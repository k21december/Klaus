"""Run a goal and record it in task history.

STATUS: functional

The web process calls this from a worker thread so the asyncio loop can
forward events to a WebSocket as they happen.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from klaus.core.agent import KlausAgent
from klaus.core.approvals import Approvals
from klaus.core.context import current_user_id
from klaus.core.events import AgentEvent
from klaus.core.history import TaskHistory
from klaus.core.tracing import current_trace_id

CANCELLED_ANSWER = "Cancelled: the console disconnected before the task finished."


class TaskCancelled(Exception):
    """Raised from the event callback to stop a goal between steps."""


def execute_goal(
    agent: KlausAgent,
    history: TaskHistory,
    goal: str,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    user_id: str = "local",
    tool_policy: Callable[[str, str], bool] | None = None,
    cancel: threading.Event | None = None,
    approvals: Approvals | None = None,
) -> dict[str, Any]:
    """Execute ``goal``, persist the trace, and return a task record.

    ``on_event`` receives JSON-ready event dicts, including a leading
    ``task`` event that carries the new id.

    ``status`` is ``error`` when the goal raised, the planner failed, or
    every tool call it made failed; ``cancelled`` when ``cancel`` was set
    (checked each time the agent emits an event, so a running worker call
    finishes first); otherwise ``success``. The row never stays ``running``.

    With ``approvals``, risky calls wait for the owner (``POST
    /api/approvals/{id}``); without it they are denied.
    """
    task_id = history.create(goal, user_id=user_id)
    if on_event is not None:
        on_event({"type": "task", "task_id": task_id, "goal": goal})

    started = time.perf_counter()
    token = current_user_id.set(user_id)
    seen: dict[str, dict[str, Any]] = {}
    usage = agent.planner_usage
    usage_start = len(usage)
    trace: dict[str, str] = {}

    def record(payload: dict[str, Any]) -> None:
        seen[payload["type"]] = payload
        history.append_event(task_id, payload)
        if on_event is not None:
            on_event(payload)

    def emit(event: AgentEvent) -> None:
        # Events fire inside the klaus.run span, so this is the run's trace id.
        trace.setdefault("id", current_trace_id())
        if cancel is not None and cancel.is_set():
            raise TaskCancelled
        record(event.to_dict())

    error: str | None = None
    try:
        approver = approvals.approver(task_id=task_id, workspace="web") if approvals else None
        answer = agent.handle_goal(goal, on_event=emit, tool_policy=tool_policy, run_id=task_id,
                                   approver=approver)
        final = seen.get("final", {})
        all_failed = final.get("total", 0) > 0 and final.get("successes", 0) == 0
        status = "error" if "error" in seen or all_failed else "success"
    except TaskCancelled:
        answer = CANCELLED_ANSWER
        status = "cancelled"
        error = "TaskCancelled"
    except Exception as exc:
        answer = f"Klaus could not finish that goal: {exc}"
        status = "error"
        error = exc.__class__.__name__
        record({"type": "error", "message": answer})
    finally:
        current_user_id.reset(token)

    latency_ms = int((time.perf_counter() - started) * 1000)
    stored = answer if len(answer) <= 100_000 else answer[:100_000] + "\n…(truncated)"
    # shortcut: sliced like the agent's budget check, so two goals sharing one
    # planner at once would count each other's calls (see KlausAgent.handle_goal).
    rows = usage[usage_start:]
    spent = {
        "tokens_in": sum(int(u.get("tokens_in", 0)) for u in rows),
        "tokens_out": sum(int(u.get("tokens_out", 0)) for u in rows),
        "cost_usd": sum(float(u.get("cost_usd", 0.0)) for u in rows),
        "trace_id": trace.get("id") or None,
    }
    history.finish(task_id, status, stored, error, latency_ms, spent)
    final = seen.get("final", {})
    return {
        "id": task_id,
        "goal": goal,
        "status": status,
        "result": stored,
        "error": error,
        "latency_ms": latency_ms,
        "successes": final.get("successes", 0),
        "total": final.get("total", 0),
        **spent,
    }
