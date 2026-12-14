"""
Worker registry for Klaus.

STATUS: functional

Maintains a central catalog of all registered ``Worker`` instances so the
agentic harness can discover available tools at runtime.

In-process workers (``register``) stay registered for the life of the
process. Remote workers (``register_remote``) must heartbeat: any read of the
registry first drops remote workers whose last heartbeat is older than
``KLAUS_HEARTBEAT_TIMEOUT`` seconds (default 15). See PROPOSALS.md.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from klaus.core.config import config

if TYPE_CHECKING:
    from klaus.workers.base import Worker

log = logging.getLogger(__name__)


class WorkerRegistry:
    """Central registry that maps worker names → Worker instances.

    Usage::

        registry = WorkerRegistry()
        registry.auto_register()          # imports & registers all workers
        print(registry.list_all())        # {name: {action: desc}}
        result = registry.get("email").run("brief")
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        heartbeat_timeout: float | None = None,
    ) -> None:
        self._workers: dict[str, Worker] = {}
        self._errors: dict[str, str] = {}
        # name -> monotonic time of the last heartbeat. Only remote workers.
        self._last_seen: dict[str, float] = {}
        self._clock = clock
        if heartbeat_timeout is None:
            heartbeat_timeout = float(config.get("KLAUS_HEARTBEAT_TIMEOUT") or 15)
        self.heartbeat_timeout = heartbeat_timeout
        # HTTP handlers write while agent threads read.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, worker: Worker) -> None:
        """Add a worker to the registry.

        Args:
            worker: A ``Worker`` instance.  Its ``name`` must be unique.

        Raises:
            ValueError: If a worker with the same name is already registered.
        """
        with self._lock:
            if worker.name in self._workers:
                raise ValueError(
                    f"Worker {worker.name!r} is already registered."
                )
            self._workers[worker.name] = worker
        log.info("Registered worker: %s", worker.name)

    def register_remote(self, worker: Worker) -> None:
        """Add or replace a remote worker and start its heartbeat clock.

        Raises ``ValueError`` if an in-process worker already has the name:
        a remote worker must not take over ``utility`` and its allow-list.
        A remote name may be re-registered (the worker restarted).
        """
        with self._lock:
            if worker.name in self._workers and worker.name not in self._last_seen:
                raise ValueError(
                    f"Worker {worker.name!r} is an in-process worker; pick another name."
                )
            old = self._workers.get(worker.name)
            self._workers[worker.name] = worker
            self._last_seen[worker.name] = self._clock()
        if old is not None and old is not worker:
            _close(old)
        log.info("Registered remote worker: %s", worker.name)

    def heartbeat(self, name: str) -> bool:
        """Record a heartbeat. ``False`` means unknown or already reaped: re-register."""
        self.reap()
        with self._lock:
            if name not in self._last_seen:
                return False
            self._last_seen[name] = self._clock()
            return True

    def deregister(self, name: str) -> bool:
        """Remove a remote worker. In-process workers cannot be removed."""
        with self._lock:
            if name not in self._last_seen:
                return False
            del self._last_seen[name]
            worker = self._workers.pop(name)
        _close(worker)
        log.info("Deregistered remote worker: %s", name)
        return True

    def reap(self) -> list[str]:
        """Drop remote workers whose last heartbeat is older than the timeout."""
        now = self._clock()
        with self._lock:
            dead = [
                name
                for name, seen in self._last_seen.items()
                if now - seen > self.heartbeat_timeout
            ]
            dropped = [self._workers.pop(name) for name in dead]
            for name in dead:
                del self._last_seen[name]
        for name, worker in zip(dead, dropped):
            log.warning("Dropped remote worker %s: no heartbeat for %.0fs.",
                        name, self.heartbeat_timeout)
            _close(worker)
        return dead

    def is_remote(self, name: str) -> bool:
        with self._lock:
            return name in self._last_seen

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def get(self, name: str) -> Worker:
        """Retrieve a worker by name.

        Args:
            name: The worker's unique name.

        Returns:
            The registered ``Worker`` instance.

        Raises:
            KeyError: If no worker with that name exists.
        """
        self.reap()
        with self._lock:
            try:
                return self._workers[name]
            except KeyError:
                raise KeyError(
                    f"No worker named {name!r}. "
                    f"Registered: {list(self._workers)}"
                ) from None

    def _items(self) -> list[tuple[str, Worker]]:
        self.reap()
        with self._lock:
            return list(self._workers.items())

    def list_all(self) -> dict[str, dict[str, str]]:
        """Return a nested mapping of every worker and its actions.

        Returns:
            ``{worker_name: {action_name: description, ...}, ...}``
        """
        return {name: worker.describe() for name, worker in self._items()}

    def schemas_all(self) -> dict[str, dict[str, dict[str, Any]]]:
        """``{worker_name: {action_name: JSON Schema}}`` for every worker."""
        return {name: worker.schemas() for name, worker in self._items()}

    def snapshot(self) -> list[dict[str, object]]:
        """Return workers, their actions, and a health summary for the console.

        Registration failures are included with status ``unavailable`` so a
        broken import is visible instead of silently missing.
        """
        rows: list[dict[str, object]] = []
        now = self._clock()
        for name, worker in self._items():
            with self._lock:
                seen = self._last_seen.get(name)
            try:
                health = worker.health()
            except Exception as exc:  # a health probe must not take the API down
                health = {"status": "degraded", "detail": str(exc)}
            rows.append(
                {
                    "name": name,
                    "status": str(health.get("status", "ok")),
                    "detail": str(health.get("detail", "")),
                    "actions": worker.describe(),
                    "version": str(getattr(worker, "version", "")),
                    "kind": worker.kind,
                    "last_heartbeat_s": None if seen is None else round(now - seen, 1),
                }
            )
        for module_path, error in self._errors.items():
            rows.append(
                {
                    "name": module_path,
                    "status": "unavailable",
                    "detail": error,
                    "actions": {},
                }
            )
        return rows

    # ------------------------------------------------------------------
    # Auto-discovery
    # ------------------------------------------------------------------

    def auto_register(self, *, mcp: bool = True) -> None:
        """Import all worker modules and register their default instances.

        Each worker module is expected to expose a module-level ``worker``
        variable that is an instance of its ``Worker`` subclass. With
        ``mcp=True``, servers from the MCP config file (see
        ``klaus.workers.mcp_worker.config_path``) are started and registered
        too; a server that fails shows up as ``unavailable``.
        """
        # The worker modules and the attribute name of their singleton.
        _WORKER_MODULES: list[str] = [
            "klaus.workers.utility",
            "klaus.workers.email",
            "klaus.workers.notion",
            "klaus.workers.agenda",
            "klaus.workers.web",
            "klaus.workers.ubereats",
            "klaus.workers.projects",
            "klaus.workers.jobs",
            "klaus.workers.code",
        ]

        import importlib

        for module_path in _WORKER_MODULES:
            try:
                mod = importlib.import_module(module_path)
                instance: Worker | None = getattr(mod, "worker", None)
                if instance is None:
                    log.warning(
                        "Module %s has no 'worker' attribute — skipped.",
                        module_path,
                    )
                    continue
                self.register(instance)
            except Exception as exc:
                self._errors[module_path] = str(exc)
                log.exception("Failed to import/register %s", module_path)

        if mcp:
            self._register_mcp()

    def _register_mcp(self) -> None:
        from klaus.workers.mcp_worker import config_path, load_mcp_workers

        path = config_path()
        if path is None:
            return
        try:
            workers, errors = load_mcp_workers(path)
        except Exception as exc:  # unreadable config: show it, keep the rest
            self._errors[f"mcp:{path}"] = str(exc)
            return
        self._errors.update(errors)
        for worker in workers:
            try:
                self.register(worker)
            except ValueError as exc:
                self._errors[f"mcp:{worker.name}"] = str(exc)
                worker.close()

    # ------------------------------------------------------------------
    # Dunder
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        with self._lock:
            names = list(self._workers)
        return f"<WorkerRegistry workers={names}>"

    def __len__(self) -> int:
        with self._lock:
            return len(self._workers)


def _close(worker: Worker) -> None:
    close = getattr(worker, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # closing a dead worker must not break the registry
            log.exception("Closing worker %s failed", worker.name)
