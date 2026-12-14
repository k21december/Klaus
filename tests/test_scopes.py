"""Permission scopes and per-workspace allowlists (klaus/core/policy.py)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from klaus.core.agent import KlausAgent
from klaus.core.history import TaskHistory
from klaus.core.policy import (
    Workspace,
    approval_reason,
    load_workspace,
    policy_for,
    tool_allowed,
)
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import NO_ARGS, scoped, scopes_of
from klaus.web.app import create_app
from klaus.web.auth import reset_limits
from klaus.workers.base import Worker


def test_every_real_action_declares_a_known_scope() -> None:
    registry = WorkerRegistry()
    registry.auto_register(mcp=False)
    for worker, actions in registry.schemas_all().items():
        for action, schema in actions.items():
            assert schema.get("x-klaus-scope"), f"{worker}.{action} has no scope"


def test_undeclared_scope_counts_as_external() -> None:
    assert scopes_of({"type": "object"}) == {"external"}
    assert scopes_of(None) == {"external"}
    with pytest.raises(ValueError):
        scoped(NO_ARGS, "admin")


def test_owner_gets_every_scope_members_only_read_and_write() -> None:
    assert tool_allowed("ubereats", "checkout", is_owner=True, scopes={"money"})
    assert tool_allowed("utility", "remember", is_owner=False, scopes={"write"})
    # External is off for members by default, even for an otherwise public tool.
    assert not tool_allowed("utility", "now", is_owner=False, scopes={"read", "external"})


def test_workspace_allow_list_opens_a_tool_but_never_host_tools_or_money() -> None:
    ws = Workspace.from_config("123", {"member_scopes": ["read", "write", "external", "money"],
                                       "allow": ["code.run_python", "ubereats.*", "pay.*"]})
    assert tool_allowed("code", "run_python", is_owner=False, scopes={"write"}, workspace=ws)
    assert not tool_allowed("ubereats", "get_menu", is_owner=False, scopes={"read"}, workspace=ws)
    assert not tool_allowed("pay", "send", is_owner=False, scopes={"money"}, workspace=ws)
    # Without the allow entry the default deny holds.
    assert not tool_allowed("code", "run_python", is_owner=False, scopes={"write"})


def test_workspace_deny_and_scope_limits_apply_to_the_owner_too() -> None:
    ws = Workspace.from_config("g", {"owner_scopes": ["read", "write"], "deny": ["utility.echo"]})
    assert not tool_allowed("utility", "echo", is_owner=True, scopes={"read"}, workspace=ws)
    assert not tool_allowed("ubereats", "checkout", is_owner=True, scopes={"money"}, workspace=ws)
    assert tool_allowed("utility", "now", is_owner=True, scopes={"read"}, workspace=ws)


def test_workspace_config_lives_in_sqlite_with_a_file_default(tmp_path, monkeypatch) -> None:
    history = TaskHistory(tmp_path / "t.db")
    assert load_workspace("web", history).member_scopes == {"read", "write"}
    default = tmp_path / "ws.json"
    default.write_text(json.dumps({"member_scopes": ["read"]}))
    monkeypatch.setenv("KLAUS_WORKSPACE_FILE", str(default))
    assert load_workspace("web", history).member_scopes == {"read"}
    history.set_workspace_config("42", {"allow": ["code.run_python"]}, "owner@example.com")
    assert load_workspace("42", history).allow == {"code.run_python"}
    assert load_workspace("43", history).allow == frozenset()


def test_approval_reason() -> None:
    assert approval_reason(scoped(NO_ARGS, "money"), {}) == "money"
    assert approval_reason(scoped(NO_ARGS, "write", "external"), {}) == "write+external"
    assert approval_reason(scoped(NO_ARGS, "read", "external"), {}) is None
    code = scoped(NO_ARGS, "write", approve_if={"network": True})
    assert approval_reason(code, {"network": True}) == "network=true"
    assert approval_reason(code, {"network": False}) is None


class _Tagged(Worker):
    def __init__(self) -> None:
        self.ran: list[str] = []

    @property
    def name(self) -> str:
        return "tagged"

    def describe(self) -> dict[str, str]:
        return {"look": "read only", "post": "posts outside"}

    def schemas(self):
        return {"look": scoped(NO_ARGS, "read"), "post": scoped(NO_ARGS, "external")}

    def run(self, action: str, **kwargs: object) -> str:
        self.ran.append(action)
        return action


class _Fixed:
    name = "fixed"

    def __init__(self, action: str) -> None:
        self.action, self.usage, self.seen = action, [], []

    def status(self):
        return {"name": self.name, "model": "", "detail": ""}

    def plan(self, goal, tools, history, blocked):
        self.seen.append(tools)
        if history:
            return []
        return [{"worker": "tagged", "action": self.action, "kwargs": {}, "reason": "x"}]


def test_agent_checks_scopes_at_execution_time() -> None:
    worker = _Tagged()
    registry = WorkerRegistry()
    registry.register(worker)
    ws = Workspace.from_config("g", {"allow": ["tagged.*"]})
    planner = _Fixed("post")
    answer = KlausAgent(registry=registry, planner=planner).handle_goal(
        "post it", tool_policy=policy_for(False, ws))
    # Allow-listed by name, but its scope (external) is not a member scope.
    assert worker.ran == [] and "not available on this account" in answer
    assert planner.seen[0] == {"tagged": {"look": "read only"}}
    KlausAgent(registry=registry, planner=_Fixed("look")).handle_goal(
        "look", tool_policy=policy_for(False, ws))
    assert worker.ran == ["look"]


def test_two_argument_policies_still_work() -> None:
    worker = _Tagged()
    registry = WorkerRegistry()
    registry.register(worker)
    KlausAgent(registry=registry, planner=_Fixed("post")).handle_goal(
        "post", tool_policy=lambda w, a: True)
    assert worker.ran == ["post"]


def test_workspace_endpoints_are_owner_only(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", "correct-horse")
    reset_limits()
    with TestClient(create_app()) as client:
        assert client.get("/api/workspaces/web").status_code == 401
        client.post("/api/auth/login", json={"email": "owner@example.com",
                                             "password": "correct-horse"})
        assert client.get("/api/workspaces/web").json()["member_scopes"] == ["read", "write"]
        bad = client.put("/api/workspaces/web", json={"member_scopes": ["root"]})
        assert bad.status_code == 422
        ok = client.put("/api/workspaces/web", json={"member_scopes": ["read"]})
        assert ok.json()["member_scopes"] == ["read"]
        assert client.get("/api/workspaces/web").json()["member_scopes"] == ["read"]
    reset_limits()
