# Klaus replan: from side project to a measured agent harness

Klaus is Krishaan's agent platform: an LLM planner running a plan-act-replan loop (`KlausAgent`), tool workers that register themselves with a `WorkerRegistry`, a Discord bot and a web console. The roadmap's goal is to turn it into a measured agent harness: the runtime around a model (tools, context, memory, execution, safety, evaluation), where every improvement is measured on a fixed benchmark, so the resume lines carry real numbers and survive a technical interview.

Source of truth: `KLAUS_ROADMAP.md`. It defines that goal, six rules for every phase (listed below), and phases 0-9. A *pipeline phase* is one unit of work handed to one engine: one prompt, one done-when, one check command, run in order by the build pipeline (which allows 2-6 of them). This file maps the ten roadmap phases onto **six pipeline phases**, in roadmap order, and picks an engine for each. The full phase prompts, done-when and check commands are in `plan.json`; the table under "Phase mapping" summarises each done-when.

**Today's priority (Krishaan, 2026-12-13).** Pipeline phase 1 (roadmap 0 + 1) runs today, and only it. Its prompt puts the eval work first: the suite runs, and `results/baseline-mock.json` and `results/baseline-live.json` are committed and pushed with real measured success, steps, tokens in/out, $ cost and latency per task and in total, before any Docker or CI work. The phase 1 check fails if either file is missing, untracked, missing a per-task or total field, or if the live run shows zero tokens, zero cost, zero latency or `partial: true`. If `OPENAI_API_KEY` fails, the phase is reported as not done rather than passed with mock numbers only. Phase 2 does not start until those files are committed.

**Terms.** An *engine* is the AI coding agent that gets one phase prompt and works in this repo: `claude` (Claude Code), `codex` (OpenAI Codex CLI), `free` (OpenCode on NVIDIA's free hosted models) and `lovable` (hosted React app builder). *Mock workers* (also called mock tools) are `Worker` subclasses in `evals/mock_workers.py` that return scripted outputs, errors and timeouts from each task's fixture. The *mock suite* is the 40-task eval run with the offline demo planner and mock workers: free, repeatable, and it runs in CI. The *live suite* is the same tasks with a real model (`gpt-4o-mini` by default) planning over the same mock tools, plus a few read-only real-tool tasks, capped by `KLAUS_EVAL_BUDGET_USD` (default $2). A *workspace* is the set of channels, repos or folders a user's policy lets tools touch (phase 5 adds per-workspace allowlists). *jarvis* is a different project on this machine; it appears only as evidence of the `free` engine's failures.

## The six roadmap rules (apply to every phase)

1. **Measure before and after.** Every phase reruns the eval and records before/after rows in `results/history.md`. A change that makes numbers worse is reverted or justified in writing.
2. **Keep Krishaan's design.** No restyling rewrites of the planner, worker protocol or Discord flow. Core design changes go to `PROPOSALS.md` (problem, options, recommendation) first.
3. **He must be able to explain it.** Each phase adds an `EXPLAIN.md` section: what changed, why, trade-offs, 5 interview questions with answers from the code.
4. **No made-up numbers.** Every metric comes from a run whose output file is committed under `results/`. If a run wasn't done, say so.
5. **Cheap by default.** Smallest adequate model, mock tools, live runs capped by `KLAUS_EVAL_BUDGET_USD`. Keys only from env vars, never committed.
6. **A check command per phase** that exits 0 only when the done-when is met.

## What exists today (checked against the code on 2026-12-13)

- Branch `cursor/finish-klaus-web-69d7`, PR #1 open. Git identity is set repo-locally (Krishaan). `gh` is logged in, Node/npm, Docker CLI, Java, Chrome and Playwright are installed, and `sudo` works. `OPENAI_API_KEY` is present in the environment.
- Gaps on this machine: the Docker daemon isn't running (needs `sudo dockerd`), the `docker compose` plugin is missing, and `redis-server` is not installed. The phases that need them install or start them first.
- `scripts/check.sh` (ruff, pytest, 6-goal eval, web build, two smoke modes, Docker checks, secret scan) exists but is **untracked**. There is no `make check` and CI runs the steps one by one.
- Workers are **in-process**. "Self-registering" today means `WorkerRegistry.auto_register()` imports the worker modules. There are no heartbeats and no remote workers yet. That matters for roadmap phases 2 and 4.
- The planner is `Planner.plan(goal, tools, history, blocked) -> steps`, with `OpenAIPlanner` (default `gpt-4o`) and the offline `DemoPlanner`. `KlausAgent.handle_goal` runs plan → execute each step through `tool_policy` → replan on failure, streaming `AgentEvent`s. There is no token or cost accounting.

## Architecture (end state)

Krishaan's shapes stay: the `Planner` protocol, the `Worker` ABC (`name`, `describe`, `run`, `health`), policy checked at execution time in `KlausAgent`, the Discord bot building its own agent, and the demo planner for offline runs. Everything new plugs in through **one adapter pattern**: anything that runs somewhere else (a remote process, an MCP server, a queue consumer) is wrapped in a class that implements the `Worker` ABC, so the registry and the agent loop don't change shape.

```
 Discord bot ─┐      Web console (React) ── HTTP/WS ──┐     klaus CLI (run, eval, worker, mcp-serve)
              │                                       ▼                  │
              └──────────────► KlausAgent loop ◄──────┴──────────────────┘
                  plan → act → observe → reflect      budgets (steps/tokens/$), retries+backoff,
                  context clipping + rolling summary, model routing (small vs planning model)
                     │                     │                           │
        Planner (OpenAI | Demo)   tool_allowed(): scopes read/write/   OpenTelemetry spans
        token+cost accounting     external/money, workspace allow-     (run → llm_call, tool_call)
                                  lists, approval gate (Discord        → JSONL traces → run viewer
                                  buttons / web), JSON Schema arg      → cost table per task/user/day
                                  validation before run()
                     │
             WorkerRegistry ── in-process workers (utility, projects, email, web, …, memory, code)
                     ├── RemoteWorker   (HTTP register + heartbeat; dropped after timeout)
                     ├── McpWorker      (tools from any MCP server via the mcp SDK)
                     └── QueueWorker    (Redis Streams: consumer groups, XAUTOCLAIM reclaim,
                                         idempotent task ids, dead-letter stream)
             klaus mcp-serve exposes the registry as an MCP server (policy still applies)

 evals/tasks/*.json (40+ tasks, 5 groups) + mock workers ─► klaus eval ─► results/<date>-<suite>.json
   ─► results/history.md (one before/after row per change) ─► CI gate: mock success may not drop > 5 pts
```

Data flow for one goal: a front end (Discord, web, CLI) calls `KlausAgent.handle_goal` with a policy for that user and workspace. The planner returns structured steps. Each step is validated against the tool's JSON Schema, checked against scopes and allowlists, paused for approval if risky, then executed by a worker (in-process, remote, MCP or queued). Tool output goes back to the planner wrapped as data, clipped or summarized if long. Every LLM call and tool call becomes a span carrying tokens, cost and errors; the run's totals land in SQLite for cost accounting and in the eval report.

### Design decisions Krishaan should be able to defend

- **Measure first.** The eval harness comes before any loop change, so each change gets a before/after row (`results/history.md`). Live numbers use `gpt-4o-mini` at temperature 0 because it's cheap enough to rerun every phase. That model choice is recorded in each results file.
- **Two suites, two jobs.** The mock suite is deterministic and free, so CI can gate on it. But the demo planner is rule-based, so the mock suite mostly tests the harness machinery (validation, budgets, policy, recovery), not the model. Resume numbers come from the live suite. Both are reported, labelled, and never mixed.
- **Adapters, not rewrites.** Remote, MCP and queued workers all implement the `Worker` ABC. The agent loop doesn't know where a tool runs. Any change to the core design goes into `PROPOSALS.md` first (rule 2).
- **Redis Streams over a plain list queue.** Consumer groups give at-least-once delivery. A task held by a killed worker stays pending and another worker reclaims it with `XAUTOCLAIM`. Idempotent task ids (`SET NX` on the result key) make the redelivery safe. That's the "killing a worker doesn't lose the task" guarantee, and it's simple to explain.
- **Policy stays at execution time.** Scopes, allowlists and approvals are all checked where the tool runs, so a prompt-injected plan still can't do anything the policy forbids.
- **Traces as JSONL files.** Spans are written with the OpenTelemetry SDK to local JSONL (OTLP optional via env). Nothing extra to run, and the run viewer and the cost check both read the same files.
- **Feature flags for loop changes.** Each roadmap-3 change is behind a config flag so its effect is an ablation (flag off vs on) on the same tasks, not a guess.

## Phase mapping

| Pipeline phase | Roadmap phases | Why grouped this way | Done when (short; full text in `plan.json`) |
|---|---|---|---|
| 1 | 0 Audit and baseline + 1 Eval harness | Both are measurement infrastructure. Phase 0 is small because CI, check.sh and Docker work already exist. | 40 tasks (8 × 5 groups); mock and live baselines committed with real per-task and total metrics; 5-point CI gate; `docker compose` runs a sample task; CI green. |
| 2 | 2 Tool protocol and MCP | Own phase: schemas, heartbeats and MCP touch the worker contract everything else builds on. | Args validated by JSON Schema; a killed remote worker is dropped within the heartbeat window (tested); MCP tools pass an eval task; eval rerun. |
| 3 | 3 The loop | Own phase: the most reasoning-heavy work, with six separately measured changes: (1) explicit plan/act/observe/reflect with structured output, (2) per-task step/token/$ budgets, (3) retries with backoff plus reflection, (4) parallel independent tool calls, (5) clipping and rolling summaries of context, (6) model routing. | Each change has its own before/after row; the final loop beats baseline live success, or matches it at lower cost. |
| 4 | 4 Distributed runtime + 5 Observability | Queue tasks and spans share the same task ids; the load test also needs the timing data. | Killing a worker mid-task loses nothing (real Redis); load test for 1/2/4 workers committed; every eval run has an OTel trace and cost table. |
| 5 | 6 Safety and HITL + 7 Memory | Both add workers (code sandbox, memory) and new eval groups through the same policy layer. HITL = human in the loop (approval gates). | Sandbox-escape suite passes on real Docker; approvals pause/resume/deny/timeout tested; injection resistance beats baseline; memory recall@k committed. |
| 6 | 8 Pilot readiness + 9 Write-up | Docs, onboarding and the final numbers check. | Fresh clone to custom tool in < 15 min (scripted); every number in README and resume notes links to a committed results file. |

The stretch Kaggle adapter (a wrapper that runs Klaus as the agent harness for the Kaggle "Physical-Engineering's Last Exam" competition) is **not** in `plan.json`. Per the roadmap it starts only after phase 9 passes, and only after reading the competition's rules on external tools and models.

## Engine choice

Rubric per phase: Total = 2a + b + c + d. a = capability fit, b = cost to Krishaan, c = runs unattended on this Linux machine, d = output testable here. Ties go to the cheaper engine.

Scores that hold across all phases, and why:

- **claude**: b = 3 (plan credit; earlier Klaus phases cost $1.22-2.50, so these larger phases probably cost $3-8 each). c = 5 (finished every Klaus phase here, including the one `free` died on). d = 5.
- **codex**: b = 3 (Krishaan's OpenAI plan terms are unclear, so I scored it the same as claude rather than guessing either way). c = 4 (installed at `~/.local/bin/codex`, runs headless with `codex exec`, but it hasn't completed a phase on this machine yet). d = 5.
- **free**: b = 5. c = 2: three of its three runs on this machine died with `UnknownError` before writing code (klaus phase 3, jarvis phase 1 twice). d = 4 (same machine, but it's weaker on long debugging loops, so it's less likely to get its own failing checks green).
- **lovable**: a = 1 in every phase, because every phase is mostly back-end, eval, runtime or docs work, and the only UI (the run viewer) is a page inside the existing Vite console in this repo, not a standalone Lovable app. b = 4 (credits already paid for). c = 1 (hosted and interactive). d = 1 (its output lives in Lovable's cloud and can't be checked by this repo's tests).

| Phase | Engine | a | b | c | d | Total |
|---|---|---|---|---|---|---|
| 1 Baseline + eval harness | **claude** | 5 | 3 | 5 | 5 | **23** |
| | codex | 4 | 3 | 4 | 5 | 20 |
| | free | 2 | 5 | 2 | 4 | 15 |
| | lovable | 1 | 4 | 1 | 1 | 8 |
| 2 Tool protocol + MCP | **claude** | 5 | 3 | 5 | 5 | **23** |
| | codex | 4 | 3 | 4 | 5 | 20 |
| | free | 2 | 5 | 2 | 4 | 15 |
| | lovable | 1 | 4 | 1 | 1 | 8 |
| 3 The loop | **claude** | 5 | 3 | 5 | 5 | **23** |
| | codex | 4 | 3 | 4 | 5 | 20 |
| | free | 1 | 5 | 2 | 4 | 13 |
| | lovable | 1 | 4 | 1 | 1 | 8 |
| 4 Runtime + observability | **claude** | 5 | 3 | 5 | 5 | **23** |
| | codex | 4 | 3 | 4 | 5 | 20 |
| | free | 2 | 5 | 2 | 4 | 15 |
| | lovable | 1 | 4 | 1 | 1 | 8 |
| 5 Safety + memory | **claude** | 5 | 3 | 5 | 5 | **23** |
| | codex | 4 | 3 | 4 | 5 | 20 |
| | free | 2 | 5 | 2 | 4 | 15 |
| | lovable | 1 | 4 | 1 | 1 | 8 |
| 6 Pilot + write-up | **claude** | 4 | 3 | 5 | 5 | **21** |
| | codex | 4 | 3 | 4 | 5 | 20 |
| | free | 3 | 5 | 2 | 4 | 17 |
| | lovable | 1 | 4 | 1 | 1 | 8 |

Choices, one line each:

1. **claude**: 40 tasks, mock workers, scorer, token accounting and compose all cross the agent, planner and CI. Multi-file Python with Docker work is claude's strongest fit.
2. **claude**: changes the worker contract, adds a heartbeat reaper and two MCP directions, with concurrency tests that need careful debugging.
3. **claude**: six measured loop changes, each needing live eval runs and judgment about regressions. That's long reasoning, which is free's weakest area.
4. **claude**: Redis Streams semantics, a kill-a-worker test, a load test, OTel spans and a console page with a phone-size screenshot check.
5. **claude**: a Docker sandbox with an escape test suite, an approval gate across agent, Discord and web, and an embedding store plus recall@k eval. The security stakes are high.
6. **claude** (21) beats codex (20) by one point on track record here (c), and both beat free (17). The phase is mostly docs, but the "every number links to a results file" check and the fresh-clone script punish made-up or stale numbers, so fit still matters.

I'm one of the candidates. The scores come out claude-heavy because `free` has failed every run on this machine and codex's cost and unattended record are unknown, not because of preference. If Krishaan confirms codex is $0 on his plan, codex's b goes to 5: it totals 22 in phases 1-5, still one point behind claude's 23, and wins phase 6 (22 vs 21). So phase 6 would switch to codex and phases 1-5 stay with claude.

## Check commands (what "done" means)

Every phase check is `make check && bash scripts/check_pN.sh` plus a few inline assertions that don't depend on the engine-written script. `make check` runs `scripts/check.sh` (lint, tests, mock eval with the 5-point gate, web build, smoke tests, Docker checks, secret scan). `scripts/ci_green.sh` (built in phase 1) waits for the GitHub Actions run on the pushed HEAD and fails unless it's green; every later phase check calls it. Each phase also appends to `results/history.md` and `EXPLAIN.md`, and the checks look for both. Phase 1's inline assertion reads both baseline JSON files itself: they must be tracked by git, have at least 40 task rows each with `id, group, success, steps, tokens_in, tokens_out, cost_usd, latency_s`, and a summary with totals and p50/p95; the live summary must name its model, not be partial, and show tokens, cost and per-task latency above zero. `ci_green.sh` runs last, so a missing push fails the check only after the results checks have passed.

## Risks

- **Pushing to GitHub.** The "CI is green" done-when means each phase pushes the feature branch `cursor/finish-klaus-web-69d7` (never `main`, never force-push). That updates PR #1, which is public. Krishaan should be OK with that before phase 1 runs.
- **Demo-planner numbers mean little.** The mock suite measures the harness, not the model. Resume claims must come from the live suite. The write-up phase checks that every number links to a results file.
- **Live eval cost and variance.** `gpt-4o-mini` at temperature 0 is still not fully deterministic. Phase 3 runs each live configuration at least twice and reports the range. The budget cap is enforced in code and tested. Expected spend is well under $1 per full live run, but that's an estimate until phase 1 measures it.
- **Phase 3 may not beat baseline.** The roadmap's done-when requires the final loop to beat baseline on success or on cost at equal success. If it doesn't, the check fails, and rule 1 says revert or justify in writing. That's a human decision, not something to paper over.
- **Big phases may run out of turns.** Phases 4 and 5 each cover two roadmap phases. Earlier runs here ran out of turns twice and finished on a second attempt. Prompts tell the engine to commit after each sub-step and to read `results/history.md` and `git log` first, so a rerun picks up where the last one stopped.
- **Docker and Redis on this box.** The daemon must be started with `sudo dockerd` and the compose plugin installed. Sandbox-escape tests are only as good as the Docker flags, and they run as root here. That's a documented limitation, not a production claim.
- **Approvals without a real Discord server.** The end-to-end approval test drives the Discord `View` callback and the web approve endpoint with fake interactions. A real-guild check stays a manual step for Krishaan.
- **Engine-written checks.** Each `check_pN.sh` is written by the engine it judges. The inline assertions in `plan.json` and the per-phase "must check" lists in the prompts are there to limit that, but Krishaan should read each new check script once.
- **Untracked planning files.** `CLAUDE.md`, `PLAN.md`, `plan.json`, `PLAN_REVIEW.md`, `BUILDLOG.md` and `.build/` are untracked. Phase 1 commits `KLAUS_ROADMAP.md` and `scripts/check.sh` only, and never `.env`.
