"""Shared fixtures. Environment overrides happen inside each test."""

import shutil
import socket
import subprocess
import time

import pytest


@pytest.fixture(autouse=True)
def _trace_dir(tmp_path, monkeypatch):
    """Traces from tests go to a temp dir, never to state/traces."""
    monkeypatch.setenv("KLAUS_TRACE_DIR", str(tmp_path / "traces"))
    # Memory uses the offline hash embedder in tests, even when a key is set.
    monkeypatch.setenv("KLAUS_MEMORY_EMBEDDER", "hash")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def redis_server(tmp_path_factory):
    """A real redis-server on a free port in a temp dir. Skips only if not installed
    (scripts/check_p4.sh fails on skips)."""
    binary = shutil.which("redis-server")
    if binary is None:
        pytest.skip("redis-server is not installed")
    port = _free_port()
    folder = tmp_path_factory.mktemp("redis")
    proc = subprocess.Popen(
        [binary, "--port", str(port), "--bind", "127.0.0.1", "--dir", str(folder),
         "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    import redis

    url = f"redis://127.0.0.1:{port}/0"
    client = redis.Redis.from_url(url)
    for _ in range(100):
        try:
            client.ping()
            break
        except redis.ConnectionError:
            time.sleep(0.05)
    else:
        proc.kill()
        pytest.fail("redis-server did not start")
    yield url
    proc.terminate()
    proc.wait(5)


@pytest.fixture
def redis_url(redis_server):
    """The session server, flushed before each test."""
    import redis

    redis.Redis.from_url(redis_server).flushall()
    return redis_server
