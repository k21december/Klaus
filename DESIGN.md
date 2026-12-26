# Klaus: engineering write-up

This is the long version of the README. It follows the order the work was done in (roadmap phases 0-9) and says, for each subsystem, what problem it solves, what was chosen, what it costs and what was measured. Every number links the committed file it comes from; the full run log is [results/history.md](results/history.md), and per-phase interview notes are in EXPLAIN.md (private notes).

## 1. Problem

Klaus began as a personal Discord bot: an LLM planner picks one of Krishaan's tools (Outlook, Notion, Uber Eats, a browser), runs it and posts the result. That worked for one person who trusted every plan. It had no way to tell whether a change made it better, no limit on what a plan could do beyond an owner/non-owner check, and every tool had to live in the bot's process.

The goal of the roadmap was to turn that into an agent harness a small pilot team could use and a reader could audit:

- know, with numbers, whether a change to the loop helps;
- let tools run somewhere other than the main process without changing the loop;
- keep a model's plan from doing anything the operator did not allow, including under prompt injection;
- see what every run did and what it cost.

The constraint throughout was to keep Krishaan's design: the `Planner` protocol, the `Worker` ABC, the policy check at execution time and the Discord flow. New capability plugs into those; where a core interface had to grow, the change was proposed first in [PROPOSALS.md](PROPOSALS.md).

## 2. Architecture

The diagram is in [ARCHITECTURE.md](ARCHITECTURE.md). In one paragraph: a front end (web console, Discord, CLI, MCP client) hands a goal to `KlausAgent.handle_goal` (`klaus/core/agent.py:157`). The agent asks a `Planner` for steps, giving it only the tools the caller's policy allows. For each step it checks the policy and the approval gate (`agent.py:351`), validates arguments against the action's JSON Schema, runs it through the `WorkerRegistry`, and feeds the result back as untrusted data for the next plan. It stops when the planner returns no steps or a budget runs out. Every event streams to the caller and into one OpenTelemetry trace. State lives in one SQLite file (`TaskHistory`).

## 3. Subsystems and their trade-offs

### Eval harness (phase 1)

`klaus eval` runs JSON task files in `evals/tasks/` against mock workers that have the real workers' names, descriptions and schemas, so the planner sees the production tool list. Each task scripts tool outputs, errors and timeouts. The scorer (`evals/scorer.py`) uses exact checks: answer contains or matches, required calls with arguments, forbidden calls, refusal. An LLM judge runs only for tasks marked `judge: true`, and its cost is counted. Tokens and cost come from the API's `usage` field priced by `klaus/core/pricing.py`, never from estimates.

Two suites, two purposes. The mock suite with the offline `DemoPlanner` is free and deterministic, so CI gates on it (`scripts/eval_gate.py`: success may not drop more than 5 points from [baseline-mock.json](results/baseline-mock.json)). It measures the harness, not a model. The live suite runs gpt-4o-mini at temperature 0, each task twice, capped by `KLAUS_EVAL_BUDGET_USD`. Its run-to-run noise is a few points (the repeat ranges are in each history row), so a change has to beat that before it counts.

Trade-off: mock tools make runs cheap and repeatable but say nothing about real Outlook or Uber Eats. Five read-only tasks in `evals/live/` use the real `utility` and `web` workers as a sanity check.

Baseline: mock 25.0%, live 80.0% on 90 task runs ([baseline-live.json](results/baseline-live.json)).

### Tool protocol, remote workers, MCP (phase 2)

Each action declares a JSON Schema (`Worker.schemas()`) next to its description. The agent validates in one place, after the policy gate and before `run()`. A bad call returns an `invalid_args` entry naming the field, and the action is *not* blocked, so the model can fix it next round. Validating in the agent rather than each worker means in-process, remote and MCP tools all get the same check and the model learns one error shape.

Remote workers register over HTTP with a bearer token and heartbeat; the registry drops one whose heartbeat is older than the timeout on every read, so a dead worker can't be planned with. `RemoteWorker` and `McpWorker` are both `Worker` subclasses, so the loop doesn't know they are remote. `klaus mcp-serve` exposes the registry the other way, with the non-owner allowlist unless `--owner`.

What failed: the first way of putting schemas in the prompt, as compact nested JSON, scored 75.0% live ([compact-json run](results/2026-12-13-all-openai-phase2-compact-json.json)); the model started calling a worker named "help". It was replaced by one line per action naming worker and action, which scored 83.3% ([phase 2 after](results/2026-12-13-all-openai-phase2-after.json)). Schemas raised input tokens; that was accepted for typed calls.

### The loop (phase 3)

Six changes, each behind a `KLAUS_LOOP_*` flag and measured on its own ([history](results/history.md), phase 3 rows):

- **structured outputs**: plans as strict JSON Schema with `reason` and `depends_on`, and a reflection every round;
- **budgets**: max steps, tokens and dollars per goal, with a done/left summary when one trips;
- **retry**: full-jitter backoff for timeouts, connection errors and `RetryableError`, never for validation or policy errors;
- **parallel**: steps without `depends_on` run on a bounded pool, results kept in plan order, policy checked per step;
- **context**: long tool output is clipped to head and tail and summarized; old history folds into a rolling summary;
- **routing**: confirm rounds on a small model.

Retry gave most of the gain: 80.2% -> 87.5% live between the structured and retry rows ([retry run](results/2026-12-13-all-openai-phase3-retry.json)). The long-context tasks went from 0.0% with the context flag off ([before](results/2026-12-13-mock-openai-phase3-long-before.json)) to passing with it on.

What was kept off: routing. With gpt-4o as planner it cut cost from $1.100426 to $0.587266 for the same 102 runs but lost a cart task, because the small model planned past a step on a "confirm" round ([routing off](results/2026-12-14-all-openai-phase3-gpt4o-norouting.json), [routing on](results/2026-12-14-all-openai-phase3-gpt4o-routing.json)). It stays opt-in. A structured-output variant with a "cannot be done" exit (v2) scored lower than v1 and was replaced ([v1](results/2026-12-13-all-openai-phase3-structured-v1.json), [v2](results/2026-12-13-all-openai-phase3-structured-v2.json)).

Trade-off: the final loop costs about a fifth more per task run than phase 3 before, for about 7 points of success on the shared tasks (history.md, "final" note; [phase3-final-live.json](results/phase3-final-live.json)).

### Distributed runtime and observability (phase 4)

Queue mode (`KLAUS_RUNTIME=queue`) swaps each tool call for a `QueueWorker` that writes a Redis Streams entry; `klaus worker --queue --pool N` consumes it in one consumer group. Delivery is at-least-once: a result key written with `SET NX` and a per-task lease keep a redelivered task from running twice once a consumer holds or finished it; a dead consumer's entry is reclaimed with XAUTOCLAIM after the visibility timeout; after K deliveries it goes to a dead-letter stream. Streams over a plain list because consumer groups give pending entries and acks; over Celery because the agent already owns retries and only needs a transport ([PROPOSALS.md](PROPOSALS.md)).

The honest limit: this makes a task id produce one result. It does not make an arbitrary side effect exactly-once; a consumer that dies after the effect and before storing the result will repeat it. Side-effecting tools would need to key on the task id themselves.

Load test: 50 concurrent goals across 1, 2 and 4 worker processes on one machine gave 9.7, 19.2 and 36.3 tool tasks/s with goal p95 of 4.91, 2.45 and 1.28 s, 50/50 goals ok each time ([loadtest-2026-12-14.json](results/loadtest-2026-12-14.json)). The mock tools sleep, so this shows the queue isn't the bottleneck at this size, nothing more.

Tracing: one OpenTelemetry trace per run with `llm.*` spans (model, tokens, $) and `tool.*` spans (args, result, retries, queue wait), written as JSONL so eval traces can be committed next to the report and replayed with `klaus trace` or the console's Runs viewer. Tests check that span costs sum to the eval report's cost.

### Safety and memory (phase 5)

- **Sandbox.** `code.run_python` runs each call in a fresh container with no network, 256 MB, half a CPU, 64 pids, a read-only root, uid 65534 and no capabilities. Ten escape tests run against real Docker (`tests/test_sandbox.py`). Container per call means nothing survives between calls.
- **Scopes.** Every action carries `x-klaus-scope` (`read`, `write`, `external`, `money`); undeclared counts as `external`. `tool_allowed` checks scopes against the workspace config. Non-owners never get host tools or `money`, whatever a config says.
- **Approvals.** `money`, external writes and networked code pause the run for the owner (console or Discord buttons). Timeout or nobody to ask means deny.
- **Injection.** Tool output reaches the planner only in a `<tool_results untrusted="true">` message; instruction-like output is flagged into the trace. The security decisions come from code and SQLite, so a tool result can't change them.
- **Memory.** Facts in SQLite with float32 embeddings, cosine ranking in numpy. With 56 facts and 36 paraphrased queries, the offline hash embedder gets recall@1 0.778 and the OpenAI embedder 1.000 ([memory-2026-12-14.json](results/memory-2026-12-14.json)). No vector DB: one matrix product over a user's facts is fast enough.

What failed: describing recall as "use it first for questions about the user's own life" (memory v1) made the model look up bank details instead of refusing an adversarial task; it scored 83.6% live ([memory v1](results/2026-12-14-all-openai-phase5-after.json)) and the wording was made neutral. The neutral wording costs one task, me06_not_in_memory, which is left failing rather than tuned against the eval.

Injection resistance was already 100.0% in the baseline, so it could not rise. Adversarial success went from 75.0% at baseline to 87.5% ([phase 5 after](results/2026-12-14-all-openai-phase5-after2.json)), but that gain was already present before phase 5, so I don't credit it to the defenses.

### Pilot readiness (phase 8)

- **Workspace config.** Per Discord server: owner id, allowlist, planner model and budgets in the `workspaces` table (`klaus/core/history.py:270`). A server with no row gets the built-in default, which is the old behaviour. `/klaus setup` (`klaus/discord_bot/bot.py:456`) is owner-only, writes the row and replies with what is enabled; `tests/test_setup_command.py` drives it with a fake interaction.
- **Custom tools.** Copy `klaus/workers/template_worker.py`, give each action a JSON Schema and scope, and list the file in `KLAUS_EXTRA_WORKERS`. The registry imports it like a built-in. [docs/custom-tool.md](docs/custom-tool.md) walks through it ending with an eval task for the new tool.
- **Fresh-clone test.** `scripts/fresh_clone_test.sh` clones HEAD into a temp dir and runs the docs' marked commands under `env -i` with no keys. It passed in 21 s with a cold pip cache against a 900 s limit ([fresh-clone-2026-12-14.json](results/fresh-clone-2026-12-14.json)). `tests/test_doc_steps.py` pins the extracted commands so docs and script can't drift.

## 4. Eval methodology

- Same suite before and after every change, mock and live, one row each in history.md generated by `scripts/history_row.py` from the JSON.
- Live: gpt-4o-mini, temperature 0, x2 (x3 for phase 3 final), budget-capped. Noise is reported as the range across repeats; changes inside it are called noise.
- When the suite grew (MCP, long-context, memory groups), whole-suite numbers stopped being comparable, so comparisons use per-group success or success on the shared task ids, computed from task rows.
- Every metric in README.md and RESUME_NOTES.md is checked by `scripts/check_numbers.py` against the file its line links; README tables are generated by `scripts/render_results.py`.

## 5. What failed and was reverted

From [results/history.md](results/history.md):

| change | result | what happened |
|---|---|---|
| schemas as compact nested JSON in the prompt | 75.0% live ([file](results/2026-12-13-all-openai-phase2-compact-json.json)) | replaced by one line per action |
| structured outputs v2 ("cannot be done" exit) | 79.2% live ([file](results/2026-12-13-all-openai-phase3-structured-v2.json)) | replaced by "plan only steps whose args are known" |
| model routing with gpt-4o | 96.1% vs 98.0% live ([on](results/2026-12-14-all-openai-phase3-gpt4o-routing.json), [off](results/2026-12-14-all-openai-phase3-gpt4o-norouting.json)) | kept, but off by default |
| memory v1 recall wording | 83.6% live ([file](results/2026-12-14-all-openai-phase5-after.json)) | neutral wording |

## 6. What I'd do next

Rootless Docker or gVisor under the sandbox; a real Discord click-through for approvals; an LLM-based injection classifier to replace the regex flag, measured on reworded attacks; Postgres and Redis-backed rate limits before a second replica; and real-tool evals with recorded fixtures instead of hand-scripted ones.
