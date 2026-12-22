"""Approval gates end to end: web endpoint, timeout, Discord View (klaus/core/approvals.py)."""

from __future__ import annotations

import asyncio
import threading
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from klaus.core.agent import KlausAgent
from klaus.core.approvals import Approvals
from klaus.core.history import TaskHistory
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import NO_ARGS, scoped
from klaus.web.app import create_app
from klaus.web.auth import reset_limits
from klaus.workers.base import Worker

OWNER_EMAIL, OWNER_PASSWORD = "owner@example.com", "correct-horse"


class _Poster(Worker):
    """One write+external action, so every call needs an approval."""

    def __init__(self) -> None:
        self.ran: list[str] = []

    @property
    def name(self) -> str:
        return "poster"

    def describe(self) -> dict[str, str]:
        return {"post": "posts a message outside"}

    def schemas(self):
        return {"post": scoped(NO_ARGS, "write", "external")}

    def run(self, action: str, **kwargs: object) -> str:
        self.ran.append(action)
        return "posted"


class _PlanPost:
    name = "fixed"

    def __init__(self) -> None:
        self.usage: list = []

    def status(self):
        return {"name": self.name, "model": "", "detail": ""}

    def plan(self, goal, tools, history, blocked):
        if history:
            return []
        return [{"worker": "poster", "action": "post", "kwargs": {}, "reason": "asked to"}]


def _agent() -> tuple[KlausAgent, _Poster]:
    worker = _Poster()
    registry = WorkerRegistry()
    registry.register(worker)
    return KlausAgent(registry=registry, planner=_PlanPost()), worker


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", OWNER_EMAIL)
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", OWNER_PASSWORD)
    monkeypatch.setenv("KLAUS_APPROVAL_TIMEOUT_S", "20")
    reset_limits()
    agent, worker = _agent()
    with TestClient(create_app(agent=agent)) as client:
        client.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
        yield client, worker
    reset_limits()


def _run_and_decide(client: TestClient, approve: bool | None) -> tuple[dict, list[dict]]:
    """Start a run in a thread, wait for its pending approval, decide it over HTTP."""
    out: dict = {}
    runner = threading.Thread(
        target=lambda: out.update(client.post("/api/tasks", json={"goal": "post it"}).json()))
    runner.start()
    pending: list[dict] = []
    deadline = time.monotonic() + 10
    while not pending and time.monotonic() < deadline:
        pending = client.get("/api/approvals").json()["approvals"]
        time.sleep(0.05)
    assert pending, "the run never paused for approval"
    assert out == {}, "the run finished before anyone decided"
    if approve is not None:
        decided = client.post(f"/api/approvals/{pending[0]['id']}", json={"approve": approve})
        assert decided.status_code == 200
        assert decided.json()["decided_by"] == f"web:{OWNER_EMAIL}"
    runner.join(30)
    return out, pending


def test_web_approve_resumes_and_the_tool_runs(web) -> None:
    client, worker = web
    task, pending = _run_and_decide(client, True)
    assert pending[0]["worker"] == "poster" and pending[0]["reason"] == "write+external"
    assert worker.ran == ["post"]
    assert task["status"] == "success" and task["successes"] == 1
    events = client.get(f"/api/tasks/{task['id']}").json()["events"]
    types = [e["type"] for e in events]
    assert "approval_required" in types and "approval" in types
    # A second decision on the same request is refused.
    again = client.post(f"/api/approvals/{pending[0]['id']}", json={"approve": False})
    assert again.status_code == 409


def test_web_deny_stops_and_the_tool_never_runs(web) -> None:
    client, worker = web
    task, pending = _run_and_decide(client, False)
    assert worker.ran == []
    assert "needs owner approval" in task["result"]
    record = client.get("/api/approvals", params={"status": "denied"}).json()["approvals"]
    assert [r["id"] for r in record] == [pending[0]["id"]]


def test_only_the_owner_may_decide(web, monkeypatch) -> None:
    client, _ = web
    client.post("/api/auth/logout")
    assert client.post("/api/approvals/x", json={"approve": True}).status_code in (401, 403)
    assert client.get("/api/approvals").status_code in (401, 403)


def test_timeout_denies(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_APPROVAL_TIMEOUT_S", "0.3")
    history = TaskHistory(tmp_path / "t.db")
    broker = Approvals(history)
    agent, worker = _agent()
    events = []
    answer = agent.handle_goal("post it", on_event=events.append,
                               tool_policy=lambda w, a: True, approver=broker.approver())
    assert worker.ran == []
    assert "needs owner approval" in answer
    (row,) = history.list_approvals("timeout")
    assert row["decided_by"] == "timeout"
    assert [e.data["approved"] for e in events if e.type == "approval"] == [False]
    # A click after the timeout changes nothing.
    assert broker.decide(row["id"], True, "late") is False


def test_no_approver_denies() -> None:
    agent, worker = _agent()
    answer = agent.handle_goal("post it", tool_policy=lambda w, a: True)
    assert worker.ran == [] and "needs owner approval" in answer


def _interaction(user_id: int) -> MagicMock:
    interaction = MagicMock()
    interaction.user.id = user_id
    interaction.response.send_message = AsyncMock()
    return interaction


def test_discord_view_owner_approves_non_owner_is_rejected(tmp_path, monkeypatch) -> None:
    from klaus.discord_bot.bot import ApprovalView

    monkeypatch.setenv("DISCORD_OWNER_ID", "111")
    history = TaskHistory(tmp_path / "t.db")
    broker = Approvals(history)
    request = {"id": "req1", "worker": "poster", "action": "post", "args": {},
               "reason": "write+external"}
    history.create_approval(request)

    async def clicks() -> None:
        view = ApprovalView(broker, "req1", timeout=5)
        stranger = _interaction(222)
        await view.approve.callback(stranger)
        assert stranger.response.send_message.await_args.kwargs.get("ephemeral") is True
        assert history.approval("req1")["status"] == "pending"
        owner = _interaction(111)
        await view.approve.callback(owner)
        assert owner.response.send_message.await_args.args[0] == "Approved"

    asyncio.run(clicks())
    row = history.approval("req1")
    assert row["status"] == "approved" and row["decided_by"] == "discord:111"


def test_discord_run_pauses_and_resumes_on_the_owner_click(tmp_path, monkeypatch) -> None:
    """Full bot path: on_message runs the agent in a thread, posts the View, waits."""
    from klaus.discord_bot import bot

    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DISCORD_OWNER_ID", "111")
    monkeypatch.setattr(bot, "_approvals", None)
    monkeypatch.setattr(bot, "parse_intent", lambda q: {"intent": "agentic_goal"})
    agent, worker = _agent()
    monkeypatch.setattr("klaus.core.agent.KlausAgent", lambda: agent)

    views: list = []

    async def send(text, view=None):
        if view is not None:
            views.append(view)
            await view.approve.callback(_interaction(111))

    message = MagicMock()
    message.author = MagicMock(id=111, bot=False)
    message.guild = None
    message.content = "klaus do post it"
    message.channel.send = send
    asyncio.run(bot.on_message(message))
    assert len(views) == 1 and worker.ran == ["post"]
