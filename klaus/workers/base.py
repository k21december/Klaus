"""
Worker base class for Klaus.

STATUS: functional

Defines the ``Worker`` abstract base class that every worker must implement.
Workers expose a uniform interface so the agentic harness can discover,
describe, and invoke any worker's actions without special-casing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from klaus.core.schema import ANY_ARGS


class RetryableError(RuntimeError):
    """Raise from ``run()`` for a failure that may pass on a second try
    (HTTP 503, rate limit). The agent retries it with backoff when
    ``KLAUS_LOOP_RETRY`` is on; a plain RuntimeError is never retried."""

    retryable = True


class Worker(ABC):
    """Abstract base for all Klaus workers.

    Subclasses must implement:
    - ``name`` — a unique, short, lowercase identifier (e.g. ``"email"``).
    - ``describe()`` — a mapping of action names to human-readable descriptions.
    - ``run(action, **kwargs)`` — dispatch to the named action and return a
      result string.

    The agentic harness uses ``describe()`` to tell the LLM what tools are
    available, and ``run()`` to actually execute them.
    """

    # ------------------------------------------------------------------
    # Abstract interface
    # ------------------------------------------------------------------

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique lowercase identifier for this worker (e.g. ``'email'``)."""
        ...

    @abstractmethod
    def describe(self) -> dict[str, str]:
        """Return a mapping ``{action_name: human_description}`` of all actions.

        The descriptions are injected into the LLM system prompt so the agent
        knows what each tool does and what arguments it expects.

        Returns:
            dict mapping action names to description strings.
        """
        ...

    @abstractmethod
    def run(self, action: str, **kwargs: object) -> str:
        """Execute *action* with the given keyword arguments.

        Args:
            action: Name of the action to execute (must be a key returned by
                ``describe()``).
            **kwargs: Action-specific arguments.

        Returns:
            A human-readable result string.

        Raises:
            ValueError: If *action* is not recognised by this worker.
            NotImplementedError: If the action is a planned stub.
        """
        ...

    # ------------------------------------------------------------------
    # Helpers (concrete)
    # ------------------------------------------------------------------

    #: Version of this worker's tool definitions. Bump it when an action's
    #: arguments or meaning change, so a planner or remote caller can tell.
    version: str = "1"
    #: Where run() executes: ``in-process``, ``remote`` (HTTP) or ``mcp``.
    kind: str = "in-process"
    #: False when run() must stay on one thread (sync Playwright objects
    #: belong to the thread that made them). With KLAUS_LOOP_PARALLEL on,
    #: such steps run on the agent's own thread instead of the pool.
    parallel_safe: bool = True

    def schemas(self) -> dict[str, dict[str, Any]]:
        """Return ``{action_name: JSON Schema for its keyword arguments}``.

        The agent validates arguments against these before ``run()``. The
        default accepts any object, so workers that declare nothing keep
        working exactly as before. ``describe()`` stays the source of truth
        for which actions exist.
        """
        return {action: dict(ANY_ARGS) for action in self.describe()}

    def health(self) -> dict[str, str]:
        """Return ``{"status": "ok"|"degraded"|"unavailable", "detail": ...}``.

        The default is healthy. Workers that depend on credentials or a
        browser override this. Implementations must not print secrets and
        must not read files under ``data/``.
        """
        return {"status": "ok", "detail": "Ready."}

    def _assert_action(self, action: str) -> None:
        """Raise ``ValueError`` if *action* is not in ``describe()``."""
        if action not in self.describe():
            raise ValueError(
                f"Worker {self.name!r} has no action {action!r}. "
                f"Available: {list(self.describe())}"
            )

    def __repr__(self) -> str:
        return f"<Worker:{self.name}>"
