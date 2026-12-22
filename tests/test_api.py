"""Web console login, scoping, and a streamed demo task."""

import pytest
from fastapi.testclient import TestClient

from klaus.web.app import create_app
from klaus.web.auth import reset_limits

OWNER = {"email": "owner@example.com", "password": "correct-horse"}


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


def test_health_is_public_and_hides_the_password(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["auth_configured"] is True
    assert body["public_signups"] is False
    assert body["planner"]["name"] == "demo"
    assert "correct-horse" not in response.text


def test_login_and_task(client: TestClient) -> None:
    assert client.get("/api/workers").status_code == 401
    denied = client.post("/api/auth/login", json={"email": OWNER["email"], "password": "wrong-password"})
    assert denied.status_code == 401
    signed = client.post("/api/auth/login", json=OWNER)
    assert signed.status_code == 200
    assert signed.json()["is_owner"] is True
    workers = client.get("/api/workers")
    assert workers.status_code == 200
    names = [row["name"] for row in workers.json()["workers"]]
    assert "utility" in names
    assert "email" in names
    email = next(row for row in workers.json()["workers"] if row["name"] == "email")
    assert email["actions"]
    task = client.post("/api/tasks", json={"goal": "What is 17 * 23?"})
    assert task.status_code == 200
    assert "391" in task.json()["result"]
    me = client.get("/api/me")
    assert me.json()["email"] == OWNER["email"]
    assert "password" not in me.text


def test_signup_is_closed(client: TestClient) -> None:
    response = client.post(
        "/api/auth/signup",
        json={"email": "guest@example.com", "password": "longpassword"},
    )
    assert response.status_code == 403


def test_rest_rejects_overlong_goal(client: TestClient) -> None:
    client.post("/api/auth/login", json=OWNER)
    response = client.post("/api/tasks", json={"goal": "x" * 2001})
    assert response.status_code == 422
    assert "2000" in response.json()["detail"]
    empty = client.post("/api/tasks", json={"goal": "   "})
    assert empty.status_code == 422


def test_hosted_account_is_scoped(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    monkeypatch.setenv("KLAUS_OWNER_EMAIL", OWNER["email"])
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", OWNER["password"])
    monkeypatch.setenv("PUBLIC_SIGNUPS", "true")
    monkeypatch.setenv("KLAUS_RATE_LIMIT_PER_MINUTE", "1")
    reset_limits()
    with TestClient(create_app()) as guest:
        created = guest.post(
            "/api/auth/signup",
            json={"email": "guest@example.com", "password": "longpassword"},
        )
        assert created.status_code == 200
        assert created.json()["is_owner"] is False
        rows = {row["name"]: row for row in guest.get("/api/workers").json()["workers"]}
        assert rows["email"]["status"] == "unavailable"
        assert rows["email"]["actions"] == {}
        assert "now" in rows["utility"]["actions"]
        assert "list_templates" in rows["projects"]["actions"]
        assert "generate" not in rows["projects"]["actions"]
        first = guest.post("/api/tasks", json={"goal": "What is 2 + 2?"})
        assert first.status_code == 200
        second = guest.post("/api/tasks", json={"goal": "What is 3 + 3?"})
        assert second.status_code == 429
        guest_task = first.json()["id"]

        guest.post("/api/auth/logout")
        owner = guest.post("/api/auth/login", json=OWNER)
        assert owner.json()["is_owner"] is True
        hidden = guest.get(f"/api/tasks/{guest_task}")
        assert hidden.status_code == 404
        email = next(row for row in guest.get("/api/workers").json()["workers"] if row["name"] == "email")
        assert email["actions"]
    reset_limits()
