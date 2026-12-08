"""Session login for the web console.

STATUS: functional

Passwords are hashed with scrypt. Session tokens are random; only their
SHA-256 is stored. A small in-memory counter slows password guessing and
limits how often a non-owner account can start a task.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time

from klaus.core.config import public_signups

SESSION_COOKIE = "klaus_session"
_LOCK = threading.Lock()
_FAILURES: dict[str, list[float]] = {}
_RATES: dict[str, list[float]] = {}
_WINDOW = 600.0
_MAX_FAILURES = 20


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


def too_many_failures(ip: str) -> bool:
    """Return True after too many rejected passwords from ``ip``."""
    now = time.monotonic()
    with _LOCK:
        stamps = [stamp for stamp in _FAILURES.get(ip, []) if now - stamp < _WINDOW]
        _FAILURES[ip] = stamps
        return len(stamps) >= _MAX_FAILURES


def record_failure(ip: str) -> None:
    """Count one rejected password for ``ip``."""
    now = time.monotonic()
    with _LOCK:
        stamps = [stamp for stamp in _FAILURES.get(ip, []) if now - stamp < _WINDOW]
        stamps.append(now)
        _FAILURES[ip] = stamps


def rate_limited(user_id: str, is_owner: bool) -> bool:
    """Limit how often a non-owner can start work. Owners are not limited.

    The cap applies whenever the account is not the owner, so a deployment
    that later turns on public signups does not need a second switch.
    ``KLAUS_RATE_LIMIT_PER_MINUTE`` defaults to 12. Personal mode only has
    the owner, so the limit stays idle.
    """
    if is_owner:
        return False
    try:
        limit = int(os.getenv("KLAUS_RATE_LIMIT_PER_MINUTE") or "12")
    except ValueError:
        limit = 12
    limit = max(1, limit)
    now = time.monotonic()
    with _LOCK:
        stamps = [stamp for stamp in _RATES.get(user_id, []) if now - stamp < 60]
        if len(stamps) >= limit:
            _RATES[user_id] = stamps
            return True
        stamps.append(now)
        _RATES[user_id] = stamps
        return False


def reset_limits() -> None:
    """Clear counters. Used by tests."""
    with _LOCK:
        _FAILURES.clear()
        _RATES.clear()


def signups_open() -> bool:
    """Whether ``PUBLIC_SIGNUPS`` allows new accounts."""
    return public_signups()
