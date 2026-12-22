"""Custom workers via KLAUS_EXTRA_WORKERS and the demo planner's explicit call."""

from __future__ import annotations

import pytest

from klaus.core.agent import KlausAgent
from klaus.core.planner import DemoPlanner
from klaus.core.policy import policy_for
from klaus.core.registry import WorkerRegistry, load_extra_workers

TEMPLATE = "klaus/workers/template_worker.py"


def test_loads_files_and_modules_and_reports_broken_ones(tmp_path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("worker = 42\n")
    rows = load_extra_workers(f"{TEMPLATE}, klaus.workers.template_worker, {bad}, missing.py")
    assert [w.name if w else None for _, w, _ in rows] == ["template", "template", None, None]
    assert "TypeError" in rows[2][2] and "FileNotFoundError" in rows[3][2]


def test_auto_register_adds_extra_workers_and_shows_failures(monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_EXTRA_WORKERS", f"{TEMPLATE},missing.py")
    registry = WorkerRegistry()
    registry.auto_register(mcp=False)
    assert "template" in registry.list_all()
    assert any(r["name"] == "missing.py" and r["status"] == "unavailable"
               for r in registry.snapshot())


def _agent() -> KlausAgent:
    registry = WorkerRegistry()
    for _, worker, _ in load_extra_workers(TEMPLATE):
        registry.register(worker)
    return KlausAgent(registry=registry, planner=DemoPlanner())


def test_demo_planner_runs_an_explicit_call_for_the_owner() -> None:
    answer = _agent().handle_goal('call template.shout with {"text": "pilot"}',
                                  tool_policy=policy_for(True))
    assert answer.strip() == "PILOT"


def test_custom_tools_are_owner_only_by_default() -> None:
    answer = _agent().handle_goal('call template.shout with {"text": "pilot"}',
                                  tool_policy=policy_for(False))
    assert "not available on this account" in answer


@pytest.mark.parametrize("goal", ["call template.shout", "call template.shout with {not json"])
def test_bad_explicit_call_is_tried_once_and_reports_the_schema_error(goal: str) -> None:
    agent = _agent()
    events = []
    answer = agent.handle_goal(goal, on_event=events.append, tool_policy=policy_for(True))
    assert "field 'text'" in answer
    assert sum(e.type == "tool_call" for e in events) == 1
