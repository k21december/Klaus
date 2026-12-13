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

import inspect
import logging
import time
from collections.abc import Callable
from typing import Any

from klaus.core.events import AgentEvent
from klaus.core.planner import DEFAULT_MODEL, Planner, build_planner
from klaus.core.policy import BLOCKED_MESSAGE, ToolPolicy, policy_for
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import SchemaError, check_args

log = logging.getLogger(__name__)

MAX_ITERATIONS: int = 8
MAX_RETRIES_PER_STEP: int = 3
_RESULT_CLIP = 4000
_PLANNER_CLIP = 2000

OnEvent = Callable[[AgentEvent], None]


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
    ) -> None:
        if registry is None:
            registry = WorkerRegistry()
            registry.auto_register()
        self._registry = registry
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

    def planner_status(self) -> dict[str, str]:
        """Non-secret description of the active planner."""
        return self._planner.status()

    def handle_goal(
        self,
        goal: str,
        on_event: OnEvent | None = None,
        tool_policy: ToolPolicy | None = None,
    ) -> str:
        """Plan and execute ``goal``.

        The planner is consulted again after the current plan finishes, and
        immediately after a step errors or is unavailable. Actions that
        failed are blocked so the loop cannot repeat them until the iteration
        cap. Returns the user-facing answer.

        ``tool_policy`` is checked right before every step, including steps
        from a replan. Without one the caller is treated as a non-owner
        (default-deny); owner paths pass ``policy_for(True)`` explicitly.
        """
        if tool_policy is None:
            tool_policy = policy_for(False)
        log.info("=== New goal: %s", goal)
        started = time.perf_counter()
        history: list[dict[str, Any]] = []
        blocked: set[tuple[str, str]] = set()
        iteration = 0
        rounds = 0

        self._emit(on_event, AgentEvent("planner", self._planner.status()))

        while iteration < MAX_ITERATIONS and rounds < MAX_ITERATIONS:
            rounds += 1
            try:
                extra: dict[str, Any] = {}
                if self._planner_takes_schemas:
                    extra["schemas"] = _visible_tools(self._registry.schemas_all(), tool_policy)
                plan = self._planner.plan(
                    goal,
                    _visible_tools(self._registry.list_all(), tool_policy),
                    _history_for_planner(history),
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
                _normalize_step(step)
                for step in plan
                if isinstance(step, dict)
            ]
            executable = [
                step
                for step in executable
                if (step["worker"], step["action"]) not in blocked
            ]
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

            for step in executable:
                if iteration >= MAX_ITERATIONS:
                    history.append(
                        {
                            "step": "limit_reached",
                            "status": "stopped",
                            "note": f"Stopped after {MAX_ITERATIONS} steps.",
                        }
                    )
                    break

                # The gate: no worker.run happens unless the policy says yes.
                if not tool_policy(step["worker"], step["action"]):
                    iteration += 1
                    denied = _error_entry(
                        step["worker"],
                        step["action"],
                        step["reason"],
                        BLOCKED_MESSAGE,
                    )
                    history.append(denied)
                    self._emit(
                        on_event,
                        AgentEvent("tool_result", _public_result(denied, iteration)),
                    )
                    blocked.add((step["worker"], step["action"]))
                    break

                iteration += 1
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
                step_started = time.perf_counter()
                result_entry = self._execute_step(step, attempt=1)
                history.append(result_entry)
                self._emit(
                    on_event,
                    AgentEvent(
                        "tool_result",
                        {
                            **_public_result(result_entry, iteration),
                            "duration_ms": int((time.perf_counter() - step_started) * 1000),
                        },
                    ),
                )

                if result_entry.get("status") in {"unavailable", "error"}:
                    # Bad arguments are the model's to fix, so the action
                    # stays open for the next round; MAX_ITERATIONS bounds it.
                    if "invalid_args" not in result_entry:
                        blocked.add((step["worker"], step["action"]))
                    log.info(
                        "Step %s.%s ended with %s — replanning.",
                        step["worker"],
                        step["action"],
                        result_entry.get("status"),
                    )
                    break

        answer = _render(self._planner.name, history)
        self._emit_final(on_event, answer, history, started)
        return answer

    def _execute_step(self, step: dict[str, Any], attempt: int) -> dict[str, Any]:
        """Run one step, retrying transient failures."""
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

        try:
            result = worker.run(action, **kwargs)
            log.info("Step [%s.%s] succeeded.", worker_name, action)
            return {
                "worker": worker_name,
                "action": action,
                "reason": reason,
                "status": "success",
                "result": result,
            }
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
        except (ValueError, RuntimeError) as exc:
            log.warning("Step [%s.%s] rejected: %s", worker_name, action, exc)
            return _error_entry(worker_name, action, reason, str(exc))
        except Exception as exc:
            log.exception(
                "Step [%s.%s] failed (attempt %d)",
                worker_name,
                action,
                attempt,
            )
            if attempt < MAX_RETRIES_PER_STEP:
                return self._execute_step(step, attempt + 1)
            return _error_entry(
                worker_name,
                action,
                reason,
                f"Failed after {attempt} attempts: {exc}",
            )

    def _emit_final(
        self,
        on_event: OnEvent | None,
        answer: str,
        history: list[dict[str, Any]],
        started: float,
    ) -> None:
        successes = sum(1 for entry in history if entry.get("status") == "success")
        counted = sum(1 for entry in history if entry.get("worker"))
        self._emit(
            on_event,
            AgentEvent(
                "final",
                {
                    "result": answer,
                    "successes": successes,
                    "total": counted,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                },
            ),
        )

    @staticmethod
    def _emit(on_event: OnEvent | None, event: AgentEvent) -> None:
        if on_event is not None:
            on_event(event)


def _visible_tools(
    tools: dict[str, dict[str, Any]],
    tool_policy: ToolPolicy,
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
    }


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
