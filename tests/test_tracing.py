"""Tracing: span shape, context propagation, and cost reconciliation with eval reports."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from evals import runner
from klaus.core.planner import OpenAIPlanner
from klaus.core.tracing import read_trace, trace_totals

ROOT = Path(__file__).resolve().parent.parent


def _fake_openai(monkeypatch) -> None:
    """Planner calls plan nothing; judge calls pass. Token counts vary per call."""
    import openai

    calls = {"n": 0}

    def create(**kwargs: Any) -> Any:
        calls["n"] += 1
        n = calls["n"]
        if kwargs.get("response_format", {}).get("type") == "json_object":
            content = json.dumps({"pass": True})
        else:
            content = json.dumps({"reflection": {"observed": "x", "next": "done"}, "steps": []})
        usage = SimpleNamespace(prompt_tokens=1000 + 37 * n, completion_tokens=11 + n,
                                prompt_tokens_details=SimpleNamespace(cached_tokens=n % 3 * 50))
        return SimpleNamespace(usage=usage, choices=[SimpleNamespace(
            message=SimpleNamespace(content=content))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "OpenAI", lambda **_: client)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")


def test_eval_trace_cost_equals_report(monkeypatch, tmp_path) -> None:
    """Sum of llm.cost_usd over the run's spans == the report's total cost (1e-6)."""
    from evals.scorer import openai_judge

    _fake_openai(monkeypatch)
    tasks = runner.load_tasks("mock")
    assert any(t.get("judge") for t in tasks)  # the judge path is covered too
    report = runner.run_eval(tasks, OpenAIPlanner(model="gpt-4o-mini", temperature=0),
                             judge=openai_judge(), trace_dir=tmp_path / "traces", repeat=2)
    s = report["summary"]
    totals = trace_totals(tmp_path / "traces")
    assert s["cost_usd"] > 0
    assert abs(totals["cost_usd"] - s["cost_usd"]) < 1e-6
    assert (totals["tokens_in"], totals["tokens_out"]) == (s["tokens_in"], s["tokens_out"])
    # One trace per task run, each findable by its id.
    assert totals["traces"] == s["n_tasks"]
    for d in report["details"]:
        assert (tmp_path / "traces" / f"{d['trace_id']}.jsonl").exists()


def _committed_traced_reports() -> list[Path]:
    paths = []
    for path in sorted((ROOT / "results").glob("*.json")):
        try:
            summary = json.loads(path.read_text()).get("summary", {})
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(summary, dict) and summary.get("trace_dir"):
            paths.append(path)
    return paths


@pytest.mark.parametrize("path", _committed_traced_reports(), ids=lambda p: p.name)
def test_committed_eval_trace_cost_equals_report(path: Path) -> None:
    """Every committed eval report with traces reconciles with them."""
    report = json.loads(path.read_text())
    s = report["summary"]
    folder = ROOT / s["trace_dir"]
    assert folder.is_dir(), f"{folder} missing"
    totals = trace_totals(folder)
    assert totals["traces"] == s["n_tasks"]
    assert abs(totals["cost_usd"] - s["cost_usd"]) < 1e-6
    assert (totals["tokens_in"], totals["tokens_out"]) == (s["tokens_in"], s["tokens_out"])


def test_parallel_tool_spans_are_children_of_the_run(monkeypatch, tmp_path) -> None:
    from klaus.core.agent import KlausAgent
    from klaus.core.policy import policy_for
    from klaus.core.registry import WorkerRegistry
    from klaus.core.tracing import current_trace_id
    from klaus.workers.utility import UtilityWorker

    class TwoSteps:
        name = "fake"
        usage: list = []

        def __init__(self):
            self.rounds = 0

        def status(self):
            return {"name": "fake", "model": ""}

        def plan(self, goal, tools, history, blocked):
            self.rounds += 1
            if self.rounds > 1:
                return []
            return [{"worker": "utility", "action": "echo", "kwargs": {"text": t}}
                    for t in ("a", "b")]

    monkeypatch.setenv("KLAUS_TRACE_DIR", str(tmp_path))
    registry = WorkerRegistry()
    registry.register(UtilityWorker())
    seen: list[str] = []

    def grab(event):
        seen.append(current_trace_id())

    KlausAgent(registry=registry, planner=TwoSteps()).handle_goal(
        "echo", on_event=grab, tool_policy=policy_for(True), run_id="run-1")
    (path,) = tmp_path.glob("*.jsonl")
    spans = read_trace(path)
    run = next(s for s in spans if s["name"] == "klaus.run")
    tools = [s for s in spans if s["name"] == "tool.utility.echo"]
    assert run["attributes"]["klaus.run_id"] == "run-1"
    assert len(tools) == 2 and all(t["parent_id"] == run["span_id"] for t in tools)
    assert {json.loads(t["attributes"]["klaus.args"])["text"] for t in tools} == {"a", "b"}
    assert path.stem == seen[0]


def test_api_costs_match_span_costs(monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from klaus.core.agent import KlausAgent
    from klaus.web.app import create_app
    from klaus.web.auth import hash_password, reset_limits

    owner = {"email": "owner@example.com", "password": "correct-horse"}
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", owner["email"])
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", owner["password"])
    _fake_openai(monkeypatch)
    reset_limits()
    agent = KlausAgent(planner=OpenAIPlanner(model="gpt-4o-mini", temperature=0))
    with TestClient(create_app(agent=agent)) as client:
        client.app.state.history.create_user("guest@example.com", hash_password("longpassword"))
        assert client.post("/api/auth/login", json=owner).status_code == 200
        ids = [client.post("/api/tasks", json={"goal": f"goal {i}"}).json()["id"]
               for i in range(3)]
        span_cost = trace_totals(tmp_path / "traces")["cost_usd"]
        assert span_cost > 0
        for by in ("task", "user", "day"):
            body = client.get(f"/api/costs?by={by}").json()
            assert abs(body["total"]["cost_usd"] - span_cost) < 1e-6
            assert abs(sum(r["cost_usd"] for r in body["rows"]) - span_cost) < 1e-6
        assert client.get("/api/costs?by=week").status_code == 422
        runs = client.get("/api/runs").json()["runs"]
        assert {r["id"] for r in runs} == set(ids)
        trace = client.get(f"/api/runs/{ids[0]}/trace").json()
        names = [s["name"] for s in trace["spans"]]
        assert names[0] == "klaus.run" and "llm.plan" in names

        client.post("/api/auth/logout")
        guest = {"email": "guest@example.com", "password": "longpassword"}
        assert client.post("/api/auth/login", json=guest).status_code == 200
        assert client.get("/api/costs?by=task").status_code == 403
        assert client.get("/api/runs").json()["runs"] == []
        assert client.get(f"/api/runs/{ids[0]}/trace").status_code == 404
    reset_limits()


def test_klaus_trace_replays_a_run(monkeypatch, tmp_path, capsys) -> None:
    from klaus.cli import main
    from klaus.core.agent import KlausAgent
    from klaus.core.planner import DemoPlanner
    from klaus.core.policy import policy_for

    monkeypatch.setenv("KLAUS_TRACE_DIR", str(tmp_path))
    KlausAgent(planner=DemoPlanner()).handle_goal(
        "What is 17 * 23?", tool_policy=policy_for(True), run_id="demo-run-1")
    assert main(["trace", "demo-run-1", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "run demo-run-1" in out and "plan round" in out and "tool utility." in out
    assert "391" in out and "final (" in out
    assert main(["trace", "no-such-run", "--dir", str(tmp_path)]) == 1
