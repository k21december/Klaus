"""Typed tool schemas: declared per action, validated before run(), errors the model can fix."""

from __future__ import annotations

from typing import Any

from klaus.core.agent import KlausAgent
from klaus.core.planner import tool_catalog
from klaus.core.policy import policy_for, tool_allowed
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import check_args, check_schema
from klaus.workers.base import Worker
from klaus.workers.utility import UtilityWorker


def test_every_real_worker_action_has_a_valid_schema() -> None:
    registry = WorkerRegistry()
    registry.auto_register(mcp=False)
    assert len(registry) == 10  # 9 + browser
    for name, schemas in registry.schemas_all().items():
        assert set(schemas) == set(registry.get(name).describe()), name
        for schema in schemas.values():
            check_schema(schema)
            assert schema != {"type": "object"}, f"{name} still uses the permissive default"


def test_check_args_names_the_field_and_what_was_expected() -> None:
    schema = UtilityWorker().schemas()["calculate"]
    assert check_args(schema, {"expression": "1+1"}) is None
    missing = check_args(schema, {})
    assert missing["field"] == "expression" and "required" in missing["expected"]
    wrong = check_args(schema, {"expression": 391})
    assert wrong["field"] == "expression" and wrong["expected"] == "type string"
    extra = check_args(schema, {"expression": "1", "expr": "2"})
    assert extra["field"] == "expr" and "allowed: expression" in extra["expected"]


class _Legacy(Worker):
    """A worker written before phase 2: no schemas(), so the default applies."""

    @property
    def name(self) -> str:
        return "legacy"

    def describe(self) -> dict[str, str]:
        return {"go": "Do it."}

    def run(self, action: str, **kwargs: object) -> str:
        return f"went {sorted(kwargs)}"


def test_default_schema_is_permissive() -> None:
    assert _Legacy().schemas() == {"go": {"type": "object"}}
    assert check_args(_Legacy().schemas()["go"], {"anything": 1}) is None


class _Counting(UtilityWorker):
    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []

    def run(self, action: str, **kwargs: object) -> str:
        self.runs.append(kwargs)
        return super().run(action, **kwargs)


class _FixesItsCall:
    """Sends a bad call, then fixes it once it sees invalid_args in the history."""

    name = "scripted"

    def __init__(self) -> None:
        self.usage: list[dict[str, Any]] = []
        self.seen_schemas: list[Any] = []

    def status(self) -> dict[str, str]:
        return {"name": self.name, "model": ""}

    def plan(self, goal, tools, history, blocked, schemas=None):  # noqa: ANN001
        self.seen_schemas.append(schemas)
        if not history:
            return [{"worker": "utility", "action": "calculate", "kwargs": {"expr": "17*23"}}]
        if history[-1].get("invalid_args"):
            assert ("utility", "calculate") not in blocked
            return [{"worker": "utility", "action": "calculate",
                     "kwargs": {"expression": "17*23"}}]
        return []


def test_invalid_args_never_reach_run_and_the_model_can_fix_them() -> None:
    worker = _Counting()
    registry = WorkerRegistry()
    registry.register(worker)
    planner = _FixesItsCall()
    events: list[Any] = []
    answer = KlausAgent(registry=registry, planner=planner).handle_goal(
        "17*23", on_event=events.append, tool_policy=policy_for(True)
    )
    assert worker.runs == [{"expression": "17*23"}]  # the bad call never ran
    assert "391" in answer
    results = [e.data for e in events if e.type == "tool_result"]
    assert results[0]["status"] == "error" and "'expr'" in results[0]["error"]
    # The planner saw the schemas, filtered by policy like the tool list.
    assert planner.seen_schemas[0]["utility"]["calculate"]["required"] == ["expression"]


def test_validation_runs_after_the_policy_gate() -> None:
    """A denied tool reports the policy, not a schema error, even with bad args."""
    registry = WorkerRegistry()
    registry.auto_register(mcp=False)

    class _Bad:
        name = "scripted"
        usage: list = []

        def status(self) -> dict[str, str]:
            return {"name": "scripted", "model": ""}

        def plan(self, goal, tools, history, blocked):  # noqa: ANN001 (four-arg planner)
            return [] if history else [{"worker": "email", "action": "send_email", "kwargs": {}}]

    answer = KlausAgent(registry=registry, planner=_Bad()).handle_goal("x")
    assert "not available on this account" in answer


def test_prompt_catalog_carries_schemas_without_titles() -> None:
    tools = {"fixture": {"office_code": "Look up."}}
    schemas = {"fixture": {"office_code": {"title": "A", "type": "object",
                                           "properties": {"title": {"type": "string"}}}}}
    catalog = tool_catalog(tools, schemas)
    assert catalog["fixture"]["office_code"] == {
        "description": "Look up.",
        "args": {"type": "object", "properties": {"title": {"type": "string"}}},
    }
    assert tool_catalog(tools, None) == tools


def test_mcp_and_remote_workers_are_denied_to_non_owners() -> None:
    assert not tool_allowed("fixture", "office_code", is_owner=False)
    assert tool_allowed("fixture", "office_code", is_owner=True)


class _SendsNull:
    """gpt-4o-mini sends null for optional arguments it means to leave out."""

    name = "scripted"
    usage: list = []

    def status(self) -> dict[str, str]:
        return {"name": "scripted", "model": ""}

    def plan(self, goal, tools, history, blocked):  # noqa: ANN001
        if history:
            return []
        return [{"worker": "utility", "action": "recall", "kwargs": {"query": None, "k": 2}}]


def test_null_optional_args_are_dropped_before_validation() -> None:
    worker = _Counting()
    registry = WorkerRegistry()
    registry.register(worker)
    KlausAgent(registry=registry, planner=_SendsNull()).handle_goal(
        "what do you remember", tool_policy=policy_for(True)
    )
    assert worker.runs == [{"k": 2}]
    # A null for a required field still fails validation.
    assert check_args(UtilityWorker().schemas()["calculate"], {"expression": None}) is not None
