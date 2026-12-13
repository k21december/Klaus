# Proposals

Design changes that touch Klaus's core. Each one states the problem, the options and a
recommendation. Krishaan decides; until then the code is built around the recommendation
without rewriting the existing pieces.

## Remote workers (phase 2)

### Problem

Every worker today is an in-process `Worker` subclass. `WorkerRegistry.auto_register()`
imports eight modules at startup and keeps them forever (`klaus/core/registry.py`). That has
three limits:

- A worker can't run on another machine. The Outlook worker needs a Windows box with a
  logged-in browser; the planner should not have to run there too.
- A worker that dies has no way to tell the registry. In-process workers can't die
  separately, so the registry never needed liveness.
- The planner can't learn about a new tool without a restart and a code change.

The roadmap asks for self-registration with heartbeats, health checks, deregistration on
timeout, capability discovery and versioned tool definitions.

### Options

**A. HTTP register + heartbeat (push liveness).** A worker process starts its own small
HTTP endpoint, then calls `POST /api/workers/register` on the Klaus app with its name,
version, actions, JSON schemas and a callback URL. It sends `POST
/api/workers/{name}/heartbeat` every few seconds. The registry keeps `last_seen` per
remote worker and drops any worker whose last heartbeat is older than
`KLAUS_HEARTBEAT_TIMEOUT`. Calls go out as `POST {callback}/run`. On the Klaus side the
remote worker is a `RemoteWorker(Worker)`, so the agent loop, policy gate and validation
don't change.

- Good: no new infrastructure (FastAPI and httpx are already dependencies); works across
  machines; the registry always reflects who is alive; the agent still calls
  `worker.run()` synchronously, which is what the loop expects.
- Bad: the worker must be reachable from Klaus (a callback URL), so it doesn't work through
  NAT without a tunnel. A call to a worker that died between heartbeats fails until the
  reaper drops it. That is at most one heartbeat timeout of errors.

**B. Queue only (pull work).** Klaus pushes tasks to a queue (Redis streams or similar);
workers pull, run and push results. Liveness is implied by queue consumers.

- Good: workers only make outbound connections, so NAT is fine; a task survives a worker
  crash if the queue redelivers it; this is where roadmap phase 4 is going anyway.
- Bad: needs a broker in every deployment, including `make check` and CI; `run()` turns
  into "enqueue and wait", so timeouts, idempotency and dead-lettering all have to exist
  first. That is phase 4's scope, not phase 2's. Discovery still needs a registration
  message, so it doesn't remove the handshake. It only moves it.

**C. TCP/WebSocket liveness.** Keep a long-lived socket per worker and treat a closed
socket as death.

- Bad: a hung process keeps the socket open, and a half-open TCP connection can take
  minutes to notice without keepalives. A heartbeat is an application-level "I am still
  able to work", which is the property the planner needs.

### Recommendation

Build A now. The registry API it adds (`register_remote`, `heartbeat`, `deregister`,
`reap`) is the same handshake a queue-based worker would use in phase 4, so B can later
replace the transport inside `RemoteWorker.run()` without changing registration or
discovery.

Details of the build:

- One shared secret, `KLAUS_WORKER_TOKEN`, guards both directions: register, heartbeat and
  deregister on the app, and `/run` on the worker. It is compared with
  `hmac.compare_digest`. When it is unset, remote registration is refused (403). Default
  off.
- A remote worker may not take the name of an in-process worker (409). Otherwise a
  remote worker named `utility` would replace the real one and get its non-owner
  allow-list.
- In-process workers are never reaped. Only remote ones have a `last_seen`.
- The reaper runs lazily on every registry read (`list_all`, `snapshot`, `get`). A dead
  worker can't be listed, planned with or called after the timeout, with no background
  thread to keep in sync. The clock is injectable, so the timeout logic is unit-tested
  without sleeping.
- Health on `GET /api/workers` comes from the last heartbeat payload. The read path never
  makes a network call, so one hung worker can't slow the console.
- The app tells the worker its heartbeat interval (timeout / 3) in the register response,
  so one setting controls both sides and a worker can miss two beats before it is dropped.

Open question for Krishaan: should a remote worker be allowed to reuse a *remote* name
(re-registration after a restart)? The build says yes and replaces the old entry, because
a restarted worker would otherwise wait out the timeout before it could come back.
