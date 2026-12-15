"""
Notion worker for Klaus — agenda / task management via the Notion API.

STATUS: functional (needs NOTION_TOKEN)

Uses the ``notion-client`` Python SDK to interact with a Notion database
for agenda/task management.  Requires ``NOTION_TOKEN`` and optionally
``NOTION_DATABASE_ID`` to be set in the environment.

Actions:
    list_agenda_items  — Query a Notion database and return agenda items.
    add_agenda_item    — Create a new page (agenda entry) in a database.
"""

from __future__ import annotations

import logging
from typing import Any

from klaus.core.config import config
from klaus.core.schema import STR, args, with_scopes
from klaus.workers.base import Worker

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Notion client — lazily initialised so we only error when actually used.
# ---------------------------------------------------------------------------

def _get_notion_client() -> Any:
    """Return an authenticated ``notion_client.Client``.

    Raises:
        RuntimeError: If ``NOTION_TOKEN`` is not set.
        ImportError: If ``notion-client`` is not installed.
    """
    token = config.get("NOTION_TOKEN")
    if not token:
        raise RuntimeError(
            "NOTION_TOKEN is not set.  To use the Notion worker:\n"
            "  1. Go to https://www.notion.so/my-integrations\n"
            "  2. Create an internal integration and copy its token.\n"
            "  3. Add  NOTION_TOKEN=<your-token>  to your .env file.\n"
            "  4. Share the target database with the integration."
        )

    try:
        from notion_client import Client  # type: ignore[import-untyped]
    except ImportError:
        raise ImportError(
            "The 'notion-client' package is required for the Notion worker.\n"
            "Install it with:  pip install notion-client"
        ) from None

    return Client(auth=token)


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------

def _list_agenda_items(database_id: str) -> list[dict[str, Any]]:
    """Query a Notion database and return agenda items.

    Each returned dict contains: ``title``, ``date``, ``status``, ``notes``,
    and ``id`` (the Notion page ID).

    Args:
        database_id: The Notion database UUID to query.

    Returns:
        A list of dicts representing agenda items.
    """
    notion = _get_notion_client()

    response = notion.databases.query(
        database_id=database_id,
        page_size=50,
    )

    items: list[dict[str, Any]] = []
    for page in response.get("results", []):
        props = page.get("properties", {})

        # Extract title — Notion stores it in a "title" type property.
        title = ""
        for prop in props.values():
            if prop.get("type") == "title":
                title_parts = prop.get("title", [])
                title = "".join(
                    t.get("plain_text", "") for t in title_parts
                )
                break

        # Extract date — look for a "date" type property.
        date = ""
        for prop in props.values():
            if prop.get("type") == "date" and prop.get("date"):
                date = prop["date"].get("start", "")
                break

        # Extract status — look for "status" or "select" type.
        status = ""
        for prop in props.values():
            if prop.get("type") == "status" and prop.get("status"):
                status = prop["status"].get("name", "")
                break
            if prop.get("type") == "select" and prop.get("select"):
                status = prop["select"].get("name", "")
                break

        # Extract notes — look for "rich_text" type property named
        # "Notes", "Description", or similar.
        notes = ""
        for prop_name, prop in props.items():
            if prop.get("type") == "rich_text" and prop_name.lower() in (
                "notes",
                "description",
                "details",
            ):
                notes = "".join(
                    t.get("plain_text", "") for t in prop.get("rich_text", [])
                )
                break

        items.append(
            {
                "id": page["id"],
                "title": title,
                "date": date,
                "status": status,
                "notes": notes,
            }
        )

    log.info("Retrieved %d agenda items from database %s.", len(items), database_id)
    return items


def _add_agenda_item(
    database_id: str,
    title: str,
    date: str,
    notes: str = "",
) -> str:
    """Create a new page (agenda entry) in a Notion database.

    The database must have at least a Title property and a Date property.

    Args:
        database_id: The Notion database UUID.
        title: Title of the agenda item.
        date: ISO-8601 date string (e.g. ``"2026-07-16"``).
        notes: Optional notes / description text.

    Returns:
        The newly created page ID.
    """
    notion = _get_notion_client()

    properties: dict[str, Any] = {
        "title": {
            "title": [{"text": {"content": title}}],
        },
    }

    # Try to set a Date property.  The exact property name varies by database,
    # so we try common names.  If the database schema doesn't match, Notion
    # will ignore unknown properties silently.
    for date_prop_name in ("Date", "date", "Due Date", "Due", "Deadline"):
        properties[date_prop_name] = {
            "date": {"start": date},
        }

    # Add notes as a rich-text property if provided.
    if notes:
        for notes_prop_name in ("Notes", "Description", "Details"):
            properties[notes_prop_name] = {
                "rich_text": [{"text": {"content": notes}}],
            }

    try:
        response = notion.pages.create(
            parent={"database_id": database_id},
            properties=properties,
        )
    except Exception as exc:
        # Notion API may reject unknown property names.  Retry with minimal
        # properties (title only + first date attempt).
        log.warning(
            "Full property set failed (%s), retrying with minimal props.", exc
        )
        minimal_props: dict[str, Any] = {
            "title": properties["title"],
            "Date": {"date": {"start": date}},
        }
        response = notion.pages.create(
            parent={"database_id": database_id},
            properties=minimal_props,
        )

    page_id: str = response["id"]
    log.info("Created agenda item %r (page %s).", title, page_id)
    return page_id


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "list_agenda_items": ("read", "external"),
    "add_agenda_item": ("write", "external"),
}


class NotionWorker(Worker):
    """Notion agenda/task worker.

    Requires ``NOTION_TOKEN`` in the environment.  If missing, all actions
    raise a clear ``RuntimeError`` with setup instructions.
    """

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "notion"

    def health(self) -> dict[str, str]:
        """Report whether Notion credentials are configured. Does not call the API."""
        if not config.get("NOTION_TOKEN"):
            return {
                "status": "degraded",
                "detail": "NOTION_TOKEN is not set. List and add will fail until it is.",
            }
        if not config.get("NOTION_DATABASE_ID"):
            return {
                "status": "degraded",
                "detail": "NOTION_TOKEN is set. Pass database_id or set NOTION_DATABASE_ID.",
            }
        return {"status": "ok", "detail": "Notion token and database id are configured."}

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "list_agenda_items": (
                "Query a Notion database and return agenda items (title, "
                "date, status, notes).  Parameters: database_id (str).  "
                "If database_id is omitted, uses NOTION_DATABASE_ID from env."
            ),
            "add_agenda_item": (
                "Create a new agenda item in a Notion database.  "
                "Parameters: database_id (str, optional — uses env default), "
                "title (str, required), date (str, ISO-8601), notes (str, optional)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "list_agenda_items": args(database_id=STR),
            "add_agenda_item": args(
                ("title",), database_id=STR, title=STR, date=STR, notes=STR
            ),
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: One of 'list_agenda_items', 'add_agenda_item'.
            **kwargs: Action-specific arguments.

        Returns:
            Result string (JSON for list, page ID for add).

        Raises:
            ValueError: If *action* is unknown.
            RuntimeError: If ``NOTION_TOKEN`` is not set.
        """
        self._assert_action(action)

        # Resolve database_id — explicit kwarg or env default.
        database_id = str(kwargs.get("database_id", "")).strip()
        if not database_id:
            database_id = config.get("NOTION_DATABASE_ID", "")
        if not database_id:
            raise RuntimeError(
                "No database_id provided and NOTION_DATABASE_ID is not set "
                "in the environment."
            )

        if action == "list_agenda_items":
            import json as _json

            items = _list_agenda_items(database_id)
            return _json.dumps(items, indent=2, default=str)

        if action == "add_agenda_item":
            title = str(kwargs.get("title", ""))
            date = str(kwargs.get("date", ""))
            notes = str(kwargs.get("notes", ""))
            if not title:
                raise ValueError("add_agenda_item requires a 'title'.")
            if not date:
                raise ValueError("add_agenda_item requires a 'date'.")
            page_id = _add_agenda_item(database_id, title, date, notes)
            return f"Created agenda item {title!r} (page {page_id})."

        raise ValueError(f"Unhandled action: {action!r}")


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = NotionWorker()
