"""SQLite task history."""

from klaus.core.history import TaskHistory


def test_roundtrip(tmp_path) -> None:
    history = TaskHistory(tmp_path / "tasks.db")
    task_id = history.create("What time is it?")
    history.append_event(task_id, {"type": "plan", "steps": []})
    history.finish(task_id, "success", "Monday", None, 12)
    listed = history.list_recent()
    assert listed[0]["id"] == task_id
    assert listed[0]["latency_ms"] == 12
    detail = history.get(task_id)
    assert detail is not None
    assert detail["events"][0]["type"] == "plan"
    assert history.get("missing") is None
