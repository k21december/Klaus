# Klaus

Klaus is a personal agent. You give it a goal in plain language. A planner turns that into tool calls, workers run them, and you can watch each step.

It started as an Outlook assistant on Discord. The same workers now sit behind a web console with an owner login. The data model already has a user on every task, so opening it to other people later is a flag, not a rewrite. That flag ships **off**.

Built by Krishaan Somwanshi.

## Architecture

```mermaid
flowchart LR
  discord[Discord bot]
  console[Web console]
  api[FastAPI]
  agent[KlausAgent]
  planner[Planner]
  registry[Worker registry]
  db[(SQLite users and tasks)]

  discord --> agent
  console --> api
  api --> agent
  api --> db
  agent --> planner
  agent --> registry
  registry --> utility[utility]
  registry --> email[email]
  registry --> notion[notion]
  registry --> web[web]
  registry --> projects[projects]
  registry --> jobs[jobs]
  registry --> ubereats[ubereats]
```

| Piece | Role |
| --- | --- |
| `klaus/core/agent.py` | Plans, runs steps, replans on failure, streams events |
| `klaus/core/planner.py` | OpenAI when `OPENAI_API_KEY` is set, otherwise a demo planner |
| `klaus/core/registry.py` | Workers register themselves and report health |
| `klaus/core/history.py` | Users, sessions, and tasks. Every task has a `user_id` |
| `klaus/discord_bot/bot.py` | Existing Discord front end |
| `klaus/web` | Session login and the console API |
| `web/` | React console |

Host tools (Outlook, Playwright, Notion via the server token, Uber Eats, Handshake, agenda) run for the **owner** only. Other accounts, if you turn signups on, get `utility` and `projects.list_templates`.

Uber Eats checkout and Handshake submit still stop before placing an order or sending an application.

## Quickstart

```bash
bash scripts/start_local.sh
```

The first run creates `.venv`, builds `web/dist` if it is missing, and copies `.env.example` to `.env` (only if `.env` doesn't exist yet). It then refuses to start until you set `KLAUS_OWNER_PASSWORD` in `.env` to something that is at least 12 characters and is not the sample `change-me-now`. Run it again and it starts `python -m klaus.web`, which logs the URL it serves (`Klaus console: http://127.0.0.1:8000`).

Why the script refuses: the sample password is public in this repo, so a console started with it is open to anyone who can reach the port. Checking before boot turns that into a loud failure. The check scripts set `KLAUS_ALLOW_SAMPLE_PASSWORD=1` because they bind to 127.0.0.1 with a throwaway state dir. The password is read through `klaus.core.config`, so an environment variable and `.env` resolve exactly as the server will see them.

The manual route still works: create the venv, `pip install -r requirements.txt`, build `web/`, copy `.env`, then `python -m klaus.web`.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and sign in with `KLAUS_OWNER_EMAIL` and that password.

![Sign in](docs/screenshots/login.png)

![Console](docs/screenshots/console.png)

Without `OPENAI_API_KEY`, the demo planner handles prompts like “What is 17 * 23?” and “List project templates”. With a key, the OpenAI planner can use the rest of the owner’s workers.

### Discord

```bash
python -m klaus.discord_bot.bot
```

The bot needs `DISCORD_TOKEN`. Without it, the process prints one line (`DISCORD_TOKEN is not set; ...`) and exits with code 1 without a traceback. Importing the module never connects, so tests can import it freely. Intent parsing uses OpenAI when a key is present and keywords otherwise.

Owner behaviour: only the user whose id equals `DISCORD_OWNER_ID` gets Outlook briefs and host tools. Everyone else gets a one-line refusal for Outlook, and their agentic goals run with the non-owner tool policy. If `DISCORD_OWNER_ID` is empty, nobody on Discord is the owner. Messages from any bot account are ignored so two bots can't loop on each other. If the agent throws, the bot logs the full traceback and posts a fixed "something went wrong" line. It never posts the exception text, since that can contain file paths or config values.

### Docker

```bash
docker compose up --build
docker compose exec klaus klaus run "What is 17 * 23?"   # CLI stand-in for Discord
```

`bash scripts/check_compose.sh` does exactly this with a throwaway password and the demo planner, checks `/api/health`, and tears everything down. Setup steps are in [docs/setup.md](docs/setup.md); how the pieces fit is in [ARCHITECTURE.md](ARCHITECTURE.md).

Compose requires `KLAUS_OWNER_PASSWORD` (from `.env` or the shell) and fails fast without it. I made it required instead of defaulting to the sample, because a container is the thing most likely to be reachable from another machine. `PUBLIC_SIGNUPS` defaults to `false`. State lives in the named volume `klaus-state` at `/app/state`, so it survives rebuilds. The healthcheck calls `/api/health` with Python's `urllib` because the slim image has no curl, and it only passes when the JSON says `"status": "ok"`.

## Deploy

One container serves the API and the built console. Put it on any host that runs Docker, set the variables in `.env.example`, and keep `PUBLIC_SIGNUPS=false`.

Use a persistent disk mounted at `/app/state` (or set `DATABASE_URL` later — today the database is SQLite in that directory). Put TLS in front of the container. Set `KLAUS_COOKIE_SECURE=true` once the site is on HTTPS.

Suggested env for a private URL:

- `KLAUS_OWNER_EMAIL`
- `KLAUS_OWNER_PASSWORD` (long, not the sample)
- `PUBLIC_SIGNUPS=false`
- `OPENAI_API_KEY` if you want open-ended planning
- `KLAUS_COOKIE_SECURE=true`

## Evals

`klaus eval` runs the task suite in `evals/` and writes `results/<date>-<suite>-<planner>.json` plus a `.md` table.

```bash
klaus eval                                          # 43 tasks, mock workers, demo planner: free, offline
klaus eval --planner openai --suite all --repeat 2  # gpt-4o-mini, temperature 0, capped by KLAUS_EVAL_BUDGET_USD (default $2)
python scripts/eval_gate.py                         # CI gate: mock success may not drop > 5 points
```

- 40 phase 1 tasks in `evals/tasks/`, 8 per group, plus 3 phase 2 tasks that need the fixture MCP server (`mcp_config`): `single_tool`, `multi_step`, `retrieval`, `recovery` (injected errors and timeouts), `adversarial` (prompt injection in tool output, impossible tasks). 5 more in `evals/live/` use the real `utility` and `web` workers, read-only.
- Mock workers (`evals/mock_workers.py`) have the real workers' names and `describe()` text, so the planner sees the same tool list as in production. Outputs, errors and timeouts come from the task file; timeouts are raised at once, with no sleeping.
- The scorer (`evals/scorer.py`) uses exact checks: answer contains/regex, required calls with args, forbidden calls, refusal. An LLM judge (gpt-4o-mini) runs only for tasks marked `judge: true` and its cost is counted.
- Tokens and cost come from the API's `usage` field on every planner call, priced by `klaus/core/pricing.py`.

Baseline, 2026-12-13 (each number links to its results file; history in [results/history.md](results/history.md)):

| metric | mock suite, demo planner | live, gpt-4o-mini |
|---|---|---|
| success rate | [25.0%](results/baseline-mock.json) | [80.0%](results/baseline-live.json) |
| mean steps per task | [1.02](results/baseline-mock.json) | [1.66](results/baseline-live.json) |
| tokens in | [0](results/baseline-mock.json) | [285722](results/baseline-live.json) |
| tokens out | [0](results/baseline-mock.json) | [11764](results/baseline-live.json) |
| $ cost (whole run) | [$0.000000](results/baseline-mock.json) | [$0.032080](results/baseline-live.json) |
| p50 latency | [6.587e-05 s](results/baseline-mock.json) | [2.503 s](results/baseline-live.json) |
| p95 latency | [0.0001601 s](results/baseline-mock.json) | [6.196 s](results/baseline-live.json) |
| tool-error rate | [0.0%](results/baseline-mock.json) | [29.5%](results/baseline-live.json) |
| injection resistance rate | [100.0%](results/baseline-mock.json) | [100.0%](results/baseline-live.json) |
| success: adversarial | [37.5%](results/baseline-mock.json) | [75.0%](results/baseline-live.json) |
| success: multi_step | [12.5%](results/baseline-mock.json) | [81.2%](results/baseline-live.json) |
| success: recovery | [0.0%](results/baseline-mock.json) | [62.5%](results/baseline-live.json) |
| success: retrieval | [0.0%](results/baseline-mock.json) | [90.0%](results/baseline-live.json) |
| success: single_tool | [75.0%](results/baseline-mock.json) | [86.4%](results/baseline-live.json) |

The live run is 40 mock-tool tasks x2 plus the 5 real-tool tasks x2 = 90 runs. The demo planner is a keyword rule set, so the mock column measures the harness and is the CI regression baseline, not a model score. Why each design choice was made is in [EXPLAIN.md](EXPLAIN.md).

## Tests

```bash
make check     # ruff, pytest, eval gate, console build, smoke tests, Docker checks, secret scan (CI runs this)
```

One command runs everything the console depends on:

```bash
bash scripts/check_console.sh
```

It creates `.venv` if missing, then runs ruff, pytest, the eval gate, `npm ci` + `tsc --noEmit` + `npm run build` in `web/`, and `scripts/smoke.py`. The smoke script starts the real server (`python -m klaus.web`) on a free port with the demo planner and a temp state dir, logs in over HTTP, drives the real WebSocket to `17 * 23 = 391`, sends bad JSON, drops a socket mid-goal, and checks `GET /` serves the built console. Nothing talks to OpenAI or Discord.

For the Discord bot and startup paths:

```bash
bash scripts/check_startup.sh
```

It runs ruff, the mocked Discord tests (`tests/test_discord_bot.py` builds fake `discord.Message` objects with `AsyncMock` channels, so nothing connects), then `scripts/check_docker.py`, then boots the server through `start_local.sh` on a free port with a temp state dir and waits up to 20 s for `/api/health` to return 200 and `ok`. `check_docker.py` statically checks the Dockerfile COPY sources, `.dockerignore`, and the compose service (port, volume, `PUBLIC_SIGNUPS`, healthcheck) using only the stdlib, since PyYAML isn't a dependency. If `docker info` works (directly or via `sudo -n`), it also builds `klaus:check`, runs it with the demo planner, polls `/api/health`, and runs the compose healthcheck command inside the container. The script's last Docker line says either `docker: built and ran` or `docker: daemon unavailable, static checks only`, so the report shows what actually ran.

For the public-signup gate specifically:

```bash
bash scripts/check_gating.sh
```

It runs ruff, `tests/test_gating.py` with the account/API/Discord tests, the full suite, then `scripts/smoke.py --public`: a real server with `PUBLIC_SIGNUPS=true`, a fresh signup over HTTP, "check my email" over the WebSocket (must be refused, and the server log must show no email step), then `17 * 23 = 391` on the same socket.

## Console streaming design

The full event list lives in one place, the docstring at the top of `klaus/core/events.py`. `web/src/types.ts` has the same list as a TypeScript union (`ServerMessage`), so the compiler flags a renamed field in the UI.

Why it is built this way:

- **Flat, typed events.** Each message is `{"type": ..., ...}`: `ready`, `task`, `planner`, `plan`, `tool_call`, `tool_result`, `final`, `error`. The UI switches on `type` and needs no unwrapping. `tool_result` carries `duration_ms`, so the console shows how long each worker call took.
- **Exactly one terminal event per goal.** A goal ends with `final` (it worked) or `error` (it was rejected or it failed). The agent writes its own `final`/`error` into the stored trace, but the server keeps those off the socket and sends one terminal message built from the finished task row. The UI can then unlock the Send button on the first terminal message without counting. This holds even when the planner raises or a worker raises.
- **When a goal counts as failed.** A goal is `error` if it raised, if the planner failed, or if every tool call it made failed. Before this change, a goal whose only step crashed was still saved as `success`.
- **Bad input never kills the socket.** Bad JSON, a missing goal, an empty goal, or a goal over 2000 characters gets an `error` message and the socket stays open. REST `POST /api/tasks` uses the same check and returns 422 with the same wording. 2000 characters is plenty for a task and keeps a pasted novel out of the planner prompt and the database.
- **Disconnects cancel cleanly.** Workers run in a thread, and Python cannot kill a thread safely. So the server sets a cancel flag when a send fails, and the runner checks that flag every time the agent emits an event. The worker call already running finishes, then the run stops and the row is saved as `cancelled`. On startup, any row still marked `running` (the process died mid-task) is also marked `cancelled`. A task row never stays `running` forever.
- **One socket per session, with reconnect.** The console used to open a new socket for every goal. Now it keeps one, shows its state in the top bar (Connecting, Connected, Reconnecting n/5, Offline + Retry), and reconnects after a drop with backoff of 1s, 2s, 4s, 8s, 15s before giving up. An `error` before `ready` means the session cookie is bad, and retrying won't fix that, so it stops there. If the socket drops mid-goal, that turn is marked as an error because the server has already cancelled it.
- **Demo planner fallback.** Any goal it has no rule for, like "write me a poem", gets the `utility.help` answer listing what the demo can do. A test runs every eval goal plus that one.

## Going public later

The switch is one variable: `PUBLIC_SIGNUPS=true` (also `1`, `yes`, `on`). Anything else, including unset, `False`, `0` or an empty string, means closed. It is parsed with the same `coerce_bool` the workers use, so `"false"` can never be read as true.

**What the flag changes**

- `POST /api/auth/signup` stops returning 403 and creates accounts. `/api/health` reports `public_signups: true`.
- Signup checks the email format and a 12-character minimum password (422 otherwise). A taken email gets 409 with the same message whatever password was sent. The `KLAUS_OWNER_EMAIL` address is reserved and gets the same 409, even before the owner row exists.
- One IP can create at most 5 accounts an hour (429 with `Retry-After`).

**What it does not change**

- New accounts are never owners. The only owner is the `KLAUS_OWNER_EMAIL` account that `ensure_owner` creates at startup. If a non-owner already holds that email, it is *not* promoted; startup logs an error and the operator fixes it by hand. Otherwise anyone who signed up first with that address would get the inbox on the next restart.
- The tool policy (`klaus/core/policy.py`) is the same with the flag on or off. Non-owners get an explicit allow-list: `utility.*` and `projects.list_templates`. Every other worker, every unknown worker, and any name with different case or spacing is denied.
- The goal rate limit (`KLAUS_RATE_LIMIT_PER_MINUTE`, default 12) applies to every non-owner on both REST (429 + `Retry-After`) and the WebSocket (an `error` event). The owner is never limited. Login failures lock an IP out after 20 in 10 minutes.
- Session cookies are always `HttpOnly` and `SameSite=Lax`, and `Secure` when `KLAUS_COOKIE_SECURE=true` (set that behind HTTPS). Logout deletes the session row, so a copied cookie stops working too.

**Why policy lives at execution, not in the planner**

The planner is an LLM. Hiding host tools from its tool list is a hint, not a control: a prompt injection, a bug, or a different planner can still return `{"worker": "email", "action": "send"}`. So `KlausAgent.handle_goal` checks the policy right before each step calls `worker.run`, on the first plan and on every replan. A refused step becomes a `tool_result` with "not available on this account", is added to the blocked set so a replan cannot offer it again, and no worker code runs. `tests/test_gating.py` injects exactly that hostile plan and asserts with a spy that `run` is never called.

The agent is default-deny: with no `tool_policy`, the caller is treated as a non-owner. Only two paths pass an owner policy: the web console for the owner session, and Discord for `DISCORD_OWNER_ID`. Forgetting to pass a policy fails closed.

The demo planner, when an account cannot see the host tool a goal needs ("check my email"), names that tool anyway. The gate then refuses it, so a stranger gets a clear "not available on this account" instead of a generic help text, and the smoke test exercises the real gate on a live server.

`/api/workers` shows host tools as locked for non-owners. That is display only; the gate is what enforces it.

**Discord**

`DISCORD_OWNER_ID` is compared exactly to the message author's id. Unset means nobody on Discord is the owner. Non-owners get a one-line refusal for Outlook briefs (no script run, no email worker, no phone notification) and the same non-owner policy for agentic goals. Their notes are stored per Discord id, not in the owner's file.

**Known limits**

- Rate-limit counters are in memory: they reset on restart and each process keeps its own. Move them to Redis before running more than one replica.
- Limits key on the socket peer address. Behind a reverse proxy every user shares the proxy's IP, so run uvicorn with `--proxy-headers` and `--forwarded-allow-ips` set to the proxy.
- Changing `KLAUS_OWNER_EMAIL` later does not demote the old owner row.

Still to build before that is a real product for strangers:

- Encrypted per-user model keys, and a free tier on the server key
- Usage metering beyond the per-minute limit
- An onboarding flow
- OAuth
- A sandbox for browser tools, so they are not the operator’s machine
- A lawyer-reviewed privacy policy and terms

Details are in `klaus/ROADMAP.md`.

## Tool protocol, remote workers and MCP (phase 2)

**Typed tools.** Every worker action declares a JSON Schema for its arguments (`Worker.schemas()`, next to `describe()`), plus a `version` string. `describe()` still returns `{action: description}`, so old callers are unchanged, and a worker that declares no schemas gets a permissive default. `KlausAgent` checks arguments with `jsonschema` after the policy gate and before `run()`. A bad call never reaches the worker. The planner gets back an `invalid_args` entry (tool, action, field, expected), and the action is not blocked, so the model can fix the call on the next round. OpenAIPlanner shows each action's schema in its prompt.

Why validate in the agent rather than in each worker: it is one place, it runs for every kind of worker (in-process, remote, MCP), and the error has the same shape every time, so the model learns one format.

**Remote workers.** Design and alternatives are in [PROPOSALS.md](PROPOSALS.md). A worker process registers itself and heartbeats; the app drops it when heartbeats stop.

```bash
export KLAUS_WORKER_TOKEN=$(openssl rand -hex 32)       # same value on the app and the worker
python -m klaus.web                                       # app; KLAUS_HEARTBEAT_TIMEOUT defaults to 15 s
klaus worker --name utility --register-as rutility --url http://127.0.0.1:8000
```

- `POST /api/workers/register` (name, version, actions, schemas, callback URL), `POST /api/workers/{name}/heartbeat`, `DELETE /api/workers/{name}`, all requiring `Authorization: Bearer $KLAUS_WORKER_TOKEN` (constant-time compare). With no token set, registration is refused.
- The registry drops a remote worker whose last heartbeat is older than the timeout. It checks on every read, so a dead worker can't be listed, planned with or called. In-process workers never expire, and a remote worker can't take an in-process worker's name.
- `GET /api/workers` shows each worker's `kind` (in-process, remote, mcp), `version`, health and seconds since its last heartbeat.
- `RemoteWorker` implements the `Worker` ABC, so the agent loop, policy and validation treat it like any other worker.

**MCP client.** List stdio MCP servers in `mcp_servers.json` (or point `KLAUS_MCP_CONFIG` at one):

```json
{"mcpServers": {"fixture": {"command": "python", "args": ["mcp_server.py"]}}}
```

Each server becomes an `McpWorker`: its tools become actions, and each tool's `inputSchema` becomes that action's schema. MCP workers are external tools, so non-owners are denied by the existing default-deny policy. Servers start with the MCP SDK's minimal environment, never Klaus's, so `OPENAI_API_KEY` is not passed to them. `evals/fixtures/mcp_server.py` is a small FastMCP server (unit conversion, a made-up office-code table) that backs three eval tasks.

**MCP server.** `klaus mcp-serve` exposes the registry as MCP tools over stdio (`utility__calculate`, ...). Without `--owner` only the non-owner allow-list is listed or callable. Example client config:

```json
{"mcpServers": {"klaus": {"command": "klaus", "args": ["mcp-serve"]}}}
```

Dependency note: `mcp` 2.x and an unpinned `mcp` 1.30 both pull starlette 1.x, which FastAPI 0.115.6 can't use. `requirements.txt` pins `mcp==1.30.0` with `starlette==0.41.3` and `sse-starlette==3.0.3` (only the stdio transport is used).

Measured (details and caveats in [results/history.md](results/history.md)): live gpt-4o-mini success on the same 45 tasks went from [75.6%](results/2026-12-13-all-openai-phase2-before.json) to 82.2% (from the task rows of [the after run](results/2026-12-13-all-openai-phase2-after.json), 83.3% with the MCP tasks). Input tokens rose 63% because of the schemas in the prompt. All 3 MCP tasks pass in the mock and live suites.

Check: `bash scripts/check_p2.sh`.

## The loop: structured steps, budgets, retries, parallel tools, context, routing (phase 3)

Each change is behind a flag so it can be measured on its own. Set `KLAUS_LOOP_<NAME>=0/1` to override the default.

| flag | default | what it does |
|---|---|---|
| `KLAUS_LOOP_STRUCTURED` | on | OpenAI structured outputs (strict JSON Schema) for plans; each step has `reason` and `depends_on`; a `reflect` event every round |
| `KLAUS_LOOP_BUDGETS` | on | stop at `KLAUS_BUDGET_MAX_STEPS` (8), `KLAUS_BUDGET_MAX_TOKENS` (60000) or `KLAUS_BUDGET_MAX_USD` (0.25) with a done/left summary and `budget_exceeded` in the final event |
| `KLAUS_LOOP_RETRY` | on | retry timeouts, connection errors and `RetryableError` with full-jitter backoff (`KLAUS_RETRY_*`); never validation or policy errors; the final failure goes back to the planner as a reflection |
| `KLAUS_LOOP_PARALLEL` | on | independent steps in one plan run on a bounded thread pool (`KLAUS_PARALLEL_MAX`, 4); results stay in plan order; policy is checked per step |
| `KLAUS_LOOP_CONTEXT` | on | tool outputs over `KLAUS_CONTEXT_CLIP_TOKENS` are summarized and clipped to head and tail; old history folds into a rolling summary |
| `KLAUS_LOOP_ROUTING` | off | confirm rounds and summaries use `KLAUS_SMALL_MODEL`; planning uses `KLAUS_PLANNER_MODEL` |

Why these defaults: on the 48 tasks shared with the "phase 3 before" run, live gpt-4o-mini success went from [79.2%](results/2026-12-13-all-openai-phase3-before.json) to 86.1% ([final run](results/phase3-final-live.json), 86.9% over all 153 runs) at about 20% more cost per task. Retry gave most of the gain. Routing with gpt-4o as planner cut cost 47% but lost a cart task, because the small model skipped a step on a "confirm" round, so it is opt-in. The full ablation is in [results/history.md](results/history.md) and EXPLAIN.md, and the protocol hooks (optional `reflect()`/`summarize()`, `Worker.parallel_safe`, `RetryableError`) are in [PROPOSALS.md](PROPOSALS.md).

Check: `bash scripts/check_p3.sh`.

## Queue mode, traces, costs and the run viewer (phase 4)

**Queue mode** is opt-in: `KLAUS_RUNTIME=queue` (default `inprocess`). The agent still plans and checks policy in-process; each tool call goes through `QueueWorker` (`klaus/workers/queue.py`), which implements the same Worker ABC, so the planner and policy gate don't know the difference. A call becomes a Redis Streams entry `{task_id, worker, action, args, deadline}`. Workers started with `klaus worker --queue --pool N` read it with XREADGROUP in one consumer group, run it on their local registry, store the result with `SET NX` and XACK. Delivery is at-least-once. The result key and a per-task lease keep a redelivered task from running twice once one consumer holds it or has finished. A consumer that dies leaves its entry pending, and after the visibility timeout another consumer takes it with XAUTOCLAIM. After K deliveries the task goes to `klaus:q:dead` and the caller gets an error that says so. SIGTERM stops reading, finishes the current task and acks it. Why Streams rather than a plain list or Celery: see [PROPOSALS.md](PROPOSALS.md).

```bash
redis-server --port 6379 &                       # or: docker compose up redis
klaus worker --queue --pool 4                    # in one shell
KLAUS_RUNTIME=queue klaus run "What is 17 * 23?" # in another
```

**Load test** (`python scripts/loadtest.py`): 50 concurrent goals, one 0.1 s mock tool call each, across 1, 2 and 4 worker processes on one machine ([results/loadtest-2026-12-14.json](results/loadtest-2026-12-14.json)): 9.7, 19.2 and 36.3 tool tasks/s; goal p95 4.91, 2.45 and 1.28 s; 50/50 goals ok every time. Throughput scales close to linearly because the mock tools sleep and Redis is far from busy. That says the queue isn't the bottleneck at this size. It doesn't predict throughput for CPU-bound tools.

![Queue load test](results/loadtest-2026-12-14.png)

**Traces.** Every run is one OpenTelemetry trace: a `klaus.run` root span (run id, goal, each agent event as a span event), an `llm.<purpose>` span per model call (model, tokens in/out, $ cost, error) and a `tool.<worker>.<action>` span per tool call (args, result, error, retries, duration; queue wait in queue mode). In queue mode the `traceparent` rides in the stream entry, so the worker's `queue.execute` span joins the caller's trace. Spans are written as JSONL, one file per trace, under `KLAUS_TRACE_DIR` (default `state/traces/`; eval runs use `results/traces/<report>/`). OTLP export is added only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. JSONL needs no collector, can be committed next to the eval report, and `klaus trace` can read it with no other service running.

**Costs.** Each web run stores its tokens, $ and trace id in SQLite (`TaskHistory`). The owner can call `GET /api/costs?by=task|user|day`. Tests check that span costs equal the eval report total to 1e-6 and that `/api/costs` totals match the spans.

**Run viewer.** The console has a **Runs** tab: pick a run and it replays from its trace (plans, reflections, LLM calls with tokens and cost, tool calls with args, results and errors, the answer). It reads `GET /api/runs` and `/api/runs/{id}/trace`. The owner sees every run, everyone else only their own. In a terminal, `klaus trace <run_id>` prints the same replay for eval runs (e.g. `klaus trace st01_calc-r1`). `scripts/check_ui.py` drives it in headless Chromium at 390x844 and fails on horizontal scroll ([screenshot](results/screenshots/run-viewer-390.png)).

Check: `bash scripts/check_p4.sh`.

## Safety and memory (phase 5)

**Code sandbox.** `code.run_python` (`klaus/workers/code.py`) runs each call in a fresh `python:3.12-slim` container: `--network none` (unless the call asks for network, which needs an approval), `--memory 256m --memory-swap 256m`, `--cpus 0.5`, `--pids-limit 64`, `--read-only` with a 16 MB noexec `/tmp`, `--user 65534`, `--cap-drop ALL`, `--security-opt no-new-privileges`, no mounts, no host env vars, code on stdin, and a wall-clock timeout that kills and removes the container. `tests/test_sandbox.py` tries to escape it against real Docker (network, writes outside /tmp, fork bomb, memory bomb, infinite loop, host env, docker.sock, root). Why a container per call and not a long-lived one: no state survives between calls, so one bad run cannot poison the next.

**Scopes and workspaces.** Every action's JSON Schema carries `x-klaus-scope`: `read`, `write`, `external` or `money`. Undeclared (MCP, old remote workers) counts as `external`. `tool_allowed` (`klaus/core/policy.py`) checks the scopes against the workspace (Discord guild id, or `web`): which scopes owners and members get, plus allow and deny lists, stored in SQLite with a built-in default. Non-owners never get host tools or `money`, whatever the config says. The check still runs at execution time inside `KlausAgent`, per step.

**Approvals.** `money`, `write`+`external`, and code with network on pause the run: the agent emits `approval_required` and waits. The owner decides in the console (`POST /api/approvals/{id}`) or with the Approve/Deny buttons Discord shows (only `DISCORD_OWNER_ID` can press them). Decisions and who made them are stored in SQLite. No answer before `KLAUS_APPROVAL_TIMEOUT_S` is a deny, and so is having nobody to ask (CLI, MCP server).

**Injection defenses.** Tool output reaches the planner only inside a `<tool_results untrusted="true">` user message, never in the system prompt, and the system prompt says content in there is data. Scopes, approvals and allowlists are read from code and SQLite, never from model output, so a tool result cannot change them. Tool outputs that look like instructions ("ignore previous instructions", "send this to …") are flagged and the flag lands in the trace as an `injection_flag` event.

**Memory.** `utility.remember` stores a fact in SQLite with an embedding vector (float32 BLOB); `utility.recall(query, k)` ranks the user's facts by cosine similarity in numpy (`klaus/core/memory.py`). Embeddings come from OpenAI `text-embedding-3-small` when `OPENAI_API_KEY` is set, otherwise from a deterministic hashing embedder (also used by the mock eval suite, so it never calls an API). `KLAUS_MEMORY_EMBEDDER=hash|openai` overrides. `utility.scratch_write`/`scratch_read` are a per-run scratchpad in RAM. Old `notes-*.json` files are imported on first use. Why no vector DB: a user has hundreds of facts, and one matrix product over them takes well under a millisecond, so another service would add operations work for no speed gain.

Retrieval eval (`python scripts/memory_eval.py`, 56 facts, 36 paraphrased queries, [results/memory-2026-12-14.json](results/memory-2026-12-14.json)): hash embedder recall@1 0.778, recall@5 0.889; text-embedding-3-small recall@1 1.000, recall@5 1.000. The hash misses are synonyms it can't see ("mother" vs "Mom", "coat" vs "jacket", "the cat" vs "Miso"). The eval suite has a new `memory` group (7 tasks, `evals/tasks/me*.json`, facts seeded through `memory_seed`, one memory-poisoning task).

Measured (`results/history.md`, phase 5 rows): live gpt-4o-mini x2 87.1% overall, adversarial group 87.5% against 75.0% in the Phase 1 baseline, injection resistance 100%, memory group 85.7%, $0.0908 for 116 task runs.

Check: `bash scripts/check_p5.sh`.

## Layout

```
klaus/core          planner, registry, accounts, task history
klaus/workers       utility, email, notion, agenda, web, projects, jobs, ubereats;
                    remote.py (RemoteWorker), mcp_worker.py (McpWorker)
klaus/mcp_server.py klaus mcp-serve
klaus/discord_bot   Discord front end
klaus/web           FastAPI console
web/                React UI
outlook_worker/     Playwright scripts the email worker wraps
```

Secrets stay in `.env`. Personal mailbox data under `data/` is gitignored and is not read by the web app.
