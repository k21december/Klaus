"""MCP client: a stdio MCP server's tools become a Worker in the registry."""

from __future__ import annotations

from pathlib import Path

import pytest

from klaus.core.agent import KlausAgent
from klaus.core.planner import DemoPlanner
from klaus.core.policy import policy_for
from klaus.core.registry import WorkerRegistry

FIXTURE_CONFIG = Path(__file__).resolve().parent.parent / "evals/fixtures/mcp_servers.json"


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KLAUS_MCP_CONFIG", str(FIXTURE_CONFIG))
    registry = WorkerRegistry()
    registry.auto_register()
    yield registry
    registry.get("fixture").close()


def test_mcp_client_tools_show_up_with_schemas(registry: WorkerRegistry) -> None:
    assert registry.list_all()["fixture"].keys() == {"convert_units", "office_code"}
    schema = registry.schemas_all()["fixture"]["convert_units"]
    assert schema["required"] == ["value", "from_unit", "to_unit"]
    row = next(r for r in registry.snapshot() if r["name"] == "fixture")
    assert row["kind"] == "mcp" and row["status"] == "ok" and row["version"]


def test_mcp_client_runs_through_the_agent(registry: WorkerRegistry) -> None:
    agent = KlausAgent(registry=registry, planner=DemoPlanner())
    answer = agent.handle_goal("What is the office code for Nairobi?",
                               tool_policy=policy_for(True))
    assert "NBO-4M" in answer


def test_mcp_client_tool_errors_and_validation(registry: WorkerRegistry) -> None:
    with pytest.raises(RuntimeError, match="No office"):
        registry.get("fixture").run("office_code", city="Atlantis")
    events = []
    agent = KlausAgent(registry=registry, planner=DemoPlanner())
    # Non-owner: MCP tools are external, so the policy gate refuses them.
    answer = agent.handle_goal("What is the office code for Osaka?", on_event=events.append)
    assert "OSA-9X" not in answer
    assert not [e for e in events if e.type == "tool_call" and e.data["worker"] == "fixture"]


def test_mcp_client_bad_server_is_reported_not_fatal(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "mcp_servers.json"
    config.write_text('{"mcpServers": {"broken": {"command": "python", "args": ["nope.py"]},'
                      ' "web": {"url": "https://example.com/mcp"}}}')
    monkeypatch.setenv("KLAUS_MCP_CONFIG", str(config))
    registry = WorkerRegistry()
    registry.auto_register()
    rows = {r["name"]: r for r in registry.snapshot()}
    assert rows["mcp:broken"]["status"] == "unavailable"
    assert "stdio" in rows["mcp:web"]["detail"]
    assert "utility" in rows
