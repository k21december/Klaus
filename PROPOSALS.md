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

## Optional planner and worker hooks for the loop (phase 3)

### Problem

Phase 3 adds reflection, context summaries, retries and parallel steps. Each needs
something the `Planner` protocol (`plan()`, `status()`) or the `Worker` ABC (`name`,
`describe()`, `run()`, `health()`) doesn't have:

- a reflection ("what happened, what next") after each round;
- a way to summarize a long tool output or old history with a model;
- a way for a worker to say "this failure is transient, retry it";
- a way for a worker to say "my `run()` must stay on one thread" (sync Playwright).

### Options

**A. Grow the required protocol.** Add `reflect()` and `summarize()` to `Planner` and
`retryable()` / `thread_safe()` to `Worker` as abstract methods.
Bad: `DemoPlanner`, every test planner, and every worker (built-in, remote, MCP)
must change. Rule 2 says not to do that.

**B. Optional hooks with defaults, looked up with `getattr`.** The agent calls
`planner.reflect()` / `planner.summarize()` only if the planner has them, and falls
back to a reflection built from step statuses, or to clipping only. Workers get a
class attribute `parallel_safe = True` and an exception class
`RetryableError(RuntimeError)` with `retryable = True`.
Good: nothing existing has to change; a planner or worker opts in. A
`RetryableError` is still a `RuntimeError`, so with the retry flag off the loop treats
it exactly as before.
Bad: the hooks are discoverable only from the docs and `getattr` calls, not from the
type checker.

**C. A separate `Reflector` / `Summarizer` object passed to `KlausAgent`.**
Cleaner separation, but it duplicates the planner's model client and usage
accounting, and the budget check would have to sum two usage lists.

### Recommendation

B, built. The hooks are:

- `Planner.reflect() -> {"observed", "next"} | None`: the structured `OpenAIPlanner`
  returns the reflection the model wrote in the same call as the plan (no extra call).
- `Planner.summarize(goal, text, rolling=False) -> str`: `OpenAIPlanner` implements it
  with `KLAUS_SMALL_MODEL` when routing is on; its calls land in the same `usage` list,
  so budgets and eval cost see them.
- `Worker.parallel_safe` (default `True`; `False` on the Playwright workers web, email,
  ubereats, jobs): with the parallel flag those steps run on the agent's own thread.
- `klaus.workers.base.RetryableError`: a worker raises it for a failure worth retrying
  (HTTP 503, rate limit). `TimeoutError` and `ConnectionError` count as transient
  too. `RemoteWorker` keeps raising plain `RuntimeError` for network failures on
  purpose: a remote call is not known to be idempotent.

Open question for Krishaan: should `RemoteWorker` let the remote side mark an action
idempotent, so its network failures can be retried?

## A task queue between the agent and its workers (phase 4)

### Problem

`KlausAgent._execute_step` calls `worker.run()` on its own thread (or on its small
parallel pool). That is fine for one person's assistant and wrong for a shared service:

- A tool call that takes seconds (a browser, Outlook) holds an agent thread, so the
  number of goals in flight is capped by threads in the web process.
- If the process dies mid-call, the call is gone. Nothing records that it was started,
  so nothing can finish it or report that it failed.
- Workers can't scale apart from the planner. Remote workers (phase 2) move one worker
  to another box, but each still serves one HTTP request at a time and there is no
  pool, no retry after a crash, and no place where a poisoned call ends up.

The roadmap asks for a queue with a worker pool, per-task timeouts, idempotent task
ids, a dead-letter queue and graceful shutdown, and a test that killing a worker
mid-task does not lose the task.

### Options

**A. Redis list (LPUSH / BRPOPLPUSH).** The smallest thing that works. A consumer
moves a task to a per-consumer "processing" list. But a crashed consumer's list must
be found and drained by hand-written code, there is no delivery count (so no automatic
dead-letter), and there is no record of who holds what.

**B. Redis Streams with a consumer group.** `XADD` appends a task; `XREADGROUP` hands
each task to exactly one consumer in the group and puts it in that consumer's
pending-entries list (PEL) until `XACK`. Redis tracks idle time and a delivery count
per pending entry, so `XAUTOCLAIM` can move tasks idle longer than a visibility timeout
from a dead consumer to a live one, and the delivery count gives the dead-letter rule
for free. One extra dependency (redis-server), which docker compose can run.

**C. Celery (or RQ / Dramatiq) on Redis.** Gives retries, timeouts and a worker CLI out of
the box. But Celery owns the worker process model, its own serialization and its own
retry semantics, which would sit beside (and fight) the agent's retry and policy logic
from phase 3. It is also a large surface to explain for a ~300-line need, and its
`acks_late` + visibility-timeout behaviour on Redis is the same at-least-once delivery
that option B shows directly.

### Recommendation

**B, Streams with a consumer group**, plugged in as a `Worker`:

- `QueueWorker` (in `klaus/workers/queue.py`) implements the `Worker` ABC. The registry
  holds one per worker name, with the real worker's `describe()` and `schemas()`, so the
  planner, the execution-time policy gate and argument validation do not change. Its
  `run()` pushes `{task_id, worker, action, args, deadline}` with `XADD` and blocks on
  the result.
- `klaus worker --queue --pool N` runs N consumers that `XREADGROUP`, execute against
  their local registry, write the result, and `XACK`. A reclaim step runs `XAUTOCLAIM`.
- Delivery is at-least-once. Idempotency comes from the task id: the result is written
  with `SET NX`, so the first result wins, and a consumer that sees a result already
  there acks without running the tool again.
- In-process execution stays the default. Queue mode is opt-in with `KLAUS_RUNTIME=queue`
  (needs `KLAUS_REDIS_URL` and at least one `klaus worker --queue` process).

What this does not give: exactly-once side effects. If a consumer dies after the tool's
side effect but before it writes the result, the reclaimed task runs again. Tools with
real side effects should take the task id as their own idempotency key; Klaus's tools do
not yet, and that is written down as a limit, not hidden.

## Two browser workers in the planner's tool list (browser agent, 2026-12-22)

**Problem.** The planner now sees both `web` (CSS selectors, the owner's persistent logged-in profile, no domain list) and `browser` (numbered page view, fresh context, allowed domains, approval before submit). In the first web eval draft, gpt-4o-mini picked `web.open` for 3 of 20 docs tasks ([draft](results/2026-12-22-web-openai-draft.json)), and `web` runs with none of the browser guards.

**Options.**
1. Leave both in the list. Nothing changes, but the model sometimes picks the unguarded one.
2. Keep the `web` module (ubereats and jobs import its context) and hide its general actions (`open`, `get_text`, `get_html`, `click`, `fill`) from the planner, so general browsing goes through `browser`.
3. Delete `web` and move ubereats and jobs onto `browser`. They need logins, which `browser` refuses on purpose, so this doesn't work without weakening the rules.

**Recommendation.** Option 2. It is a small change to `WebWorker.describe()`, and nothing that imports `web` breaks. The tasks scripted against `web.*` (ad02, lc01, lc02, ms08, rc01, rc04, rt01, rt05, lv04, lv05) would have to move to `browser` fixtures. Until Krishaan decides, both stay in production, and only the web eval suite leaves `web` out (`evals/runner.py`), so that suite measures the browser worker alone.
