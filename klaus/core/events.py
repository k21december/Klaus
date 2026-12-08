"""Structured events emitted while a goal is planned and executed.

STATUS: functional

The Discord bot ignores these events. The web console streams them to the
browser so a person can watch the plan and each tool call as they happen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AgentEvent:
    """One observable moment in a goal run.

    ``type`` is a short name such as ``plan``, ``step_start``, ``step_end``,
    ``final``, or ``error``. ``data`` is JSON-serializable context for that
    moment. Secrets are never placed in ``data``.
    """

    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready mapping including the event type."""
        payload = {"type": self.type}
        payload.update(self.data)
        return payload
