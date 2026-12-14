"""Queue mode: tool calls travel over a Redis Stream to a pool of consumers.

STATUS: functional

Design and the alternatives are in PROPOSALS.md ("A task queue between the
agent and its workers"). Two halves:

- ``QueueWorker`` sits in the app's registry and implements the ``Worker``
  ABC, so the planner, the execution-time policy gate and argument
  validation are unchanged. ``run()`` XADDs ``{task_id, worker, action,
  args, deadline}`` to ``klaus:q:tasks`` and blocks on ``klaus:q:done:<id>``.
- ``Consumer`` runs in ``klaus worker --queue --pool N``. Each one reads
  with XREADGROUP, executes on its local registry, writes the result, XACKs.

Delivery is at-least-once. What makes that safe:

- The result is written with ``SET NX``: the first result wins, and a
  redelivered task whose result exists is acked without running again.
- A running task holds a lease (``SET NX PX``) that a heartbeat thread
  refreshes, together with the stream entry's idle time (XCLAIM JUSTID).
  When a consumer dies, both go stale, and another consumer's XAUTOCLAIM
  takes the task after ``visibility_s``.
- After ``max_deliveries`` deliveries a task goes to ``klaus:q:dead`` and
  the caller gets an error naming the last failure.

Tool exceptions are results (the caller sees the same exception type the
in-process worker would raise), except transient ones (timeouts,
connection errors, ``RetryableError``): those are left unacked so the queue
redelivers them, which is where retries live in queue mode.

shortcut: a side effect that happened just before a consumer died, and
before its result was written, runs again on redelivery; tools with real
side effects should take ``task_id`` as an idempotency key (none do yet).
"""

from __future__ import annotations

import json
import logging
import math
import os
import socket
import threading
import time
import uuid
from typing import Any

from klaus.core.schema import SchemaError, check_args
from klaus.core.tracing import extract_context, inject_context, tracer
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

STREAM = "klaus:q:tasks"
DEAD = "klaus:q:dead"
GROUP = "klaus-workers"
RESULT_TTL_S = 3600

# The caller re-raises these types; anything else becomes RuntimeError.
_ERRORS: dict[str, type[Exception]] = {
    "NotImplementedError": NotImplementedError,
    "ValueError": ValueError,
}


def _key(kind: str, task_id: str) -> str:
    return f"klaus:q:{kind}:{task_id}"


def redis_client(url: str | None = None) -> Any:
    import redis

    return redis.Redis.from_url(
        url or os.environ.get("KLAUS_REDIS_URL") or "redis://127.0.0.1:6379/0",
        decode_responses=True,
    )


def ensure_group(client: Any) -> None:
    import redis

    try:
        client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


# ----------------------------------------------------------------------
# Caller side
# ----------------------------------------------------------------------


class QueueWorker(Worker):
    """Registry-side proxy: the same actions and schemas, run() over the queue."""

    kind = "queue"

    def __init__(
        self,
        name: str,
        actions: dict[str, str],
        schemas: dict[str, dict[str, Any]] | None = None,
        *,
        client: Any = None,
        timeout: float = 60.0,
        version: str = "1",
    ) -> None:
        self._name = name
        self._actions = dict(actions)
        self._schemas = dict(schemas or {})
        self._client = client if client is not None else redis_client()
        self._timeout = timeout
        self.version = version
        ensure_group(self._client)

    @property
    def name(self) -> str:
        return self._name

    def describe(self) -> dict[str, str]:
        return dict(self._actions)

    def schemas(self) -> dict[str, dict[str, Any]]:
        defaults = super().schemas()
        return {**defaults, **{a: s for a, s in self._schemas.items() if a in defaults}}

    def health(self) -> dict[str, str]:
        try:
            consumers = self._client.xinfo_consumers(STREAM, GROUP)
        except Exception as exc:  # redis down: show it, do not raise
            return {"status": "unavailable", "detail": f"Redis: {exc.__class__.__name__}"}
        if not consumers:
            return {"status": "degraded", "detail": "Queue up, no consumers yet."}
        return {"status": "ok", "detail": f"Queue, {len(consumers)} consumer(s)."}

    def submit(self, action: str, kwargs: dict[str, Any], *, task_id: str | None = None,
               timeout: float | None = None) -> tuple[str, float]:
        """XADD one task; return ``(task_id, deadline)``. Same id = same task."""
        task_id = task_id or uuid.uuid4().hex
        deadline = time.time() + (timeout if timeout is not None else self._timeout)
        fields = {
            "task_id": task_id,
            "worker": self._name,
            "action": action,
            "args": json.dumps(kwargs),
            "deadline": repr(deadline),
            "enqueued": repr(time.time()),
            **inject_context(),
        }
        self._client.xadd(STREAM, fields)
        return task_id, deadline

    def wait(self, task_id: str, deadline: float) -> dict[str, Any]:
        """Block until the task's result arrives or the deadline passes."""
        stored = self._client.get(_key("result", task_id))
        # BLPOP in slices of at most 2 s: redis-py's default socket timeout is
        # 5 s, so one long BLPOP would fail with "Timeout reading" first.
        while stored is None and (left := deadline - time.time()) > 0:
            popped = self._client.blpop(_key("done", task_id), timeout=min(2, max(1, math.ceil(left))))
            stored = popped[1] if popped else self._client.get(_key("result", task_id))
        if stored is None:
            raise RuntimeError(
                f"Queue task {self._name}.{task_id[:8]} timed out: no worker finished it "
                "before its deadline."
            )
        return json.loads(stored)

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        task_id, deadline = self.submit(action, dict(kwargs))
        payload = self.wait(task_id, deadline)
        from opentelemetry import trace

        span = trace.get_current_span()
        span.set_attribute("klaus.task_id", task_id)
        span.set_attribute("klaus.queue_wait_s", float(payload.get("queue_wait_s") or 0.0))
        span.set_attribute("klaus.deliveries", int(payload.get("deliveries") or 1))
        if payload.get("ok"):
            return str(payload.get("result", ""))
        error = _ERRORS.get(str(payload.get("error_type")), RuntimeError)
        raise error(str(payload.get("error", "queue worker error")))


def queue_registry(local: Any, client: Any = None, timeout: float | None = None) -> Any:
    """A registry of QueueWorkers mirroring ``local``'s names, actions and schemas."""
    from klaus.core.registry import WorkerRegistry

    client = client if client is not None else redis_client()
    timeout = timeout or float(os.environ.get("KLAUS_QUEUE_TIMEOUT_S") or 60)
    registry = WorkerRegistry()
    for name, worker in local._items():
        registry.register(QueueWorker(
            name, worker.describe(), worker.schemas(), client=client, timeout=timeout,
            version=str(getattr(worker, "version", "1")),
        ))
    return registry


# ----------------------------------------------------------------------
# Worker-process side
# ----------------------------------------------------------------------


def _transient(exc: BaseException) -> bool:
    from klaus.core.agent import is_transient

    return is_transient(exc)


class Consumer:
    """One member of the consumer group. ``run_forever()`` until ``stop`` is set."""

    def __init__(
        self,
        client: Any,
        registry: Any,
        name: str | None = None,
        *,
        stop: threading.Event | None = None,
        visibility_s: float = 30.0,
        max_deliveries: int = 3,
        block_ms: int = 500,
    ) -> None:
        self.client = client
        self.registry = registry
        self.name = name or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:4]}"
        self.stop = stop or threading.Event()
        self.visibility_ms = int(visibility_s * 1000)
        self.max_deliveries = max_deliveries
        self.block_ms = block_ms
        self.handled = 0
        ensure_group(client)

    def run_forever(self) -> None:
        log.info("consumer %s started", self.name)
        while not self.stop.is_set():
            self.step()
        log.info("consumer %s stopped after %d tasks", self.name, self.handled)

    def step(self) -> None:
        """Reclaim stale tasks, then read new ones (blocking up to block_ms)."""
        for msg_id, fields in self.reclaim():
            if self.stop.is_set():
                return
            self.handle(msg_id, fields)
        if self.stop.is_set():
            return
        batches = self.client.xreadgroup(
            GROUP, self.name, {STREAM: ">"}, count=1, block=self.block_ms
        )
        for _stream, messages in batches or []:
            for msg_id, fields in messages:
                self.handle(msg_id, fields)

    def reclaim(self) -> list[tuple[str, dict[str, str]]]:
        """XAUTOCLAIM entries idle longer than the visibility timeout."""
        reply = self.client.xautoclaim(
            STREAM, GROUP, self.name, min_idle_time=self.visibility_ms, start_id="0-0", count=10
        )
        messages = reply[1] if len(reply) > 1 else []
        # Entries trimmed from the stream come back as (id, None).
        return [(m_id, f) for m_id, f in messages if f]

    def _deliveries(self, msg_id: str) -> int:
        rows = self.client.xpending_range(STREAM, GROUP, min=msg_id, max=msg_id, count=1)
        return int(rows[0]["times_delivered"]) if rows else 1

    def handle(self, msg_id: str, fields: dict[str, str]) -> None:
        task_id = fields.get("task_id") or msg_id
        if self.client.exists(_key("result", task_id)):
            # Redelivery of a finished task (or a duplicate submit): the first
            # result stands, nothing runs twice.
            self.client.xack(STREAM, GROUP, msg_id)
            return
        deliveries = self._deliveries(msg_id)
        if deliveries > self.max_deliveries:
            self._dead_letter(msg_id, fields, deliveries)
            return
        deadline = float(fields.get("deadline") or 0) or math.inf
        if time.time() > deadline:
            self._finish(msg_id, task_id, {
                "ok": False, "error_type": "TimeoutError",
                "error": "Task deadline passed before a worker could run it.",
            })
            return
        lease = f"{self.name}|{msg_id}"
        if not self.client.set(_key("lease", task_id), lease, nx=True, px=self.visibility_ms):
            holder = self.client.get(_key("lease", task_id)) or ""
            if not holder.endswith(f"|{msg_id}"):
                # A second entry for a task id another live consumer is running:
                # that entry carries the work, so this duplicate can go.
                self.client.xack(STREAM, GROUP, msg_id)
            # Otherwise leave it pending: XAUTOCLAIM brings it back if the holder dies.
            return
        self._execute(msg_id, task_id, fields, deliveries, deadline)

    def _execute(self, msg_id: str, task_id: str, fields: dict[str, str],
                 deliveries: int, deadline: float) -> None:
        enqueued = float(fields.get("enqueued") or time.time())
        queue_wait = max(0.0, time.time() - enqueued)
        worker_name, action = fields.get("worker", ""), fields.get("action", "")
        alive = threading.Event()
        beat = threading.Thread(
            target=self._heartbeat, args=(msg_id, task_id, alive), daemon=True
        )
        beat.start()
        with tracer().start_as_current_span(
            "queue.execute", context=extract_context(fields),
            attributes={"klaus.worker": worker_name, "klaus.action": action,
                        "klaus.task_id": task_id, "klaus.consumer": self.name,
                        "klaus.queue_wait_s": queue_wait, "klaus.deliveries": deliveries},
        ) as span:
            try:
                outcome = self._call(worker_name, action, fields.get("args") or "{}",
                                     deadline - time.time())
            finally:
                alive.set()
                beat.join()
            if isinstance(outcome, BaseException) and _transient(outcome):
                span.set_attribute("klaus.error", f"{outcome.__class__.__name__}: {outcome}")
                # Leave it pending: XAUTOCLAIM redelivers it until max_deliveries.
                self.client.set(_key("err", task_id), f"{outcome.__class__.__name__}: {outcome}",
                                ex=RESULT_TTL_S)
                self._release(task_id)
                log.warning("task %s transient failure (delivery %d): %s",
                            task_id[:8], deliveries, outcome)
                return
            if isinstance(outcome, BaseException):
                span.set_attribute("klaus.error", f"{outcome.__class__.__name__}: {outcome}")
                payload = {"ok": False, "error_type": outcome.__class__.__name__,
                           "error": str(outcome)}
            else:
                payload = {"ok": True, "result": outcome}
        payload.update(queue_wait_s=queue_wait, deliveries=deliveries, consumer=self.name)
        self._finish(msg_id, task_id, payload)
        self._release(task_id)

    def _call(self, worker_name: str, action: str, raw_args: str, budget_s: float) -> Any:
        """Run the tool with a time limit. Returns the result or the exception."""
        try:
            worker = self.registry.get(worker_name)
            kwargs = json.loads(raw_args)
            if not isinstance(kwargs, dict):
                raise ValueError("args must be a JSON object")
            # Validate here too: anyone who can XADD to the stream reaches run().
            schema = worker.schemas().get(action)
            problem = check_args(schema, kwargs) if schema is not None else None
            if problem:
                raise ValueError(f"Invalid arguments for {worker_name}.{action}: "
                                 f"{problem['field']!r}: expected {problem['expected']}")
        except (KeyError, ValueError, SchemaError) as exc:
            return ValueError(str(exc)) if not isinstance(exc, ValueError) else exc
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["result"] = worker.run(action, **kwargs)
            except BaseException as exc:  # returned to the caller, not raised here
                box["error"] = exc

        thread = threading.Thread(target=target, daemon=True, name=f"task-{action}")
        thread.start()
        thread.join(max(0.0, budget_s))
        if thread.is_alive():
            # shortcut: Python cannot kill a thread; the tool keeps running in
            # the background and its late result is dropped. Use subprocess
            # execution if a tool can hang for good.
            return RuntimeError(f"{worker_name}.{action} timed out after {budget_s:.1f}s.")
        if "error" in box:
            return box["error"]
        return str(box.get("result", ""))

    def _heartbeat(self, msg_id: str, task_id: str, done: threading.Event) -> None:
        # Refresh the lease and reset the entry's idle time, so XAUTOCLAIM
        # only takes the task from a consumer that stopped beating.
        while not done.wait(self.visibility_ms / 3000):
            try:
                self.client.pexpire(_key("lease", task_id), self.visibility_ms)
                self.client.xclaim(STREAM, GROUP, self.name, 0, [msg_id], justid=True)
            except Exception as exc:  # a missed beat only risks a duplicate delivery
                log.warning("heartbeat for %s failed: %s", task_id[:8], exc)

    def _release(self, task_id: str) -> None:
        if (self.client.get(_key("lease", task_id)) or "").startswith(f"{self.name}|"):
            self.client.delete(_key("lease", task_id))

    def _finish(self, msg_id: str, task_id: str, payload: dict[str, Any]) -> None:
        body = json.dumps(payload)
        if self.client.set(_key("result", task_id), body, nx=True, ex=RESULT_TTL_S):
            pipe = self.client.pipeline()
            pipe.rpush(_key("done", task_id), body)
            pipe.expire(_key("done", task_id), RESULT_TTL_S)
            pipe.execute()
        self.client.xack(STREAM, GROUP, msg_id)
        self.handled += 1

    def _dead_letter(self, msg_id: str, fields: dict[str, str], deliveries: int) -> None:
        task_id = fields.get("task_id") or msg_id
        last = self.client.get(_key("err", task_id)) or "worker died or never acked"
        self.client.xadd(DEAD, {**fields, "deliveries": str(deliveries - 1), "last_error": last})
        log.error("task %s dead-lettered after %d deliveries: %s", task_id[:8],
                  deliveries - 1, last)
        self._finish(msg_id, task_id, {
            "ok": False, "error_type": "DeadLetter", "deliveries": deliveries - 1,
            "error": (f"{fields.get('worker')}.{fields.get('action')} failed on "
                      f"{deliveries - 1} deliveries and was moved to the dead-letter "
                      f"queue. Last error: {last}"),
        })


def serve_pool(registry: Any, pool: int, *, client: Any = None,
               stop: threading.Event | None = None, **options: Any) -> list[Consumer]:
    """Run ``pool`` consumers on threads until ``stop`` is set; returns them after."""
    client = client if client is not None else redis_client()
    stop = stop or threading.Event()
    base = f"{socket.gethostname()}-{os.getpid()}"
    consumers = [Consumer(client, registry, f"{base}-{i}", stop=stop, **options)
                 for i in range(pool)]
    threads = [threading.Thread(target=c.run_forever, name=c.name) for c in consumers]
    for t in threads:
        t.start()
    # Wake up often so the main thread sees signals while the pool works.
    while any(t.is_alive() for t in threads):
        for t in threads:
            t.join(0.2)
    return consumers
