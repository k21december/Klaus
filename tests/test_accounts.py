"""Account scoping and the hosted-tool allowlist."""

from klaus.core.context import current_user_id
from klaus.core.history import TaskHistory
from klaus.core.policy import tool_allowed
from klaus.workers.utility import worker as utility_worker


def test_tasks_are_scoped_to_the_user(tmp_path) -> None:
    history = TaskHistory(tmp_path / "klaus.db")
    owned = history.create("owner goal", user_id="owner")
    other = history.create("guest goal", user_id="guest")
    assert history.get(owned, user_id="guest") is None
    assert history.get(owned, user_id="owner")["goal"] == "owner goal"
    assert [row["id"] for row in history.list_recent(user_id="guest")] == [other]


def test_hosted_allowlist() -> None:
    assert tool_allowed("email", "brief", is_owner=True)
    assert tool_allowed("utility", "now", is_owner=False)
    assert tool_allowed("projects", "list_templates", is_owner=False)
    assert not tool_allowed("email", "brief", is_owner=False)
    assert not tool_allowed("web", "open", is_owner=False)
    assert not tool_allowed("projects", "generate", is_owner=False)


def test_notes_follow_the_user(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    first = current_user_id.set("user-a")
    utility_worker.run("remember", text="alpha-secret")
    current_user_id.reset(first)
    second = current_user_id.set("user-b")
    recalled = utility_worker.run("recall")
    current_user_id.reset(second)
    assert "alpha-secret" not in recalled
