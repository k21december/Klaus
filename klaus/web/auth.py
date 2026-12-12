"""Session login for the web console.

STATUS: functional

Passwords are hashed with scrypt. Session tokens are random; only their
SHA-256 is stored. A small in-memory counter slows password guessing and
limits how often a non-owner account can start a task, and how many
accounts one IP address can create.
"""

from __future__ import annotations

import hashlib
import math
import os
import secrets
import threading
import time

from klaus.core.config import public_signups

SESSION_COOKIE = "klaus_session"
_LOCK = threading.Lock()
_FAILURES: dict[str, list[float]] = {}
_RATES: dict[str, list[float]] = {}
_SIGNUPS: dict[str, list[float]] = {}
# shortcut: counters live in this process's memory, so they reset on restart
# and each replica keeps its own; move them to Redis before running more than one.
_WINDOW = 600.0
_MAX_FAILURES = 20
_MAX_SIGNUPS = 5
MIN_SIGNUP_PASSWORD = 12


def hash_password(password: str) -> str:
    """Return a scrypt hash. The password itself is not retained."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Return True when ``password`` matches a value from :func:`hash_password`."""
    try:
        scheme, salt_hex, derived_hex = stored.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(derived_hex)
        got = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return secrets.compare_digest(got, expected)
    except (ValueError, TypeError):
        return False


def token_hash(raw: str) -> str:
    """Hash a session token for storage."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _retry_after(
    bucket: dict[str, list[float]], key: str, limit: int, window: float, *, count: bool
) -> int:
    """Sliding-window check. Returns 0 when allowed, else seconds to wait.

    With ``count`` the allowed call is recorded in the window.
    """
    now = time.monotonic()
    with _LOCK:
        stamps = [stamp for stamp in bucket.get(key, []) if now - stamp < window]
        if len(stamps) >= limit:
            bucket[key] = stamps
            return max(1, math.ceil(window - (now - stamps[0])))
        if count:
            stamps.append(now)
        bucket[key] = stamps
        return 0


def too_many_failures(ip: str) -> int:
    """Seconds ``ip`` must wait after too many rejected passwords, else 0."""
    return _retry_after(_FAILURES, ip, _MAX_FAILURES, _WINDOW, count=False)


def record_failure(ip: str) -> None:
    """Count one rejected password for ``ip``."""
    _retry_after(_FAILURES, ip, 10**9, _WINDOW, count=True)


def signup_limited(ip: str) -> int:
    """Count one signup attempt from ``ip``. Returns seconds to wait, else 0.

    Stops one address from mass-creating accounts.
    """
    return _retry_after(_SIGNUPS, ip, _MAX_SIGNUPS, 3600.0, count=True)


def rate_limited(user_id: str, is_owner: bool) -> int:
    """Count one goal for a non-owner. Returns seconds to wait, else 0.

    Owners are not limited. The cap applies whenever the account is not the
    owner, so turning on public signups does not need a second switch.
    ``KLAUS_RATE_LIMIT_PER_MINUTE`` defaults to 12.
    """
    if is_owner:
        return 0
    try:
        limit = int(os.getenv("KLAUS_RATE_LIMIT_PER_MINUTE") or "12")
    except ValueError:
        limit = 12
    return _retry_after(_RATES, user_id, max(1, limit), 60.0, count=True)


def reset_limits() -> None:
    """Clear counters. Used by tests."""
    with _LOCK:
        _FAILURES.clear()
        _RATES.clear()
        _SIGNUPS.clear()


def signups_open() -> bool:
    """Whether ``PUBLIC_SIGNUPS`` allows new accounts."""
    return public_signups()
