"""Remote workers: a Worker whose run() executes in another process over HTTP.

STATUS: functional

Two halves (design in PROPOSALS.md, "Remote workers"):

- ``RemoteWorker`` lives in the Klaus app's registry. It implements the
  ``Worker`` ABC, so the agent loop, policy gate and argument validation
  treat it like any in-process worker. ``run()`` becomes ``POST {url}/run``.
- ``serve()`` runs in the worker process (``klaus worker``). It wraps a real
  in-process worker in a small HTTP server, registers with the app, and
  heartbeats until it is stopped.

Both directions use the shared secret ``KLAUS_WORKER_TOKEN`` as a bearer
token, compared in constant time.
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from klaus.core.schema import SchemaError, check_args
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

# Exceptions the agent loop distinguishes. Anything else becomes RuntimeError.
_ERRORS: dict[str, type[Exception]] = {
    "NotImplementedError": NotImplementedError,
    "ValueError": ValueError,
}


def token_ok(given: str | None, expected: str | None) -> bool:
    """Constant-time bearer check. An unset expected token never matches."""
    if not expected or not given:
        return False
    return hmac.compare_digest(given.encode(), expected.encode())


def bearer(header: str | None) -> str:
    header = header or ""
    return header[7:] if header.startswith("Bearer ") else ""


class RemoteWorker(Worker):
    """Registry-side proxy for a worker that registered over HTTP."""

    kind = "remote"

    def __init__(
        self,
        name: str,
        url: str,
        token: str,
        actions: dict[str, str],
        schemas: dict[str, dict[str, Any]] | None = None,
        version: str = "1",
        timeout: float = 30.0,
    ) -> None:
        self._name = name
        self._url = url.rstrip("/")
        self._token = token
        self._actions = dict(actions)
        self._schemas = dict(schemas or {})
        self.version = version
        self._timeout = timeout
        self.last_health: dict[str, str] = {"status": "ok", "detail": "Registered."}

    @property
    def name(self) -> str:
        return self._name

    @property
    def url(self) -> str:
        return self._url

    def describe(self) -> dict[str, str]:
        return dict(self._actions)

    def schemas(self) -> dict[str, dict[str, Any]]:
        defaults = super().schemas()
        return {**defaults, **{a: s for a, s in self._schemas.items() if a in defaults}}

    def health(self) -> dict[str, str]:
        # From the last heartbeat: the read path never waits on the network.
        return dict(self.last_health)

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        try:
            response = httpx.post(
                f"{self._url}/run",
                json={"action": action, "kwargs": kwargs},
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=self._timeout,
            )
        except httpx.HTTPError as exc:
            # RuntimeError, not TimeoutError: the agent retries generic
            # failures, and a remote call is not known to be idempotent.
            raise RuntimeError(
                f"Remote worker {self._name!r} unreachable ({exc.__class__.__name__})."
            ) from exc
        if response.status_code != 200:
            raise RuntimeError(
                f"Remote worker {self._name!r} returned HTTP {response.status_code}."
            )
        body = response.json()
        if body.get("ok"):
            return str(body.get("result", ""))
        error = _ERRORS.get(str(body.get("error_type")), RuntimeError)
        raise error(str(body.get("error", "remote worker error")))


# ----------------------------------------------------------------------
# Worker-process side
# ----------------------------------------------------------------------


def _handler(worker: Worker, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            if self.path != "/run":
                return self._send(404, {"ok": False, "error": "not found"})
            if not token_ok(bearer(self.headers.get("Authorization")), token):
                return self._send(401, {"ok": False, "error": "bad worker token"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 1_000_000)) or b"{}")
                action = str(body["action"])
                kwargs = body.get("kwargs") or {}
                if not isinstance(kwargs, dict):
                    raise ValueError("kwargs must be an object")
            except (ValueError, KeyError) as exc:
                return self._send(400, {"ok": False, "error": f"bad request: {exc}"})
            # Validate here too: /run is reachable by anyone holding the token.
            schema = worker.schemas().get(action)
            try:
                problem = check_args(schema, kwargs) if schema is not None else None
            except SchemaError as exc:
                problem = {"field": "(schema)", "expected": "valid schema", "message": exc.message}
            if problem:
                return self._send(200, {
                    "ok": False, "error_type": "ValueError",
                    "error": f"field {problem['field']!r}: expected {problem['expected']}",
                })
            try:
                result = worker.run(action, **kwargs)
            except Exception as exc:  # report to the caller; never kill the server
                log.warning("remote %s.%s failed: %s", worker.name, action, exc)
                return self._send(200, {
                    "ok": False, "error_type": type(exc).__name__, "error": str(exc),
                })
            self._send(200, {"ok": True, "result": result})

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            log.debug("worker http: " + format, *args)

    return Handler


def serve(
    worker: Worker,
    *,
    app_url: str,
    token: str,
    name: str | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    advertise: str | None = None,
    stop: threading.Event | None = None,
) -> None:
    """Serve ``worker`` over HTTP, register with the app and heartbeat until ``stop``.

    Blocks. ``port=0`` picks a free port. If a heartbeat gets 404 (the app
    restarted or reaped us), the worker registers again.
    """
    if not token:
        raise RuntimeError("Set KLAUS_WORKER_TOKEN (the same value as on the Klaus app).")
    stop = stop or threading.Event()
    name = name or worker.name
    server = ThreadingHTTPServer((host, port), _handler(worker, token))
    url = advertise or f"http://{host}:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, name="worker-http", daemon=True).start()
    app_url = app_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}
    registration = {
        "name": name,
        "version": worker.version,
        "url": url,
        "actions": worker.describe(),
        "schemas": worker.schemas(),
    }

    def register() -> float:
        response = httpx.post(f"{app_url}/api/workers/register", json=registration,
                              headers=headers, timeout=10)
        response.raise_for_status()
        interval = float(response.json().get("heartbeat_interval", 5))
        log.info("Registered %s at %s (serving %s); heartbeat every %.1fs.",
                 name, app_url, url, interval)
        return interval

    try:
        interval = register()
        while not stop.wait(interval):
            try:
                beat = httpx.post(f"{app_url}/api/workers/{name}/heartbeat",
                                  json={"health": worker.health()}, headers=headers, timeout=5)
                if beat.status_code == 404:
                    interval = register()
                else:
                    beat.raise_for_status()
            except httpx.HTTPError as exc:  # app down: keep trying, it may come back
                log.warning("Heartbeat to %s failed: %s", app_url, exc)
    finally:
        try:
            httpx.delete(f"{app_url}/api/workers/{name}", headers=headers, timeout=5)
        except httpx.HTTPError:
            pass  # the reaper drops us anyway
        server.shutdown()
        server.server_close()
