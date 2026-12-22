"""Discord bot handler and entry point, with mocks only (no Discord, no OpenAI)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from klaus.discord_bot import bot

OWNER = 111
STRANGER = 222


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DISCORD_OWNER_ID", str(OWNER))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(bot, "_ai_client", lambda: None)


def fake_message(content: str, author_id: int = OWNER, is_bot: bool = False) -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.author = MagicMock(id=author_id, bot=is_bot)
    message.content = content
    message.channel.send = AsyncMock()
    return message


def replies(message: MagicMock) -> list[str]:
    return [call.args[0] for call in message.channel.send.await_args_list]


def test_messages_from_bots_are_ignored() -> None:
    message = fake_message("klaus what is 17 * 23?", is_bot=True)
    asyncio.run(bot.on_message(message))
    message.channel.send.assert_not_awaited()


def test_owner_math_goal_gets_391_from_demo_planner() -> None:
    message = fake_message("klaus what is 17 * 23?")
    asyncio.run(bot.on_message(message))
    assert any("391" in text for text in replies(message))


def test_agent_exception_becomes_short_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    from klaus.core import agent as agent_module

    class Boom:
        def handle_goal(self, *args: object, **kwargs: object) -> str:
            raise RuntimeError("secret path /home/owner/.env")

    monkeypatch.setattr(agent_module, "KlausAgent", Boom)
    message = fake_message("klaus what is 17 * 23?")
    asyncio.run(bot.on_message(message))  # must not raise
    assert replies(message)[-1] == bot.ERROR_REPLY
    assert "secret" not in " ".join(replies(message))


def test_non_owner_check_email_never_reaches_email_worker(monkeypatch) -> None:
    from klaus.workers.email import worker as email_worker

    email_run = MagicMock(return_value="1")
    brief = MagicMock(return_value="")
    monkeypatch.setattr(email_worker, "run", email_run)
    monkeypatch.setattr(bot, "run_outlook_brief", brief)

    for text in ("klaus check my email", "klaus do check my email"):
        message = fake_message(text, author_id=STRANGER)
        asyncio.run(bot.on_message(message))
        assert replies(message), text
    email_run.assert_not_called()
    brief.assert_not_called()


def test_main_without_token_exits_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    run = MagicMock()
    monkeypatch.setattr(bot.client, "run", run)
    with pytest.raises(SystemExit) as exc:
        bot.main()
    assert exc.value.code and exc.value.code != 0
    assert "DISCORD_TOKEN" in str(exc.value.code)
    run.assert_not_called()
