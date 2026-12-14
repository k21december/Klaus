"""
Local utility worker — time, arithmetic, notes, and a demo help text.

STATUS: functional

These actions do not call the network and do not read ``data/``. Notes are
stored in the gitignored state directory (``KLAUS_STATE_DIR``, default
``./state``). The offline demo planner and the eval script depend on this
worker so Klaus can complete a goal with no API keys configured.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any

from klaus.core.arithmetic import ArithmeticError, format_result
from klaus.core.config import config
from klaus.core.context import current_user_id
from klaus.core.schema import NO_ARGS, STR, args, with_scopes
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

_LOCK = threading.Lock()

_HELP = """\
Klaus is running with the offline demo planner because OPENAI_API_KEY is not set.

Try one of these:
• What time is it?
• What is 17 * 23?
• List project templates
• Remember that the demo passphrase is cedar-lantern and then tell me what you remember
• Echo hello

Outlook, Notion, Uber Eats, and Handshake run through the OpenAI planner once their credentials and browser profile are configured. Registered workers stay visible in the console either way.\
"""


def _notes_path():
    raw = current_user_id.get() or "local"
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in "-_")[:64] or "local"
    return config.state_dir() / f"notes-{safe}.json"


def _load_notes() -> list[dict[str, str]]:
    path = _notes_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    notes: list[dict[str, str]] = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            notes.append({"text": item["text"], "at": str(item.get("at", ""))})
    return notes


def _remember(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("remember requires text.")
    if len(cleaned) > 2000:
        raise ValueError("That note is too long.")
    entry = {
        "text": cleaned,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with _LOCK:
        notes = _load_notes()
        notes.append(entry)
        notes = notes[-50:]
        _notes_path().write_text(json.dumps(notes, indent=2), encoding="utf-8")
    log.info("Stored a note (%d chars).", len(cleaned))
    return f"Remembered: {cleaned}"


def _recall() -> str:
    with _LOCK:
        notes = _load_notes()
    if not notes:
        return "You have not asked me to remember anything yet."
    lines = ["Notes:"]
    for note in notes[-10:]:
        lines.append(f"• {note['text']}")
    return "\n".join(lines)


# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "now": ("read",),
    "calculate": ("read",),
    "remember": ("write",),
    "recall": ("read",),
    "echo": ("read",),
    "help": ("read",),
}


class UtilityWorker(Worker):
    """Offline tools that make the planner demonstrable without credentials."""

    @property
    def name(self) -> str:
        return "utility"

    def health(self) -> dict[str, str]:
        return {"status": "ok", "detail": "Local tools. No credentials required."}

    def describe(self) -> dict[str, str]:
        return {
            "now": "Return the current local date and time. No parameters.",
            "calculate": (
                "Evaluate a safe arithmetic expression. "
                "Parameters: expression (str). Operators: + - * / ** and parentheses."
            ),
            "remember": (
                "Store a short note on local disk. Parameters: text (str)."
            ),
            "recall": "List notes stored by remember. No parameters.",
            "echo": "Return the given text. Parameters: text (str).",
            "help": (
                "Explain what the offline demo can do, and what needs an API key. "
                "No parameters."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "now": NO_ARGS,
            "calculate": args(("expression",), expression=STR),
            "remember": args(("text",), text={"type": "string", "minLength": 1}),
            "recall": NO_ARGS,
            "echo": args(("text",), text=STR),
            "help": NO_ARGS,
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)

        if action == "now":
            now = datetime.now().astimezone()
            return now.strftime("%A, %B %d, %Y at %I:%M %p %Z")

        if action == "calculate":
            expression = str(kwargs.get("expression", "")).strip()
            if not expression:
                raise ValueError("calculate requires an 'expression'.")
            try:
                return format_result(expression)
            except ArithmeticError as exc:
                raise ValueError(str(exc)) from exc

        if action == "remember":
            return _remember(str(kwargs.get("text", "")))

        if action == "recall":
            return _recall()

        if action == "echo":
            text = str(kwargs.get("text", ""))
            if not text.strip():
                raise ValueError("echo requires 'text'.")
            return text.strip()

        if action == "help":
            return _HELP

        raise ValueError(f"Unhandled action: {action!r}")


worker = UtilityWorker()
