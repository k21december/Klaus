#!/usr/bin/env python3
"""End-to-end smoke test: a real Klaus web server over HTTP and WebSocket.

STATUS: functional

Starts ``python -m klaus.web`` on a free port with the offline demo planner
and a throwaway state directory, signs in as the owner over HTTP, drives
the real ``/api/ws`` socket to a ``391`` answer, and checks that the built
console is served. Never calls OpenAI or Discord. Exits 0 only if every
step passed.

``--public`` starts the server with ``PUBLIC_SIGNUPS=true`` instead, signs
up a brand-new account, and checks that "check my email" is refused by the
policy gate (no host worker step in the events or the server log) while
plain arithmetic still answers 391.

Usage:
    python scripts/smoke.py
    python scripts/smoke.py --public
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parent.parent
OWNER = {"email": "smoke@example.com", "password": "smoke-test-password"}
TERMINAL = {"final", "error"}
HOST_TOOLS = {"email", "web", "ubereats", "jobs", "agenda", "notion"}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def step(message: str) -> None:
    print(f"[smoke] {message}", flush=True)


def run_goal(ws: Any, goal: str) -> list[dict[str, Any]]:
    ws.send(json.dumps({"type": "run", "goal": goal}))
    messages = []
    while True:
        message = json.loads(ws.recv(timeout=20))
        messages.append(message)
        if message["type"] in TERMINAL:
            return messages


def wait_healthy(base: str) -> dict[str, Any]:
    step("waiting for /api/health")
    deadline = time.monotonic() + 30
    while True:
        try:
            health = httpx.get(f"{base}/api/health", timeout=2).json()
            if health["status"] == "ok":
                break
        except (httpx.HTTPError, ValueError):
            pass
        if time.monotonic() > deadline:
            raise AssertionError("server did not become healthy within 30s")
        time.sleep(0.3)
    assert health["planner"]["name"] == "demo", health
    return health


def check_public(base: str, ws_url: str, log_path: Path) -> None:
    health = wait_healthy(base)
    assert health["public_signups"] is True, health
    step("healthy: planner demo, signups open")

    with httpx.Client(base_url=base, timeout=10) as http:
        guest = {"email": "stranger@example.com", "password": "stranger-password-1"}
        response = http.post("/api/auth/signup", json=guest)
        assert response.status_code == 200, response.text
        assert response.json()["is_owner"] is False, response.json()
        cookie = http.cookies.get("klaus_session")
        assert cookie, "signup did not set the session cookie"
        step("signed up a new non-owner account over HTTP")

        owner_grab = http.post("/api/auth/signup", json={**OWNER, "password": "x" * 16})
        assert owner_grab.status_code == 409, owner_grab.text
        step("owner email cannot be registered (409)")

        workers = http.get("/api/workers").json()["workers"]
        runnable = [w["name"] for w in workers if w["name"] in HOST_TOOLS and w["actions"]]
        assert runnable == [], runnable
        step("/api/workers lists no runnable host tools")

    headers = {"Cookie": f"klaus_session={cookie}"}
    with connect(ws_url, additional_headers=headers) as ws:
        assert json.loads(ws.recv(timeout=5))["type"] == "ready"
        messages = run_goal(ws, "check my email")
        types = [m["type"] for m in messages]
        step(f"'check my email' events: {' -> '.join(types)}")
        calls = [m for m in messages if m["type"] == "tool_call" and m["worker"] in HOST_TOOLS]
        assert calls == [], calls
        refused = [m for m in messages if m["type"] == "tool_result" and m["worker"] == "email"]
        assert refused and "not available on this account" in refused[0]["error"], messages
        assert "not available on this account" in messages[-1]["message"], messages[-1]
        step(f"blocked: {messages[-1]['message']}")

        messages = run_goal(ws, "What is 17 * 23?")
        assert messages[-1]["type"] == "final", messages[-1]
        assert "391" in messages[-1]["result"], messages[-1]
        step("same socket: 17 * 23 -> 391")

    ran = [line for line in log_path.read_text().splitlines() if "Step [email." in line]
    assert ran == [], ran
    step("server log shows no email worker step")


def check(base: str, ws_url: str) -> None:
    health = wait_healthy(base)
    assert health["public_signups"] is False, health
    step(f"healthy: version {health['version']}, planner demo, signups closed")

    with httpx.Client(base_url=base, timeout=10) as http:
        assert http.get("/api/workers").status_code == 401
        response = http.post("/api/auth/login", json=OWNER)
        assert response.status_code == 200, response.text
        assert response.json()["is_owner"] is True
        cookie = http.cookies.get("klaus_session")
        assert cookie, "login did not set the session cookie"
        step("logged in as owner over HTTP, got session cookie")

        with connect(ws_url) as anon:
            assert json.loads(anon.recv(timeout=5))["type"] == "error"
        step("WebSocket without a cookie gets an error event")

        headers = {"Cookie": f"klaus_session={cookie}"}
        with connect(ws_url, additional_headers=headers) as ws:
            assert json.loads(ws.recv(timeout=5))["type"] == "ready"
            step("WebSocket open, got ready")
            messages = run_goal(ws, "What is 17 * 23?")
            types = [m["type"] for m in messages]
            step(f"events: {' -> '.join(types)}")
            assert "tool_call" in types, types
            assert types[-1] == "final", messages[-1]
            assert types.index("tool_call") < types.index("final")
            assert sum(t in TERMINAL for t in types) == 1, types
            assert "391" in messages[-1]["result"], messages[-1]
            step("tool_call then final with 391")

            ws.send("{not json")
            assert json.loads(ws.recv(timeout=5))["type"] == "error"
            assert "391" in run_goal(ws, "What is 17 * 23?")[-1]["result"]
            step("malformed JSON -> error, same socket still answers")

        with connect(ws_url, additional_headers=headers) as ws:
            ws.recv(timeout=5)
            ws.send(json.dumps({"type": "run", "goal": "What time is it?"}))
        step("closed a socket right after sending a goal")
        deadline = time.monotonic() + 10
        while True:
            tasks = http.get("/api/tasks").json()["tasks"]
            running = [t for t in tasks if t["status"] == "running"]
            if not running:
                break
            if time.monotonic() > deadline:
                raise AssertionError(f"task rows stuck running: {running}")
            time.sleep(0.2)
        assert httpx.get(f"{base}/api/health", timeout=2).status_code == 200
        step(f"no task rows left running ({len(tasks)} recorded), server still healthy")

        page = http.get("/")
        if (ROOT / "web" / "dist" / "index.html").is_file():
            assert page.status_code == 200, page.status_code
            assert '<div id="root">' in page.text, page.text[:200]
            step("GET / serves the built console HTML")
        else:
            assert page.status_code == 503
            step("web/dist missing: GET / returns the build hint (console check skipped)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--public", action="store_true", help="PUBLIC_SIGNUPS=true mode")
    public = parser.parse_args().public
    port = free_port()
    state = tempfile.mkdtemp(prefix="klaus-smoke-")
    env = {key: value for key, value in os.environ.items() if key != "OPENAI_API_KEY"}
    env.update(
        KLAUS_PLANNER="demo",
        KLAUS_STATE_DIR=state,
        KLAUS_OWNER_EMAIL=OWNER["email"],
        KLAUS_OWNER_PASSWORD=OWNER["password"],
        PUBLIC_SIGNUPS="true" if public else "false",
        KLAUS_HOST="127.0.0.1",
        KLAUS_PORT=str(port),
        DISCORD_BOT_TOKEN="",
    )
    log_path = Path(state) / "server.log"
    step(f"starting python -m klaus.web on port {port} (state {state})")
    with log_path.open("w") as log:
        server = subprocess.Popen(
            [sys.executable, "-m", "klaus.web"],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        base, ws_url = f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}/api/ws"
        if public:
            check_public(base, ws_url, log_path)
        else:
            check(base, ws_url)
        if server.poll() is not None:
            raise AssertionError(f"server exited early with code {server.returncode}")
    except Exception as exc:
        step(f"FAILED: {exc.__class__.__name__}: {exc}")
        step("server log tail:")
        print("\n".join(log_path.read_text().splitlines()[-40:]))
        return 1
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        step("server stopped")
    step("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
