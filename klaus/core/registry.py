"""
Worker registry for Klaus.

STATUS: functional

Maintains a central catalog of all registered ``Worker`` instances so the
agentic harness can discover available tools at runtime.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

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

    def __init__(self) -> None:
        self._workers: dict[str, Worker] = {}
        self._errors: dict[str, str] = {}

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
        if worker.name in self._workers:
            raise ValueError(
                f"Worker {worker.name!r} is already registered."
            )
        self._workers[worker.name] = worker
        log.info("Registered worker: %s", worker.name)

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
        try:
            return self._workers[name]
        except KeyError:
            raise KeyError(
                f"No worker named {name!r}. "
                f"Registered: {list(self._workers)}"
            ) from None

    def list_all(self) -> dict[str, dict[str, str]]:
        """Return a nested mapping of every worker and its actions.

        Returns:
            ``{worker_name: {action_name: description, ...}, ...}``
        """
        return {
            name: worker.describe()
            for name, worker in self._workers.items()
        }

    def snapshot(self) -> list[dict[str, object]]:
        """Return workers, their actions, and a health summary for the console.

        Registration failures are included with status ``unavailable`` so a
        broken import is visible instead of silently missing.
        """
        rows: list[dict[str, object]] = []
        for name, worker in self._workers.items():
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

    def auto_register(self) -> None:
        """Import all worker modules and register their default instances.

        Each worker module is expected to expose a module-level ``worker``
        variable that is an instance of its ``Worker`` subclass.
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

    # ------------------------------------------------------------------
    # Dunder
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        names = list(self._workers)
        return f"<WorkerRegistry workers={names}>"

    def __len__(self) -> int:
        return len(self._workers)
