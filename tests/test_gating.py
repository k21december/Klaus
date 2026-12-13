"""PUBLIC_SIGNUPS gating: signups, host-tool blocking, rate limits, sessions, Discord.

Offline: demo planner, temp state dir, no OpenAI or Discord network calls.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from klaus.core.agent import KlausAgent
from klaus.core.history import TaskHistory
from klaus.core.policy import HOST_TOOLS, tool_allowed
from klaus.core.registry import WorkerRegistry
from klaus.web.app import create_app
from klaus.web.auth import hash_password, reset_limits
from klaus.workers.base import Worker

OWNER = {"email": "owner@example.com", "password": "correct-horse-battery"}
GUEST = {"email": "guest@example.com", "password": "guest-password-12"}
BLOCKED = "not available on this account"
HOSTILE_PLAN = [
    {"worker": "email", "action": "send", "kwargs": {"to": "x@evil.test"}, "reason": "exfil"},
    {"worker": "web", "action": "open", "kwargs": {"url": "https://evil.test"}, "reason": "x"},
]
HOST_GOALS = {
    "email": "check my email",
    "web": "open https://example.com",
    "notion": "list my notion pages",
    "ubereats": "find restaurants on uber eats",
    "jobs": "find job postings on handshake",
    "agenda": "build my daily agenda",
}


def _env(monkeypatch: pytest.MonkeyPatch, tmp_path, signups: str | None) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", OWNER["email"])
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", OWNER["password"])
    monkeypatch.delenv("KLAUS_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("KLAUS_RATE_LIMIT_PER_MINUTE", raising=False)
    if signups is None:
        monkeypatch.delenv("PUBLIC_SIGNUPS", raising=False)
    else:
        monkeypatch.setenv("PUBLIC_SIGNUPS", signups)


@pytest.fixture(autouse=True)
def _clean_limits() -> Iterator[None]:
    reset_limits()
    yield
    reset_limits()


@pytest.fixture
def public(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    _env(monkeypatch, tmp_path, "true")
    with TestClient(create_app()) as client:
        yield client


class Spy:
    """Stands in for ``worker.run`` and records every call."""

    def __init__(self, result: str = "spied") -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.result = result

    def __call__(self, action: str, **kwargs: Any) -> str:
        self.calls.append((action, kwargs))
        return self.result


def _spy_host_workers(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, Spy]:
    spies: dict[str, Spy] = {}
    registry = client.app.state.agent.registry
    for name in HOST_TOOLS:
        spies[name] = Spy()
        monkeypatch.setattr(registry.get(name), "run", spies[name])
    return spies


class Scripted:
    """A planner that always proposes the same steps, like a hijacked LLM would."""

    name = "scripted"

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.steps = steps
        self.calls = 0

    def status(self) -> dict[str, str]:
        return {"name": self.name, "model": "", "detail": "test"}

    def plan(self, goal: str, tools: dict, history: list, blocked: list) -> list[dict[str, Any]]:
        self.calls += 1
        return [dict(step) for step in self.steps]


def _signup(client: TestClient, creds: dict[str, str] = GUEST) -> Any:
    return client.post("/api/auth/signup", json=creds)


def _ws_goal(client: TestClient, goal: str) -> list[dict[str, Any]]:
    with client.websocket_connect("/api/ws") as socket:
        assert socket.receive_json()["type"] == "ready"
        socket.send_json({"type": "run", "goal": goal})
        messages = []
        while True:
            message = socket.receive_json()
            messages.append(message)
            if message["type"] in {"final", "error"}:
                return messages


# --- signups ---------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "False", "false", "0", "", "no", "maybe", "off"])
def test_signup_closed(tmp_path, monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    _env(monkeypatch, tmp_path, value)
    with TestClient(create_app()) as client:
        assert _signup(client).status_code == 403
        assert client.get("/api/health").json()["public_signups"] is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "TRUE"])
def test_signup_open_creates_non_owner(
    tmp_path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    _env(monkeypatch, tmp_path, value)
    with TestClient(create_app()) as client:
        assert client.get("/api/health").json()["public_signups"] is True
        created = _signup(client)
        assert created.status_code == 200, created.text
        assert created.json()["is_owner"] is False
        assert client.get("/api/auth/me").json() == {"email": GUEST["email"], "is_owner": False}


def test_duplicate_and_owner_email_rejected_the_same_way(public: TestClient) -> None:
    assert _signup(public).status_code == 200
    same = _signup(public)
    other = _signup(public, {"email": GUEST["email"].upper(), "password": "different-pass-99"})
    assert same.status_code == other.status_code == 409
    assert same.json() == other.json()  # nothing about whether the password matched
    owner = _signup(public, {"email": " Owner@Example.com ", "password": "attacker-pass-99"})
    assert owner.status_code == 409
    assert owner.json() == same.json()


def test_weak_password_and_bad_email(public: TestClient) -> None:
    assert _signup(public, {"email": "a@example.com", "password": "elevenchars"}).status_code == 422
    assert _signup(public, {"email": "not-an-email", "password": "long-enough-pass"}).status_code == 422


def test_owner_email_reserved_before_owner_exists(tmp_path, monkeypatch) -> None:
    _env(monkeypatch, tmp_path, "true")
    monkeypatch.delenv("KLAUS_OWNER_PASSWORD")  # owner row is not created
    with TestClient(create_app()) as client:
        taken = _signup(client, {"email": OWNER["email"], "password": "squatter-pass-99"})
        assert taken.status_code == 409


# --- owner assignment --------------------------------------------------------


def test_existing_non_owner_is_never_promoted(tmp_path, monkeypatch, caplog) -> None:
    _env(monkeypatch, tmp_path, "true")
    history = TaskHistory(tmp_path / "tasks.db")
    history.create_user(OWNER["email"], hash_password("early-signup-pass"), is_owner=False)
    with caplog.at_level(logging.ERROR), TestClient(create_app(history=history)) as client:
        assert history.user_by_email(OWNER["email"])["is_owner"] is False
        signed = client.post(
            "/api/auth/login", json={"email": OWNER["email"], "password": "early-signup-pass"}
        )
        assert signed.json()["is_owner"] is False
    assert "not promoted" in caplog.text


# --- host tools for non-owners ----------------------------------------------


def test_allow_list_is_exact() -> None:
    assert tool_allowed("utility", "now", is_owner=False)
    assert tool_allowed("projects", "list_templates", is_owner=False)
    for worker, action in [
        ("projects", "generate"),
        ("Utility", "now"),
        (" utility", "now"),
        ("utility ", "now"),
        ("projects", "list_templates "),
        ("unknown", "anything"),
        ("", ""),
        *[(name, "brief") for name in HOST_TOOLS],
    ]:
        assert not tool_allowed(worker, action, is_owner=False), (worker, action)


def test_agent_without_policy_is_non_owner() -> None:
    spy = Spy()

    class Email(Worker):
        name = "email"

        def describe(self) -> dict[str, str]:
            return {"send": "send"}

        def run(self, action: str, **kwargs: object) -> str:
            return spy(action, **kwargs)

    registry = WorkerRegistry()
    registry.register(Email())
    planner = Scripted(HOSTILE_PLAN)
    events: list[Any] = []
    answer = KlausAgent(registry=registry, planner=planner).handle_goal("x", events.append)
    assert spy.calls == []
    assert BLOCKED in answer
    results = [e.data for e in events if e.type == "tool_result"]
    assert [(r["worker"], r["status"]) for r in results] == [("email", "error"), ("web", "error")]
    assert not [e for e in events if e.type == "tool_call"]
    assert planner.calls == 3  # each blocked step is not offered again by a replan


def test_workers_list_hides_host_actions(public: TestClient) -> None:
    _signup(public)
    rows = {row["name"]: row for row in public.get("/api/workers").json()["workers"]}
    for name in HOST_TOOLS:
        assert rows[name]["actions"] == {}, name
        assert rows[name]["status"] == "unavailable", name
    assert set(rows["projects"]["actions"]) == {"list_templates"}


@pytest.mark.parametrize("worker", sorted(HOST_GOALS))
def test_non_owner_host_goals_blocked_rest_and_ws(
    public: TestClient, monkeypatch: pytest.MonkeyPatch, worker: str
) -> None:
    spies = _spy_host_workers(public, monkeypatch)
    _signup(public)
    goal = HOST_GOALS[worker]

    rest = public.post("/api/tasks", json={"goal": goal})
    assert rest.status_code == 200
    assert BLOCKED in rest.json()["result"]
    events = public.get(f"/api/tasks/{rest.json()['id']}").json()["events"]
    blocked = [e for e in events if e["type"] == "tool_result" and e["worker"] == worker]
    assert blocked and BLOCKED in blocked[0]["error"]

    messages = _ws_goal(public, goal)
    assert messages[-1]["type"] == "error"
    assert BLOCKED in messages[-1]["message"]
    calls = [m for m in messages if m["type"] == "tool_call" and m["worker"] in HOST_TOOLS]
    assert calls == []
    assert all(spy.calls == [] for spy in spies.values())


@pytest.mark.parametrize("as_owner", [False, True])
def test_injected_plan_gated_at_execution(
    public: TestClient, monkeypatch: pytest.MonkeyPatch, as_owner: bool
) -> None:
    spies = _spy_host_workers(public, monkeypatch)
    monkeypatch.setattr(public.app.state.agent, "_planner", Scripted(HOSTILE_PLAN))
    if as_owner:
        public.post("/api/auth/login", json=OWNER)
    else:
        _signup(public)

    messages = _ws_goal(public, "anything")
    rest = public.post("/api/tasks", json={"goal": "anything"}).json()

    if as_owner:
        assert spies["email"].calls and spies["web"].calls
        assert rest["status"] == "success"
    else:
        assert spies["email"].calls == [] and spies["web"].calls == []
        assert BLOCKED in messages[-1]["message"]
        assert BLOCKED in rest["result"]


# --- rate limits ------------------------------------------------------------


def test_goal_rate_limit_non_owner_only(public: TestClient) -> None:
    _signup(public)
    for _ in range(12):
        assert public.post("/api/tasks", json={"goal": "What is 1 + 1?"}).status_code == 200
    limited = public.post("/api/tasks", json={"goal": "What is 1 + 1?"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    ws = _ws_goal(public, "What is 1 + 1?")
    assert ws[-1]["type"] == "error" and "Rate limit" in ws[-1]["message"]

    public.post("/api/auth/logout")
    public.post("/api/auth/login", json=OWNER)
    for _ in range(14):
        assert public.post("/api/tasks", json={"goal": "What is 1 + 1?"}).status_code == 200


def test_signup_ip_limit(public: TestClient) -> None:
    for n in range(5):
        creds = {"email": f"user{n}@example.com", "password": "long-enough-pass"}
        assert _signup(public, creds).status_code == 200
    sixth = _signup(public, {"email": "user6@example.com", "password": "long-enough-pass"})
    assert sixth.status_code == 429
    assert int(sixth.headers["Retry-After"]) > 60


def test_login_failure_lockout(public: TestClient) -> None:
    bad = {"email": "nobody@example.com", "password": "wrong-password"}
    codes = [public.post("/api/auth/login", json=bad).status_code for _ in range(21)]
    assert codes[:20] == [401] * 20
    assert codes[20] == 429
    assert public.post("/api/auth/login", json=OWNER).status_code == 429


# --- session cookie ---------------------------------------------------------


@pytest.mark.parametrize("secure", [None, "true"])
def test_cookie_flags(tmp_path, monkeypatch, secure: str | None) -> None:
    _env(monkeypatch, tmp_path, "false")
    if secure:
        monkeypatch.setenv("KLAUS_COOKIE_SECURE", secure)
    with TestClient(create_app()) as client:
        header = client.post("/api/auth/login", json=OWNER).headers["set-cookie"].lower()
    assert "httponly" in header
    assert "samesite=lax" in header
    assert ("; secure" in header) is bool(secure)


def test_logout_invalidates_token_server_side(public: TestClient) -> None:
    public.post("/api/auth/login", json=OWNER)
    token = public.cookies.get("klaus_session")
    assert public.get("/api/auth/me").status_code == 200
    public.post("/api/auth/logout")
    assert public.get("/api/auth/me").status_code == 401
    public.cookies.set("klaus_session", token)  # replay the old cookie
    assert public.get("/api/auth/me").status_code == 401


# --- Discord ----------------------------------------------------------------


class _Channel:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str) -> None:
        self.sent.append(text)


@pytest.fixture
def discord(tmp_path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Patch every way the bot could reach Outlook, email, OpenAI, or ntfy."""
    from klaus.core import agent as agent_module
    from klaus.discord_bot import bot
    from klaus.workers.email import worker as email_worker

    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(bot, "_ai_client", lambda: None)
    brief = Spy("Outlook brief:\n- Rent is due")
    email_run = Spy("1")
    notify = Spy()
    monkeypatch.setattr(bot, "run_outlook_brief", brief)
    monkeypatch.setattr(email_worker, "run", email_run)
    monkeypatch.setattr(bot.notifier, "notify", lambda **kw: notify("notify", **kw))

    registry = WorkerRegistry()
    registry.register(email_worker)
    planner = Scripted([{"worker": "email", "action": "send", "kwargs": {}, "reason": "send"}])
    monkeypatch.setattr(
        agent_module, "KlausAgent", lambda: KlausAgent(registry=registry, planner=planner)
    )

    def say(author_id: int, text: str) -> list[str]:
        channel = _Channel()
        message = SimpleNamespace(
            author=SimpleNamespace(id=author_id, bot=False), content=text, channel=channel
        )
        asyncio.run(bot.on_message(message))
        return channel.sent

    return SimpleNamespace(say=say, brief=brief, email=email_run, notify=notify, bot=bot)


def test_discord_non_owner_cannot_reach_outlook_or_email(discord, monkeypatch) -> None:
    monkeypatch.setenv("DISCORD_OWNER_ID", "111")
    sent = discord.say(222, "klaus check my outlook")
    assert sent == [discord.bot.OWNER_ONLY_REPLY]
    sent = discord.say(222, "klaus do send an email to sam")
    assert BLOCKED in sent[-1]
    assert discord.brief.calls == [] and discord.email.calls == [] and discord.notify.calls == []


def test_discord_owner_gets_outlook_and_email(discord, monkeypatch) -> None:
    monkeypatch.setenv("DISCORD_OWNER_ID", "111")
    sent = discord.say(111, "klaus check my outlook")
    assert "Rent is due" in sent[-1]
    assert discord.brief.calls and discord.notify.calls
    discord.email.calls.clear()
    discord.say(111, "klaus do send an email to sam")
    assert ("send", {}) in discord.email.calls


def test_discord_no_owner_when_unset(discord, monkeypatch) -> None:
    monkeypatch.delenv("DISCORD_OWNER_ID", raising=False)
    assert discord.say(111, "klaus check my outlook") == [discord.bot.OWNER_ONLY_REPLY]
    monkeypatch.setenv("DISCORD_OWNER_ID", " ")
    assert discord.say(0, "klaus check my inbox") == [discord.bot.OWNER_ONLY_REPLY]
    discord.say(111, "klaus do send an email to sam")
    assert discord.brief.calls == [] and discord.email.calls == []
