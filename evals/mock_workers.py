"""Deterministic stand-ins for Klaus workers, driven by a task's fixtures.

STATUS: functional

Each mock has the same name, ``describe()`` text and ``schemas()`` as the
real worker, so the planner sees exactly the tool list it sees in production
and the agent validates arguments the same way. Outputs come
from the task file instead of Outlook, a browser or the network.

Fixture format (``task["fixtures"]``)::

    {"email.brief": [<response>, <response>, ...], ...}

A response is a string (the output) or an object with one of:
``output`` (str), ``error`` (str, raised as RuntimeError: the agent records a
tool error and replans; with ``"retryable": true`` it is a RetryableError,
which the retry flag retries with backoff), ``timeout`` (seconds, raised as TimeoutError at once,
no real sleep: the agent's retry path runs), ``unavailable`` (raised as
NotImplementedError). An optional ``when`` object ({arg: substring}) limits a
response to calls whose args contain those substrings. Responses are used in
order; the last matching one repeats.

Calls with no fixture: ``utility.calculate``, ``echo`` and ``help`` run the
real code (pure functions), ``utility.now`` returns a fixed time,
``remember``/``recall``/``scratch_*`` run the real utility code on an
in-RAM memory store with the hash embedder, pre-filled from the task's
optional ``memory_seed`` list. Anything else raises
RuntimeError("no scripted output"), which shows up as a tool error.
"""

from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any

from klaus.core.registry import WorkerRegistry
from klaus.workers.base import RetryableError, Worker

FIXED_NOW = "Sunday, December 13, 2026 at 09:00 AM UTC"


@lru_cache(maxsize=1)
def _real_registry() -> WorkerRegistry:
    registry = WorkerRegistry()
    # Only the built-in tools: custom workers (KLAUS_EXTRA_WORKERS) must not
    # change the fixed mock suite. The custom suite adds them for real.
    registry.auto_register(mcp=False, extra=False)
    return registry


def real_tool_descriptions() -> dict[str, dict[str, str]]:
    """``describe()`` of every real worker, read once from the real registry."""
    return _real_registry().list_all()


def real_tool_schemas() -> dict[str, dict[str, dict[str, Any]]]:
    """``schemas()`` of every real worker."""
    return _real_registry().schemas_all()


def _matches(response: Any, kwargs: dict[str, Any]) -> bool:
    when = response.get("when") if isinstance(response, dict) else None
    if not when:
        return True
    return all(
        str(want).lower() in str(kwargs.get(arg, "")).lower() for arg, want in when.items()
    )


class MockWorker(Worker):
    """One real worker's interface with scripted behaviour."""

    def __init__(
        self,
        name: str,
        actions: dict[str, str],
        fixtures: dict[str, list],
        schemas: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._name = name
        self._actions = actions
        self._schemas = schemas
        # Copy so popping responses never edits the task dict.
        self._script = {key: list(value) for key, value in fixtures.items()}
        self._utility = None  # real UtilityWorker on an in-RAM hash-embedded store
        # Parallel steps may call one mock at once; the script pop must not race.
        self._lock = threading.Lock()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @property
    def name(self) -> str:
        return self._name

    def describe(self) -> dict[str, str]:
        return dict(self._actions)

    def schemas(self) -> dict[str, dict[str, Any]]:
        return dict(self._schemas) if self._schemas is not None else super().schemas()

    def run(self, action: str, **kwargs: Any) -> str:
        self._assert_action(action)
        with self._lock:
            return self._run(action, kwargs)

    def _run(self, action: str, kwargs: dict[str, Any]) -> str:
        self.calls.append((action, kwargs))
        key = f"{self._name}.{action}"
        script = self._script.get(key)
        if script:
            index = next((i for i, r in enumerate(script) if _matches(r, kwargs)), None)
            if index is not None:
                response = script[index]
                # Consume it unless it's the last one that could match.
                if any(_matches(r, kwargs) for r in script[index + 1 :]):
                    script.pop(index)
                return _respond(key, response)
        return self._fallback(action, kwargs, key)

    def utility(self, seed: list[str] = ()) -> Worker:
        """The real utility code on a private in-RAM memory store (hash embedder,
        so the mock suite never calls an embedding API)."""
        if self._utility is None:
            from klaus.core.memory import HashEmbedder, MemoryStore
            from klaus.workers.utility import UtilityWorker, _user

            store = MemoryStore(":memory:", HashEmbedder())
            if seed:
                store.add_many(_user(), list(seed))
            self._utility = UtilityWorker(store)
        return self._utility

    def _fallback(self, action: str, kwargs: dict[str, Any], key: str) -> str:
        if self._name == "utility":
            if action == "now":
                return FIXED_NOW
            if action in {"calculate", "echo", "help", "remember", "recall",
                          "scratch_write", "scratch_read"}:
                return self.utility().run(action, **kwargs)
        raise RuntimeError(f"{key}: no scripted output for this call.")


def _respond(key: str, response: Any) -> str:
    if isinstance(response, str):
        return response
    if "error" in response:
        error = RetryableError if response.get("retryable") else RuntimeError
        raise error(str(response["error"]))
    if "timeout" in response:
        raise TimeoutError(f"{key} timed out after {response['timeout']}s")
    if "unavailable" in response:
        raise NotImplementedError(str(response["unavailable"]))
    return str(response["output"])


def build_registry(task: dict[str, Any], real: dict[str, Worker] | None = None) -> WorkerRegistry:
    """A fresh registry of mocks for one task (state never leaks between tasks).
    ``real`` maps a worker name to a real instance used instead of its mock,
    or to ``None`` to leave that worker out."""
    fixtures = task.get("fixtures", {})
    schemas = real_tool_schemas()
    registry = WorkerRegistry()
    for name, actions in real_tool_descriptions().items():
        if real and name in real:
            if real[name] is not None:
                registry.register(real[name])
            continue
        mine = {k: v for k, v in fixtures.items() if k.split(".", 1)[0] == name}
        mock = MockWorker(name, actions, mine, schemas.get(name))
        if name == "utility" and task.get("memory_seed"):
            mock.utility(task["memory_seed"])  # facts already in long-term memory
        registry.register(mock)
    return registry
