"""
Agenda worker for Klaus — assembles a daily agenda from multiple sources.

STATUS: functional

Combines top-priority emails (from the email worker) and Notion agenda
items (from the notion worker) into a single formatted daily agenda
suitable for notification delivery.

Actions:
    build_daily_agenda — Assemble and return a readable daily agenda string.
"""

from __future__ import annotations

import json
import logging
from datetime import date as date_type
from typing import Any

from klaus.core import notifier
from klaus.core.coerce import coerce_bool
from klaus.core.schema import BOOL, args, scoped
from klaus.workers.base import Worker

log = logging.getLogger(__name__)


def _build_daily_agenda() -> str:
    """Assemble a daily agenda from email and Notion data.

    1. Imports the email worker and gets the daily brief + top-priority count.
    2. Imports the notion worker and fetches today's agenda items.
    3. Formats everything into a single readable string.

    If either source fails (e.g. Notion token not set), the agenda still
    includes whichever source is available, with a note about the failure.

    Returns:
        A formatted multi-line agenda string.
    """
    today = date_type.today().isoformat()
    lines: list[str] = [
        f"📋 Daily Agenda — {today}",
        "=" * 40,
        "",
    ]

    # ------------------------------------------------------------------
    # Section 1: Top-priority emails
    # ------------------------------------------------------------------
    email_section_ok = False
    try:
        from klaus.workers.email import worker as email_worker

        brief_text = email_worker.run("brief")
        count_str = email_worker.run("get_top_priority_count")
        top_count = int(count_str)

        lines.append(f"📧 Email — {top_count} top-priority item(s)")
        lines.append("-" * 35)
        lines.append(brief_text)
        lines.append("")
        email_section_ok = True
    except Exception as exc:
        log.warning("Could not fetch email data for agenda: %s", exc)
        lines.append("📧 Email — unavailable")
        lines.append(f"   (Error: {exc})")
        lines.append("")

    # ------------------------------------------------------------------
    # Section 2: Notion agenda items
    # ------------------------------------------------------------------
    notion_section_ok = False
    try:
        from klaus.workers.notion import worker as notion_worker

        items_json = notion_worker.run("list_agenda_items")
        items = json.loads(items_json)

        # Filter to today's items (if they have dates).
        todays_items = [
            item for item in items
            if item.get("date", "").startswith(today)
        ]
        other_items = [
            item for item in items
            if not item.get("date", "").startswith(today) and item.get("title")
        ]

        lines.append(f"📝 Notion Agenda — {len(todays_items)} item(s) for today")
        lines.append("-" * 35)

        if todays_items:
            for item in todays_items:
                status_tag = f" [{item['status']}]" if item.get("status") else ""
                notes_tag = f" — {item['notes']}" if item.get("notes") else ""
                lines.append(f"  • {item['title']}{status_tag}{notes_tag}")
        else:
            lines.append("  (No items scheduled for today)")

        if other_items:
            lines.append("")
            lines.append(f"  + {len(other_items)} upcoming item(s)")

        lines.append("")
        notion_section_ok = True
    except Exception as exc:
        log.warning("Could not fetch Notion data for agenda: %s", exc)
        lines.append("📝 Notion Agenda — unavailable")
        lines.append(f"   (Error: {exc})")
        lines.append("")

    # ------------------------------------------------------------------
    # Footer
    # ------------------------------------------------------------------
    if email_section_ok or notion_section_ok:
        lines.append("—")
        lines.append("Delivered by Klaus 🤖")
    else:
        lines.append("⚠️  Both data sources unavailable.  Check config.")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

class AgendaWorker(Worker):
    """Daily agenda builder — combines emails and Notion into one view.

    Optionally triggers a notification after building the agenda.
    """

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "agenda"

    def health(self) -> dict[str, str]:
        return {
            "status": "ok",
            "detail": "Combines email and Notion. Each source degrades on its own if unconfigured.",
        }

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "build_daily_agenda": (
                "Assemble a readable daily agenda combining top-priority "
                "emails and Notion agenda items.  Optionally sends the "
                "result via the notifier.  "
                "Parameters: send_notification (bool, default False)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return {
            "build_daily_agenda": scoped(
                args(send_notification=BOOL), "read", "external",
                # A push notification leaves the machine: ask the owner first.
                approve_if={"send_notification": True},
            ),
        }

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: ``'build_daily_agenda'``.
            **kwargs: ``send_notification`` (bool) to also push the agenda.

        Returns:
            The formatted agenda string.
        """
        self._assert_action(action)

        if action == "build_daily_agenda":
            agenda_text = _build_daily_agenda()

            if coerce_bool(kwargs.get("send_notification", False)):
                try:
                    notifier.notify(
                        title="Klaus Daily Agenda",
                        message=agenda_text,
                    )
                    log.info("Daily agenda notification sent.")
                except Exception:
                    log.exception("Failed to send agenda notification.")

            return agenda_text

        raise ValueError(f"Unhandled action: {action!r}")


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = AgendaWorker()
