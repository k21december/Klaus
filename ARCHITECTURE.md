# How Klaus works

Final state after roadmap phases 0-9, read from the code on 2026-12-14 (branch `cursor/finish-klaus-web-69d7`). The 2026-12-13 audit version of this file is in git history (`git show c859346:ARCHITECTURE.md`). Why each piece looks the way it does is in [DESIGN.md](DESIGN.md) and EXPLAIN.md (private notes).

## Components

```mermaid
flowchart LR
  subgraph frontends[Front ends]
    discord["Discord bot<br/>/klaus setup, approvals"]
    web["Web console (React)<br/>live stream, Runs viewer"]
    cli["klaus CLI<br/>run, eval, trace, worker"]
    mcpc["MCP clients<br/>klaus mcp-serve"]
  end
  api["FastAPI + WebSocket<br/>klaus/web"]
  db[("SQLite TaskHistory<br/>users, tasks, costs,<br/>workspaces, approvals, memory")]
  agent["KlausAgent loop<br/>klaus/core/agent.py"]
  planner["Planner protocol<br/>OpenAIPlanner | DemoPlanner"]
  policy["tool_policy + scopes<br/>checked per step"]
  approvals["Approval gate<br/>owner decides, timeout denies"]
  trace["OpenTelemetry spans<br/>JSONL per run"]
  registry["WorkerRegistry"]
  subgraph workers[Worker ABC implementations]
    inproc["in-process: utility, email, notion,<br/>agenda, web, ubereats, projects, jobs"]
    code["CodeWorker<br/>Docker sandbox"]
    remote["RemoteWorker<br/>HTTP + heartbeats"]
    mcpw["McpWorker<br/>stdio MCP servers"]
    queue["QueueWorker<br/>Redis Streams"]
    extra["custom tools<br/>KLAUS_EXTRA_WORKERS"]
  end
  evals["klaus eval<br/>mock workers, scorer"]

  web -- "HTTP + /api/ws" --> api
  api --> db
  api --> agent
  discord --> agent
  discord --> db
  cli --> agent
  mcpc --> registry
  evals --> agent
  agent --> planner
  agent --> policy
  agent --> approvals
  agent --> trace
  policy --> db
  approvals --> db
  agent --> registry
  registry --> inproc
  registry --> code
  registry --> remote
  registry --> mcpw
  registry --> queue
  registry --> extra
  queue -. "XREADGROUP" .-> qw["klaus worker --queue --pool N"]
```

| Piece | What it does |
|---|---|
| `KlausAgent.handle_goal` (`klaus/core/agent.py:157`) | The loop: plan, check policy and approval per step (`agent.py:351`), validate args against the JSON Schema, run (in parallel where steps are independent), retry transient errors, reflect, replan. Budgets on steps, tokens and $. Streams `AgentEvent`s and records one trace per run. |
| `Planner` protocol (`klaus/core/planner.py:221`) | `plan(goal, tools, history, blocked) -> steps`. `OpenAIPlanner` (`planner.py:499`) uses structured outputs; tool results go in a `<tool_results untrusted="true">` user message (`planner.py:150`). `DemoPlanner` (`planner.py:653`) is a keyword rule set for offline use and CI. |
| `tool_allowed` / `policy_for` (`klaus/core/policy.py:125`, `:177`) | Owner vs member, per-action scopes (`read`, `write`, `external`, `money`) and per-workspace allow/deny lists. Default-deny. |
| `TaskHistory` (`klaus/core/history.py:36`) | One SQLite file: users, sessions, tasks with tokens/$/trace id, approvals (`history.py:228`), workspace configs (`history.py:270`). |
| `WorkerRegistry` (`klaus/core/registry.py:225`) | Name -> `Worker`. Imports the built-in workers, MCP servers from `mcp_servers.json`, and custom tools named in `KLAUS_EXTRA_WORKERS` (`registry.py:321`). Drops remote workers whose heartbeats stop. |
| `Worker` ABC (`klaus/workers/base.py:27`) | `name`, `describe()`, `schemas()` (JSON Schema + `x-klaus-scope`), `run(action, **kwargs) -> str`, `health()`. Every execution location implements it. |
| `MemoryStore` (`klaus/core/memory.py:118`) | Facts in SQLite with float32 embeddings; cosine ranking in numpy. OpenAI or hash embedder. |
| Tracing (`klaus/core/tracing.py`) | `klaus.run`, `llm.*` and `tool.*` spans to JSONL; OTLP only if an endpoint is set. |
| Discord bot (`klaus/discord_bot/bot.py`) | Goals from messages, Approve/Deny buttons for the owner, `/klaus setup` (`bot.py:456`) for the per-server workspace config. |
| `klaus` CLI (`klaus/cli.py`) | `run`, `eval`, `trace`, `worker [--queue --pool N]`, `mcp-serve`. |

## One goal through the web console

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as FastAPI /api/ws
  participant K as KlausAgent
  participant P as Planner
  participant T as policy + approvals
  participant W as Worker

  B->>A: {"type":"run","goal":"What is 17 * 23?"}
  A->>A: session, rate limit, task row, workspace config
  A->>K: handle_goal(goal, on_event, policy_for(is_owner, workspace))
  K->>P: plan(goal, visible tools + schemas, history, blocked)
  P-->>K: steps [{worker, action, kwargs, reason, depends_on}]
  K-->>B: plan event
  K->>T: allowed? needs approval?
  T-->>K: yes (or pause for owner, or deny)
  K->>K: validate kwargs (JSON Schema)
  K->>W: run(action, **kwargs)
  W-->>K: result (retry on transient error)
  K-->>B: tool_call / tool_result events
  K->>P: plan(..., history + untrusted results)
  P-->>K: [] (done)
  K-->>A: answer, usage, trace id
  A->>A: store tokens, $ and trace id on the task row
  A-->>B: final {result, latency_ms, cost}
```

Discord and the CLI take the same path with `policy_for(owner, workspace)`; Discord renders approval requests as buttons only the owner can press.

## Deployment

One container (`Dockerfile`, `docker-compose.yml`) runs the web app with the in-process workers and the built console; compose adds Redis for queue mode. `scripts/check_compose.sh` proves it end to end. The code sandbox needs a Docker daemon on the host (rootful today; see the limitations in [README.md](README.md#limitations)).
