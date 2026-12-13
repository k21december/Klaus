"""Planner parsing and the offline demo planner."""

from klaus.core.planner import DemoPlanner, extract_expression, parse_plan


def test_parse_plan_strips_fences_and_normalizes() -> None:
    raw = """```json
[{"worker": "utility", "action": "now", "reason": "clock"}]
```"""
    plan = parse_plan(raw)
    assert plan == [
        {"worker": "utility", "action": "now", "kwargs": {}, "reason": "clock"}
    ]


def test_parse_plan_accepts_steps_object() -> None:
    plan = parse_plan('{"steps": [{"worker": "utility", "action": "help"}]}')
    assert plan[0]["action"] == "help"
    assert plan[0]["kwargs"] == {}


def test_extract_expression() -> None:
    assert extract_expression("What is 17 * 23?") == "17 * 23"
    assert extract_expression("Calculate (12 + 8) / 4") == "(12 + 8) / 4"
    assert extract_expression("What time is it?") is None
    assert extract_expression("the date is 2026-12-08") is None


def _tools() -> dict[str, dict[str, str]]:
    return {
        "utility": {
            "now": "time",
            "calculate": "math",
            "remember": "save",
            "recall": "read",
            "echo": "echo",
            "help": "help",
        },
        "projects": {"list_templates": "templates"},
    }


def test_demo_planner_math_then_done() -> None:
    planner = DemoPlanner()
    tools = _tools()
    first = planner.plan("What is 17 * 23?", tools, [], [])
    assert first[0]["action"] == "calculate"
    assert first[0]["kwargs"]["expression"] == "17 * 23"
    done = planner.plan(
        "What is 17 * 23?",
        tools,
        [{"worker": "utility", "action": "calculate", "status": "success", "result": "391"}],
        [],
    )
    assert done == []


def test_demo_planner_remember_then_recall() -> None:
    planner = DemoPlanner()
    tools = _tools()
    goal = (
        "Remember that the demo passphrase is cedar-lantern "
        "and then tell me what you remember"
    )
    first = planner.plan(goal, tools, [], [])
    assert first[0]["action"] == "remember"
    assert "cedar-lantern" in first[0]["kwargs"]["text"]
    second = planner.plan(
        goal,
        tools,
        [{"worker": "utility", "action": "remember", "status": "success", "result": "ok"}],
        [],
    )
    assert second[0]["action"] == "recall"


def test_demo_planner_skips_blocked_browser_goals() -> None:
    planner = DemoPlanner()
    owner_tools = {**_tools(), "agenda": {"build_daily_agenda": "agenda"}}
    step = planner.plan("build my daily agenda from outlook", owner_tools, [], [])
    assert step[0]["action"] == "help"
    # A non-owner cannot see agenda: the planner names it so the agent's gate refuses it.
    hidden = planner.plan("build my daily agenda from outlook", _tools(), [], [])
    assert (hidden[0]["worker"], hidden[0]["action"]) == ("agenda", "build_daily_agenda")
    assert planner.plan("check my inbox", _tools(), [], [("email", "brief")]) == []


def test_demo_planner_explains_itself_for_unknown_goals(tmp_path, monkeypatch) -> None:
    """The old scripts/eval.py goals and an off-topic goal get an answer from
    the real workers; nothing raises. (The same goals live on in evals/tasks.)"""
    from klaus.core.agent import KlausAgent

    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    goals = [
        ("What time is it?", "at"),
        ("What is 17 * 23?", "391"),
        ("Calculate (12 + 8) / 4", "= 5"),
        ("List the project templates you can generate", "website"),
        ("Remember that the demo passphrase is cedar-lantern and then tell me "
         "what you remember", "cedar-lantern"),
        ("What can you do?", "demo planner"),
    ]

    agent = KlausAgent()
    for goal, expect in goals:
        assert expect.lower() in agent.handle_goal(goal).lower()

    step = DemoPlanner().plan("write me a poem", _tools(), [], [])
    assert step[0]["action"] == "help"
    answer = agent.handle_goal("write me a poem")
    assert "demo planner" in answer
    assert "17 * 23" in answer
