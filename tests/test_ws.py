"""WebSocket contract: one terminal event per goal, and the socket survives bad input."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from klaus.core.history import TaskHistory
from klaus.web.app import create_app
from klaus.web.auth import reset_limits

OWNER = {"email": "owner@example.com", "password": "correct-horse"}
TERMINAL = {"final", "error"}


@pytest.fixture
def client(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", OWNER["email"])
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", OWNER["password"])
    monkeypatch.setenv("PUBLIC_SIGNUPS", "false")
    reset_limits()
    with TestClient(create_app()) as test_client:
        yield test_client
    reset_limits()


def _run(socket: Any, goal: Any) -> list[dict[str, Any]]:
    """Send a goal and collect messages up to and including the terminal one."""
    socket.send_json({"type": "run", "goal": goal})
    messages = []
    while True:
        message = socket.receive_json()
        messages.append(message)
        if message["type"] in TERMINAL:
            return messages


def _signed_in(client: TestClient) -> None:
    assert client.post("/api/auth/login", json=OWNER).status_code == 200


def test_unauthenticated_socket_gets_error(client: TestClient) -> None:
    with client.websocket_connect("/api/ws") as socket:
        message = socket.receive_json()
        assert message == {"type": "error", "message": "Sign in required."}


def test_owner_gets_tool_call_then_final(client: TestClient) -> None:
    _signed_in(client)
    with client.websocket_connect("/api/ws") as socket:
        assert socket.receive_json()["type"] == "ready"
        messages = _run(socket, "What is 17 * 23?")
    types = [message["type"] for message in messages]
    assert types[0] == "task"
    assert types.index("tool_call") < types.index("tool_result") < types.index("final")
    assert sum(kind in TERMINAL for kind in types) == 1
    call = messages[types.index("tool_call")]
    assert (call["worker"], call["action"]) == ("utility", "calculate")
    assert call["args"] == {"expression": "17 * 23"}
    result = messages[types.index("tool_result")]
    assert result["status"] == "success"
    assert isinstance(result["duration_ms"], int)
    final = messages[-1]
    assert "391" in final["result"]
    assert final["task_id"] == messages[0]["task_id"]


def test_malformed_json_keeps_socket_open(client: TestClient) -> None:
    _signed_in(client)
    with client.websocket_connect("/api/ws") as socket:
        socket.receive_json()
        socket.send_text("{not json")
        assert socket.receive_json()["type"] == "error"
        socket.send_json({"type": "run"})
        assert "empty" in socket.receive_json()["message"]
        socket.send_json(["run"])
        assert socket.receive_json()["type"] == "error"
        assert "391" in _run(socket, "What is 17 * 23?")[-1]["result"]


def test_overlong_goal_is_rejected(client: TestClient) -> None:
    _signed_in(client)
    with client.websocket_connect("/api/ws") as socket:
        socket.receive_json()
        messages = _run(socket, "x" * 2001)
    assert messages == [
        {"type": "error", "message": "Goal is 2001 characters. The limit is 2000."}
    ]


def test_raising_worker_ends_with_error_and_closes_row(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from klaus.workers.utility import UtilityWorker

    def boom(self: Any, action: str, **kwargs: Any) -> str:
        raise OSError("disk on fire")

    monkeypatch.setattr(UtilityWorker, "run", boom)
    _signed_in(client)
    with client.websocket_connect("/api/ws") as socket:
        socket.receive_json()
        messages = _run(socket, "What is 17 * 23?")
        # The socket still works after a failed goal.
        socket.send_text("nope")
        assert socket.receive_json()["type"] == "error"
    terminal = messages[-1]
    assert terminal["type"] == "error"
    assert "disk on fire" in terminal["message"]
    assert sum(message["type"] in TERMINAL for message in messages) == 1
    row = client.get(f"/api/tasks/{terminal['task_id']}").json()
    assert row["status"] == "error"


def test_raising_planner_ends_with_one_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from klaus.core.planner import DemoPlanner

    def broken(self: Any, *args: Any) -> list[dict[str, Any]]:
        raise RuntimeError("planner down")

    monkeypatch.setattr(DemoPlanner, "plan", broken)
    _signed_in(client)
    with client.websocket_connect("/api/ws") as socket:
        socket.receive_json()
        messages = _run(socket, "What is 17 * 23?")
    assert [m["type"] for m in messages if m["type"] in TERMINAL] == ["error"]
    assert "planner down" in messages[-1]["message"]
    assert client.get(f"/api/tasks/{messages[-1]['task_id']}").json()["status"] == "error"


def test_cancel_closes_row(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A disconnect sets the cancel flag; the row must end 'cancelled', not 'running'."""
    import threading

    from klaus.core.agent import KlausAgent
    from klaus.web.runner import execute_goal

    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    history = TaskHistory()
    cancel = threading.Event()
    cancel.set()
    record = execute_goal(KlausAgent(), history, "What is 17 * 23?", cancel=cancel)
    assert record["status"] == "cancelled"
    assert history.get(record["id"])["status"] == "cancelled"


def test_startup_closes_rows_left_running(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    history = TaskHistory()
    task_id = history.create("left behind")
    assert history.cancel_unfinished() == 1
    assert history.get(task_id)["status"] == "cancelled"
