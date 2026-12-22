"""Tools for queue-mode tests and the load test: fixed latency, visible side effects.

STATUS: functional

``klaus worker --queue --registry evals.queue_tools:registry`` serves these.

- ``qtest.slow_effect(seconds, marker)`` sleeps, then appends one line to the
  file ``marker``: the line count is the number of times the side effect ran.
- ``qtest.flaky()`` always raises RetryableError (dead-letter tests).
- ``qtest.sleep(seconds)`` sleeps and returns (timeout and shutdown tests).
- ``utility`` is the real UtilityWorker behind a fixed delay of
  ``KLAUS_MOCK_LATENCY_S`` seconds (default 0.1), for the load test.
"""

from __future__ import annotations

import os
import time
from typing import Any

from klaus.core.registry import WorkerRegistry
from klaus.workers.base import RetryableError, Worker
from klaus.workers.utility import UtilityWorker


class QTestWorker(Worker):
    name = "qtest"  # type: ignore[assignment]

    def describe(self) -> dict[str, str]:
        return {
            "slow_effect": "Sleep `seconds`, then append a line to file `marker`.",
            "flaky": "Always fails with a retryable error.",
            "sleep": "Sleep `seconds` and return.",
        }

    def run(self, action: str, **kwargs: Any) -> str:
        self._assert_action(action)
        if action == "flaky":
            raise RetryableError("qtest.flaky: upstream 503")
        time.sleep(float(kwargs.get("seconds", 0)))
        if action == "slow_effect":
            with open(str(kwargs["marker"]), "a") as fh:
                fh.write(f"{os.getpid()}\n")
            return f"effect done by pid {os.getpid()}"
        return f"slept {kwargs.get('seconds', 0)}s"


class SlowUtility(UtilityWorker):
    def run(self, action: str, **kwargs: Any) -> str:
        time.sleep(float(os.environ.get("KLAUS_MOCK_LATENCY_S") or 0.1))
        return super().run(action, **kwargs)


def registry() -> WorkerRegistry:
    reg = WorkerRegistry()
    reg.register(QTestWorker())
    reg.register(SlowUtility())
    return reg
