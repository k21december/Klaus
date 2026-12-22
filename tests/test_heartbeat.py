"""Remote workers: registration, heartbeats, the reaper, and RemoteWorker over HTTP."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from klaus.core.registry import WorkerRegistry
from klaus.web.app import create_app
from klaus.web.auth import reset_limits
from klaus.workers.remote import RemoteWorker, _handler
from klaus.workers.utility import UtilityWorker

ROOT = Path(__file__).resolve().parent.parent
OWNER = {"email": "owner@example.com", "password": "correct-horse"}
TOKEN = "test-worker-token-123"


def _remote(name: str = "rutility") -> RemoteWorker:
    return RemoteWorker(name, "http://127.0.0.1:9", TOKEN, {"calculate": "Do math."})


def test_heartbeat_reaper_drops_after_timeout_with_injected_clock() -> None:
    now = [100.0]
    registry = WorkerRegistry(clock=lambda: now[0], heartbeat_timeout=15)
    registry.register(UtilityWorker())
    registry.register_remote(_remote())

    now[0] += 15.0  # exactly the timeout: still alive
    assert "rutility" in registry.list_all()
    assert registry.heartbeat("rutility")  # resets the clock
    now[0] += 14.9
    assert registry.get("rutility").name == "rutility"
    now[0] += 0.2  # 15.1 s since the last heartbeat
    assert "rutility" not in registry.list_all()
    with pytest.raises(KeyError):
        registry.get("rutility")
    assert not registry.heartbeat("rutility")  # tells the worker to re-register

    now[0] += 10_000  # in-process workers are never reaped
    assert "utility" in registry.list_all()


def test_heartbeat_registry_rules() -> None:
    registry = WorkerRegistry(heartbeat_timeout=15)
    registry.register(UtilityWorker())
    with pytest.raises(ValueError, match="in-process"):
        registry.register_remote(_remote("utility"))
    registry.register_remote(_remote())
    registry.register_remote(_remote())  # a restarted worker re-registers
    row = next(r for r in registry.snapshot() if r["name"] == "rutility")
    assert row["kind"] == "remote" and row["version"] == "1" and row["last_heartbeat_s"] == 0
    assert not registry.deregister("utility")
    assert registry.deregister("rutility") and "rutility" not in registry.list_all()


@pytest.fixture
def client(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", OWNER["email"])
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", OWNER["password"])
    monkeypatch.delenv("KLAUS_MCP_CONFIG", raising=False)
    reset_limits()
    with TestClient(create_app()) as test_client:
        yield test_client


REG = {"name": "rutility", "version": "2.1", "url": "http://127.0.0.1:9",
       "actions": {"calculate": "Do math."},
       "schemas": {"calculate": {"type": "object", "required": ["expression"]}}}


def test_heartbeat_registration_without_token_is_rejected(client, monkeypatch) -> None:
    monkeypatch.delenv("KLAUS_WORKER_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    assert client.post("/api/workers/register", json=REG, headers=auth).status_code == 403
    monkeypatch.setenv("KLAUS_WORKER_TOKEN", TOKEN)
    assert client.post("/api/workers/register", json=REG).status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert client.post("/api/workers/register", json=REG, headers=wrong).status_code == 401
    assert client.post("/api/workers/rutility/heartbeat", json={}, headers=wrong).status_code == 401
    assert client.delete("/api/workers/rutility", headers=wrong).status_code == 401


def test_heartbeat_endpoints_and_discovery(client, monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_WORKER_TOKEN", TOKEN)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    taken = client.post("/api/workers/register", json={**REG, "name": "utility"}, headers=auth)
    assert taken.status_code == 409
    bad = {**REG, "schemas": {"calculate": {"type": "nonsense"}}}
    assert client.post("/api/workers/register", json=bad, headers=auth).status_code == 400
    ok = client.post("/api/workers/register", json=REG, headers=auth)
    assert ok.status_code == 200 and ok.json()["heartbeat_interval"] == pytest.approx(5)

    beat = {"health": {"status": "degraded", "detail": "disk 91% full"}}
    assert client.post("/api/workers/rutility/heartbeat", json=beat, headers=auth).status_code == 200
    assert client.post("/api/workers/ghost/heartbeat", json={}, headers=auth).status_code == 404

    client.post("/api/auth/login", json=OWNER)
    rows = {r["name"]: r for r in client.get("/api/workers").json()["workers"]}
    assert rows["rutility"]["version"] == "2.1" and rows["rutility"]["kind"] == "remote"
    assert rows["rutility"]["status"] == "degraded"
    assert rows["utility"]["kind"] == "in-process"

    assert client.delete("/api/workers/rutility", headers=auth).status_code == 200
    rows = {r["name"] for r in client.get("/api/workers").json()["workers"]}
    assert "rutility" not in rows


def test_heartbeat_remote_worker_runs_over_http() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(UtilityWorker(), TOKEN))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        utility = UtilityWorker()
        remote = RemoteWorker("rutility", url, TOKEN, utility.describe(), utility.schemas())
        assert remote.run("calculate", expression="17*23") == "17*23 = 391"
        with pytest.raises(ValueError, match="expression"):
            remote.run("calculate", expr="1")  # validated on the worker side too
        stranger = RemoteWorker("rutility", url, "wrong", utility.describe())
        with pytest.raises(RuntimeError, match="HTTP 401"):
            stranger.run("calculate", expression="1+1")
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(RuntimeError, match="unreachable"):
        remote.run("calculate", expression="1+1")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait(predicate, timeout: float, step: float = 0.1) -> float:
    """Poll until predicate() is true; return seconds waited, or fail."""
    start = time.monotonic()
    while not predicate():
        if time.monotonic() - start > timeout:
            raise AssertionError(f"condition not met within {timeout}s")
        time.sleep(step)
    return time.monotonic() - start


def test_heartbeat_sigkilled_worker_is_dropped_within_the_window(tmp_path: Path) -> None:
    timeout = 2.0
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items()
           if k not in {"OPENAI_API_KEY", "KLAUS_MCP_CONFIG", "DISCORD_TOKEN"}}
    env.update({
        "KLAUS_HOST": "127.0.0.1", "KLAUS_PORT": str(port), "KLAUS_STATE_DIR": str(tmp_path),
        "KLAUS_PLANNER": "demo", "KLAUS_OWNER_EMAIL": OWNER["email"],
        "KLAUS_OWNER_PASSWORD": OWNER["password"], "PUBLIC_SIGNUPS": "false",
        "KLAUS_WORKER_TOKEN": TOKEN, "KLAUS_HEARTBEAT_TIMEOUT": str(timeout),
    })
    app = subprocess.Popen([sys.executable, "-m", "klaus.web"], cwd=tmp_path, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    worker = None
    try:
        http = httpx.Client(base_url=base, timeout=5)

        def healthy() -> bool:
            try:
                return http.get("/api/health").status_code == 200
            except httpx.HTTPError:
                return False

        _wait(healthy, 30)
        assert http.post("/api/auth/login", json=OWNER).status_code == 200

        def names() -> dict[str, dict]:
            return {r["name"]: r for r in http.get("/api/workers").json()["workers"]}

        worker = subprocess.Popen(
            [sys.executable, "-m", "klaus.cli", "worker", "--name", "utility",
             "--register-as", "rutility", "--url", base],
            cwd=tmp_path, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        _wait(lambda: "rutility" in names(), 20)
        row = names()["rutility"]
        assert row["kind"] == "remote" and row["status"] == "ok"
        assert "calculate" in row["actions"]

        # Alive across several heartbeat intervals (interval = timeout / 3).
        time.sleep(timeout * 1.5)
        assert "rutility" in names()

        worker.send_signal(signal.SIGKILL)  # no chance to deregister
        worker.wait(5)
        killed_at = time.monotonic()
        _wait(lambda: "rutility" not in names(), timeout + 1.0, step=0.05)
        assert time.monotonic() - killed_at <= timeout + 1.0
    finally:
        for proc in (worker, app):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(5)
