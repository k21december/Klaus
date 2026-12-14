"""SQLite accounts and task history for the web console.

STATUS: functional

One database holds users, sessions, and tasks. Every task row has a
``user_id``. The file lives under ``KLAUS_STATE_DIR`` (default ``./state``),
which is gitignored and is not ``data/``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from klaus.core.config import config

log = logging.getLogger(__name__)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class TaskHistory:
    """Append-only record of goals run through the web console."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config.state_dir() / "tasks.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    is_owner INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT 'local',
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    latency_ms INTEGER,
                    events_json TEXT NOT NULL
                )
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
            if "user_id" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'"
                )
            # Phase 5 cost accounting: per-run usage and the trace that holds it.
            for column, kind in (("tokens_in", "INTEGER NOT NULL DEFAULT 0"),
                                 ("tokens_out", "INTEGER NOT NULL DEFAULT 0"),
                                 ("cost_usd", "REAL NOT NULL DEFAULT 0"),
                                 ("trace_id", "TEXT")):
                if column not in columns:
                    conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} {kind}")
            # Approval requests and who decided them (klaus/core/approvals.py).
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL DEFAULT '',
                    workspace TEXT NOT NULL DEFAULT '',
                    worker TEXT NOT NULL,
                    action TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL,
                    decided_by TEXT,
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                )
                """
            )
            # Per-workspace tool policy (klaus/core/policy.py, Workspace).
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workspaces (
                    name TEXT PRIMARY KEY,
                    config_json TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def create_user(self, email: str, password_hash: str, *, is_owner: bool = False) -> str:
        """Insert a user. Raises ``ValueError`` if the email is taken."""
        user_id = uuid.uuid4().hex
        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO users (id, email, password_hash, is_owner, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (user_id, email.strip().lower(), password_hash, 1 if is_owner else 0, _utcnow()),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError("An account with that email already exists.") from exc
        return user_id

    def ensure_owner(self, email: str, password_hash: str) -> bool:
        """Create the owner account when that email is not registered yet.

        An existing owner is left alone, so a password changed later is not
        reset on every restart. An existing *non-owner* with that email is
        also left alone and an error is logged: promoting it would hand host
        tools to whoever signed up first with that address. Returns whether
        the email now belongs to an owner.
        """
        existing = self.user_by_email(email)
        if existing is None:
            self.create_user(email, password_hash, is_owner=True)
            return True
        if not existing["is_owner"]:
            log.error(
                "KLAUS_OWNER_EMAIL matches an existing non-owner account. It was "
                "not promoted. Delete that row from the users table in %s or "
                "pick another owner email, then restart.",
                self.path,
            )
            return False
        return True

    def has_users(self) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        return row is not None

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, email, password_hash, is_owner FROM users WHERE email = ?",
                (email.strip().lower(),),
            ).fetchone()
        return _user(row) if row else None

    def user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, email, password_hash, is_owner FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        return _user(row) if row else None

    def create_session(self, user_id: str) -> str:
        """Return a new raw session token. Only its hash is stored."""
        raw = secrets.token_urlsafe(32)
        expires = (datetime.now(timezone.utc) + timedelta(days=14)).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (_token_hash(raw), user_id, expires),
            )
        return raw

    def user_for_token(self, raw: str | None) -> dict[str, Any] | None:
        """Resolve a session cookie to a public user dict, or ``None``."""
        if not raw:
            return None
        now = _utcnow()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.id, u.email, u.password_hash, u.is_owner
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.expires_at > ?
                """,
                (_token_hash(raw), now),
            ).fetchone()
        if row is None:
            return None
        user = _user(row)
        user.pop("password_hash", None)
        return user

    def delete_session(self, raw: str | None) -> None:
        if not raw:
            return
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(raw),))

    def create_approval(self, request: dict[str, Any], *, task_id: str = "",
                        workspace: str = "") -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (id, task_id, workspace, worker, action, args_json,
                                       reason, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (request["id"], task_id, workspace, request["worker"], request["action"],
                 json.dumps(request.get("args", {})), request.get("reason", ""), _utcnow()),
            )

    def decide_approval(self, approval_id: str, status: str, decided_by: str) -> bool:
        """Set a pending approval's outcome. False if it was not pending (first one wins)."""
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (status, decided_by, _utcnow(), approval_id),
            )
        return cursor.rowcount == 1

    def approval(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            return None
        record = dict(row)
        record["args"] = json.loads(record.pop("args_json"))
        return record

    def list_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT id FROM approvals"
        params: tuple[Any, ...] = ()
        if status:
            query, params = query + " WHERE status = ?", (status,)
        with self._lock, self._connect() as conn:
            ids = [r["id"] for r in conn.execute(
                query + " ORDER BY created_at DESC LIMIT ?", (*params, limit))]
        return [a for a in (self.approval(i) for i in ids) if a]

    def workspace_config(self, name: str) -> dict[str, Any] | None:
        """The stored policy config for a workspace, or ``None`` (use the file default)."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT config_json FROM workspaces WHERE name = ?", (name,)
            ).fetchone()
        return json.loads(row["config_json"]) if row else None

    def set_workspace_config(self, name: str, cfg: dict[str, Any], updated_by: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workspaces (name, config_json, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET config_json = excluded.config_json,
                    updated_by = excluded.updated_by, updated_at = excluded.updated_at
                """,
                (name, json.dumps(cfg), updated_by, _utcnow()),
            )

    def create(self, goal: str, user_id: str = "local") -> str:
        """Insert a running task and return its id."""
        task_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, user_id, goal, status, result, error, created_at, events_json
                ) VALUES (?, ?, ?, 'running', '', NULL, ?, '[]')
                """,
                (task_id, user_id, goal, _utcnow()),
            )
        return task_id

    def append_event(self, task_id: str, event: dict[str, Any]) -> None:
        """Append one event to a task's trace."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT events_json FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return
            try:
                events = json.loads(row["events_json"])
            except json.JSONDecodeError:
                events = []
            if not isinstance(events, list):
                events = []
            events.append(event)
            conn.execute(
                "UPDATE tasks SET events_json = ? WHERE id = ?",
                (json.dumps(events), task_id),
            )

    def finish(
        self,
        task_id: str,
        status: str,
        result: str,
        error: str | None,
        latency_ms: int,
        usage: dict[str, Any] | None = None,
    ) -> None:
        """Mark a task complete. ``usage``: tokens_in, tokens_out, cost_usd, trace_id."""
        usage = usage or {}
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, result = ?, error = ?, finished_at = ?, latency_ms = ?,
                    tokens_in = ?, tokens_out = ?, cost_usd = ?, trace_id = ?
                WHERE id = ?
                """,
                (status, result, error, _utcnow(), latency_ms,
                 int(usage.get("tokens_in", 0)), int(usage.get("tokens_out", 0)),
                 float(usage.get("cost_usd", 0.0)), usage.get("trace_id"), task_id),
            )

    def costs(self, by: str, user_id: str | None = None, limit: int = 100) -> dict[str, Any]:
        """Tokens and $ grouped by ``task``, ``user`` (email) or ``day`` (UTC), plus a total."""
        key = {"task": "t.id", "user": "COALESCE(u.email, t.user_id)",
               "day": "substr(t.created_at, 1, 10)"}.get(by)
        if key is None:
            raise ValueError("by must be task, user or day")
        where, args = ("WHERE t.user_id = ?", [user_id]) if user_id else ("", [])
        sums = ("COUNT(*) AS tasks, SUM(t.tokens_in) AS tokens_in, "
                "SUM(t.tokens_out) AS tokens_out, SUM(t.cost_usd) AS cost_usd")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT {key} AS key, {sums} FROM tasks t LEFT JOIN users u ON u.id = t.user_id "
                f"{where} GROUP BY key ORDER BY MAX(t.created_at) DESC LIMIT ?",
                (*args, max(1, min(limit, 1000))),
            ).fetchall()
            total = conn.execute(f"SELECT {sums} FROM tasks t {where}", args).fetchone()
        return {
            "by": by,
            "rows": [dict(row) for row in rows],
            "total": {k: (total[k] or 0) for k in ("tasks", "tokens_in", "tokens_out", "cost_usd")},
        }

    def cancel_unfinished(self) -> int:
        """Close rows left ``running`` by a previous process. Returns the count.

        Klaus runs one web process, so at startup nothing can still be running.
        """
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE tasks
                SET status = 'cancelled', error = 'Interrupted',
                    result = 'Klaus restarted before this task finished.', finished_at = ?
                WHERE status = 'running'
                """,
                (_utcnow(),),
            )
        return cursor.rowcount

    def list_recent(self, limit: int = 40, user_id: str | None = None) -> list[dict[str, Any]]:
        """Return recent tasks without their event traces.

        When ``user_id`` is set, only that account's tasks are returned.
        """
        limit = max(1, min(limit, 100))
        with self._lock, self._connect() as conn:
            if user_id is None:
                rows = conn.execute(
                    """
                    SELECT id, goal, status, result, error, created_at, finished_at, latency_ms,
                           user_id, tokens_in, tokens_out, cost_usd, trace_id
                    FROM tasks
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, goal, status, result, error, created_at, finished_at, latency_ms,
                           user_id, tokens_in, tokens_out, cost_usd, trace_id
                    FROM tasks
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
        return [_summary(row) for row in rows]

    def get(self, task_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        """Return one task including its events, or ``None``.

        A ``user_id`` that does not own the task yields ``None``.
        """
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
        if row is None:
            return None
        if user_id is not None and row["user_id"] != user_id:
            return None
        item = _summary(row)
        try:
            events = json.loads(row["events_json"])
        except json.JSONDecodeError:
            events = []
        item["events"] = events if isinstance(events, list) else []
        return item


def _user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "email": row["email"],
        "password_hash": row["password_hash"],
        "is_owner": bool(row["is_owner"]),
    }


def _summary(row: sqlite3.Row) -> dict[str, Any]:
    result = row["result"] or ""
    if len(result) > 500:
        result = result[:500] + "…"
    return {
        "id": row["id"],
        "goal": row["goal"],
        "status": row["status"],
        "result": result,
        "error": row["error"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "latency_ms": row["latency_ms"],
        "user_id": row["user_id"],
        "tokens_in": row["tokens_in"],
        "tokens_out": row["tokens_out"],
        "cost_usd": row["cost_usd"],
        "trace_id": row["trace_id"],
    }
