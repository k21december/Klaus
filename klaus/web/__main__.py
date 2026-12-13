"""Run the Klaus web console.

STATUS: functional

    python -m klaus.web
"""

from __future__ import annotations

import logging

import uvicorn

from klaus.core.config import config


def main() -> None:
    """Bind uvicorn using ``KLAUS_HOST`` and ``KLAUS_PORT``."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    host = config.get("KLAUS_HOST", "127.0.0.1") or "127.0.0.1"
    port = int(config.get("KLAUS_PORT", "8000") or "8000")
    if not config.get("KLAUS_OWNER_EMAIL") or not config.get("KLAUS_OWNER_PASSWORD"):
        logging.getLogger("klaus.web").warning(
            "Set KLAUS_OWNER_EMAIL and KLAUS_OWNER_PASSWORD before signing in."
        )
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    logging.getLogger("klaus.web").info("Klaus console: http://%s:%d", shown, port)
    uvicorn.run("klaus.web.app:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
