"""Phase 3 loop changes, each behind its KLAUS_LOOP_* flag, with fake planners.

Test names carry the change name (structured, budget, retry, parallel,
context, routing) so scripts/check_p3.sh can select them with ``-k``.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any

import pytest

from klaus.core.agent import Budget, KlausAgent, backoff_s, is_transient
from klaus.core.events import AgentEvent
from klaus.core.planner import OpenAIPlanner, parse_structured
from klaus.core.policy import policy_for
from klaus.core.registry import WorkerRegistry
from klaus.workers.base import RetryableError, Worker
from klaus.workers.utility import UtilityWorker

OWNER = policy_for(True)
FLAGS = ("STRUCTURED", "BUDGETS", "RETRY", "PARALLEL", "CONTEXT", "ROUTING")


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch: pytest.MonkeyPatch) -> None:
    for flag in FLAGS:
        monkeypatch.setenv(f"KLAUS_LOOP_{flag}", "0")


def _on(monkeypatch: pytest.MonkeyPatch, *flags: str) -> None:
    for flag in flags:
        monkeypatch.setenv(f"KLAUS_LOOP_{flag}", "1")


def step(worker: str, action: str, depends_on: list[int] | None = None, **kwargs: Any) -> dict:
    out = {"worker": worker, "action": action, "kwargs": kwargs, "reason": "test"}
    if depends_on is not None:
        out["depends_on"] = depends_on
    return out


class FakePlanner:
    """Returns scripted plans; records history; charges fixed usage per call."""

    name = "fake"

    def __init__(self, plans: list[list[dict]], tokens: int = 0, usd: float = 0.0) -> None:
        self.plans = [list(p) for p in plans]
        self.tokens, self.usd = tokens, usd
        self.usage: list[dict[str, Any]] = []
        self.histories: list[list[dict]] = []
        self.summaries: list[str] = []

    def status(self) -> dict[str, str]:
        return {"name": self.name, "model": "", "detail": "fake"}

    def plan(self, goal, tools, history, blocked) -> list[dict]:
        self.histories.append(history)
        self.usage.append({"model": "fake", "purpose": "plan", "tokens_in": self.tokens,
                           "tokens_out": 0, "cost_usd": self.usd})
        return self.plans.pop(0) if self.plans else []


class Sleepy(Worker):
    """Two actions that each sleep; records start/end times."""

    parallel_safe = True

    def __init__(self, seconds: float = 0.2) -> None:
        self.seconds = seconds
        self.log: list[tuple[str, float, float]] = []

    @property
    def name(self) -> str:
        return "sleepy"

    def describe(self) -> dict[str, str]:
        return {"a": "sleep", "b": "sleep", "c": "sleep"}

    def run(self, action: str, **kwargs: object) -> str:
        began = time.perf_counter()
        time.sleep(self.seconds)
        self.log.append((action, began, time.perf_counter()))
        return f"{action} done"


class Failing(Worker):
    """Raises the given exceptions in order, then succeeds."""

    def __init__(self, errors: list[BaseException], output: str = "ok") -> None:
        self.errors, self.output, self.calls = list(errors), output, 0

    @property
    def name(self) -> str:
        return "failing"

    def describe(self) -> dict[str, str]:
        return {"go": "may fail", "other": "always works"}

    def run(self, action: str, **kwargs: object) -> str:
        self.calls += 1
        if action == "go" and self.errors:
            raise self.errors.pop(0)
        return f"{self.output} {kwargs.get('url', '')}".strip()


def registry(*workers: Worker) -> WorkerRegistry:
    reg = WorkerRegistry()
    for worker in workers:
        reg.register(worker)
    return reg


def run(agent: KlausAgent, goal: str = "goal", **kw: Any) -> tuple[str, list[AgentEvent]]:
    events: list[AgentEvent] = []
    answer = agent.handle_goal(goal, on_event=events.append, tool_policy=OWNER, **kw)
    return answer, events


def final(events: list[AgentEvent]) -> dict:
    return next(e.data for e in events if e.type == "final")


# --- 1. structured plan, act, observe, reflect --------------------------------


def test_structured_parse_reads_args_json_and_reflection() -> None:
    raw = json.dumps({
        "reflection": {"observed": "nothing yet", "next": "calculate"},
        "steps": [
            {"worker": "utility", "action": "calculate", "args_json": '{"expression": "2+2"}',
             "reason": "math", "depends_on": []},
            {"worker": "utility", "action": "echo", "args_json": "not json",
             "reason": "x", "depends_on": [0]},
        ],
    })
    steps, reflection = parse_structured(raw)
    assert steps[0]["kwargs"] == {"expression": "2+2"} and steps[0]["depends_on"] == []
    assert steps[1]["kwargs"] == {} and steps[1]["depends_on"] == [0]
    assert reflection == {"observed": "nothing yet", "next": "calculate"}


def _fake_openai(monkeypatch: pytest.MonkeyPatch, replies: list[str]) -> list[dict]:
    """Patch openai.OpenAI; return the list of create() kwargs."""
    import openai

    sent: list[dict] = []

    def create(**kwargs: Any) -> Any:
        sent.append(kwargs)
        usage = SimpleNamespace(prompt_tokens=100, completion_tokens=10,
                                prompt_tokens_details=None)
        message = SimpleNamespace(content=replies.pop(0))
        return SimpleNamespace(usage=usage, choices=[SimpleNamespace(message=message)])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "OpenAI", lambda **_: client)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    return sent


def test_structured_planner_uses_json_schema_and_agent_emits_reflect(monkeypatch) -> None:
    _on(monkeypatch, "STRUCTURED")
    sent = _fake_openai(monkeypatch, [
        json.dumps({"reflection": {"observed": "nothing yet", "next": "add"},
                    "steps": [{"worker": "utility", "action": "calculate",
                               "args_json": '{"expression": "2 + 2"}', "reason": "math",
                               "depends_on": []}]}),
        json.dumps({"reflection": {"observed": "2 + 2 = 4", "next": "done"}, "steps": []}),
    ])
    planner = OpenAIPlanner(model="gpt-4o-mini", temperature=0)
    answer, events = run(KlausAgent(registry=registry(UtilityWorker()), planner=planner), "2+2?")
    assert "4" in answer
    assert sent[0]["response_format"]["type"] == "json_schema"
    assert sent[0]["response_format"]["json_schema"]["strict"] is True
    reflects = [e.data for e in events if e.type == "reflect"]
    assert reflects == [{"step": "reflect", "round": 2, "observed": "2 + 2 = 4",
                         "next": "done", "source": "model"}]
    assert [u["purpose"] for u in planner.usage] == ["plan", "plan"]


def test_structured_flag_off_keeps_free_text_parsing(monkeypatch) -> None:
    sent = _fake_openai(monkeypatch, ['[{"worker": "utility", "action": "now", "kwargs": {}}]',
                                      "[]"])
    planner = OpenAIPlanner(model="gpt-4o-mini", temperature=0)
    _, events = run(KlausAgent(registry=registry(UtilityWorker()), planner=planner))
    assert "response_format" not in sent[0]
    assert not [e for e in events if e.type == "reflect"]


def test_structured_loop_reflection_for_planners_without_reflect(monkeypatch) -> None:
    _on(monkeypatch, "STRUCTURED")
    planner = FakePlanner([[step("utility", "echo", text="hi")]])
    _, events = run(KlausAgent(registry=registry(UtilityWorker()), planner=planner))
    (reflect,) = [e.data for e in events if e.type == "reflect"]
    assert reflect["source"] == "loop" and "1/1" in reflect["observed"]
    assert reflect["next"].startswith("stop")
    # The loop's own reflections stay out of the planner prompt.
    assert all(e.get("step") != "reflect" for h in planner.histories for e in h)


# --- 2. budgets -----------------------------------------------------------------


def test_budget_steps_stops_with_summary(monkeypatch) -> None:
    _on(monkeypatch, "BUDGETS")
    plan = [step("utility", "echo", text=str(i)) for i in range(4)]
    agent = KlausAgent(registry=registry(UtilityWorker()), planner=FakePlanner([plan]))
    answer, events = run(agent, budget=Budget(max_steps=2))
    data = final(events)
    assert data["budget_exceeded"] is True
    assert data["budget"]["kind"] == "steps" and data["budget"]["limit"] == 2
    assert data["budget"]["left"] == ["utility.echo", "utility.echo"]
    assert sum(e.type == "tool_call" for e in events) == 2
    assert "Stopped early: the steps budget" in answer and "Left: utility.echo" in answer


def test_budget_tokens_stops_before_next_plan(monkeypatch) -> None:
    _on(monkeypatch, "BUDGETS")
    plans = [[step("utility", "echo", text="a")], [step("utility", "echo", text="b")]]
    planner = FakePlanner(plans, tokens=600)
    answer, events = run(KlausAgent(registry=registry(UtilityWorker()), planner=planner),
                         budget=Budget(max_tokens=1000))
    data = final(events)
    assert data["budget_exceeded"] and data["budget"]["kind"] == "tokens"
    assert data["budget"]["used"] == 1200 and len(planner.usage) == 2
    assert "Done: utility.echo, utility.echo" in answer


def test_budget_usd_stops_after_first_plan(monkeypatch) -> None:
    _on(monkeypatch, "BUDGETS")
    plans = [[step("utility", "echo", text="a")], [step("utility", "echo", text="b")]]
    planner = FakePlanner(plans, usd=0.02)
    _, events = run(KlausAgent(registry=registry(UtilityWorker()), planner=planner),
                    budget=Budget(max_usd=0.01))
    data = final(events)
    assert data["budget_exceeded"] and data["budget"]["kind"] == "usd"
    assert len(planner.usage) == 1 and sum(e.type == "tool_call" for e in events) == 1


def test_budget_env_defaults_and_flag_off(monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_BUDGET_MAX_STEPS", "3")
    monkeypatch.setenv("KLAUS_BUDGET_MAX_TOKENS", "0")
    assert Budget.from_env() == Budget(max_steps=3, max_tokens=None, max_usd=0.25)
    # Flag off: the budget argument is ignored and the final event says no stop.
    planner = FakePlanner([[step("utility", "echo", text="a")]], tokens=10_000)
    _, events = run(KlausAgent(registry=registry(UtilityWorker()), planner=planner),
                    budget=Budget(max_tokens=1))
    assert final(events)["budget_exceeded"] is False


# --- 3. retry ---------------------------------------------------------------------


def test_retry_backoff_with_jitter_on_transient_errors(monkeypatch) -> None:
    _on(monkeypatch, "RETRY")
    monkeypatch.setenv("KLAUS_RETRY_MAX_ATTEMPTS", "4")
    monkeypatch.setenv("KLAUS_RETRY_BASE_S", "1")
    sleeps: list[float] = []
    worker = Failing([TimeoutError("t"), ConnectionError("c"), RetryableError("503")])
    agent = KlausAgent(registry=registry(worker), planner=FakePlanner([[step("failing", "go")]]),
                       sleep=sleeps.append, rng=lambda: 0.5)
    answer, _ = run(agent)
    assert answer.startswith("ok") and worker.calls == 4
    assert sleeps == [0.5, 1.0, 2.0]  # 0.5 * base * 2**(n-1)


def test_retry_gives_up_and_feeds_reflection_to_planner(monkeypatch) -> None:
    _on(monkeypatch, "RETRY")
    monkeypatch.setenv("KLAUS_RETRY_MAX_ATTEMPTS", "2")
    sleeps: list[float] = []
    worker = Failing([TimeoutError("slow"), TimeoutError("slow")])
    planner = FakePlanner([[step("failing", "go", url="a")], [step("failing", "go", url="b")]])
    agent = KlausAgent(registry=registry(worker), planner=planner, sleep=sleeps.append)
    answer, _ = run(agent)
    assert len(sleeps) == 1 and worker.calls == 3
    reflection = planner.histories[1][-1]
    assert reflection["step"] == "reflect" and "Failed after 2 attempts" in reflection["observed"]
    # Only the exact failed call is blocked, so the second URL was tried.
    assert "ok b" in answer


def test_retry_never_for_validation_or_policy(monkeypatch) -> None:
    _on(monkeypatch, "RETRY")
    sleeps: list[float] = []
    worker = Failing([ValueError("bad"), RuntimeError("hard")])
    planner = FakePlanner([[step("failing", "go")], [step("failing", "go", x=1)]])
    agent = KlausAgent(registry=registry(worker), planner=planner, sleep=sleeps.append)
    run(agent)
    assert worker.calls == 2 and sleeps == []
    # A policy denial never reaches run() at all.
    denied = Failing([])
    agent = KlausAgent(registry=registry(denied), planner=FakePlanner([[step("failing", "go")]]),
                       sleep=sleeps.append)
    agent.handle_goal("x", tool_policy=lambda w, a: False)
    assert denied.calls == 0 and sleeps == []


def test_retry_helpers() -> None:
    assert is_transient(TimeoutError()) and is_transient(ConnectionError())
    assert is_transient(RetryableError("x")) and not is_transient(RuntimeError("x"))
    assert not is_transient(ValueError("x"))
    assert backoff_s(1, 0.0) == 0.0 and backoff_s(10, 1.0) == 4.0  # capped


# --- 4. parallel ------------------------------------------------------------------


def test_parallel_independent_steps_overlap(monkeypatch) -> None:
    _on(monkeypatch, "PARALLEL")
    worker = Sleepy(0.2)
    plan = [step("sleepy", "a", depends_on=[]), step("sleepy", "b", depends_on=[])]
    agent = KlausAgent(registry=registry(worker), planner=FakePlanner([plan]))
    began = time.perf_counter()
    answer, events = run(agent)
    elapsed = time.perf_counter() - began
    assert elapsed < 0.35, elapsed  # about 0.2 s, not 0.4 s
    assert [e.data["action"] for e in events if e.type == "tool_result"] == ["a", "b"]
    assert answer.index("a done") < answer.index("b done")


def test_parallel_dependent_step_waits(monkeypatch) -> None:
    _on(monkeypatch, "PARALLEL")
    worker = Sleepy(0.1)
    plan = [step("sleepy", "a", depends_on=[]), step("sleepy", "b", depends_on=[]),
            step("sleepy", "c", depends_on=[0])]
    run(KlausAgent(registry=registry(worker), planner=FakePlanner([plan])))
    times = {action: (start, end) for action, start, end in worker.log}
    assert times["c"][0] >= times["a"][1]


def test_parallel_off_or_unknown_deps_stay_sequential(monkeypatch) -> None:
    worker = Sleepy(0.1)
    plan = [step("sleepy", "a", depends_on=[]), step("sleepy", "b", depends_on=[])]
    began = time.perf_counter()
    run(KlausAgent(registry=registry(worker), planner=FakePlanner([plan])))
    assert time.perf_counter() - began >= 0.2
    _on(monkeypatch, "PARALLEL")
    worker = Sleepy(0.1)
    began = time.perf_counter()
    run(KlausAgent(registry=registry(worker),
                   planner=FakePlanner([[step("sleepy", "a"), step("sleepy", "b")]])))
    assert time.perf_counter() - began >= 0.2


def test_parallel_policy_checked_per_step(monkeypatch) -> None:
    _on(monkeypatch, "PARALLEL")
    worker = Sleepy(0.01)
    plan = [step("sleepy", "a", depends_on=[]), step("sleepy", "b", depends_on=[]),
            step("sleepy", "c", depends_on=[])]
    agent = KlausAgent(registry=registry(worker), planner=FakePlanner([plan]))
    events: list[AgentEvent] = []
    agent.handle_goal("x", on_event=events.append, tool_policy=lambda w, a: a != "b")
    assert [a for a, *_ in worker.log] == ["a"]
    results = [(e.data["action"], e.data["status"]) for e in events if e.type == "tool_result"]
    assert results == [("a", "success"), ("b", "error")]


def test_parallel_unsafe_worker_runs_on_calling_thread(monkeypatch) -> None:
    import threading

    _on(monkeypatch, "PARALLEL")
    seen: list[str] = []

    class Browser(Sleepy):
        parallel_safe = False

        def run(self, action: str, **kwargs: object) -> str:
            seen.append(threading.current_thread().name)
            return action

    plan = [step("sleepy", "a", depends_on=[]), step("sleepy", "b", depends_on=[])]
    run(KlausAgent(registry=registry(Browser()), planner=FakePlanner([plan])))
    assert seen == [threading.current_thread().name] * 2


# --- 5. context -------------------------------------------------------------------


class Big(Worker):
    @property
    def name(self) -> str:
        return "big"

    def describe(self) -> dict[str, str]:
        return {"dump": "long output"}

    def run(self, action: str, **kwargs: object) -> str:
        return "HEAD " + "filler " * 2000 + " MIDDLE-FACT " + "filler " * 2000 + " TAIL"


class Summarizing(FakePlanner):
    def summarize(self, goal: str, text: str, rolling: bool = False) -> str:
        self.summaries.append("rolling" if rolling else "output")
        return "summary: MIDDLE-FACT" if "MIDDLE-FACT" in text else "older steps"


def test_context_clips_head_tail_and_summarizes_once(monkeypatch) -> None:
    _on(monkeypatch, "CONTEXT")
    monkeypatch.setenv("KLAUS_CONTEXT_CLIP_TOKENS", "200")
    planner = Summarizing([[step("big", "dump")], [step("big", "dump")]])
    answer, _ = run(KlausAgent(registry=registry(Big()), planner=planner))
    seen = planner.histories[1][0]["result"]
    assert seen.startswith("HEAD") and seen.endswith("TAIL") and len(seen) < 1200
    assert "summary of the full output: summary: MIDDLE-FACT" in seen
    # Two outputs, two summaries; the first is cached across the third call.
    assert planner.summaries == ["output", "output"]
    assert "MIDDLE-FACT" in answer  # the user's answer keeps the full output


def test_context_without_summarizer_still_keeps_tail(monkeypatch) -> None:
    _on(monkeypatch, "CONTEXT")
    monkeypatch.setenv("KLAUS_CONTEXT_CLIP_TOKENS", "200")
    planner = FakePlanner([[step("big", "dump")]])
    run(KlausAgent(registry=registry(Big()), planner=planner))
    seen = planner.histories[1][0]["result"]
    assert seen.endswith("TAIL") and "characters omitted]" in seen
    # Flag off: the old head-only clip at 2000 characters.
    monkeypatch.setenv("KLAUS_LOOP_CONTEXT", "0")
    planner = FakePlanner([[step("big", "dump")]])
    run(KlausAgent(registry=registry(Big()), planner=planner))
    assert not planner.histories[1][0]["result"].endswith("TAIL")


def test_context_rolling_summary_keeps_prompt_under_cap(monkeypatch) -> None:
    _on(monkeypatch, "CONTEXT")
    monkeypatch.setenv("KLAUS_CONTEXT_HISTORY_TOKENS", "300")
    plans = [[step("utility", "echo", text=f"note {i} " + "x" * 300)] for i in range(7)]
    planner = Summarizing(plans)
    run(KlausAgent(registry=registry(UtilityWorker()), planner=planner))
    last = planner.histories[-1]
    assert last[0]["step"] == "summary" and last[0]["note"] == "older steps"
    assert len(last) == 5  # summary + 4 recent entries
    assert planner.summaries.count("rolling") >= 1


# --- 6. routing -------------------------------------------------------------------


def test_routing_sends_confirm_rounds_and_summaries_to_small_model(monkeypatch) -> None:
    _on(monkeypatch, "ROUTING", "CONTEXT")
    monkeypatch.setenv("KLAUS_SMALL_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("KLAUS_CONTEXT_CLIP_TOKENS", "200")
    _fake_openai(monkeypatch, [
        '[{"worker": "big", "action": "dump", "kwargs": {}}]',
        "short summary",
        "[]",
    ])
    planner = OpenAIPlanner(model="gpt-4o", temperature=0)
    run(KlausAgent(registry=registry(Big()), planner=planner))
    assert [(u["model"], u["purpose"]) for u in planner.usage] == [
        ("gpt-4o", "plan"), ("gpt-4o-mini", "summarize"), ("gpt-4o-mini", "confirm"),
    ]


def test_routing_off_uses_planning_model_everywhere(monkeypatch) -> None:
    _on(monkeypatch, "CONTEXT")
    monkeypatch.setenv("KLAUS_CONTEXT_CLIP_TOKENS", "200")
    _fake_openai(monkeypatch, ['[{"worker": "big", "action": "dump", "kwargs": {}}]',
                               "short summary", "[]"])
    planner = OpenAIPlanner(model="gpt-4o", temperature=0)
    run(KlausAgent(registry=registry(Big()), planner=planner))
    assert {u["model"] for u in planner.usage} == {"gpt-4o"}
