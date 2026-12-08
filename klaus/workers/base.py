"""
Worker base class for Klaus.

STATUS: functional

Defines the ``Worker`` abstract base class that every worker must implement.
Workers expose a uniform interface so the agentic harness can discover,
describe, and invoke any worker's actions without special-casing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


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
