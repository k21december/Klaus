"""
Email worker for Klaus — wraps the existing outlook_worker modules.

STATUS: functional

Provides a uniform Worker interface over the Playwright-based Outlook
scanner, daily-brief generator, and a new send_email action that composes
and sends email through the Outlook web UI using the existing browser
profile session.

Actions:
    scan      — Run a visible scan of the Outlook inbox.
    brief     — Generate a prioritised daily brief.
    get_top_priority_count — Return the number of top-priority emails.
    send_email — Compose and send an email via Outlook web.
"""

from __future__ import annotations

import io
import json
import logging
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

from klaus.core.schema import NO_ARGS, STR, args, with_scopes
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths (mirrors the constants in outlook_worker/)
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_OUTLOOK_WORKER = _PROJECT_ROOT / "outlook_worker"
_PROFILE_DIR = _PROJECT_ROOT / "data" / "browser_profile"
_OUTLOOK_URL = "https://outlook.office.com/mail/"
_OVERRIDES_FILE = _PROJECT_ROOT / "data" / "email_priority_overrides.json"


# ---------------------------------------------------------------------------
# Helpers — import from the existing outlook_worker, adding its dir to path.
# ---------------------------------------------------------------------------

def _ensure_outlook_importable() -> None:
    """Make sure the ``outlook_worker`` package is importable."""
    worker_str = str(_OUTLOOK_WORKER)
    if worker_str not in sys.path:
        sys.path.insert(0, worker_str)


def _run_scan() -> str:
    """Run ``scan_outlook.main()`` and capture its stdout."""
    _ensure_outlook_importable()
    from scan_outlook import main as scan_main  # type: ignore[import-not-found]

    buf = io.StringIO()
    with redirect_stdout(buf):
        scan_main()
    return buf.getvalue().strip() or "Scan completed."


def _run_brief() -> str:
    """Run ``outlook_daily_brief.main()`` and capture its stdout.

    We monkey-patch ``sys.argv`` to avoid argparse picking up unrelated args.
    """
    _ensure_outlook_importable()

    old_argv = sys.argv
    sys.argv = ["outlook_daily_brief"]
    try:
        from outlook_daily_brief import main as brief_main  # type: ignore[import-not-found]

        buf = io.StringIO()
        with redirect_stdout(buf):
            brief_main()
        return buf.getvalue().strip() or "No output from daily brief."
    finally:
        sys.argv = old_argv


def _get_top_priority_count() -> int:
    """Run the brief pipeline and count top-priority emails.

    Reads the ranked output file written by ``outlook_daily_brief.main()``.
    Falls back to running the brief if the file doesn't exist.
    """
    ranked_file = _PROJECT_ROOT / "data" / "outlook_daily_ranked.json"
    if not ranked_file.exists():
        _run_brief()

    if ranked_file.exists():
        ranked = json.loads(ranked_file.read_text(encoding="utf-8"))
        return sum(1 for e in ranked if e.get("tier") == "top_priority")

    return 0


def _send_email(to: str, subject: str, body: str) -> str:
    """Compose and send an email via the Outlook web UI.

    Uses the same persistent Playwright browser profile that the existing
    Outlook worker uses for scanning, so no additional login is needed.

    Args:
        to: Recipient email address.
        subject: Email subject line.
        body: Plain-text email body.

    Returns:
        Confirmation message.
    """
    log.info("Composing email to=%s subject=%r", to, subject)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(_PROFILE_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
        )

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(_OUTLOOK_URL)
        page.wait_for_timeout(5000)

        # Click "New mail" button.
        new_mail_btn = page.locator(
            "button:has-text('New mail'), "
            "[aria-label*='New mail'], "
            "[data-testid*='new-message']"
        )
        new_mail_btn.first.click(timeout=10000)
        page.wait_for_timeout(2000)

        # Fill the To field.
        to_field = page.locator(
            "[aria-label*='To'], "
            "input[placeholder*='To'], "
            "[role='textbox'][aria-label*='To']"
        )
        to_field.first.click(timeout=5000)
        to_field.first.fill(to)
        page.keyboard.press("Tab")
        page.wait_for_timeout(1000)

        # Fill the Subject field.
        subject_field = page.locator(
            "[aria-label*='Subject'], "
            "input[placeholder*='subject' i], "
            "[aria-label='Add a subject']"
        )
        subject_field.first.click(timeout=5000)
        subject_field.first.fill(subject)
        page.wait_for_timeout(500)

        # Fill the body.
        body_field = page.locator(
            "[aria-label*='Message body'], "
            "[role='textbox'][aria-label*='body' i], "
            "div[contenteditable='true']"
        )
        body_field.first.click(timeout=5000)
        body_field.first.fill(body)
        page.wait_for_timeout(500)

        # Click Send.
        send_btn = page.locator(
            "button:has-text('Send'), "
            "[aria-label='Send'], "
            "[title='Send']"
        )
        send_btn.first.click(timeout=5000)
        page.wait_for_timeout(3000)

        context.close()

    msg = f"Email sent to {to} with subject {subject!r}."
    log.info(msg)
    return msg


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "scan": ("read", "external"),
    "brief": ("read", "external"),
    "get_top_priority_count": ("read", "external"),
    "send_email": ("write", "external"),
}


class EmailWorker(Worker):
    """Outlook email worker — scan, brief, count, and send.

    Wraps the existing ``outlook_worker/`` Playwright-based scripts behind
    the uniform Worker interface.
    """

    parallel_safe = False  # sync Playwright: one thread only

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "email"

    def health(self) -> dict[str, str]:
        """Report whether an Outlook browser profile exists. Does not read it."""
        if not _PROFILE_DIR.exists():
            return {
                "status": "degraded",
                "detail": (
                    "No Outlook browser profile yet. Run "
                    "outlook_worker/login_outlook.py once on a machine with a display."
                ),
            }
        return {
            "status": "ok",
            "detail": "Outlook browser profile is present. Inbox actions use Playwright.",
        }

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "scan": (
                "Run a visible-text scan of the Outlook inbox and save "
                "the raw data.  No parameters."
            ),
            "brief": (
                "Generate a prioritised daily email brief.  Returns a "
                "formatted text summary of top-priority, needs-review, "
                "and notification-tier emails.  No parameters."
            ),
            "get_top_priority_count": (
                "Return the number of top-priority emails from the most "
                "recent brief.  No parameters."
            ),
            "send_email": (
                "Compose and send an email via Outlook web.  "
                "Parameters: to (str), subject (str), body (str)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "scan": NO_ARGS,
            "brief": NO_ARGS,
            "get_top_priority_count": NO_ARGS,
            "send_email": args(("to", "subject", "body"), to=STR, subject=STR, body=STR),
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: One of 'scan', 'brief', 'get_top_priority_count',
                    'send_email'.
            **kwargs: Action-specific arguments.

        Returns:
            Result string.

        Raises:
            ValueError: If *action* is unknown.
        """
        self._assert_action(action)

        if action == "scan":
            return _run_scan()

        if action == "brief":
            return _run_brief()

        if action == "get_top_priority_count":
            count = _get_top_priority_count()
            return str(count)

        if action == "send_email":
            to = str(kwargs.get("to", ""))
            subject = str(kwargs.get("subject", ""))
            body = str(kwargs.get("body", ""))
            if not to:
                raise ValueError("send_email requires a 'to' address.")
            return _send_email(to, subject, body)

        raise ValueError(f"Unhandled action: {action!r}")


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = EmailWorker()
