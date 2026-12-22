"""Human approval for risky tool calls.

STATUS: functional

When ``klaus.core.policy.approval_reason`` says a call needs approval
(money, write+external, or an ``x-klaus-approve-if`` argument), the agent
emits ``approval_required`` and calls its approver, which blocks the run
until the owner decides or the timeout passes. **No decision is a deny.**

``Approvals`` is the shared broker: one SQLite row per request (in the
``approvals`` table of ``TaskHistory``, with who decided and when) and one
``threading.Event`` per pending request in this process. The web endpoint
``POST /api/approvals/{id}`` and the Discord ``ApprovalView`` buttons both
call :meth:`Approvals.decide`. The row is updated with ``WHERE status =
'pending'``, so the first decision wins and a late click after a timeout
changes nothing.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from klaus.core.config import config
from klaus.core.history import TaskHistory

DEFAULT_TIMEOUT_S = 120.0

#: approver(request) -> {"approved": bool, "by": str}. ``request`` has
#: id, worker, action, args (secrets masked), reason, scopes.
Approver = Callable[[dict[str, Any]], dict[str, Any]]


def timeout_s() -> float:
    return config.number("KLAUS_APPROVAL_TIMEOUT_S", DEFAULT_TIMEOUT_S)


class Approvals:
    """Pending approvals: rows in SQLite, a wake-up Event per pending id."""

    def __init__(self, history: TaskHistory) -> None:
        self.history = history
        self._events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def request(
        self,
        request: dict[str, Any],
        *,
        task_id: str = "",
        workspace: str = "",
        timeout: float | None = None,
        on_pending: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Store the request, call ``on_pending`` (post the buttons), then wait.

        Returns ``{"approved": bool, "by": str, "status": ...}``. A timeout
        records ``status = "timeout"``, ``decided_by = "timeout"`` and denies.
        """
        event = threading.Event()
        with self._lock:
            self._events[request["id"]] = event
        try:
            self.history.create_approval(request, task_id=task_id, workspace=workspace)
            if on_pending is not None:
                on_pending(request)
            event.wait(timeout_s() if timeout is None else timeout)
            self.history.decide_approval(request["id"], "timeout", "timeout")
            row = self.history.approval(request["id"]) or {}
        finally:
            with self._lock:
                self._events.pop(request["id"], None)
        return {"approved": row.get("status") == "approved",
                "by": row.get("decided_by") or "timeout", "status": row.get("status")}

    def decide(self, approval_id: str, approved: bool, by: str) -> bool:
        """Record a decision. False if the request is unknown or already decided."""
        changed = self.history.decide_approval(
            approval_id, "approved" if approved else "denied", by)
        if changed:
            with self._lock:
                event = self._events.get(approval_id)
            if event is not None:
                event.set()
        return changed

    def approver(self, *, task_id: str = "", workspace: str = "",
                 on_pending: Callable[[dict[str, Any]], None] | None = None) -> Approver:
        """An approver for one run, for ``KlausAgent.handle_goal(approver=...)``."""

        def approve(request: dict[str, Any]) -> dict[str, Any]:
            return self.request(request, task_id=task_id, workspace=workspace,
                                on_pending=on_pending)

        return approve


def deny_all(request: dict[str, Any]) -> dict[str, Any]:
    """The approver when nobody is there to ask (CLI, MCP server): deny."""
    return {"approved": False, "by": "no approver"}
