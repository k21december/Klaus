"""``klaus mcp-serve``: an MCP client session lists and calls Klaus's workers."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _session_run(tmp_path: Path, owner: bool, calls: list[tuple[str, dict[str, Any]]]):
    env = {k: v for k, v in os.environ.items()
           if k not in {"OPENAI_API_KEY", "KLAUS_MCP_CONFIG", "DISCORD_TOKEN"}}
    env.update({"KLAUS_STATE_DIR": str(tmp_path), "KLAUS_PLANNER": "demo"})
    args = ["-m", "klaus.cli", "mcp-serve"] + (["--owner"] if owner else [])
    params = StdioServerParameters(command=sys.executable, args=args, env=env, cwd=str(tmp_path))

    async def main():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                results = [await session.call_tool(name, arguments) for name, arguments in calls]
                return init, tools, results

    return asyncio.run(main())


def _text(result) -> str:
    return "\n".join(block.text for block in result.content if block.type == "text")


def test_mcp_server_lists_and_runs_tools_without_host_tools(tmp_path: Path) -> None:
    init, tools, results = _session_run(tmp_path, owner=False, calls=[
        ("utility__calculate", {"expression": "17*23"}),
        ("email__brief", {}),                     # not listed, and not callable either
        ("utility__calculate", {"expr": "1+1"}),  # fails Klaus's schema check
    ])
    assert init.serverInfo.name == "klaus"
    assert "utility__calculate" in tools and "projects__list_templates" in tools
    assert tools["utility__calculate"].inputSchema["required"] == ["expression"]
    assert not any(name.split("__")[0] in {"email", "web", "ubereats", "jobs", "agenda",
                                           "notion"} for name in tools)
    assert "projects__generate" not in tools
    ok, denied, invalid = results
    assert not ok.isError and "391" in _text(ok)
    assert denied.isError and "not available on this account" in _text(denied)
    assert invalid.isError and "'expr'" in _text(invalid)


def test_mcp_server_owner_lists_host_tools(tmp_path: Path) -> None:
    _, tools, _ = _session_run(tmp_path, owner=True, calls=[])
    assert "email__brief" in tools and "projects__generate" in tools
