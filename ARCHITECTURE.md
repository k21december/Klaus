# How Klaus works today

Read from the code on 2026-12-13 (branch `cursor/finish-klaus-web-69d7`). This describes what exists, not the roadmap's end state.

## Components

```mermaid
flowchart LR
  subgraph frontends[Front ends]
    discord["Discord bot<br/>klaus/discord_bot/bot.py"]
    web["Web console (React)<br/>web/src"]
    cli["klaus CLI<br/>klaus/cli.py"]
  end
  api["FastAPI + WebSocket<br/>klaus/web/app.py"]
  db[("SQLite: users, sessions, tasks<br/>klaus/core/history.py")]
  agent["KlausAgent<br/>klaus/core/agent.py"]
  policy["tool_policy<br/>klaus/core/policy.py"]
  planner["Planner<br/>OpenAIPlanner | DemoPlanner<br/>klaus/core/planner.py"]
  registry["WorkerRegistry<br/>klaus/core/registry.py"]
  workers["In-process workers<br/>utility, email, notion, agenda,<br/>web, ubereats, projects, jobs"]
  evals["klaus eval<br/>evals/ (mock workers, scorer)"]

  web -- "HTTP + /api/ws" --> api
  api --> db
  api --> agent
  discord --> agent
  cli --> agent
  evals --> agent
  agent --> planner
  agent --> policy
  agent --> registry
  registry --> workers
```

| Piece | What it does |
|---|---|
| `KlausAgent.handle_goal` (`klaus/core/agent.py:79`) | The loop: plan, check policy, execute, replan. Streams `AgentEvent`s to an optional callback. Returns the answer string. |
| `Planner` protocol (`klaus/core/planner.py`) | `plan(goal, tools, history, blocked) -> steps`. `OpenAIPlanner` asks a chat model for a JSON array of steps; `DemoPlanner` is a keyword rule set for offline use. `build_planner` (`planner.py:127`) picks one from `KLAUS_PLANNER` and whether `OPENAI_API_KEY` is set. |
| `tool_policy` (`klaus/core/policy.py`) | `(worker, action) -> bool`. Owner: everything. Anyone else: only `PUBLIC_TOOLS` (`policy.py:25`), default-deny. |
| `WorkerRegistry` (`klaus/core/registry.py`) | Name -> `Worker` map. `list_all()` gives the planner its tool list; `snapshot()` adds health for the console. |
| `Worker` ABC (`klaus/workers/base.py`) | `name`, `describe() -> {action: description}`, `run(action, **kwargs) -> str`, `health()`. |
| Web app (`klaus/web/app.py`, `klaus/web/runner.py`) | Owner login with session cookies, optional public signups, rate limit, task history, and a WebSocket that streams one goal's events. |
| Discord bot (`klaus/discord_bot/bot.py`) | Builds its own `KlausAgent`. Owner is `DISCORD_OWNER_ID`. Outlook briefs use a separate intent parser (OpenAI or keywords). |
| `klaus` CLI (`klaus/cli.py`) | `klaus run "<goal>"` (non-owner policy unless `--owner`) and `klaus eval`. In docker compose it stands in for Discord. |

## How workers register

There is no network handshake. `WorkerRegistry.auto_register()` (`registry.py:126`) imports a fixed list of modules (`registry.py:133`) in the same process and registers each module's `worker` singleton. A module that fails to import is recorded in `_errors` and shown as `unavailable` in the console, so a broken worker is visible rather than silently missing.

Plainly: **there are no heartbeats, no remote workers, no capability versioning and no deregistration.** A worker is alive as long as the Python process is. Health is whatever `worker.health()` returns when the console asks. Roadmap phase 2 adds remote workers as `Worker` subclasses that talk to another process, so the registry and loop keep their shape.

## The planner loop

`handle_goal` (`agent.py:79`):

1. Ask the planner for steps, giving it only the tools the policy allows (`_visible_tools`, `agent.py:320`), the history so far (tool results clipped to 2000 chars) and the `blocked` list.
2. For each step, **check the policy right before running it** (`agent.py:174`). A denied step is recorded as an error, its action is blocked, and the loop replans. This holds even if the planner proposes a tool it was never shown (an injected or confused plan).
3. Run the step (`_execute_step`, `agent.py:232`). `ValueError`/`RuntimeError` from a worker is a tool error. `NotImplementedError` is `unavailable`. Any other exception (a timeout, a crash) is retried up to `MAX_RETRIES_PER_STEP = 3` times in place (`agent.py:283`).
4. On error or unavailable, add `(worker, action)` to `blocked` (`agent.py:219`) and replan. A blocked action can't be called again in this goal, **even with different arguments**.
5. When a plan's steps all succeed, replan anyway. The planner returns `[]` when the goal is done.
6. Stop at `MAX_ITERATIONS = 8` executed steps or 8 planning rounds (`agent.py:107`).
7. The answer is `_render(history)` (`agent.py:228`): the successful tool outputs and the failures joined together. There is no separate "final answer" written by the model.

## One goal through the web console

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as FastAPI /api/ws
  participant K as KlausAgent
  participant P as Planner
  participant T as tool_policy
  participant W as Worker

  B->>A: {"type":"run","goal":"What is 17 * 23?"}
  A->>A: check session, rate limit, create task row
  A-->>B: task {task_id}
  A->>K: handle_goal(goal, on_event, policy_for(is_owner)) in a thread
  K-->>B: planner {name, model}
  K->>P: plan(goal, visible tools, history=[], blocked=[])
  P-->>K: [{worker: utility, action: calculate, kwargs: {expression: "17 * 23"}}]
  K-->>B: plan {round 1, steps}
  K->>T: allowed("utility","calculate")?
  T-->>K: yes
  K-->>B: tool_call {n:1}
  K->>W: run("calculate", expression="17 * 23")
  W-->>K: "17 * 23 = 391"
  K-->>B: tool_result {status: success}
  K->>P: plan(goal, tools, history=[result], blocked=[])
  P-->>K: []
  K-->>A: "17 * 23 = 391"
  A->>A: store result on the task row
  A-->>B: final {task_id, result, latency_ms}
```

Discord follows the same agent path without events: `bot.py:341` calls `agent.handle_goal(user_query, tool_policy=policy_for(owner))` and posts the returned string. The CLI does the same with `policy_for(--owner)`.

## Deployment

One container (`Dockerfile`, `docker-compose.yml`) runs the web app with the in-process workers and the built console. The `klaus` CLI is installed in the image, so `docker compose exec klaus klaus run "<goal>"` runs a goal without Discord. `scripts/check_compose.sh` proves this end to end.
