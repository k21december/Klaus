"""MCP server mode: expose Klaus's workers as MCP tools over stdio.

STATUS: functional

    klaus mcp-serve            # non-owner policy: utility + projects.list_templates
    klaus mcp-serve --owner    # every worker, including host tools

Each allowed ``worker.action`` becomes one tool named ``worker__action``
(double underscore, because MCP clients differ on whether dots are legal in
tool names). The tool's ``inputSchema`` is the worker's JSON Schema.

The same two checks as ``KlausAgent`` run on every call, in the same order:
the policy gate first (a tool that is not listed is also not callable, even
if a client guesses its name), then argument validation, then ``run()``.
"""

from __future__ import annotations

from typing import Any

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from klaus import __version__
from klaus.core.policy import BLOCKED_MESSAGE, approval_reason, policy_for
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import check_args, scopes_of

SEP = "__"


def build_server(registry: WorkerRegistry, *, owner: bool) -> Server:
    policy = policy_for(owner)
    server: Server = Server("klaus", version=__version__)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        tools = []
        schemas = registry.schemas_all()
        for worker, actions in registry.list_all().items():
            for action, description in actions.items():
                if policy(worker, action):
                    tools.append(types.Tool(
                        name=f"{worker}{SEP}{action}",
                        description=description,
                        inputSchema=schemas[worker].get(action, {"type": "object"}),
                    ))
        return tools

    # Klaus validates itself, after the policy check, with Klaus's error format.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[types.TextContent]:
        worker_name, sep, action = name.partition(SEP)
        if not sep or not policy(worker_name, action):
            raise ValueError(f"{name}: {BLOCKED_MESSAGE}")
        try:
            worker = registry.get(worker_name)
        except KeyError:
            raise ValueError(f"Unknown tool {name!r}.") from None
        schema = worker.schemas().get(action)
        if not policy(worker_name, action, scopes=scopes_of(schema)):
            raise ValueError(f"{name}: {BLOCKED_MESSAGE}")
        # No human is on this path to press Approve, so risky calls are refused.
        reason = approval_reason(schema, arguments)
        if reason:
            raise ValueError(f"{name}: needs owner approval ({reason}); not available over MCP.")
        problem = check_args(schema, arguments) if schema is not None else None
        if problem:
            raise ValueError(
                f"Invalid arguments for {name}: field {problem['field']!r}: "
                f"expected {problem['expected']}."
            )
        # Workers are sync (some drive Playwright's sync API): run off the loop.
        result = await anyio.to_thread.run_sync(lambda: worker.run(action, **arguments))
        return [types.TextContent(type="text", text=str(result))]

    return server


def serve(*, owner: bool) -> None:
    """Register workers and serve MCP on stdin/stdout until the client hangs up."""
    registry = WorkerRegistry()
    registry.auto_register()
    server = build_server(registry, owner=owner)

    async def main() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(main)
