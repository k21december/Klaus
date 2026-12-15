"""/klaus setup (Discord onboarding) driven with a fake interaction; no Discord."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from klaus.core.history import TaskHistory
from klaus.core.policy import load_workspace
from klaus.discord_bot import bot

OWNER, STRANGER, ADMIN, GUILD = 111, 222, 333, 999


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DISCORD_OWNER_ID", str(OWNER))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def interaction(user_id: int, guild_id: int | None = GUILD) -> MagicMock:
    it = MagicMock()
    it.user = MagicMock(id=user_id)
    it.guild = MagicMock(id=guild_id) if guild_id is not None else None
    it.response.send_message = AsyncMock()
    return it


def run_setup(it: MagicMock, **options) -> str:
    asyncio.run(bot.setup_command.callback(it, **options))
    it.response.send_message.assert_awaited_once()
    assert it.response.send_message.await_args.kwargs.get("ephemeral") is True
    return it.response.send_message.await_args.args[0]


def test_setup_is_registered_as_klaus_setup() -> None:
    assert bot.tree.get_command("klaus").get_command("setup") is bot.setup_command


def test_owner_setup_stores_config_and_replies_with_what_is_enabled() -> None:
    reply = run_setup(interaction(OWNER), model="gpt-4o-mini", max_usd=0.1, max_steps=5,
                      allow="code.run_python")
    ws = load_workspace(str(GUILD), TaskHistory())
    assert ws.owner_id == str(OWNER)
    assert ws.planner_model == "gpt-4o-mini"
    assert ws.budgets == {"max_usd": 0.1, "max_steps": 5}
    assert ws.allow == frozenset({"code.run_python"})
    assert ws.owner_scopes == frozenset({"read", "write", "external", "money"})  # defaults kept
    for text in ("gpt-4o-mini", "max_usd=0.1", "max_steps=5", "code.run_python", "utility.*",
                 "Member scopes: read, write"):
        assert text in reply


def test_setup_with_no_options_keeps_current_behaviour() -> None:
    reply = run_setup(interaction(OWNER))
    ws = load_workspace(str(GUILD), TaskHistory())
    assert ws.planner_model == "" and ws.budgets == {} and ws.allow == frozenset()
    assert "deployment default" in reply


def test_non_owner_cannot_run_setup_and_nothing_is_stored() -> None:
    reply = run_setup(interaction(STRANGER), model="gpt-4o")
    assert "Only the owner" in reply
    assert TaskHistory().workspace_config(str(GUILD)) is None


def test_named_workspace_owner_can_update_but_gets_no_host_tools() -> None:
    admin = MagicMock(id=ADMIN)
    run_setup(interaction(OWNER), owner=admin)
    run_setup(interaction(ADMIN), max_steps=3)
    ws = load_workspace(str(GUILD), TaskHistory())
    assert ws.owner_id == str(ADMIN) and ws.budgets == {"max_steps": 3}
    assert not bot.is_discord_owner(ADMIN)  # host tools still need DISCORD_OWNER_ID


def test_bad_option_is_reported_not_stored() -> None:
    reply = run_setup(interaction(OWNER), max_usd=-1.0)
    assert reply.startswith("Setup failed")
    assert TaskHistory().workspace_config(str(GUILD)) is None


def test_setup_outside_a_server_is_refused() -> None:
    assert "inside a server" in run_setup(interaction(OWNER, guild_id=None))


def test_messages_in_a_configured_server_use_its_model_and_budget(monkeypatch) -> None:
    run_setup(interaction(OWNER), model="gpt-4o-mini", max_steps=2)
    seen = {}

    class FakeAgent:
        def __init__(self, model: str = "default") -> None:
            seen["model"] = model

        def handle_goal(self, goal, **kwargs) -> str:
            seen["budget"] = kwargs["budget"]
            return "done"

    monkeypatch.setattr("klaus.core.agent.KlausAgent", FakeAgent)
    message = MagicMock()
    message.author = MagicMock(id=OWNER, bot=False)
    message.guild = MagicMock(id=GUILD)
    message.content = "klaus what is 2 + 2?"
    message.channel.send = AsyncMock()
    monkeypatch.setattr(bot, "_ai_client", lambda: None)
    asyncio.run(bot.on_message(message))
    assert seen["model"] == "gpt-4o-mini"
    assert seen["budget"].max_steps == 2
