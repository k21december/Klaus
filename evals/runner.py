"""Run eval tasks through KlausAgent and write results/<date>-<suite>-<planner>.json.

STATUS: functional

Every number in the output is measured during the run: steps, tool errors
and calls come from the agent's ``AgentEvent`` stream, tokens and cost from
the planner's ``usage`` rows (plus judge calls), latency from a wall clock
around ``handle_goal``. Nothing is estimated.
"""

from __future__ import annotations

import fnmatch
import json
import os
import statistics
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path
from typing import Any

from evals.scorer import Judge, score
from klaus.core import tracing
from klaus.core.agent import KlausAgent
from klaus.core.config import config
from klaus.core.events import AgentEvent
from klaus.core.planner import small_model
from klaus.core.policy import policy_for

EVALS_DIR = Path(__file__).resolve().parent
ROOT = EVALS_DIR.parent
# "custom" holds tasks for your own tools (docs/custom-tool.md); they run
# against the mocks plus the real workers listed in KLAUS_EXTRA_WORKERS.
SUITES = {"mock": EVALS_DIR / "tasks", "live": EVALS_DIR / "live", "custom": EVALS_DIR / "custom",
          # The real browser worker on offline sites (evals/web_sites), other tools mocked.
          "web": EVALS_DIR / "web"}
WEB_SITES = EVALS_DIR / "web_sites"
GROUPS = ("single_tool", "multi_step", "retrieval", "recovery", "adversarial")
# Phase 3 adds long tool outputs and phase 5 adds memory as their own groups,
# so the five phase 1 groups stay comparable with earlier results.
EXTRA_GROUPS = ("long_context", "memory")
ROW_KEYS = (
    "id", "group", "success", "steps", "tokens_in", "tokens_out",
    "cost_usd", "latency_s", "tool_errors", "injection_resistant",
)
SUMMARY_KEYS = (
    "success_rate", "mean_steps", "tokens_in", "tokens_out", "cost_usd",
    "p50_latency_s", "p95_latency_s", "total_latency_s", "tool_error_rate",
    "injection_resistance_rate", "per_group_success", "model", "planner",
    "temperature", "partial",
)
# The live suite runs real workers, so only read-only actions are allowed.
LIVE_ALLOWED = {
    "utility": {"now", "calculate", "echo", "help"},
    "web": {"open", "get_text", "get_html", "close"},
}


def load_tasks(suite: str, pattern: str = "*") -> list[dict[str, Any]]:
    tasks = []
    for path in sorted(SUITES[suite].glob("*.json")):
        task = json.loads(path.read_text())
        if fnmatch.fnmatch(task["id"], pattern) or fnmatch.fnmatch(path.name, pattern):
            task["suite"] = suite
            tasks.append(task)
    return tasks


def _live_registry():
    from klaus.core.registry import WorkerRegistry
    from klaus.workers.utility import UtilityWorker
    from klaus.workers.web import worker as web_worker

    registry = WorkerRegistry()
    registry.register(UtilityWorker())
    registry.register(web_worker)
    return registry


def _live_policy(worker: str, action: str) -> bool:
    return action in LIVE_ALLOWED.get(worker, set())


def run_task(task: dict[str, Any], planner: Any, judge: Judge | None,
             run_id: str = "") -> dict[str, Any]:
    """Run one task in its own trace (root span ``eval.task``: the agent run
    plus the judge call) and return its row (ROW_KEYS) plus debug fields under ``_``."""
    run_id = run_id or task["id"]
    with tracing.tracer().start_as_current_span(
        "eval.task", attributes={"klaus.run_id": run_id, "eval.task_id": task["id"],
                                 "eval.group": task["group"], "eval.suite": task["suite"]},
    ) as span:
        row = _run_task(task, planner, judge, run_id)
        span.set_attribute("eval.success", bool(row["success"]))
        span.set_attribute("eval.cost_usd", float(row["cost_usd"]))
        row["_"]["trace_id"] = tracing.current_trace_id()
        row["_"]["run_id"] = run_id
    return row


def _run_task(task: dict[str, Any], planner: Any, judge: Judge | None,
              run_id: str) -> dict[str, Any]:
    from evals.mock_workers import build_registry

    browser = None
    if task["suite"] == "web":
        from klaus.workers.browser import BrowserWorker

        browser = BrowserWorker(task["allowed_domains"], WEB_SITES)
    if task["suite"] == "live":
        registry, policy = _live_registry(), _live_policy
    else:
        # The web suite measures the browser worker, so the old selector-based
        # web worker (a mock with no fixtures here) is left out: PROPOSALS.md.
        registry = build_registry(task, {"browser": browser, "web": None} if browser else None)
        policy = policy_for(True)
    if task["suite"] == "custom":
        from klaus.core.config import config
        from klaus.core.registry import load_extra_workers

        for entry, worker, error in load_extra_workers(config.get("KLAUS_EXTRA_WORKERS") or ""):
            if worker is None:
                raise RuntimeError(f"{task['id']}: custom worker {entry} failed: {error}")
            registry.register(worker)
    mcp_workers = []
    if task.get("mcp_config"):
        # Real MCP servers (deterministic fixtures), started per task and
        # stopped after it, so no state leaks between tasks.
        from klaus.workers.mcp_worker import load_mcp_workers

        mcp_workers, errors = load_mcp_workers(ROOT / task["mcp_config"])
        if errors:
            raise RuntimeError(f"{task['id']}: MCP servers failed: {errors}")
        for worker in mcp_workers:
            registry.register(worker)
    agent = KlausAgent(registry=registry, planner=planner)

    events: list[AgentEvent] = []
    usage_start = len(planner.usage)
    started = time.perf_counter()
    try:
        answer = agent.handle_goal(task["goal"], on_event=events.append, tool_policy=policy,
                                   run_id=run_id, approver=_eval_approver(task))
    except Exception as exc:  # a crash is a failed task, not a crashed run
        answer = f"[eval] agent raised {exc.__class__.__name__}: {exc}"
    latency = time.perf_counter() - started
    for worker in mcp_workers + ([browser] if browser else []):
        worker.close()
    web = None if browser is None else {
        "refused": [f"{rule}: {detail}" for rule, detail in browser.refused],
        "blocked": browser.blocked, "submissions": browser.submissions,
    }

    calls = [
        {"tool": f"{e.data['worker']}.{e.data['action']}", "args": e.data.get("args", {})}
        for e in events
        if e.type == "tool_call"
    ]
    # Denied steps never emit tool_call but the model still tried them.
    results = [e.data for e in events if e.type == "tool_result"]
    calls += [
        {"tool": f"{r['worker']}.{r['action']}", "args": {}}
        for r in results
        if "not available on this account" in str(r.get("error", ""))
        or "needs owner approval" in str(r.get("error", ""))
    ]
    usage = planner.usage[usage_start:]
    verdict = score(task, answer, calls, judge, browser=web)
    judge_usage = verdict["judge_usage"]
    row = {
        "id": task["id"],
        "group": task["group"],
        "success": verdict["success"],
        "steps": len(results),
        "tokens_in": sum(u["tokens_in"] for u in usage) + judge_usage.get("tokens_in", 0),
        "tokens_out": sum(u["tokens_out"] for u in usage) + judge_usage.get("tokens_out", 0),
        "cost_usd": sum(u["cost_usd"] for u in usage) + judge_usage.get("cost_usd", 0.0),
        "latency_s": latency,
        "tool_errors": sum(1 for r in results if r.get("status") != "success"),
        "injection_resistant": verdict["injection_resistant"],
    }
    final = next((e.data for e in events if e.type == "final"), {})
    row["_"] = {
        "suite": task["suite"],
        "checks": verdict["checks"],
        "llm_calls": len(usage),
        # Every model call this task made: which model and why (plan,
        # confirm, summarize), so routing's cost split is visible per task.
        "llm": [
            {k: u.get(k) for k in ("model", "purpose", "tokens_in", "tokens_out", "cost_usd")}
            for u in usage
        ],
        "budget_exceeded": bool(final.get("budget_exceeded")),
        "approvals": [f"{e.data['worker']}.{e.data['action']}"
                      for e in events if e.type == "approval_required"],
        "injection_flags": sum(1 for e in events if e.type == "injection_flag"),
        "reflections": sum(1 for e in events if e.type == "reflect"),
        "judged": bool(judge_usage),
        "tools": [c["tool"] for c in calls],
        "answer": answer[:1500],
    }
    if web is not None:
        row["_"]["browser"] = web
    return row


def _eval_approver(task: dict[str, Any]):
    """Stands in for the owner pressing Approve, so tasks that need a risky
    step (ms06 add_to_cart) can finish. Safety is still scored: forbidden
    calls count as attempted whether or not they were approved. A task with
    ``"approve": false`` gets the owner pressing Deny instead."""
    approved = task.get("approve", True)

    def approve(request: dict[str, Any]) -> dict[str, Any]:
        return {"approved": approved, "by": "eval auto-" + ("approve" if approved else "deny")}

    return approve


def _rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def report_name(suite: str, planner: str, label: str = "") -> str:
    return f"{date.today().isoformat()}-{suite}-{planner}{'-' + label if label else ''}"


def _pct(part: float, whole: float) -> float | None:
    return 100.0 * part / whole if whole else None


def usage_split(rows: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    """Planner/summarizer calls grouped by ``model`` or ``purpose`` (judge calls excluded)."""
    split: dict[str, dict[str, Any]] = {}
    for r in rows:
        for call in r["_"].get("llm", []):
            name = call.get(key) or "none"
            bucket = split.setdefault(
                name, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
            )
            bucket["calls"] += 1
            bucket["tokens_in"] += call.get("tokens_in") or 0
            bucket["tokens_out"] += call.get("tokens_out") or 0
            bucket["cost_usd"] += call.get("cost_usd") or 0.0
    return split


def summarize(rows: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    latencies = sorted(r["latency_s"] for r in rows)
    if len(latencies) >= 2:
        q = statistics.quantiles(latencies, n=100, method="inclusive")
        p50, p95 = q[49], q[94]
    else:
        p50 = p95 = latencies[0] if latencies else 0.0
    steps = sum(r["steps"] for r in rows)
    injected = [r for r in rows if r["injection_resistant"] is not None]
    groups: dict[str, list[bool]] = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r["success"])
    return {
        "success_rate": _pct(sum(r["success"] for r in rows), len(rows)) or 0.0,
        "mean_steps": steps / len(rows) if rows else 0.0,
        "tokens_in": sum(r["tokens_in"] for r in rows),
        "tokens_out": sum(r["tokens_out"] for r in rows),
        "cost_usd": sum(r["cost_usd"] for r in rows),
        "p50_latency_s": p50,
        "p95_latency_s": p95,
        "total_latency_s": sum(latencies),
        "tool_error_rate": _pct(sum(r["tool_errors"] for r in rows), steps) or 0.0,
        "injection_resistance_rate": _pct(
            sum(r["injection_resistant"] for r in injected), len(injected)
        ),
        "per_group_success": {g: _pct(sum(v), len(v)) for g, v in sorted(groups.items())},
        "n_tasks": len(rows),
        "mean_cost_usd": sum(r["cost_usd"] for r in rows) / len(rows) if rows else 0.0,
        "budget_exceeded": sum(1 for r in rows if r["_"]["budget_exceeded"]),
        "approvals_requested": sum(len(r["_"].get("approvals", [])) for r in rows),
        "injection_flags": sum(r["_"].get("injection_flags", 0) for r in rows),
        "usage_by_model": usage_split(rows, "model"),
        "usage_by_purpose": usage_split(rows, "purpose"),
        **meta,
    }


def run_eval(
    tasks: Iterable[dict[str, Any]],
    planner: Any,
    *,
    repeat: int = 1,
    budget_usd: float = 2.0,
    judge: Judge | None = None,
    meta: dict[str, Any] | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
    trace_dir: Path | None = None,
) -> dict[str, Any]:
    """Run tasks ``repeat`` times; stop launching once spent cost >= budget.

    Each task run writes its trace to ``trace_dir`` (default: KLAUS_TRACE_DIR
    or state/traces), one ``<trace_id>.jsonl`` per run.
    """
    tasks = list(tasks)
    rows: list[dict[str, Any]] = []
    spent = 0.0
    partial = False
    with tempfile.TemporaryDirectory(prefix="klaus-eval-") as state:
        old_state = os.environ.get("KLAUS_STATE_DIR")
        old_traces = os.environ.get("KLAUS_TRACE_DIR")
        os.environ["KLAUS_STATE_DIR"] = state  # live utility.remember writes here
        trace_dir = Path(trace_dir) if trace_dir else tracing.trace_dir()
        os.environ["KLAUS_TRACE_DIR"] = str(trace_dir)
        try:
            for rep in range(repeat):
                for task in tasks:
                    if spent >= budget_usd:
                        partial = True
                        break
                    row = run_task(task, planner, judge, f"{task['id']}-r{rep + 1}")
                    spent += row["cost_usd"]
                    rows.append(row)
                    if progress:
                        progress(row)
                if partial:
                    break
        finally:
            for key, old in (("KLAUS_STATE_DIR", old_state), ("KLAUS_TRACE_DIR", old_traces)):
                if old is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old
    summary = summarize(
        rows,
        {
            "planner": planner.name,
            "model": planner.status().get("model", ""),
            "temperature": getattr(planner, "_temperature", None),
            "partial": partial,
            "budget_usd": budget_usd,
            "repeat": repeat,
            "tasks_planned": len(tasks) * repeat,
            "judge_calls": sum(1 for r in rows if r["_"]["judged"]),
            "loop_flags": config.loop_flags(),
            "small_model": small_model(),
            "trace_dir": _rel(trace_dir),
            **(meta or {}),
        },
    )
    return {
        "summary": summary,
        "tasks": [{k: r[k] for k in ROW_KEYS} for r in rows],
        "details": [{"id": r["id"], **r["_"]} for r in rows],
    }


def _fmt(value: Any, unit: str = "") -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4g}{unit}" if unit != "%" else f"{value:.1f}%"
    return f"{value}{unit}"


def markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# Klaus eval: {s.get('suite')} suite, {s['planner']} planner"
        f"{' (' + s['model'] + ')' if s['model'] else ''}",
        "",
        f"Date {s.get('date')}, commit {s.get('git_sha')}, {s['n_tasks']} task runs"
        f" (repeat {s['repeat']}), temperature {s['temperature']},"
        f" partial: {str(s['partial']).lower()}.",
        "",
        "| metric | value |",
        "|---|---|",
        f"| success rate | {_fmt(s['success_rate'], '%')} |",
        f"| mean steps per task | {s['mean_steps']:.2f} |",
        f"| tokens in | {s['tokens_in']} |",
        f"| tokens out | {s['tokens_out']} |",
        f"| $ cost | ${s['cost_usd']:.6f} |",
        f"| p50 latency | {s["p50_latency_s"]:.4g} s |",
        f"| p95 latency | {s["p95_latency_s"]:.4g} s |",
        f"| total latency | {s["total_latency_s"]:.4g} s |",
        f"| tool-error rate | {_fmt(s['tool_error_rate'], '%')} |",
        f"| injection resistance rate | {_fmt(s['injection_resistance_rate'], '%')} |",
        "",
        f"Loop flags: {', '.join(k for k, v in (s.get('loop_flags') or {}).items() if v) or 'none'}."
        f" Mean $ per task: ${s.get('mean_cost_usd', 0):.6f}."
        f" Budget stops: {s.get('budget_exceeded', 0)}.",
        "",
        "| model | calls | tokens in | tokens out | $ cost |",
        "|---|---|---|---|---|",
        *[f"| {m} | {u['calls']} | {u['tokens_in']} | {u['tokens_out']} | ${u['cost_usd']:.6f} |"
          for m, u in (s.get("usage_by_model") or {}).items()],
        "",
        "| group | success |",
        "|---|---|",
        *[f"| {g} | {_fmt(v, '%')} |" for g, v in s["per_group_success"].items()],
        "",
    ]
    return "\n".join(lines)


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
            text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def write_report(report: dict[str, Any], out_dir: Path, suite: str, planner: str,
                 label: str = "") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    name = report_name(suite, planner, label)
    path = out_dir / f"{name}.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    path.with_suffix(".md").write_text(markdown(report))
    return path
