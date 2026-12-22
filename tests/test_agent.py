"""The execution harness with a scripted planner and in-memory workers."""

from klaus.core.agent import KlausAgent
from klaus.core.events import AgentEvent
from klaus.core.policy import policy_for
from klaus.core.registry import WorkerRegistry
from klaus.workers.base import Worker
from klaus.workers.utility import worker as utility_worker

OWNER = policy_for(True)


class _Scripted:
    name = "scripted"

    def __init__(self, plans: list[list[dict]]) -> None:
        self._plans = [list(plan) for plan in plans]
        self.calls = 0

    def status(self) -> dict[str, str]:
        return {"name": self.name, "model": "", "detail": "test planner"}

    def plan(self, goal: str, tools: dict, history: list, blocked: list) -> list[dict]:
        del goal, tools, history, blocked
        self.calls += 1
        if not self._plans:
            return []
        return self._plans.pop(0)


class _Flaky(Worker):
    def __init__(self) -> None:
        self.calls = 0

    @property
    def name(self) -> str:
        return "flaky"

    def describe(self) -> dict[str, str]:
        return {"ping": "Fails once, then succeeds."}

    def run(self, action: str, **kwargs: object) -> str:
        del kwargs
        self._assert_action(action)
        self.calls += 1
        if self.calls == 1:
            raise ConnectionError("transient")
        return "pong"


class _Stub(Worker):
    @property
    def name(self) -> str:
        return "stub"

    def describe(self) -> dict[str, str]:
        return {"later": "Not built."}

    def run(self, action: str, **kwargs: object) -> str:
        del kwargs
        self._assert_action(action)
        raise NotImplementedError("later")


def test_agent_runs_plan_and_emits_events() -> None:
    registry = WorkerRegistry()
    registry.register(utility_worker)
    planner = _Scripted(
        [
            [
                {
                    "worker": "utility",
                    "action": "calculate",
                    "kwargs": {"expression": "2 + 2"},
                    "reason": "math",
                }
            ]
        ]
    )
    events: list[AgentEvent] = []
    agent = KlausAgent(registry=registry, planner=planner)
    answer = agent.handle_goal("add", on_event=events.append, tool_policy=OWNER)
    assert "4" in answer
    kinds = [event.type for event in events]
    assert kinds[0] == "planner"
    assert "plan" in kinds
    assert "tool_call" in kinds
    assert "tool_result" in kinds
    result = next(event for event in events if event.type == "tool_result")
    assert isinstance(result.data["duration_ms"], int)
    assert kinds[-1] == "final"
    assert planner.calls == 2  # one plan, then an empty follow-up


def test_retries_transient_errors() -> None:
    registry = WorkerRegistry()
    flaky = _Flaky()
    registry.register(flaky)
    planner = _Scripted(
        [[{"worker": "flaky", "action": "ping", "kwargs": {}, "reason": "try"}]]
    )
    answer = KlausAgent(registry=registry, planner=planner).handle_goal("ping", tool_policy=OWNER)
    assert answer == "pong"
    assert flaky.calls == 2


def test_unavailable_action_is_not_retried_forever() -> None:
    registry = WorkerRegistry()
    registry.register(_Stub())
    registry.register(utility_worker)
    planner = _Scripted(
        [
            [{"worker": "stub", "action": "later", "kwargs": {}, "reason": "nope"}],
            [
                {
                    "worker": "utility",
                    "action": "echo",
                    "kwargs": {"text": "recovered"},
                    "reason": "fallback",
                }
            ],
        ]
    )
    answer = KlausAgent(registry=registry, planner=planner).handle_goal("do it", tool_policy=OWNER)
    assert "recovered" in answer
    assert "not implemented" in answer.lower() or "stub.later failed" in answer


def test_demo_planner_end_to_end(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    registry = WorkerRegistry()
    registry.register(utility_worker)
    from klaus.core.planner import DemoPlanner

    agent = KlausAgent(registry=registry, planner=DemoPlanner())
    answer = agent.handle_goal(
        "Remember that the demo passphrase is cedar-lantern and then tell me what you remember"
    )
    assert "cedar-lantern" in answer
    assert "Completed 2/2 steps." in answer
