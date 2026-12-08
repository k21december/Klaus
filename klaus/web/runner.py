"""Run a goal and record it in task history.

STATUS: functional

The web process calls this from a worker thread so the asyncio loop can
forward events to a WebSocket as they happen.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from klaus.core.agent import KlausAgent
from klaus.core.context import current_user_id
from klaus.core.events import AgentEvent
from klaus.core.history import TaskHistory


def execute_goal(
    agent: KlausAgent,
    history: TaskHistory,
    goal: str,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    user_id: str = "local",
    tool_policy: Callable[[str, str], bool] | None = None,
) -> dict[str, Any]:
    """Execute ``goal``, persist the trace, and return a task record.

    ``on_event`` receives JSON-ready event dicts, including a leading
    ``task`` event that carries the new id.
    """
    task_id = history.create(goal, user_id=user_id)
    if on_event is not None:
        on_event({"type": "task", "id": task_id, "goal": goal})

    started = time.perf_counter()
    token = current_user_id.set(user_id)

    def emit(event: AgentEvent) -> None:
        payload = event.to_dict()
        history.append_event(task_id, payload)
        if on_event is not None:
            on_event(payload)

    error: str | None = None
    try:
        answer = agent.handle_goal(goal, on_event=emit, tool_policy=tool_policy)
        status = "success" if not answer.lower().startswith("klaus could not") else "error"
    except Exception as exc:
        answer = f"Klaus could not finish that goal: {exc}"
        status = "error"
        error = exc.__class__.__name__
        emit(AgentEvent("error", {"message": answer}))
    finally:
        current_user_id.reset(token)

    latency_ms = int((time.perf_counter() - started) * 1000)
    stored = answer if len(answer) <= 100_000 else answer[:100_000] + "\n…(truncated)"
    history.finish(task_id, status, stored, error, latency_ms)
    return {
        "id": task_id,
        "goal": goal,
        "status": status,
        "result": stored,
        "error": error,
        "latency_ms": latency_ms,
    }
