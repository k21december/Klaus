"""
Local utility worker — time, arithmetic, notes, and a demo help text.

STATUS: functional

These actions do not read ``data/``. ``remember``/``recall`` are long-term
memory (``klaus/core/memory.py``: SQLite in the gitignored state directory,
``KLAUS_STATE_DIR``, with embeddings; OpenAI embeddings when a key is set,
else a local hashing embedder). ``scratch_write``/``scratch_read`` are a
per-run scratchpad held in RAM. The offline demo planner and the eval script depend on this
worker so Klaus can complete a goal with no API keys configured.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict
from datetime import datetime
from typing import Any

from klaus.core.arithmetic import ArithmeticError, format_result
from klaus.core.config import config
from klaus.core.context import current_run_id, current_user_id
from klaus.core.memory import MemoryStore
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


def _user() -> str:
    raw = current_user_id.get() or "local"
    return "".join(ch for ch in raw if ch.isalnum() or ch in "-_")[:64] or "local"


def _import_old_notes(store: MemoryStore, user: str) -> None:
    """Move notes from the pre-phase-5 JSON file into the memory store once."""
    path = config.state_dir() / f"notes-{user}.json"
    if not path.exists() or store.count(user):
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    texts = [n["text"] for n in data if isinstance(n, dict) and isinstance(n.get("text"), str)]
    if texts:
        store.add_many(user, texts)
    path.rename(path.with_suffix(".json.imported"))  # kept, not deleted
    log.info("Imported %d old notes into memory.", len(texts))


# Per-run scratchpad: run id -> notes. Oldest runs are dropped past _SCRATCH_RUNS.
_SCRATCH_RUNS = 256
# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "now": ("read",),
    "calculate": ("read",),
    "remember": ("write",),
    "recall": ("read",),
    "scratch_write": ("write",),
    "scratch_read": ("read",),
    "echo": ("read",),
    "help": ("read",),
}


class UtilityWorker(Worker):
    """Offline tools that make the planner demonstrable without credentials."""

    def __init__(self, memory: MemoryStore | None = None) -> None:
        self._memory = memory
        self._fixed = memory is not None
        self._scratch: OrderedDict[str, list[str]] = OrderedDict()

    @property
    def memory(self) -> MemoryStore:
        # Opened on first use: importing the worker must not create a database.
        with _LOCK:
            path = config.state_dir() / "memory.db"
            if not self._fixed and (self._memory is None or self._memory.path != str(path)):
                self._memory = MemoryStore(path)  # reopened if KLAUS_STATE_DIR changed
            return self._memory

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
                "Store a fact in long-term memory (kept across runs). Parameters: text (str)."
            ),
            "recall": (
                "Search long-term memory: facts the user told Klaus before (people, codes, "
                "dates, money owed, preferences). Use it first for questions about the user's own "
                "life. Parameters: query (str, optional: returns the k notes closest in meaning; "
                "omit to list the latest notes), k (int 1-10, default 3)."
            ),
            "scratch_write": (
                "Save a working note for this run only (forgotten when the run ends). "
                "Parameters: text (str)."
            ),
            "scratch_read": "Read this run's working notes. No parameters.",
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
            "recall": args(query={"type": "string", "minLength": 1},
                           k={"type": "integer", "minimum": 1, "maximum": 10}),
            "scratch_write": args(("text",), text={"type": "string", "minLength": 1}),
            "scratch_read": NO_ARGS,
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
            return self._remember(str(kwargs.get("text", "")))

        if action == "recall":
            return self._recall(str(kwargs.get("query") or "").strip(), int(kwargs.get("k") or 3))

        if action == "scratch_write":
            text = str(kwargs.get("text", "")).strip()
            if not text:
                raise ValueError("scratch_write requires text.")
            with _LOCK:
                notes = self._scratch.setdefault(current_run_id.get() or "none", [])
                notes.append(text[:2000])
                while len(self._scratch) > _SCRATCH_RUNS:
                    self._scratch.popitem(last=False)
            return f"Saved to this run's scratchpad ({len(notes)} notes)."

        if action == "scratch_read":
            with _LOCK:
                notes = list(self._scratch.get(current_run_id.get() or "none", []))
            if not notes:
                return "The scratchpad for this run is empty."
            return "Scratchpad:\n" + "\n".join(f"• {n}" for n in notes)

        if action == "echo":
            text = str(kwargs.get("text", ""))
            if not text.strip():
                raise ValueError("echo requires 'text'.")
            return text.strip()

        if action == "help":
            return _HELP

        raise ValueError(f"Unhandled action: {action!r}")

    def _remember(self, text: str) -> str:
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("remember requires text.")
        if len(cleaned) > 2000:
            raise ValueError("That note is too long.")
        user = _user()
        _import_old_notes(self.memory, user)
        self.memory.add(user, cleaned)
        log.info("Stored a note (%d chars).", len(cleaned))
        return f"Remembered: {cleaned}"

    def _recall(self, query: str, k: int) -> str:
        user = _user()
        _import_old_notes(self.memory, user)
        if not query:
            notes = self.memory.recent(user, 10)
            if not notes:
                return "You have not asked me to remember anything yet."
            return "Notes:\n" + "\n".join(f"• {n['text']}" for n in notes)
        hits = self.memory.search(user, query, max(1, min(k, 10)))
        if not hits:
            return "You have not asked me to remember anything yet."
        return f"Closest notes to {query!r}:\n" + "\n".join(
            f"• {h['text']} (similarity {h['score']:.2f})" for h in hits)


worker = UtilityWorker()
