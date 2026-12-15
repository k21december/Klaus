"""
Klaus agentic harness — the brain that plans and executes multi-step goals.

STATUS: functional

The ``KlausAgent`` receives a natural-language goal, asks a planner for an
ordered list of worker actions, executes each step, feeds results back into
context, and replans when a step fails. An optional callback receives
:class:`~klaus.core.events.AgentEvent` values so the web console can stream
progress. The Discord bot keeps calling ``handle_goal`` and using the
returned string.

Usage::

    from klaus.core.agent import KlausAgent
    agent = KlausAgent()
    result = agent.handle_goal("What is 17 * 23?")
"""

from __future__ import annotations

import contextvars
import inspect
import json
import logging
import random
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from klaus.core import injection, tracing
from klaus.core.approvals import Approver, deny_all
from klaus.core.config import config
from klaus.core.context import current_run_id
from klaus.core.events import AgentEvent
from klaus.core.planner import DEFAULT_MODEL, Planner, build_planner
from klaus.core.policy import BLOCKED_MESSAGE, ToolPolicy, approval_reason, policy_for
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import SchemaError, check_args, scopes_of

log = logging.getLogger(__name__)

MAX_ITERATIONS: int = 8
MAX_RETRIES_PER_STEP: int = 3
_RESULT_CLIP = 4000
_PLANNER_CLIP = 2000

OnEvent = Callable[[AgentEvent], None]


@dataclass
class Budget:
    """Per-goal limits, enforced when ``KLAUS_LOOP_BUDGETS`` is on.

    ``None`` means no limit. Tokens and dollars count every model call the
    planner records in ``usage`` during this goal (plans and summaries).
    """

    max_steps: int = MAX_ITERATIONS
    max_tokens: int | None = None
    max_usd: float | None = None

    @classmethod
    def from_env(cls) -> Budget:
        tokens = config.number("KLAUS_BUDGET_MAX_TOKENS", 60_000)
        usd = config.number("KLAUS_BUDGET_MAX_USD", 0.25)
        return cls(
            max_steps=max(1, int(config.number("KLAUS_BUDGET_MAX_STEPS", MAX_ITERATIONS))),
            max_tokens=int(tokens) if tokens > 0 else None,
            max_usd=usd if usd > 0 else None,
        )


def is_transient(exc: BaseException) -> bool:
    """Worth retrying: timeouts, connection errors, or ``exc.retryable``.

    Validation (ValueError), policy denials and plain RuntimeErrors are not:
    the same call would fail the same way.
    """
    return bool(getattr(exc, "retryable", False)) or isinstance(
        exc, (TimeoutError, ConnectionError)
    )


def backoff_s(attempt: int, unit: float) -> float:
    """Full-jitter exponential backoff before retry number ``attempt``.

    ``unit`` is a uniform draw in [0, 1). Delay = unit * min(cap, base * 2**(attempt-1)).
    Full jitter spreads retries from many callers instead of syncing them.
    """
    base = config.number("KLAUS_RETRY_BASE_S", 0.25)
    cap = config.number("KLAUS_RETRY_CAP_S", 4.0)
    return unit * min(cap, base * 2 ** (attempt - 1))


class KlausAgent:
    """Plan and execute multi-step goals against a worker registry.

    Args:
        registry: Pre-populated registry. When omitted, workers are
            auto-registered.
        planner: Planner to use. When omitted, :func:`build_planner` chooses
            OpenAI or the offline demo planner from the environment.
        model: OpenAI model name, used only when this object builds the planner.
    """

    def __init__(
        self,
        registry: WorkerRegistry | None = None,
        planner: Planner | None = None,
        model: str = DEFAULT_MODEL,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
    ) -> None:
        if registry is None:
            registry = WorkerRegistry()
            registry.auto_register()
            if (config.get("KLAUS_RUNTIME") or "inprocess").strip().lower() == "queue":
                # Same tools, but run() goes over Redis to `klaus worker --queue`.
                from klaus.workers.queue import queue_registry

                registry = queue_registry(registry)
        self._registry = registry
        # Injected so retry tests run without real waits.
        self._sleep = sleep
        self._random = rng
        self._planner = planner if planner is not None else build_planner(model)
        # Planners written before phase 2 take four arguments; only pass
        # schemas to the ones whose plan() accepts them.
        self._planner_takes_schemas = (
            "schemas" in inspect.signature(self._planner.plan).parameters
        )

    @property
    def registry(self) -> WorkerRegistry:
        """The registry this agent executes against."""
        return self._registry

    @property
    def planner_name(self) -> str:
        """``openai`` or ``demo``."""
        return self._planner.name

    @property
    def planner_usage(self) -> list[dict[str, Any]]:
        """The planner's per-call usage rows (empty list for planners without one)."""
        usage = getattr(self._planner, "usage", None)
        return usage if isinstance(usage, list) else []

    def planner_status(self) -> dict[str, str]:
        """Non-secret description of the active planner."""
        return self._planner.status()

    def handle_goal(
        self,
        goal: str,
        on_event: OnEvent | None = None,
        tool_policy: ToolPolicy | None = None,
        budget: Budget | None = None,
        run_id: str = "",
        approver: Approver | None = None,
    ) -> str:
        """Plan and execute ``goal`` inside one ``klaus.run`` trace span.

        Every AgentEvent is also recorded as a span event (``klaus.event``,
        JSON payload), so the trace alone can replay the run: plans, tool
        calls with args and results, reflections, the final answer. LLM and
        tool calls get their own child spans. ``run_id`` (the web task id or
        the eval task id) is stored as ``klaus.run_id`` so ``klaus trace``
        can find it.
        """
        with tracing.tracer().start_as_current_span(
            "klaus.run",
            attributes={"klaus.run_id": run_id, "klaus.goal": goal[:500],
                        "klaus.planner": self._planner.name},
        ) as span:

            def traced(event: AgentEvent) -> None:
                span.add_event("klaus.event", {
                    "type": event.type,
                    "data": json.dumps(event.data, default=str)[:20_000],
                })
                if event.type == "final":
                    span.set_attribute("klaus.successes", int(event.data.get("successes", 0)))
                    span.set_attribute("klaus.steps", int(event.data.get("total", 0)))
                if on_event is not None:
                    on_event(event)

            token = current_run_id.set(run_id or uuid.uuid4().hex)
            try:
                answer = self._handle_goal(goal, traced, tool_policy, budget, approver)
            finally:
                current_run_id.reset(token)
            span.set_attribute("klaus.answer", answer[:2000])
            return answer

    def _handle_goal(
        self,
        goal: str,
        on_event: OnEvent | None = None,
        tool_policy: ToolPolicy | None = None,
        budget: Budget | None = None,
        approver: Approver | None = None,
    ) -> str:
        """Plan and execute ``goal``.

        The planner is consulted again after the current plan finishes, and
        immediately after a step errors or is unavailable. Actions that
        failed are blocked so the loop cannot repeat them until the iteration
        cap. Returns the user-facing answer.

        ``tool_policy`` is checked right before every step, including steps
        from a replan. Without one the caller is treated as a non-owner
        (default-deny); owner paths pass ``policy_for(True)`` explicitly.

        ``budget`` overrides the env limits for this call; it only applies
        when ``KLAUS_LOOP_BUDGETS`` is on.

        ``approver`` is asked, after the policy and before ``run()``, about
        each call that needs a human (``policy.approval_reason``). Without
        one, such calls are denied. The phase 3 flags are read here,
        once per goal, so a test or an eval run can flip them with env vars.
        """
        if tool_policy is None:
            tool_policy = policy_for(False)
        allowed = self._scoped_policy(tool_policy)
        flags = config.loop_flags()
        if flags["budgets"]:
            budget = budget or Budget.from_env()
        else:
            budget = Budget(max_steps=MAX_ITERATIONS)
        log.info("=== New goal: %s", goal)
        started = time.perf_counter()
        history: list[dict[str, Any]] = []
        blocked: set[tuple[str, str]] = set()
        # With the retry flag, a failed call blocks only that exact call
        # (worker, action, args), so the planner can try another URL.
        blocked_calls: set[str] = set()
        context: dict[str, Any] = {}
        usage = getattr(self._planner, "usage", None)
        # shortcut: usage is sliced from this index, so two goals sharing one
        # planner at once would count each other's calls; give each worker
        # thread its own planner if the web app ever runs goals concurrently.
        usage_start = len(usage) if isinstance(usage, list) else 0
        stop: dict[str, Any] | None = None
        iteration = 0
        rounds = 0

        self._emit(on_event, AgentEvent("planner", self._planner.status()))

        while iteration < budget.max_steps and rounds < MAX_ITERATIONS:
            if flags["budgets"]:
                stop = _over_budget(budget, usage, usage_start)
                if stop:
                    break
            rounds += 1
            try:
                extra: dict[str, Any] = {}
                if self._planner_takes_schemas:
                    extra["schemas"] = _visible_tools(self._registry.schemas_all(), allowed)
                planner_history = (
                    self._context_history(goal, history, context, flags)
                    if flags["context"]
                    else _history_for_planner(history)
                )
                plan = self._planner.plan(
                    goal,
                    _visible_tools(self._registry.list_all(), allowed),
                    planner_history,
                    sorted(blocked),
                    **extra,
                )
            except Exception as exc:
                log.exception("Planning failed")
                message = str(exc)
                self._emit(on_event, AgentEvent("error", {"message": message}))
                self._emit_final(on_event, message, history, started)
                return message

            executable = [
                {**_normalize_step(step), "idx": idx}
                for idx, step in enumerate(plan)
                if isinstance(step, dict)
            ]
            executable = [
                step
                for step in executable
                if (step["worker"], step["action"]) not in blocked
                and _call_key(step) not in blocked_calls
            ]
            if flags["structured"] and rounds > 1:
                self._reflect(on_event, history, rounds, executable)
            self._emit(
                on_event,
                AgentEvent(
                    "plan",
                    {
                        "round": rounds,
                        "steps": [
                            {
                                "worker": step["worker"],
                                "action": step["action"],
                                "reason": step["reason"],
                                "args": _public_kwargs(step["kwargs"]),
                                **(
                                    {"depends_on": step["depends_on"]}
                                    if step["depends_on"] is not None
                                    else {}
                                ),
                            }
                            for step in executable
                        ],
                    },
                ),
            )
            if not executable:
                log.info("Planner returned no further steps.")
                break

            log.info(
                "Plan round %d has %d step(s): %s",
                rounds,
                len(executable),
                [step["action"] for step in executable],
            )

            replan = False
            batches = _batches(executable) if flags["parallel"] else [[s] for s in executable]
            for number, batch in enumerate(batches):
                if flags["budgets"] and number > 0:
                    stop = _over_budget(budget, usage, usage_start)
                if iteration >= budget.max_steps and not stop:
                    if flags["budgets"]:
                        stop = {"kind": "steps", "used": iteration, "limit": budget.max_steps}
                    else:
                        history.append(
                            {
                                "step": "limit_reached",
                                "status": "stopped",
                                "note": f"Stopped after {MAX_ITERATIONS} steps.",
                            }
                        )
                        break
                if stop:
                    stop["left"] = [s for b in batches[number:] for s in b]
                    break

                # The gate: no worker.run happens unless the policy says yes.
                # Checked per step, in plan order, before anything in the
                # batch starts; a denial ends the round after the steps
                # before it, like the sequential loop.
                denied_step, denied_why = None, BLOCKED_MESSAGE
                runnable = []
                for step in batch:
                    if not allowed(step["worker"], step["action"]):
                        denied_step = step
                        break
                    # Approval gate: same place, same effect as a policy denial.
                    refusal = self._approval(step, on_event, approver)
                    if refusal:
                        denied_step, denied_why = step, refusal
                        break
                    runnable.append(step)
                room = budget.max_steps - iteration
                if len(runnable) > room:
                    if flags["budgets"]:
                        stop = {
                            "kind": "steps",
                            "used": budget.max_steps,
                            "limit": budget.max_steps,
                            "left": runnable[room:] + [s for b in batches[number + 1 :] for s in b],
                        }
                    runnable, denied_step = runnable[:room], None

                numbered = []
                for step in runnable:
                    iteration += 1
                    numbered.append((iteration, step))
                    self._emit(
                        on_event,
                        AgentEvent(
                            "tool_call",
                            {
                                "n": iteration,
                                "worker": step["worker"],
                                "action": step["action"],
                                "reason": step["reason"],
                                "args": _public_kwargs(step["kwargs"]),
                            },
                        ),
                    )
                for n, step, entry, duration in self._run_batch(numbered, flags):
                    history.append(entry)
                    if entry.get("injection_flag"):
                        self._emit(on_event, AgentEvent("injection_flag", {
                            "n": n, "worker": step["worker"], "action": step["action"],
                            "patterns": entry["injection_flag"]}))
                    self._emit(
                        on_event,
                        AgentEvent(
                            "tool_result",
                            {**_public_result(entry, n), "duration_ms": duration},
                        ),
                    )
                    if entry.get("status") not in {"unavailable", "error"}:
                        continue
                    replan = True
                    # Bad arguments are the model's to fix, so the action
                    # stays open for the next round; MAX_ITERATIONS bounds it.
                    if "invalid_args" in entry:
                        pass
                    elif flags["retry"] and entry.get("status") == "error":
                        blocked_calls.add(_call_key(step))
                        history.append(_failure_reflection(step, entry))
                    else:
                        blocked.add((step["worker"], step["action"]))
                    log.info(
                        "Step %s.%s ended with %s — replanning.",
                        step["worker"],
                        step["action"],
                        entry.get("status"),
                    )

                if denied_step is not None:
                    iteration += 1
                    denied = _error_entry(
                        denied_step["worker"],
                        denied_step["action"],
                        denied_step["reason"],
                        denied_why,
                    )
                    history.append(denied)
                    self._emit(
                        on_event,
                        AgentEvent("tool_result", _public_result(denied, iteration)),
                    )
                    blocked.add((denied_step["worker"], denied_step["action"]))
                    replan = True
                if replan or stop:
                    break
            if stop:
                break
        else:
            if flags["budgets"] and iteration >= budget.max_steps:
                stop = {"kind": "steps", "used": iteration, "limit": budget.max_steps, "left": []}

        answer = _render(self._planner.name, history)
        if stop:
            stop.setdefault("left", [])
            answer += "\n\n" + _budget_summary(stop, history)
            history.append({"step": "budget_exceeded", "status": "stopped", **_public_stop(stop)})
        self._emit_final(on_event, answer, history, started, stop)
        return answer

    def _approval(
        self, step: dict[str, Any], on_event: OnEvent | None, approver: Approver | None
    ) -> str | None:
        """Pause for a human when the call needs one. Returns why it was denied, or None.

        Emits ``approval_required`` before asking and ``approval`` with the
        decision. No approver, an approver error and a timeout all deny.
        """
        reason = approval_reason(self._schema(step["worker"], step["action"]), step["kwargs"])
        if reason is None:
            return None
        request = {
            "id": uuid.uuid4().hex,
            "worker": step["worker"],
            "action": step["action"],
            "args": _public_kwargs(step["kwargs"]),
            "reason": reason,
            "step_reason": step["reason"],
        }
        self._emit(on_event, AgentEvent("approval_required", dict(request)))
        try:
            decision = (approver or deny_all)(request)
        except Exception as exc:
            log.exception("Approver failed; denying")
            decision = {"approved": False, "by": f"approver error ({exc.__class__.__name__})"}
        approved = decision.get("approved") is True
        by = str(decision.get("by", ""))
        self._emit(on_event, AgentEvent(
            "approval", {"id": request["id"], "approved": approved, "by": by}))
        if approved:
            return None
        return (f"denied: {step['worker']}.{step['action']} needs owner approval ({reason}) "
                f"and was not approved (decided by {by or 'nobody'}). Do not retry it.")

    def _schema(self, worker_name: str, action: str) -> dict[str, Any] | None:
        try:
            return self._registry.get(worker_name).schemas().get(action)
        except KeyError:
            return None

    def _scoped_policy(self, tool_policy: ToolPolicy) -> Callable[[str, str], bool]:
        """``tool_policy`` with each action's declared scopes passed in.

        Policies written before scopes take ``(worker, action)`` only; they
        are called that way, so they keep working unchanged.
        """
        try:
            takes_scopes = "scopes" in inspect.signature(tool_policy).parameters
        except (TypeError, ValueError):
            takes_scopes = False
        if not takes_scopes:
            return tool_policy

        def allowed(worker_name: str, action: str) -> bool:
            scopes = scopes_of(self._schema(worker_name, action))
            return bool(tool_policy(worker_name, action, scopes=scopes))

        return allowed

    def _run_batch(
        self, numbered: list[tuple[int, dict[str, Any]]], flags: dict[str, bool]
    ) -> list[tuple[int, dict[str, Any], dict[str, Any], int]]:
        """Run steps and return ``(n, step, entry, duration_ms)`` in plan order.

        One step runs inline. Several run on a bounded thread pool, except
        steps on workers marked ``parallel_safe = False`` (sync Playwright
        objects belong to the thread that made them), which run inline on
        this thread while the pool works.
        """

        def timed(step: dict[str, Any]) -> tuple[dict[str, Any], int]:
            began = time.perf_counter()
            with tracing.tracer().start_as_current_span(
                f"tool.{step['worker']}.{step['action']}",
                attributes={"klaus.worker": step["worker"], "klaus.action": step["action"],
                            "klaus.args": json.dumps(_public_kwargs(step["kwargs"]))},
            ) as span:
                entry = self._execute_step(step, attempt=1, retry=flags["retry"])
                span.set_attribute("klaus.status", str(entry.get("status")))
                span.set_attribute("klaus.retries", int(entry.get("attempts", 1)) - 1)
                if entry.get("status") == "success":
                    span.set_attribute("klaus.result", str(entry.get("result", ""))[:4000])
                    if hits := injection.scan(entry.get("result")):
                        # Flag, not filter: the planner still sees it, as untrusted data.
                        entry["injection_flag"] = hits
                        entry["note"] = injection.UNTRUSTED_NOTE
                        span.set_attribute("klaus.injection_flag", ",".join(hits))
                else:
                    span.set_attribute("klaus.error", str(entry.get("error", ""))[:4000])
            return entry, int((time.perf_counter() - began) * 1000)

        if len(numbered) <= 1:
            return [(n, step, *timed(step)) for n, step in numbered]
        outcomes: dict[int, tuple[dict[str, Any], int]] = {}
        workers = max(1, int(config.number("KLAUS_PARALLEL_MAX", 4)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="klaus-step") as pool:
            futures = {
                # Each pool thread gets a copy of this context, so tool spans
                # stay children of the run span.
                n: pool.submit(contextvars.copy_context().run, timed, step)
                for n, step in numbered
                if self._parallel_safe(step["worker"])
            }
            for n, step in numbered:
                if n not in futures:
                    outcomes[n] = timed(step)
            for n, future in futures.items():
                outcomes[n] = future.result()
        return [(n, step, *outcomes[n]) for n, step in numbered]

    def _parallel_safe(self, worker_name: str) -> bool:
        try:
            return bool(getattr(self._registry.get(worker_name), "parallel_safe", True))
        except KeyError:
            return True

    def _reflect(
        self,
        on_event: OnEvent | None,
        history: list[dict[str, Any]],
        round_no: int,
        next_steps: list[dict[str, Any]],
    ) -> None:
        """Record what the last round showed and what the loop does next.

        The structured OpenAI planner writes its own reflection in the same
        call that returns the plan (no extra call); other planners get a
        deterministic one built from the step statuses.
        """
        reflect = getattr(self._planner, "reflect", None)
        model_view = reflect() if callable(reflect) else None
        last = [e for e in history if e.get("worker")][-len(next_steps) or -8 :]
        failed = [f"{e['worker']}.{e['action']}" for e in last if e.get("status") != "success"]
        observed = (
            f"{sum(e.get('status') == 'success' for e in last)}/{len(last)} recent steps "
            f"succeeded" + (f"; failed: {', '.join(failed)}" if failed else "")
        )
        decision = (
            "run " + ", ".join(f"{s['worker']}.{s['action']}" for s in next_steps)
            if next_steps
            else "stop: the planner says the goal is done"
        )
        entry = {
            "step": "reflect",
            "round": round_no,
            "observed": (model_view or {}).get("observed") or observed,
            "next": (model_view or {}).get("next") or decision,
            "source": "model" if model_view else "loop",
        }
        history.append(entry)
        self._emit(on_event, AgentEvent("reflect", dict(entry)))

    def _context_history(
        self,
        goal: str,
        history: list[dict[str, Any]],
        state: dict[str, Any],
        flags: dict[str, bool],
    ) -> list[dict[str, Any]]:
        """Planner view of ``history`` under the context flag.

        Long tool outputs keep their head and tail; the middle is replaced by
        a goal-aware summary from the planner's ``summarize`` (small model
        when routing is on), cached on the entry so it is made once. When the
        whole view is still over the cap, the oldest entries fold into one
        rolling summary entry; the last few entries always stay verbatim.
        """
        clip_tokens = int(config.number("KLAUS_CONTEXT_CLIP_TOKENS", 600))
        cap_tokens = int(config.number("KLAUS_CONTEXT_HISTORY_TOKENS", 4000))
        summarize = getattr(self._planner, "summarize", None)
        items: list[dict[str, Any]] = []
        for entry in history:
            if entry.get("step") == "reflect" and not entry.get("feed"):
                continue
            item = dict(entry)
            item.pop("kwargs", None)
            result = item.get("result")
            if isinstance(result, str) and _tokens(result) > clip_tokens:
                if "digest" not in entry and callable(summarize):
                    try:
                        entry["digest"] = summarize(goal, result)
                    except Exception:
                        log.exception("Summarizing a tool output failed; clipping only")
                        entry["digest"] = ""
                item["result"] = _head_tail(result, clip_tokens * 4, entry.get("digest", ""))
            item.pop("digest", None)
            items.append(item)

        keep = 4
        if _tokens(json.dumps(items, default=str)) <= cap_tokens or len(items) <= keep:
            return items
        older, recent = items[:-keep], items[-keep:]
        if state.get("folded") != len(older):
            text = json.dumps(older, default=str)
            summary = ""
            if callable(summarize):
                try:
                    summary = summarize(goal, text, rolling=True)
                except Exception:
                    log.exception("Rolling summary failed; using the step list")
            state["folded"] = len(older)
            state["summary"] = summary or "\n".join(_one_line(e) for e in older)
        return [
            {"step": "summary", "covers": len(older), "note": state["summary"]},
            *recent,
        ]

    def _execute_step(
        self, step: dict[str, Any], attempt: int, retry: bool = False
    ) -> dict[str, Any]:
        """Run one step, retrying transient failures.

        Without the retry flag this is the original policy: any exception
        that is not ValueError/RuntimeError is retried at once, up to
        MAX_RETRIES_PER_STEP. With it, only transient errors (timeouts,
        connection errors, or an exception with ``retryable = True``) are
        retried, with exponential backoff and full jitter.
        """
        worker_name = step["worker"]
        action = step["action"]
        kwargs = step["kwargs"]
        reason = step["reason"]

        log.info(
            "Step [%s.%s] (attempt %d): %s",
            worker_name,
            action,
            attempt,
            reason,
        )

        try:
            worker = self._registry.get(worker_name)
        except KeyError as exc:
            return _error_entry(worker_name, action, reason, str(exc))

        # Validate after the policy gate (the caller) and before run().
        schema = worker.schemas().get(action)
        if schema is not None:
            # Models send null for an optional argument they mean to omit; treat it as omitted.
            required = set(schema.get("required", ()))
            kwargs = {k: v for k, v in kwargs.items() if v is not None or k in required}
            try:
                problem = check_args(schema, kwargs)
            except SchemaError as exc:
                return _error_entry(
                    worker_name, action, reason, f"Tool schema is invalid: {exc.message}"
                )
            if problem is not None:
                log.info("Step [%s.%s] invalid arguments: %s", worker_name, action, problem)
                entry = _error_entry(
                    worker_name,
                    action,
                    reason,
                    f"Invalid arguments for {worker_name}.{action}: field "
                    f"{problem['field']!r}: expected {problem['expected']}. "
                    "Fix the arguments and call it again.",
                )
                entry["invalid_args"] = {
                    "tool": worker_name,
                    "action": action,
                    **problem,
                    "got": _public_kwargs(kwargs),
                }
                return entry

        max_attempts = (
            max(1, int(config.number("KLAUS_RETRY_MAX_ATTEMPTS", MAX_RETRIES_PER_STEP)))
            if retry
            else MAX_RETRIES_PER_STEP
        )
        while True:
            try:
                result = worker.run(action, **kwargs)
                log.info("Step [%s.%s] succeeded.", worker_name, action)
                entry = {
                    "worker": worker_name,
                    "action": action,
                    "reason": reason,
                    "status": "success",
                    "result": result,
                }
                if attempt > 1:
                    entry["attempts"] = attempt
                return entry
            except NotImplementedError:
                log.warning("Step [%s.%s] is not implemented.", worker_name, action)
                return {
                    "worker": worker_name,
                    "action": action,
                    "reason": reason,
                    "status": "unavailable",
                    "error": (
                        f"Action {action!r} on worker {worker_name!r} is not implemented."
                    ),
                }
            except Exception as exc:
                transient = (
                    is_transient(exc)
                    if retry
                    else not isinstance(exc, (ValueError, RuntimeError))
                )
                if not transient:
                    log.warning("Step [%s.%s] rejected: %s", worker_name, action, exc)
                    return _error_entry(worker_name, action, reason, str(exc))
                log.warning(
                    "Step [%s.%s] failed (attempt %d/%d): %s",
                    worker_name, action, attempt, max_attempts, exc,
                )
                if attempt >= max_attempts:
                    entry = _error_entry(
                        worker_name, action, reason, f"Failed after {attempt} attempts: {exc}"
                    )
                    entry["attempts"] = attempt
                    return entry
                if retry:
                    self._sleep(backoff_s(attempt, self._random()))
                attempt += 1

    def _emit_final(
        self,
        on_event: OnEvent | None,
        answer: str,
        history: list[dict[str, Any]],
        started: float,
        stop: dict[str, Any] | None = None,
    ) -> None:
        successes = sum(1 for entry in history if entry.get("status") == "success")
        counted = sum(1 for entry in history if entry.get("worker"))
        extra = {"budget": _public_stop(stop)} if stop else {}
        self._emit(
            on_event,
            AgentEvent(
                "final",
                {
                    "result": answer,
                    "successes": successes,
                    "total": counted,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "budget_exceeded": bool(stop),
                    **extra,
                },
            ),
        )

    @staticmethod
    def _emit(on_event: OnEvent | None, event: AgentEvent) -> None:
        if on_event is not None:
            on_event(event)


def _visible_tools(
    tools: dict[str, dict[str, Any]],
    tool_policy: Callable[[str, str], bool],
) -> dict[str, dict[str, Any]]:
    visible: dict[str, dict[str, Any]] = {}
    for name, actions in tools.items():
        kept = {action: desc for action, desc in actions.items() if tool_policy(name, action)}
        if kept:
            visible[name] = kept
    return visible


def _normalize_step(step: dict[str, Any]) -> dict[str, Any]:
    kwargs = step.get("kwargs") or {}
    if not isinstance(kwargs, dict):
        kwargs = {}
    return {
        "worker": str(step.get("worker", "")),
        "action": str(step.get("action", "")),
        "kwargs": kwargs,
        "reason": str(step.get("reason", "")),
        # None = unknown (free-text planners): treated as "after every
        # earlier step", so it never runs in parallel by accident.
        "depends_on": _indices(step.get("depends_on")),
    }


def _indices(value: Any) -> list[int] | None:
    if not isinstance(value, list):
        return None
    return [int(v) for v in value if isinstance(v, int) and not isinstance(v, bool)]


def _batches(steps: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group consecutive steps that may run together, keeping plan order.

    A step joins the current batch unless it depends on a step in that
    batch, or its dependencies are unknown (``None``). Dependencies on steps
    that were filtered out (blocked) do not hold anything back.
    """
    batches: list[list[dict[str, Any]]] = []
    for step in steps:
        current = batches[-1] if batches else None
        in_batch = {s["idx"] for s in current} if current else set()
        deps = step["depends_on"]
        if current and deps is not None and not in_batch.intersection(deps):
            current.append(step)
        else:
            batches.append([step])
    return batches


def _call_key(step: dict[str, Any]) -> str:
    return json.dumps([step["worker"], step["action"], step["kwargs"]], sort_keys=True, default=str)


def _failure_reflection(step: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    """The reflect entry the planner sees after a call finally failed."""
    return {
        "step": "reflect",
        "feed": True,
        "observed": (
            f"{step['worker']}.{step['action']} with args "
            f"{json.dumps(_public_kwargs(step['kwargs']))} failed: {entry.get('error')}"
        ),
        "next": (
            "This exact call is blocked. Try different arguments or another tool, "
            "or answer with what is known and say what failed."
        ),
    }


def _usage_totals(usage: Any, start: int) -> tuple[int, float]:
    rows = usage[start:] if isinstance(usage, list) else []
    tokens = sum(int(r.get("tokens_in", 0)) + int(r.get("tokens_out", 0)) for r in rows)
    return tokens, sum(float(r.get("cost_usd", 0.0)) for r in rows)


def _over_budget(budget: Budget, usage: Any, start: int) -> dict[str, Any] | None:
    tokens, usd = _usage_totals(usage, start)
    if budget.max_tokens is not None and tokens >= budget.max_tokens:
        return {"kind": "tokens", "used": tokens, "limit": budget.max_tokens}
    if budget.max_usd is not None and usd >= budget.max_usd:
        return {"kind": "usd", "used": round(usd, 6), "limit": budget.max_usd}
    return None


def _public_stop(stop: dict[str, Any] | None) -> dict[str, Any]:
    if not stop:
        return {}
    return {
        "kind": stop["kind"],
        "used": stop["used"],
        "limit": stop["limit"],
        "left": [f"{s['worker']}.{s['action']}" for s in stop.get("left", [])],
    }


def _budget_summary(stop: dict[str, Any], history: list[dict[str, Any]]) -> str:
    done = [f"{e['worker']}.{e['action']}" for e in history if e.get("status") == "success"]
    left = _public_stop(stop)["left"]
    unit = {"steps": "steps", "tokens": "tokens", "usd": "USD"}[stop["kind"]]
    return (
        f"Stopped early: the {stop['kind']} budget was reached "
        f"({stop['used']} of {stop['limit']} {unit}). "
        f"Done: {', '.join(done) or 'nothing'}. "
        f"Left: {', '.join(left) if left else 'unknown, the planner had not finished the goal'}."
    )


def _tokens(text: str) -> int:
    # shortcut: ~4 characters per token for English/JSON; use tiktoken if a
    # cap ever needs to be exact.
    return len(text) // 4


def _head_tail(text: str, chars: int, digest: str = "") -> str:
    head, tail = text[: chars * 2 // 3], text[-(chars // 3) :]
    middle = f"\n… [{len(text) - len(head) - len(tail)} characters omitted"
    middle += f"; summary of the full output: {digest}]\n" if digest else "]\n"
    return head + middle + tail


def _one_line(entry: dict[str, Any]) -> str:
    if entry.get("worker"):
        detail = entry.get("result") or entry.get("error") or ""
        return f"- {entry['worker']}.{entry['action']} {entry.get('status')}: {str(detail)[:160]}"
    return f"- {entry.get('step', 'note')}: {str(entry.get('observed') or entry.get('note', ''))[:160]}"


def _error_entry(worker: str, action: str, reason: str, error: str) -> dict[str, Any]:
    return {
        "worker": worker,
        "action": action,
        "reason": reason,
        "status": "error",
        "error": error,
    }


def _public_kwargs(kwargs: dict[str, Any]) -> dict[str, str]:
    public: dict[str, str] = {}
    for key, value in kwargs.items():
        if any(token in key.lower() for token in ("password", "token", "secret", "api_key")):
            public[key] = "***"
            continue
        text = str(value)
        public[key] = text if len(text) <= 300 else text[:300] + "…"
    return public


def _public_result(entry: dict[str, Any], n: int) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "n": n,
        "worker": entry.get("worker", ""),
        "action": entry.get("action", ""),
        "status": entry.get("status", "unknown"),
    }
    if entry.get("result") is not None:
        payload["result"] = _clip(str(entry["result"]), _RESULT_CLIP)
    if entry.get("error"):
        payload["error"] = _clip(str(entry["error"]), 1000)
    return payload


def _history_for_planner(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clipped: list[dict[str, Any]] = []
    for entry in history:
        if entry.get("step") == "reflect" and not entry.get("feed"):
            continue
        item = dict(entry)
        result = item.get("result")
        if isinstance(result, str):
            item["result"] = _clip(result, _PLANNER_CLIP)
        item.pop("kwargs", None)
        clipped.append(item)
    return clipped


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… ({len(text) - limit} more characters)"


def _render(planner_name: str, history: list[dict[str, Any]]) -> str:
    if not history:
        if planner_name == "demo":
            return (
                "The demo planner did not take a step. Try “what time is it”, "
                "“what is 17 * 23”, “list project templates”, or "
                "“remember that …”. Set OPENAI_API_KEY for open-ended planning."
            )
        return "No steps were required."

    parts: list[str] = []
    for entry in history:
        status = entry.get("status")
        if status == "success":
            parts.append(str(entry.get("result", "")))
        elif status in {"error", "unavailable"}:
            who = f"{entry.get('worker')}.{entry.get('action')}"
            parts.append(f"{who} failed: {entry.get('error', status)}")
        elif entry.get("step") == "limit_reached":
            parts.append(str(entry.get("note", "Stopped at the step limit.")))

    answer = "\n\n".join(part for part in parts if part)
    counted = [entry for entry in history if entry.get("worker")]
    if len(counted) > 1:
        successes = sum(1 for entry in counted if entry.get("status") == "success")
        answer += f"\n\nCompleted {successes}/{len(counted)} steps."
    return answer
