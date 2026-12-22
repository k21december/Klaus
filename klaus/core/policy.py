"""Which tools an account may run.

STATUS: functional

The owner (the private deployment) can use every worker, including Outlook,
Playwright, and other host tools. Any other account (web signups when
``PUBLIC_SIGNUPS`` is on, or a Discord user who is not ``DISCORD_OWNER_ID``)
gets an explicit allow-list of offline tools. Everything not on that list is
denied, including workers that do not exist yet.

Phase 5 adds scopes and workspaces. Every action declares scopes (read,
write, external, money) in its schema. A workspace (Discord guild id, or
"web") says which scopes owners and members get, plus extra allow and deny
entries; it lives in SQLite (``TaskHistory.workspace_config``) with a file
default. Non-owners never get host tools or ``money``.

The agent checks this right before every step runs, so it holds no matter
what the planner proposes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from klaus.core.config import config
from klaus.core.schema import APPROVE_IF_KEY, SCOPES, scopes_of

# Workers that drive a browser profile, a personal API token on the server,
# or the host filesystem. Not offered to non-owner accounts.
HOST_TOOLS = frozenset({"email", "web", "browser", "ubereats", "jobs", "agenda", "notion"})

# MCP servers (klaus/workers/mcp_worker.py) and remote workers
# (klaus/workers/remote.py) are external tools too. They are never added to
# PUBLIC_TOOLS, so default-deny keeps them owner-only without a second list.

# The whole non-owner allow-list. ``None`` means every action on that worker.
# projects.generate writes files on the server, so only list_templates is here.
PUBLIC_TOOLS: dict[str, frozenset[str] | None] = {
    "utility": None,
    "projects": frozenset({"list_templates"}),
}

BLOCKED_MESSAGE = "not available on this account (owner-only tool)."

# policy(worker, action) or policy(worker, action, scopes=...) -> allowed
ToolPolicy = Callable[..., bool]

#: Scopes an account may use when the workspace config does not say.
#: ``money`` is never granted to a non-owner, whatever the config says.
DEFAULT_WORKSPACE: dict[str, Any] = {
    "owner_scopes": ["read", "write", "external", "money"],
    "member_scopes": ["read", "write"],
    "allow": [],  # extra "worker.action" or "worker.*" for non-owners
    "deny": [],   # "worker.action" or "worker.*" denied to everyone here
    # Phase 6 (pilot): who owns the workspace, which planner model it uses and
    # its per-goal limits. Empty means the deployment default
    # (DISCORD_OWNER_ID, DEFAULT_MODEL, KLAUS_BUDGET_* env vars).
    "owner_id": "",
    "planner_model": "",
    "budgets": {},
}
BUDGET_KEYS = ("max_steps", "max_tokens", "max_usd")


@dataclass(frozen=True)
class Workspace:
    """Per-workspace policy: a Discord guild id, or ``"web"`` for the console."""

    name: str = "web"
    owner_scopes: frozenset[str] = frozenset(DEFAULT_WORKSPACE["owner_scopes"])
    member_scopes: frozenset[str] = frozenset(DEFAULT_WORKSPACE["member_scopes"])
    allow: frozenset[str] = frozenset()
    deny: frozenset[str] = frozenset()
    owner_id: str = ""
    planner_model: str = ""
    budgets: dict[str, float] = field(default_factory=dict, hash=False)

    @classmethod
    def from_config(cls, name: str, cfg: dict[str, Any]) -> Workspace:
        merged = {**DEFAULT_WORKSPACE, **cfg}
        for key in ("owner_scopes", "member_scopes"):
            if not set(merged[key]) <= set(SCOPES):
                raise ValueError(f"{key} must be a subset of {SCOPES}")
        budgets = dict(merged["budgets"] or {})
        for key, value in budgets.items():
            if key not in BUDGET_KEYS:
                raise ValueError(f"budgets.{key}: expected one of {BUDGET_KEYS}")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"budgets.{key} must be a positive number")
        return cls(name, *(frozenset(merged[k]) for k in
                           ("owner_scopes", "member_scopes", "allow", "deny")),
                   owner_id=str(merged["owner_id"] or ""),
                   planner_model=str(merged["planner_model"] or ""),
                   budgets=budgets)

    def to_config(self) -> dict[str, Any]:
        cfg: dict[str, Any] = {k: sorted(getattr(self, k))
                               for k in ("owner_scopes", "member_scopes", "allow", "deny")}
        return {**cfg, "owner_id": self.owner_id, "planner_model": self.planner_model,
                "budgets": dict(self.budgets)}


def _listed(names: frozenset[str], worker: str, action: str) -> bool:
    return f"{worker}.{action}" in names or f"{worker}.*" in names


def default_config() -> dict[str, Any]:
    """The file default: ``KLAUS_WORKSPACE_FILE`` (JSON) if set, else DEFAULT_WORKSPACE."""
    path = config.get("KLAUS_WORKSPACE_FILE")
    if path:
        return {**DEFAULT_WORKSPACE, **json.loads(Path(path).read_text())}
    return dict(DEFAULT_WORKSPACE)


def load_workspace(name: str, history: Any = None) -> Workspace:
    """The workspace's row in SQLite (``TaskHistory.workspace_config``), else the file default."""
    cfg = history.workspace_config(name) if history is not None else None
    return Workspace.from_config(name, cfg if cfg is not None else default_config())


def tool_allowed(
    worker: str,
    action: str,
    *,
    is_owner: bool,
    scopes: Iterable[str] | None = None,
    workspace: Workspace | None = None,
) -> bool:
    """Return whether this account may run ``worker.action`` in ``workspace``.

    Names are compared exactly. ``" utility"`` or ``"Utility"`` is not
    ``utility``, so it is denied. ``scopes`` are the action's declared scopes
    (``klaus.core.schema.scopes_of``); ``None`` skips the scope check (display
    callers that only know names).
    """
    ws = workspace or Workspace()
    if _listed(ws.deny, worker, action):
        return False
    wanted = frozenset(scopes) if scopes is not None else None
    if wanted is not None and not wanted <= (ws.owner_scopes if is_owner else ws.member_scopes):
        return False
    if is_owner:
        return True
    # Hard lines for non-owners that no workspace config can open.
    if worker in HOST_TOOLS or (wanted is not None and "money" in wanted):
        return False
    if _listed(ws.allow, worker, action):
        return True
    if worker not in PUBLIC_TOOLS:
        return False
    actions = PUBLIC_TOOLS[worker]
    return actions is None or action in actions


def approval_reason(schema: dict[str, Any] | None, kwargs: dict[str, Any]) -> str | None:
    """Why this call needs a human approval first, or ``None``.

    ``money``, or ``write`` together with ``external`` (it changes something
    outside this machine), or an argument listed in the schema's
    ``x-klaus-approve-if`` (``code.run_python`` with ``network: true``).
    """
    scopes = scopes_of(schema)
    if "money" in scopes:
        return "money"
    if {"write", "external"} <= scopes:
        return "write+external"
    for arg, value in ((schema or {}).get(APPROVE_IF_KEY) or {}).items():
        if kwargs.get(arg) == value:
            return f"{arg}={json.dumps(value)}"
    return None


def policy_for(is_owner: bool, workspace: Workspace | None = None) -> ToolPolicy:
    """Bind :func:`tool_allowed` to one account in one workspace.

    The returned callable takes ``(worker, action, scopes=None)``. The agent
    passes the action's declared scopes; old two-argument callers still work.
    """

    def policy(worker: str, action: str, scopes: Iterable[str] | None = None) -> bool:
        return tool_allowed(worker, action, is_owner=is_owner, scopes=scopes, workspace=workspace)

    return policy
