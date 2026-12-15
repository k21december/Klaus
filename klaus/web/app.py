"""FastAPI application for the Klaus web console.

STATUS: functional

The console uses a session cookie. ``GET /api/health`` is public.
``PUBLIC_SIGNUPS`` defaults to false, so only the owner created from
``KLAUS_OWNER_EMAIL`` / ``KLAUS_OWNER_PASSWORD`` can sign in.

When ``web/dist`` exists it is served as the single-page console.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from klaus import __version__
from klaus.core import tracing
from klaus.core.agent import KlausAgent
from klaus.core.config import config
from klaus.core.approvals import Approvals
from klaus.core.history import TaskHistory
from klaus.core.policy import Workspace, load_workspace, policy_for, tool_allowed
from klaus.core.schema import SchemaError, check_schema
from klaus.core.coerce import coerce_bool
from klaus.web.auth import (
    MIN_SIGNUP_PASSWORD,
    SESSION_COOKIE,
    hash_password,
    rate_limited,
    record_failure,
    signup_limited,
    signups_open,
    too_many_failures,
    verify_password,
)
from klaus.web.runner import execute_goal
from klaus.workers.remote import RemoteWorker, bearer, token_ok

log = logging.getLogger(__name__)

_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
_EMAIL = re.compile(r"^[^@\s]+@([^@\s]+\.[^@\s]+|localhost)$")
_NO_UI = {
    "detail": (
        "The web console has not been built. From the repo root run "
        "`cd web && npm install && npm run build`, or start Klaus with "
        "`docker compose up --build`."
    )
}


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=200)


class WorkerRegistration(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    version: str = Field(default="1", max_length=40)
    url: str = Field(pattern=r"^https?://[^\s]+$", max_length=500)
    actions: dict[str, str] = Field(min_length=1, max_length=100)
    schemas: dict[str, dict[str, Any]] = Field(default_factory=dict)


class WorkerHeartbeat(BaseModel):
    health: dict[str, str] = Field(default_factory=dict)


def _require_worker_token(request: Request) -> str:
    """Remote-worker endpoints need ``KLAUS_WORKER_TOKEN``; unset means disabled."""
    expected = config.get("KLAUS_WORKER_TOKEN") or ""
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="Remote workers are disabled: set KLAUS_WORKER_TOKEN on the Klaus app.",
        )
    if not token_ok(bearer(request.headers.get("authorization")), expected):
        raise HTTPException(status_code=401, detail="Bad worker token.")
    return expected


class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=MIN_SIGNUP_PASSWORD, max_length=200)


def _too_many(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=429, detail=detail, headers={"Retry-After": str(retry_after)}
    )


MAX_GOAL_CHARS = 2000


class ApprovalIn(BaseModel):
    approve: bool


class GoalIn(BaseModel):
    goal: str


def _goal_problem(goal: str) -> str | None:
    """Return a user-facing reason the goal is unusable, or ``None``."""
    if not goal:
        return "Goal is empty. Type what you want Klaus to do."
    if len(goal) > MAX_GOAL_CHARS:
        return f"Goal is {len(goal)} characters. The limit is {MAX_GOAL_CHARS}."
    return None


def _client_ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host or "unknown"


def _history(request: Request) -> TaskHistory:
    history = request.app.state.history
    if history is None:
        raise HTTPException(status_code=503, detail="Klaus is still starting.")
    return history


def _agent(request: Request) -> KlausAgent:
    agent = request.app.state.agent
    if agent is None:
        raise HTTPException(status_code=503, detail="Klaus is still starting.")
    return agent


def _user_from_request(request: Request) -> dict[str, Any]:
    history = _history(request)
    user = history.user_for_token(request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    return user


def _require_owner(request: Request) -> dict[str, Any]:
    user = _user_from_request(request)
    if not user["is_owner"]:
        raise HTTPException(status_code=403, detail="Owner only.")
    return user


def _policy_for(user: dict[str, Any], history: TaskHistory | None = None) -> Callable[..., bool]:
    # The console is one workspace, "web"; its config is in SQLite or the file default.
    return policy_for(bool(user["is_owner"]), load_workspace("web", history))


def _present_workers(rows: list[dict[str, Any]], user: dict[str, Any]) -> list[dict[str, Any]]:
    """Show only actions this account may run; lock workers with none.

    The registry itself is unchanged. This is display only: the agent's
    execution-time policy is what actually blocks a host tool.
    """
    owner = bool(user["is_owner"])
    presented: list[dict[str, Any]] = []
    for row in rows:
        actions = row.get("actions") or {}
        if not isinstance(actions, dict):
            actions = {}
        allowed = {
            name: desc
            for name, desc in actions.items()
            if tool_allowed(str(row["name"]), name, is_owner=owner)
        }
        if not owner and not allowed:
            presented.append(
                {
                    **row,
                    "status": "unavailable",
                    "detail": (
                        "Disabled for hosted accounts. Browser, inbox, and other "
                        "host tools stay with the owner of this deployment."
                    ),
                    "actions": {},
                }
            )
        else:
            presented.append({**row, "actions": allowed})
    return presented


def _set_session(response: Response, token: str) -> None:
    secure = coerce_bool(config.get("KLAUS_COOKIE_SECURE"))
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=14 * 24 * 3600,
        path="/",
    )


def _public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {"email": user["email"], "is_owner": bool(user["is_owner"])}


def _check_credentials(history: TaskHistory, body: Credentials, ip: str) -> dict[str, Any]:
    if wait := too_many_failures(ip):
        raise _too_many("Too many sign-in attempts. Try again later.", wait)
    email = body.email.strip().lower()
    if not _EMAIL.match(email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    user = history.user_by_email(email)
    if user is None or not verify_password(body.password, str(user["password_hash"])):
        record_failure(ip)
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    public = dict(user)
    public.pop("password_hash", None)
    return public


def _bootstrap(history: TaskHistory) -> None:
    email = (config.get("KLAUS_OWNER_EMAIL") or "").strip()
    password = config.get("KLAUS_OWNER_PASSWORD") or ""
    if not email or not password:
        log.warning(
            "KLAUS_OWNER_EMAIL and KLAUS_OWNER_PASSWORD are not both set. "
            "The console has no account until they are."
        )
        return
    if len(password) < MIN_SIGNUP_PASSWORD:
        log.warning("KLAUS_OWNER_PASSWORD should be at least %d characters.", MIN_SIGNUP_PASSWORD)
    if password == "change-me-now":
        log.warning(
            "KLAUS_OWNER_PASSWORD is still the sample value. Change it before sharing the URL."
        )
    history.ensure_owner(email, hash_password(password))
    log.info("Owner account ready for %s. public_signups=%s", email, signups_open())


def create_app(
    agent: KlausAgent | None = None,
    history: TaskHistory | None = None,
) -> FastAPI:
    """Build the ASGI app. Tests may pass their own agent."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.history is None:
            app.state.history = TaskHistory()
        _bootstrap(app.state.history)
        # One broker per process: runs wait on it, POST /api/approvals decides.
        app.state.approvals = Approvals(app.state.history)
        stale = app.state.history.cancel_unfinished()
        if stale:
            log.warning("Marked %d task(s) left running by an earlier process as cancelled.", stale)
        if app.state.agent is None:
            log.info("Registering workers.")
            app.state.agent = KlausAgent()
        # Playwright's sync API refuses to start on the asyncio loop.
        await asyncio.to_thread(app.state.agent.registry.snapshot)
        log.info("Klaus %s ready. planner=%s", __version__, app.state.agent.planner_name)
        yield

    app = FastAPI(title="Klaus", version=__version__, lifespan=lifespan)
    app.state.agent = agent
    app.state.history = history

    origins = [
        item.strip()
        for item in (config.get("KLAUS_CORS_ORIGINS") or "").split(",")
        if item.strip()
    ]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        current = app.state.agent
        history_ok = app.state.history
        configured = bool(history_ok and history_ok.has_users())
        planner = None
        status = "ok"
        detail = "ready"
        if current is None:
            status = "starting"
            detail = "Workers are not registered yet."
        else:
            try:
                planner = current.planner_status()
            except Exception as exc:
                status = "degraded"
                detail = str(exc)
        if not configured:
            detail = "Set KLAUS_OWNER_EMAIL and KLAUS_OWNER_PASSWORD, then restart."
        return {
            "status": status,
            "version": __version__,
            "planner": planner,
            "auth_configured": configured,
            "public_signups": signups_open(),
            "detail": detail,
        }

    @app.post("/api/auth/login")
    def login(body: Credentials, request: Request, response: Response) -> dict[str, Any]:
        history = _history(request)
        if not history.has_users():
            raise HTTPException(
                status_code=503,
                detail="No account yet. Set KLAUS_OWNER_EMAIL and KLAUS_OWNER_PASSWORD, then restart.",
            )
        user = _check_credentials(history, body, _client_ip(request))
        _set_session(response, history.create_session(user["id"]))
        return {"ok": True, **_public_user(user)}

    @app.post("/api/auth/signup")
    def signup(body: SignupIn, request: Request, response: Response) -> dict[str, Any]:
        if not signups_open():
            raise HTTPException(status_code=403, detail="Signups are closed on this deployment.")
        history = _history(request)
        email = body.email.strip().lower()
        if not _EMAIL.match(email):
            raise HTTPException(status_code=422, detail="Enter a valid email address.")
        ip = _client_ip(request)
        if wait := too_many_failures(ip):
            raise _too_many("Too many attempts. Try again later.", wait)
        if wait := signup_limited(ip):
            raise _too_many("Too many new accounts from this address. Try again later.", wait)
        taken = "An account with that email already exists."
        # The owner email is reserved even before the owner account exists,
        # so a public signup can never sit where the owner should be.
        if email == (config.get("KLAUS_OWNER_EMAIL") or "").strip().lower():
            raise HTTPException(status_code=409, detail=taken)
        try:
            # New accounts are never owners. The password is not compared to
            # an existing account, so 409 says nothing about it.
            user_id = history.create_user(email, hash_password(body.password), is_owner=False)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=taken) from exc
        _set_session(response, history.create_session(user_id))
        return {"ok": True, "email": email, "is_owner": False}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        _history(request).delete_session(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    @app.get("/api/auth/me")
    def me(request: Request) -> dict[str, Any]:
        return _public_user(_user_from_request(request))

    @app.get("/api/workers")
    def workers(request: Request) -> dict[str, Any]:
        user = _user_from_request(request)
        agent_obj = _agent(request)
        return {
            "planner": agent_obj.planner_status(),
            "integrations": config.runtime_info(),
            "workers": _present_workers(agent_obj.registry.snapshot(), user),
        }

    @app.post("/api/workers/register")
    def register_worker(body: WorkerRegistration, request: Request) -> dict[str, Any]:
        token = _require_worker_token(request)
        unknown = set(body.schemas) - set(body.actions)
        if unknown:
            raise HTTPException(status_code=400, detail=f"Schemas for unknown actions: {sorted(unknown)}")
        try:
            for schema in body.schemas.values():
                check_schema(schema)
        except SchemaError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid schema: {exc.message}") from None
        registry = _agent(request).registry
        worker = RemoteWorker(body.name, body.url, token, body.actions, body.schemas, body.version)
        try:
            registry.register_remote(worker)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        timeout = registry.heartbeat_timeout
        # Interval = timeout / 3: a worker can miss two beats before it is dropped.
        return {"registered": body.name, "heartbeat_interval": timeout / 3, "timeout": timeout}

    @app.post("/api/workers/{name}/heartbeat")
    def worker_heartbeat(name: str, body: WorkerHeartbeat, request: Request) -> dict[str, Any]:
        _require_worker_token(request)
        registry = _agent(request).registry
        if not registry.heartbeat(name):
            raise HTTPException(status_code=404, detail="Unknown worker; register again.")
        if body.health:
            worker = registry.get(name)
            if isinstance(worker, RemoteWorker):
                worker.last_health = {
                    "status": body.health.get("status", "ok")[:20],
                    "detail": body.health.get("detail", "")[:300],
                }
        return {"ok": True}

    @app.delete("/api/workers/{name}")
    def deregister_worker(name: str, request: Request) -> dict[str, Any]:
        _require_worker_token(request)
        if not _agent(request).registry.deregister(name):
            raise HTTPException(status_code=404, detail="No remote worker with that name.")
        return {"ok": True}

    @app.get("/api/tasks")
    def tasks(request: Request, limit: int = 40) -> dict[str, Any]:
        user = _user_from_request(request)
        return {"tasks": _history(request).list_recent(limit, user_id=user["id"])}

    @app.get("/api/tasks/{task_id}")
    def task_detail(task_id: str, request: Request) -> dict[str, Any]:
        user = _user_from_request(request)
        record = _history(request).get(task_id, user_id=user["id"])
        if record is None:
            raise HTTPException(status_code=404, detail="No task with that id.")
        return record

    @app.get("/api/costs")
    def costs(request: Request, by: str = "task", limit: int = 100) -> dict[str, Any]:
        """Tokens and $ per task, user or day. Owner only: it shows every account."""
        user = _user_from_request(request)
        if not user["is_owner"]:
            raise HTTPException(status_code=403, detail="Cost accounting is owner only.")
        try:
            return _history(request).costs(by, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/approvals")
    def list_approvals(request: Request, status: str = "pending") -> dict[str, Any]:
        """Approval requests (pending by default). Owner only."""
        _require_owner(request)
        return {"approvals": _history(request).list_approvals(status or None)}

    @app.post("/api/approvals/{approval_id}")
    def decide_approval(approval_id: str, body: ApprovalIn, request: Request) -> dict[str, Any]:
        """Approve or deny a paused run. Owner only; the first decision wins."""
        user = _require_owner(request)
        approvals: Approvals = request.app.state.approvals
        if not approvals.decide(approval_id, body.approve, f"web:{user['email']}"):
            raise HTTPException(status_code=409, detail="Not pending (unknown, decided or timed out).")
        return _history(request).approval(approval_id) or {}

    @app.get("/api/workspaces/{name}")
    def get_workspace(name: str, request: Request) -> dict[str, Any]:
        """Tool policy of one workspace ("web" or a Discord guild id). Owner only."""
        _require_owner(request)
        return load_workspace(name, _history(request)).to_config()

    @app.put("/api/workspaces/{name}")
    def put_workspace(name: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        """Store a workspace's policy in SQLite. Unknown scopes are rejected."""
        user = _require_owner(request)
        try:
            cfg = Workspace.from_config(name, body).to_config()
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        _history(request).set_workspace_config(name, cfg, user["email"])
        return cfg

    @app.get("/api/runs")
    def runs(request: Request, limit: int = 40) -> dict[str, Any]:
        """Recent runs for the run viewer: every account's for the owner, else your own."""
        user = _user_from_request(request)
        scope = None if user["is_owner"] else user["id"]
        return {"runs": _history(request).list_recent(limit, user_id=scope)}

    @app.get("/api/runs/{run_id}/trace")
    def run_trace(run_id: str, request: Request) -> dict[str, Any]:
        """The run's spans from its JSONL trace, in start order."""
        user = _user_from_request(request)
        scope = None if user["is_owner"] else user["id"]
        record = _history(request).get(run_id, user_id=scope)
        if record is None:
            raise HTTPException(status_code=404, detail="No run with that id.")
        trace_id = record.get("trace_id") or ""
        path = tracing.trace_dir() / f"{trace_id}.jsonl"
        # trace_id comes from our own DB row, but keep the path inside the trace dir.
        if not trace_id.isalnum() or not path.is_file():
            raise HTTPException(status_code=404, detail="No trace stored for this run.")
        spans = sorted(tracing.read_trace(path), key=lambda span: span["start_ns"])
        return {"run": {k: v for k, v in record.items() if k != "events"},
                "trace_id": trace_id, "replay": tracing.replay(spans), "spans": spans}

    @app.post("/api/tasks")
    async def create_task(body: GoalIn, request: Request) -> dict[str, Any]:
        user = _user_from_request(request)
        goal = body.goal.strip()
        problem = _goal_problem(goal)
        if problem:
            raise HTTPException(status_code=422, detail=problem)
        if wait := rate_limited(user["id"], bool(user["is_owner"])):
            raise _too_many("Rate limit reached. Wait a minute and try again.", wait)
        return await asyncio.to_thread(
            execute_goal,
            _agent(request),
            _history(request),
            goal,
            None,
            user["id"],
            _policy_for(user, _history(request)),
            None,
            request.app.state.approvals,
        )

    @app.websocket("/api/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        history: TaskHistory = websocket.app.state.history
        user = history.user_for_token(websocket.cookies.get(SESSION_COOKIE)) if history else None
        if user is None:
            await _ws_error(websocket, "Sign in required.")
            return
        agent_obj: KlausAgent = websocket.app.state.agent
        planner = agent_obj.planner_status() if agent_obj is not None else {}
        await websocket.send_json({"type": "ready", "planner": planner})
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    message = json.loads(raw)
                except ValueError:
                    message = None
                if not isinstance(message, dict) or message.get("type") != "run":
                    await _send(websocket, _error('Send JSON like {"type": "run", "goal": "..."}.'))
                    continue
                goal = message.get("goal")
                goal = goal.strip() if isinstance(goal, str) else ""
                problem = _goal_problem(goal)
                if problem:
                    await _send(websocket, _error(problem))
                    continue
                if wait := rate_limited(user["id"], bool(user["is_owner"])):
                    await _send(
                        websocket,
                        _error(f"Rate limit reached. Try again in {wait} seconds."),
                    )
                    continue
                if not await _stream_goal(websocket, agent_obj, history, goal, user):
                    return
        except WebSocketDisconnect:
            return

    if (_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/", include_in_schema=False, response_model=None)
    def root() -> FileResponse | JSONResponse:
        return _ui_file("index.html")

    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def spa(full_path: str) -> FileResponse | JSONResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found.")
        return _ui_file(full_path)

    return app


def _error(message: str, task_id: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": "error", "message": message}
    if task_id:
        payload["task_id"] = task_id
    return payload


async def _send(websocket: WebSocket, payload: dict[str, Any]) -> bool:
    """Send one message. Returns False when the client is gone."""
    try:
        await websocket.send_json(payload)
    except Exception:  # Starlette and uvicorn raise different types on a closed socket.
        return False
    return True


async def _ws_error(websocket: WebSocket, message: str) -> None:
    await _send(websocket, _error(message))
    await websocket.close()


async def _stream_goal(
    websocket: WebSocket,
    agent: KlausAgent,
    history: TaskHistory,
    goal: str,
    user: dict[str, Any],
) -> bool:
    """Run one goal, forward its events, and finish with one terminal event.

    Returns False when the client disconnected. The run is then cancelled
    at its next event and still awaited, so its task row is closed.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    cancel = threading.Event()

    def on_event(payload: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, payload)

    async def produce() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                execute_goal,
                agent,
                history,
                goal,
                on_event,
                user["id"],
                _policy_for(user, history),
                cancel,
                websocket.app.state.approvals,
            )
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    producer = asyncio.create_task(produce())
    connected = True
    task_id: str | None = None
    while (item := await queue.get()) is not None:
        if item["type"] == "task":
            task_id = item["task_id"]
        if item["type"] in {"final", "error"} or not connected:
            continue  # the terminal event is built from the record below
        if not await _send(websocket, item):
            connected = False
            cancel.set()
            log.info("Client left during task %s; cancelling.", task_id)

    try:
        record = await producer
    except Exception as exc:
        log.exception("Task %s crashed outside the agent", task_id)
        terminal = _error(f"Klaus could not run that goal ({exc.__class__.__name__}).", task_id)
    else:
        if record["status"] == "success":
            terminal = {
                "type": "final",
                "task_id": record["id"],
                "status": "success",
                "result": record["result"],
                "successes": record["successes"],
                "total": record["total"],
                "latency_ms": record["latency_ms"],
            }
        else:
            terminal = _error(record["result"], record["id"])
    return connected and await _send(websocket, terminal)


def _ui_file(relative: str) -> FileResponse | JSONResponse:
    if not (_DIST / "index.html").is_file():
        return JSONResponse(_NO_UI, status_code=503)
    root = _DIST.resolve()
    candidate = (_DIST / relative).resolve() if relative else root / "index.html"
    if candidate.is_file() and _inside(candidate, root):
        return FileResponse(candidate)
    return FileResponse(root / "index.html")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


app = create_app()
