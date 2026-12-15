"""Structured events emitted while a goal is planned and executed.

STATUS: functional

The Discord bot ignores these events. The web console streams them to the
browser so a person can watch the plan and each tool call as they happen.

WebSocket contract (``/api/ws``)
================================

This docstring is the single reference. ``web/src/types.ts`` mirrors it
as the ``ServerMessage`` union; change both together.

Client -> server, one JSON object per message::

    {"type": "run", "goal": "<1-2000 characters>"}

Server -> client, one JSON object per message, ``type`` first:

``ready``        ``{planner}``. Sent once after the session cookie checks out.
``task``         ``{task_id, goal}``. A task row was created for this goal.
``planner``      ``{name, model, detail}``. Which planner is handling it.
``plan``         ``{round, steps: [{worker, action, reason, args, depends_on?}]}``.
                 ``depends_on`` (structured planner) lists indexes of steps in
                 this plan that must finish first.
``reflect``      ``{step: "reflect", round, observed, next, source}``. With
                 ``KLAUS_LOOP_STRUCTURED``: what the last round showed and
                 what the loop does next. ``source`` is ``model`` or ``loop``.
``tool_call``    ``{n, worker, action, reason, args}``. A worker action starts.
``tool_result``  ``{n, worker, action, status, result?, error?, duration_ms}``.
                 ``status`` is ``success``, ``error``, or ``unavailable``.
``final``        ``{task_id, status: "success", result, successes, total,
                 latency_ms}``. Terminal: the goal finished. The agent's own
                 trace copy also has ``budget_exceeded`` and, when true,
                 ``budget: {kind, used, limit, left}``.
``error``        ``{message, task_id?}``. Terminal: the goal was rejected
                 (not signed in, bad JSON, empty or too long, rate limit) or
                 it ran and failed. ``task_id`` is set when a row exists.

Every goal ends with exactly one terminal event, ``final`` or ``error``.
The socket stays open after either one, except for the unauthenticated
``error``, which is followed by a close. The agent also records its own
``final``/``error`` events in the stored trace; the server keeps those off
the socket and sends one terminal built from the finished task record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AgentEvent:
    """One observable moment in a goal run.

    ``type`` is one of the names in the module docstring, such as ``plan``,
    ``tool_call``, ``tool_result``, ``final``, or ``error``. ``data`` is
    JSON-serializable context for that moment. Secrets are never placed in it.
    """

    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready mapping including the event type."""
        payload = {"type": self.type}
        payload.update(self.data)
        return payload
