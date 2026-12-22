"""
Centralized configuration for Klaus.

STATUS: functional

Loads environment variables from .env via python-dotenv and provides
typed accessors. Never prints, logs, or exposes secret values.
All modules should read config through this module instead of calling
os.getenv() directly.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from klaus.core.coerce import coerce_bool

# ---------------------------------------------------------------------------
# Load .env once at import time.  The .env file is expected at the project
# root (one level above the klaus/ package).
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_ENV_PATH = _PROJECT_ROOT / ".env"

load_dotenv(dotenv_path=_ENV_PATH)


# ---------------------------------------------------------------------------
# Known configuration keys (documented here for discoverability, never with
# default secret values).
# ---------------------------------------------------------------------------
KNOWN_KEYS: list[str] = [
    "DISCORD_TOKEN",
    "DISCORD_OWNER_ID",
    "OPENAI_API_KEY",
    "NTFY_TOPIC",
    "NOTION_TOKEN",
    "NOTION_DATABASE_ID",
    "KLAUS_OWNER_EMAIL",
    "KLAUS_OWNER_PASSWORD",
    "KLAUS_PLANNER",
    "KLAUS_EXTRA_WORKERS",
    "KLAUS_HOST",
    "KLAUS_PORT",
    "KLAUS_STATE_DIR",
    "KLAUS_CORS_ORIGINS",
    "KLAUS_COOKIE_SECURE",
    "KLAUS_RATE_LIMIT_PER_MINUTE",
    "PUBLIC_SIGNUPS",
    "WEB_HEADLESS",
    # Phase 3 loop flags and limits (see loop_flags() and the README).
    "KLAUS_LOOP_STRUCTURED",
    "KLAUS_LOOP_BUDGETS",
    "KLAUS_LOOP_RETRY",
    "KLAUS_LOOP_PARALLEL",
    "KLAUS_LOOP_CONTEXT",
    "KLAUS_LOOP_ROUTING",
    "KLAUS_PLANNER_MODEL",
    "KLAUS_SMALL_MODEL",
    "KLAUS_BUDGET_MAX_STEPS",
    "KLAUS_BUDGET_MAX_TOKENS",
    "KLAUS_BUDGET_MAX_USD",
    "KLAUS_RETRY_MAX_ATTEMPTS",
    "KLAUS_RETRY_BASE_S",
    "KLAUS_PARALLEL_MAX",
    "KLAUS_CONTEXT_CLIP_TOKENS",
    "KLAUS_CONTEXT_HISTORY_TOKENS",
    # Phase 4/5: queue runtime and tracing.
    "KLAUS_RUNTIME",
    "KLAUS_REDIS_URL",
    "KLAUS_QUEUE_TIMEOUT_S",
    "KLAUS_TRACE_DIR",
    "KLAUS_TRACING",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
]

# Each phase 3 loop change sits behind its own flag so it can be measured
# alone (results/history.md). An unset flag takes the default below.
LOOP_DEFAULTS: dict[str, bool] = {
    "STRUCTURED": True,
    "BUDGETS": True,
    "RETRY": True,
    "PARALLEL": True,
    "CONTEXT": True,
    "ROUTING": False,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get(key: str, default: str | None = None) -> str | None:
    """Return the value of an environment variable, or *default*.

    Args:
        key: Environment-variable name.
        default: Fallback when the variable is unset.  Defaults to ``None``.

    Returns:
        The value string, or *default*.
    """
    return os.getenv(key, default)


def state_dir() -> Path:
    """Return the writable directory for task history and notes.

    Uses ``KLAUS_STATE_DIR`` when set, otherwise ``<project>/state``.
    The directory is created if needed. It is gitignored and is not ``data/``.
    """
    raw = os.getenv("KLAUS_STATE_DIR")
    path = Path(raw) if raw else _PROJECT_ROOT / "state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def public_signups() -> bool:
    """Return True when ``PUBLIC_SIGNUPS`` allows new accounts.

    Parsed with :func:`coerce_bool` (true/1/yes/on). Anything else, including
    unset, ``"False"``, ``"0"`` and ``""``, keeps signups closed.
    """
    return coerce_bool(os.getenv("PUBLIC_SIGNUPS"))


def runtime_info() -> dict[str, bool | str]:
    """Return non-secret flags describing which integrations are configured.

    Values are booleans or the planner mode name. Secret values are never
    included.
    """
    return {
        "planner_mode": os.getenv("KLAUS_PLANNER") or "auto",
        "openai_configured": bool(os.getenv("OPENAI_API_KEY")),
        "discord_configured": bool(os.getenv("DISCORD_TOKEN")),
        "notion_configured": bool(os.getenv("NOTION_TOKEN")),
        "ntfy_configured": bool(os.getenv("NTFY_TOPIC")),
        "public_signups": public_signups(),
        "owner_configured": bool(os.getenv("KLAUS_OWNER_EMAIL") and os.getenv("KLAUS_OWNER_PASSWORD")),
    }


def loop_flag(name: str) -> bool:
    """``KLAUS_LOOP_<NAME>`` parsed with :func:`coerce_bool`, else ``LOOP_DEFAULTS``."""
    return coerce_bool(os.getenv(f"KLAUS_LOOP_{name}"), LOOP_DEFAULTS[name])


def loop_flags() -> dict[str, bool]:
    """Every loop flag, lowercase names: ``{"structured": True, ...}``."""
    return {name.lower(): loop_flag(name) for name in LOOP_DEFAULTS}


def number(key: str, default: float) -> float:
    """A numeric env var; unset or unparsable falls back to ``default``."""
    try:
        return float(os.getenv(key) or default)
    except ValueError:
        return default


def require(key: str) -> str:
    """Return the value of an environment variable, or raise if missing.

    Args:
        key: Environment-variable name.

    Returns:
        The value string.

    Raises:
        RuntimeError: If the variable is not set.
    """
    value = os.getenv(key)
    if value is None:
        raise RuntimeError(
            f"Required environment variable {key!r} is not set. "
            f"Add it to your .env file or export it in your shell."
        )
    return value


# ---------------------------------------------------------------------------
# Convenience: module-level singleton so callers can do
#   from klaus.core.config import config
#   config.require("OPENAI_API_KEY")
# ---------------------------------------------------------------------------

class _Config:
    """Thin wrapper exposing get/require as methods for a nicer call-site."""

    get = staticmethod(get)
    require = staticmethod(require)
    state_dir = staticmethod(state_dir)
    runtime_info = staticmethod(runtime_info)
    public_signups = staticmethod(public_signups)
    loop_flag = staticmethod(loop_flag)
    loop_flags = staticmethod(loop_flags)
    number = staticmethod(number)

    def __repr__(self) -> str:  # noqa: D401
        return "<KlausConfig>"


config = _Config()
