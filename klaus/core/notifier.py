"""
Notification system for Klaus.

STATUS: functional

Provides fan-out notifications across multiple channels:
- Discord DM (via the running Discord bot client)
- Phone push notifications (via ntfy.sh)

Usage::

    from klaus.core.notifier import notify
    notify("Daily Brief", "You have 3 top-priority emails.", channels=["discord", "phone"])
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from klaus.core.config import config

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Discord bot client handle — set by the Discord bot module at startup.
# This avoids a hard import-time dependency on a running event loop.
# ---------------------------------------------------------------------------
_discord_client: Any = None


def set_discord_client(client: Any) -> None:
    """Store a reference to the running ``discord.Client`` for DM delivery.

    Called by the Discord bot module once the client is ready.

    Args:
        client: A ``discord.Client`` instance.
    """
    global _discord_client
    _discord_client = client
    log.info("Discord client registered with notifier.")


# ---------------------------------------------------------------------------
# Channel implementations
# ---------------------------------------------------------------------------

async def _send_discord_dm_async(user_id: str, message: str) -> None:
    """Internal async helper — sends a Discord DM."""
    if _discord_client is None:
        raise RuntimeError(
            "Discord client is not available. "
            "Start the Discord bot before sending DMs."
        )
    user = await _discord_client.fetch_user(int(user_id))
    dm_channel = await user.create_dm()
    # Discord has a 2000-char limit per message.
    for i in range(0, len(message), 1900):
        await dm_channel.send(message[i : i + 1900])


def send_discord_dm(user_id: str, message: str) -> None:
    """Send a Discord direct message to *user_id*.

    If no *user_id* is supplied, falls back to ``DISCORD_OWNER_ID`` from env.

    This function schedules the coroutine on the Discord client's event loop
    so it can be called from synchronous code.

    Args:
        user_id: Discord user ID (numeric string).
        message: Message body.

    Raises:
        RuntimeError: If the Discord client is not available.
    """
    if not user_id:
        user_id = config.require("DISCORD_OWNER_ID")

    if _discord_client is None:
        raise RuntimeError(
            "Discord client is not available. "
            "Start the Discord bot before sending DMs."
        )

    import asyncio

    loop = _discord_client.loop
    asyncio.run_coroutine_threadsafe(
        _send_discord_dm_async(user_id, message), loop
    ).result(timeout=30)

    log.info("Discord DM sent to user %s (%d chars).", user_id, len(message))


def send_phone_push(title: str, message: str) -> None:
    """Send a push notification via ntfy.sh.

    Reads ``NTFY_TOPIC`` from the environment.  Posts a simple notification
    to ``https://ntfy.sh/<topic>``.

    Args:
        title: Notification title.
        message: Notification body.

    Raises:
        RuntimeError: If ``NTFY_TOPIC`` is not configured.
        requests.HTTPError: If the ntfy.sh request fails.
    """
    topic = config.require("NTFY_TOPIC")
    url = f"https://ntfy.sh/{topic}"

    resp = requests.post(
        url,
        data=message.encode("utf-8"),
        headers={
            "Title": title,
            "Priority": "default",
        },
        timeout=15,
    )
    resp.raise_for_status()

    log.info("Phone push sent via ntfy.sh topic (title=%r).", title)


def notify(
    title: str,
    message: str,
    channels: list[str] | None = None,
) -> list[str]:
    """Fan-out notification to one or more channels.

    Each channel is delivered independently: a failure on one channel is
    logged and does not prevent delivery on the others.  Rather than raising,
    this function reports which channels succeeded so callers can decide how
    to proceed (e.g. hard-gated actions that must abort if nothing was
    delivered).

    Args:
        title: Notification title / subject.
        message: Notification body.
        channels: List of channel names to deliver to.  Supported:
            ``"discord"``, ``"phone"``.  Defaults to both.

    Returns:
        The list of channel names that delivered successfully.  An empty
        list means the notification reached no one.
    """
    if channels is None:
        channels = ["discord", "phone"]

    delivered: list[str] = []
    for channel in channels:
        try:
            if channel == "discord":
                owner_id = config.get("DISCORD_OWNER_ID", "")
                if not owner_id:
                    log.warning(
                        "DISCORD_OWNER_ID not set — skipping Discord DM."
                    )
                    continue
                send_discord_dm(owner_id, f"**{title}**\n\n{message}")
                delivered.append(channel)

            elif channel == "phone":
                send_phone_push(title, message)
                delivered.append(channel)

            else:
                log.warning("Unknown notification channel: %r", channel)

        except Exception:
            log.exception(
                "Failed to send notification via %r channel.", channel
            )

    return delivered
