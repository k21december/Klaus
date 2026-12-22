"""Per-request identifiers for multi-user runs.

STATUS: functional

The web runner sets ``current_user_id`` before a goal executes so notes and
other local state stay separated. Discord and the eval script leave the
default (``local``).
"""

from __future__ import annotations

from contextvars import ContextVar

current_user_id: ContextVar[str] = ContextVar("klaus_user_id", default="local")
# The agent sets this for each run so utility.scratch_* keeps per-run notes.
current_run_id: ContextVar[str] = ContextVar("klaus_run_id", default="")
