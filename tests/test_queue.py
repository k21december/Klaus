"""Queue mode against a real redis-server (see the redis_server fixture)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from evals.queue_tools import registry as qtest_registry
from klaus.workers.queue import DEAD, GROUP, STREAM, QueueWorker, redis_client, serve_pool

ROOT = Path(__file__).resolve().parent.parent
QTEST = {
    "slow_effect": "", "flaky": "", "sleep": "",
}


def _caller(url: str, timeout: float = 15.0) -> QueueWorker:
    return QueueWorker("qtest", QTEST, client=redis_client(url), timeout=timeout)


class Pool:
    """Consumers on threads in this process."""

    def __init__(self, url: str, size: int = 1, **options):
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=serve_pool, args=(qtest_registry(), size),
            kwargs={"client": redis_client(url), "stop": self.stop, "block_ms": 100, **options},
            daemon=True,
        )

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(10)


def _spawn(url: str, tmp: Path, *extra: str) -> subprocess.Popen:
    env = {**os.environ, "KLAUS_REDIS_URL": url, "KLAUS_TRACE_DIR": str(tmp / "traces"),
           "PYTHONPATH": str(ROOT)}
    return subprocess.Popen(
        [sys.executable, "-m", "klaus.cli", "worker", "--queue", "--pool", "1",
         "--registry", "evals.queue_tools:registry", *extra],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


def _wait_for(predicate, timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


def _wait_consumers(client, n: int) -> None:
    def ready():
        try:
            return len(client.xinfo_consumers(STREAM, GROUP)) >= n
        except Exception:
            return False
    _wait_for(ready, 20)


def test_queue_round_trip(redis_url):
    with Pool(redis_url):
        assert _caller(redis_url).run("sleep", seconds=0) == "slept 0s"


def test_queue_wait_longer_than_socket_timeout(redis_url):
    # redis-py's default socket timeout is 5 s; a task that takes 6 s must still return.
    with Pool(redis_url):
        assert _caller(redis_url).run("sleep", seconds=6) == "slept 6s"


def test_queue_error_types_cross_the_queue(redis_url):
    with Pool(redis_url), pytest.raises(ValueError, match="no action"):
        caller = QueueWorker("qtest", {**QTEST, "nope": ""}, client=redis_client(redis_url))
        caller.run("nope")


def test_queue_idempotent_task_id(redis_url, tmp_path):
    marker = tmp_path / "effects.txt"
    caller = _caller(redis_url)
    args = {"seconds": 0.1, "marker": str(marker)}
    # The same task id submitted twice (a client retry, a redelivery) runs once.
    task_id, deadline = caller.submit("slow_effect", args, task_id="same-id")
    caller.submit("slow_effect", args, task_id="same-id")
    with Pool(redis_url, size=2):
        first = caller.wait(task_id, deadline)
        _wait_for(lambda: not redis_client(redis_url).xpending(STREAM, GROUP)["pending"])
        second = caller.wait(task_id, deadline)
    assert first["ok"] and first == second
    assert len(marker.read_text().splitlines()) == 1


def test_queue_dead_letter_after_k_failures(redis_url):
    client = redis_client(redis_url)
    caller = _caller(redis_url)
    with Pool(redis_url, visibility_s=0.3, max_deliveries=2):
        with pytest.raises(RuntimeError, match="dead-letter queue.*503"):
            caller.run("flaky")
    dead = client.xrange(DEAD)
    assert len(dead) == 1
    assert dead[0][1]["action"] == "flaky" and dead[0][1]["deliveries"] == "2"
    assert client.xpending(STREAM, GROUP)["pending"] == 0


def test_queue_per_task_timeout(redis_url):
    caller = _caller(redis_url, timeout=1.0)
    with Pool(redis_url):
        started = time.time()
        with pytest.raises(RuntimeError, match="timed out"):
            caller.run("sleep", seconds=3)
        assert time.time() - started < 2.5
    # The consumer also gave up at the deadline and acked with a timeout result.
    stored = _wait_for(lambda: [k for k in redis_client(redis_url).keys("klaus:q:result:*")])
    body = json.loads(redis_client(redis_url).get(stored[0]))
    assert not body["ok"] and "timed out" in body["error"]


def test_queue_graceful_shutdown(redis_url, tmp_path):
    client = redis_client(redis_url)
    proc = _spawn(redis_url, tmp_path)
    try:
        _wait_consumers(client, 1)
        caller = _caller(redis_url)
        task_id, deadline = caller.submit("sleep", {"seconds": 1.5})
        _wait_for(lambda: client.get(f"klaus:q:lease:{task_id}"))
        proc.send_signal(signal.SIGTERM)  # mid-task
        result = caller.wait(task_id, deadline)
        assert result["ok"] and result["result"] == "slept 1.5s"
        assert proc.wait(10) == 0
        assert client.xpending(STREAM, GROUP)["pending"] == 0
    finally:
        proc.kill()


def test_queue_kill_worker_mid_task(redis_url, tmp_path):
    """SIGKILL the consumer holding a 2 s task: the other one reclaims and finishes it,
    and the side effect happens exactly once."""
    client = redis_client(redis_url)
    marker = tmp_path / "effects.txt"
    procs = [_spawn(redis_url, tmp_path, "--visibility", "1") for _ in range(2)]
    try:
        _wait_consumers(client, 2)
        caller = _caller(redis_url, timeout=30)
        task_id, deadline = caller.submit("slow_effect", {"seconds": 2, "marker": str(marker)})
        holder = _wait_for(lambda: client.get(f"klaus:q:lease:{task_id}"))
        victim = int(holder.split("|")[0].rsplit("-", 2)[1])
        assert victim in {p.pid for p in procs}
        time.sleep(0.5)
        os.kill(victim, signal.SIGKILL)
        result = caller.wait(task_id, deadline)
        assert result["ok"], result
        assert result["deliveries"] == 2 and str(victim) not in result["consumer"]
        lines = marker.read_text().splitlines()
        assert lines == [result["result"].rsplit(" ", 1)[1]]  # once, by the survivor
    finally:
        for p in procs:
            p.kill()


def test_queue_trace_context_joins_caller_trace(redis_url, tmp_path, monkeypatch):
    from klaus.core.tracing import current_trace_id, read_trace, tracer

    monkeypatch.setenv("KLAUS_TRACE_DIR", str(tmp_path))
    with Pool(redis_url), tracer().start_as_current_span("klaus.run"):
        trace_id = current_trace_id()
        _caller(redis_url).run("sleep", seconds=0)
    spans = read_trace(tmp_path / f"{trace_id}.jsonl")
    execute = [s for s in spans if s["name"] == "queue.execute"]
    assert len(execute) == 1 and execute[0]["parent_id"]
    assert execute[0]["attributes"]["klaus.queue_wait_s"] >= 0


def test_agent_in_queue_mode_runs_tools_over_redis(redis_url, monkeypatch):
    from klaus.core.agent import KlausAgent
    from klaus.core.planner import DemoPlanner
    from klaus.core.policy import policy_for

    monkeypatch.setenv("KLAUS_RUNTIME", "queue")
    monkeypatch.setenv("KLAUS_REDIS_URL", redis_url)
    monkeypatch.setenv("KLAUS_MOCK_LATENCY_S", "0")
    agent = KlausAgent(planner=DemoPlanner())
    assert agent.registry.get("utility").kind == "queue"
    with Pool(redis_url):
        answer = agent.handle_goal("What is 17 * 23?", tool_policy=policy_for(True))
    assert "391" in answer
