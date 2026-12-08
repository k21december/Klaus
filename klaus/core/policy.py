"""Which tools an account may run.

STATUS: functional

The owner (the private deployment) can use every worker, including Outlook,
Playwright, and other host tools. Any other account — only possible when
``PUBLIC_SIGNUPS`` is on — is limited to offline tools that do not touch
the host machine or the operator's personal sessions.
"""

from __future__ import annotations

# Workers that drive a browser profile, a personal API token on the server,
# or the host filesystem. Not offered to non-owner accounts.
HOST_TOOLS = frozenset({"email", "web", "ubereats", "jobs", "agenda", "notion"})


def tool_allowed(worker: str, action: str, *, is_owner: bool) -> bool:
    """Return whether this account may run ``worker.action``.

    ``projects.generate`` writes files on the server, so hosted accounts only
    get ``projects.list_templates``. ``utility`` is always allowed.
    """
    if is_owner:
        return True
    if worker == "utility":
        return True
    if worker == "projects" and action == "list_templates":
        return True
    return False
