"""MCP client: each configured MCP server becomes one Worker.

STATUS: functional

An adapter, not a new execution path: ``McpWorker`` implements the same
``Worker`` ABC as every built-in worker. The server's tools become actions,
each tool's ``inputSchema`` becomes the action's JSON Schema, so the agent's
policy gate and argument validation apply unchanged.

Config (``KLAUS_MCP_CONFIG``, default ``./mcp_servers.json`` when present)::

    {"mcpServers": {"units": {"command": "python", "args": ["server.py"],
                              "env": {"SOME_VAR": "value"}}}}

Only stdio servers are supported for now. Each server starts in the config
file's directory. ``"command": "python"`` means the interpreter running
Klaus. The server gets the MCP SDK's minimal default environment (PATH,
HOME, ...) plus its ``env`` block, never Klaus's own environment, so API keys
do not leak to third-party servers.

The MCP SDK is async and ``Worker.run`` is sync. Each McpWorker owns one
event loop on a background thread; a single long-lived task holds the stdio
session open (anyio requires enter and exit in the same task) and ``run()``
submits ``call_tool`` to that loop.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import re
import sys
import threading
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from klaus.core.config import config
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


class McpWorker(Worker):
    """One stdio MCP server, its tools exposed as actions."""

    kind = "mcp"

    def __init__(
        self,
        name: str,
        command: str,
        args: list[str] | None = None,
        *,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        timeout: float = 30.0,
    ) -> None:
        if not _NAME.match(name):
            raise ValueError(f"MCP server name {name!r} must match {_NAME.pattern}")
        self._name = name
        self._timeout = timeout
        self._params = StdioServerParameters(
            command=sys.executable if command in {"python", "python3"} else command,
            args=list(args or []),
            env=env,
            cwd=str(cwd) if cwd else None,
        )
        self._tools: dict[str, Any] = {}
        self._session: ClientSession | None = None
        self._failure = ""
        self.version = ""
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._loop.run_forever, name=f"mcp-{name}", daemon=True
        )
        self._thread.start()
        self._stop: asyncio.Event | None = None
        ready: concurrent.futures.Future[None] = concurrent.futures.Future()
        self._serving = asyncio.run_coroutine_threadsafe(self._serve(ready), self._loop)
        try:
            ready.result(timeout)
        except BaseException:
            self.close()
            raise

    async def _serve(self, ready: concurrent.futures.Future[None]) -> None:
        self._stop = asyncio.Event()
        try:
            async with stdio_client(self._params) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    tools: list[Any] = []
                    cursor = None
                    while True:
                        page = await session.list_tools(cursor=cursor)
                        tools += page.tools
                        cursor = page.nextCursor
                        if not cursor:
                            break
                    self._tools = {tool.name: tool for tool in tools}
                    self.version = str(init.serverInfo.version or "")
                    self._session = session
                    ready.set_result(None)
                    await self._stop.wait()
        except BaseException as exc:  # noqa: BLE001 (report startup or crash)
            if not ready.done():
                ready.set_exception(RuntimeError(f"MCP server {self._name!r} failed: {exc!r}"))
            else:
                self._failure = repr(exc)
                log.error("MCP server %s stopped: %r", self._name, exc)
        finally:
            self._session = None

    @property
    def name(self) -> str:
        return self._name

    def describe(self) -> dict[str, str]:
        return {name: (tool.description or "").strip() for name, tool in self._tools.items()}

    def schemas(self) -> dict[str, dict[str, Any]]:
        return {name: dict(tool.inputSchema or {"type": "object"})
                for name, tool in self._tools.items()}

    def health(self) -> dict[str, str]:
        if self._session is not None:
            return {"status": "ok", "detail": f"MCP stdio server, {len(self._tools)} tools."}
        return {"status": "unavailable", "detail": self._failure or "MCP server not running."}

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        session = self._session
        if session is None:
            raise RuntimeError(f"MCP server {self._name!r} is not running.")
        future = asyncio.run_coroutine_threadsafe(
            session.call_tool(action, dict(kwargs)), self._loop
        )
        try:
            result = future.result(self._timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise RuntimeError(
                f"MCP tool {self._name}.{action} timed out after {self._timeout:.0f}s."
            ) from None
        text = "\n".join(
            block.text for block in result.content if getattr(block, "type", "") == "text"
        )
        if not text and result.structuredContent is not None:
            text = json.dumps(result.structuredContent)
        if result.isError:
            raise RuntimeError(text or f"MCP tool {self._name}.{action} failed.")
        return text

    def close(self) -> None:
        """Stop the session and the server process. Safe to call twice."""
        if self._loop.is_closed():
            return
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        try:
            self._serving.result(10)
        except BaseException:  # noqa: BLE001 (already reported in _serve)
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
        self._loop.close()


def config_path() -> Path | None:
    """``KLAUS_MCP_CONFIG``, else ``./mcp_servers.json`` if it exists, else None."""
    configured = config.get("KLAUS_MCP_CONFIG")
    if configured:
        return Path(configured)
    default = Path("mcp_servers.json")
    return default if default.exists() else None


def load_mcp_workers(path: str | Path) -> tuple[list[McpWorker], dict[str, str]]:
    """Start every server in the config file. Returns (workers, {name: error})."""
    path = Path(path)
    servers = json.loads(path.read_text()).get("mcpServers", {})
    workers: list[McpWorker] = []
    errors: dict[str, str] = {}
    for name, spec in servers.items():
        if "command" not in spec or spec.get("type", "stdio") != "stdio":
            errors[f"mcp:{name}"] = "Only stdio MCP servers (with a command) are supported."
            continue
        try:
            workers.append(
                McpWorker(
                    name,
                    spec["command"],
                    spec.get("args", []),
                    env=spec.get("env"),
                    cwd=path.resolve().parent,
                    timeout=float(spec.get("timeout", 30)),
                )
            )
        except Exception as exc:  # one bad server must not stop the others
            errors[f"mcp:{name}"] = str(exc)
            log.exception("MCP server %s failed to start", name)
    return workers, errors
