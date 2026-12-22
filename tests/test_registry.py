"""Worker registry registration and discovery."""

import pytest

from klaus.core.registry import WorkerRegistry
from klaus.workers.base import Worker
from klaus.workers.utility import UtilityWorker


class _Echo(Worker):
    @property
    def name(self) -> str:
        return "echo"

    def describe(self) -> dict[str, str]:
        return {"say": "Repeat text. Parameters: text."}

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        return str(kwargs.get("text", ""))


def test_register_list_and_run() -> None:
    registry = WorkerRegistry()
    registry.register(_Echo())
    registry.register(UtilityWorker())
    listed = registry.list_all()
    assert "say" in listed["echo"]
    assert "calculate" in listed["utility"]
    assert registry.get("echo").run("say", text="hi") == "hi"
    snapshot = registry.snapshot()
    assert snapshot[0]["status"] == "ok"


def test_duplicate_name_rejected() -> None:
    registry = WorkerRegistry()
    registry.register(_Echo())
    with pytest.raises(ValueError):
        registry.register(_Echo())


def test_unknown_worker() -> None:
    registry = WorkerRegistry()
    with pytest.raises(KeyError):
        registry.get("missing")
