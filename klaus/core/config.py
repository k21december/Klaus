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
]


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

    def __repr__(self) -> str:  # noqa: D401
        return "<KlausConfig>"


config = _Config()
