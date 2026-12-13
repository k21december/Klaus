"""Which tools an account may run.

STATUS: functional

The owner (the private deployment) can use every worker, including Outlook,
Playwright, and other host tools. Any other account (web signups when
``PUBLIC_SIGNUPS`` is on, or a Discord user who is not ``DISCORD_OWNER_ID``)
gets an explicit allow-list of offline tools. Everything not on that list is
denied, including workers that do not exist yet.

The agent checks this right before every step runs, so it holds no matter
what the planner proposes.
"""

from __future__ import annotations

from collections.abc import Callable

# Workers that drive a browser profile, a personal API token on the server,
# or the host filesystem. Not offered to non-owner accounts.
HOST_TOOLS = frozenset({"email", "web", "ubereats", "jobs", "agenda", "notion"})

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

ToolPolicy = Callable[[str, str], bool]


def tool_allowed(worker: str, action: str, *, is_owner: bool) -> bool:
    """Return whether this account may run ``worker.action``.

    Names are compared exactly. ``" utility"`` or ``"Utility"`` is not
    ``utility``, so it is denied.
    """
    if is_owner:
        return True
    if worker not in PUBLIC_TOOLS:
        return False
    actions = PUBLIC_TOOLS[worker]
    return actions is None or action in actions


def policy_for(is_owner: bool) -> ToolPolicy:
    """Bind :func:`tool_allowed` to one account."""

    def policy(worker: str, action: str) -> bool:
        return tool_allowed(worker, action, is_owner=is_owner)

    return policy
