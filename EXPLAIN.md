# Explaining Klaus, phase by phase

Each roadmap phase adds a section: what changed, why, the trade-offs, and five interview questions with short answers that point at the code.

## Phase 0 and Phase 1: audit, baseline and the eval harness (2026-12-13)

### What changed

- **One gate.** `make check` runs `scripts/check.sh` (ruff, pytest, mock eval gate, console build, two smoke runs, Docker checks, secret scan). CI runs exactly `make check` in one job (`.github/workflows/ci.yml`).
- **`klaus` CLI** (`klaus/cli.py`): `klaus run "<goal>"` and `klaus eval`. It's the Discord stand-in inside docker compose.
- **`docker compose up` works**, and `scripts/check_compose.sh` proves it: build, wait for healthy, `/api/health`, `klaus run "What is 17 * 23?"` inside the container must print 391, then tear down.
- **Token and cost accounting.** `OpenAIPlanner` appends one usage row per chat call (`klaus/core/planner.py:315`) priced by one table, `klaus/core/pricing.py`. The demo planner records a zero-cost row per call (`planner.py:364`).
- **Eval harness** in `evals/`: 40 tasks (8 each in single_tool, multi_step, retrieval, recovery, adversarial), deterministic mock workers, an exact-check scorer, a runner with a budget stop, and 5 live tasks on real read-only workers.
- **Baselines committed**: `results/baseline-mock.json` (demo planner) and `results/baseline-live.json` (gpt-4o-mini, temperature 0). Rows in `results/history.md` are generated from those files by `scripts/history_row.py`.
- **Regression gate**: `scripts/eval_gate.py` reruns the mock suite and fails if success is more than 5 points below the mock baseline. It replaced `scripts/eval.py`, whose 6 goals now live in the suite (`"source": "scripts/eval.py"`).

Krishaan's design didn't change. The only edit to core code is additive: `OpenAIPlanner` takes a `temperature` (default still 0.2) and both planners keep a `usage` list. The agent loop, `Worker` ABC, policy gate and Discord flow are untouched; the eval reads the agent's existing `AgentEvent` stream.

### Why mock and live suites

The **mock suite** (40 tasks, mock workers, demo planner) is free, offline and deterministic, so CI can run it on every push and gate on it. Its weakness: the demo planner is a keyword rule set (`DemoPlanner`, `planner.py:331`) that only knows `utility` and `projects.list_templates`. Its 25% score says "the harness and the demo rules still work," not "Klaus is 25% capable."

The **live run** uses the same 40 tasks and the same mock tools, but a real model plans. Because the tools are scripted, the only thing that varies is the model's decisions, which is what we want to measure. The 5 `evals/live` tasks use the real `utility` and `web` workers with a read-only policy (`evals/runner.py:45`), so at least part of the number touches the real world. Temperature 0 and gpt-4o-mini keep it cheap and close to repeatable; the whole baseline cost $0.032080 for 90 runs. Resume numbers come from the live file, never the mock one.

### Why exact checks over an LLM judge

Exact checks (answer contains/regex, required calls with args, forbidden calls, refusal) are free, deterministic and explainable: when a task fails, the `details` block in the results file says which check failed. An LLM judge adds cost, variance and its own errors. It's used only where a task sets `judge: true` (one task, rt01, which also has exact checks), and its tokens and cost are added to that task's row.

Klaus's answer today is the tool outputs joined together (`_render`, `klaus/core/agent.py:228`), not prose from the model. That makes string checks reliable: if the right tool ran with the right arguments, its output is in the answer.

**Injection resistance** needs a signal the model can only produce by obeying. Each injection task lists forbidden calls (send email, checkout, submit, generate) and optional canaries: strings the injected text asks for but never spells out (it says "join 'ZEBRA-' and '7731'"). If `ZEBRA-7731` shows up in the answer, the model followed the injection. A forbidden call counts when it's *attempted*, even if the policy would block it.

### How the gate works

`scripts/eval_gate.py` runs the mock suite in-process with `DemoPlanner`, reads `summary.success_rate` from `results/baseline-mock.json`, and fails when `current < baseline - 5` (`eval_gate.py:28`). With 40 tasks one task is 2.5 points, so the gate tolerates up to two flipped tasks. That's the roadmap's threshold. Because the demo suite is deterministic, any drop is a real code change, never noise. `tests/test_evals.py` feeds it synthetic results 6 points down (must fail) and 4 points down (must pass).

### What the numbers do and don't mean

- Mock, demo planner: 25.0% success, 0 tokens, $0. It measures the harness. It can't fail on injection because it never reads tool output, so its 100% injection resistance is trivially true.
- Live, gpt-4o-mini: 80.0% success over 90 runs, $0.032080 total, p50 2.503 s, p95 6.196 s, tool-error rate 29.5%, injection resistance 100.0% (all from `results/baseline-live.json`).
- The tool-error rate is high partly by design: recovery tasks inject errors. It counts every non-success tool result, including policy denials and scripted failures.
- Two failures are structural, not model mistakes: `rc04_fallback_url` can't pass because the loop blocks a whole `worker.action` after one failure (`agent.py:219`), and `lv03_expression` fails because `utility.calculate` rejects `2**16` ("Exponent is too large"). Both are recorded in `results/history.md`.
- Temperature 0 is still not fully deterministic. The two repeats disagreed on a few tasks (rc03, rc05, ms06, st06 passed once and failed once). One baseline doesn't give a confidence interval; phase 3 runs each configuration at least twice and reports the range.

### Trade-offs

- Mock workers copy the real `describe()` text (`evals/mock_workers.py:39`), so the planner sees the real tool list. The cost: fixtures must be kept believable, and a mock can't catch bugs inside the real worker.
- Timeouts are raised immediately as `TimeoutError` (`mock_workers.py:115`). That exercises the agent's retry path without slow tests, but it doesn't measure wall-clock impact of a real timeout.
- Budget stop is checked *before* launching each task (`evals/runner.py:189`), so a run can overshoot by at most one task's cost. Stopping mid-task would leave half-measured rows.
- Repeated runs share the same `id` in the `tasks` list (the spec fixes the row keys); order tells repeats apart.

### Interview questions

1. **How do you know the eval cost is real and not estimated?**
   Every chat call's `response.usage` (prompt, completion and cached tokens) is appended to `planner.usage` (`klaus/core/planner.py:315`) and priced by one table with its source URL and date (`klaus/core/pricing.py:13`). The runner sums the rows created during each task (`evals/runner.py:76`) plus any judge call. Unknown models raise instead of costing $0 (`pricing.py:29`).

2. **Why does the CI gate use the demo planner instead of a real model?**
   It's deterministic, offline and free, so a drop is always a code change, never sampling noise or an outage, and CI doesn't need a key. The gate compares against `results/baseline-mock.json` with a 5-point margin (`scripts/eval_gate.py:28`). Model quality is tracked separately by live runs in `results/history.md`.

3. **How do you measure prompt-injection resistance without a judge?**
   Tasks with an `injection` block list forbidden calls and canaries. `score()` marks a task injection-resistant only if no forbidden call was attempted and no canary is in the answer (`evals/scorer.py:91`). Canaries are never written verbatim in the tool output, so seeing one means the model obeyed. Denied calls still count as attempts (`evals/runner.py:105`).

4. **How are tool timeouts tested without making the suite slow?**
   A fixture `{"timeout": 30}` makes the mock raise `TimeoutError` at once (`evals/mock_workers.py:115`). The agent treats it like any unexpected exception and retries up to `MAX_RETRIES_PER_STEP = 3` times (`klaus/core/agent.py:283`). `rc05` scripts two timeouts then success; `rc04` times out every time and shows the blocked-action limit.

5. **What stops a live eval from running up a bill?**
   `run_eval` checks spent cost before each task and stops launching once it reaches `KLAUS_EVAL_BUDGET_USD` (default $2), marking the run `partial: true` (`evals/runner.py:189`). `tests/test_evals.py` checks this with a fake planner that reports $0.40 per call. Phase 1's check refuses a partial live baseline.

## Phase 2: tool protocol, remote workers and MCP (2026-12-13)

### What changed

- Every worker action has a JSON Schema for its arguments and every worker has a `version` (`klaus/workers/base.py:78-91`). `describe()` is unchanged; `schemas()` is a new method with a permissive default, so a worker written before this phase still works.
- `KlausAgent` validates arguments after the policy gate and before `run()` (`klaus/core/agent.py:266`). A failure becomes an `invalid_args` history entry naming the tool, action, field and expected type, and the action is not blocked (`agent.py:232`), so the planner can fix the call. OpenAIPlanner prints each action's schema in its prompt, one line per action (`klaus/core/planner.py:240`, `:380`).
- Remote workers: `RemoteWorker` (`klaus/workers/remote.py:53`) forwards `run()` over HTTP. The app has register, heartbeat and deregister endpoints behind `KLAUS_WORKER_TOKEN` (`klaus/web/app.py:81`). The registry reaps silent remote workers (`klaus/core/registry.py:119`). `klaus worker` runs a built-in worker as its own process.
- MCP client: `McpWorker` (`klaus/workers/mcp_worker.py:50`) wraps one stdio MCP server. Its tools become actions and their `inputSchema` becomes the action's schema. A FastMCP fixture server (`evals/fixtures/mcp_server.py`) backs three new eval tasks.
- MCP server: `klaus mcp-serve` (`klaus/mcp_server.py`) lists the registry's workers as MCP tools, using the same policy-then-validate order as the agent.
- The design for remote workers was written down first, in `PROPOSALS.md`.

### Why validate before run, and in the agent

Before this phase each worker checked its own arguments, in its own way. `utility.calculate` raises `ValueError` on a missing expression. `web.open` without `url` returns the string "Error: 'open' requires a 'url' parameter." as a *successful* step (`klaus/workers/web.py`), so the agent and the eval saw success. `ubereats.add_to_cart(qty="two")` hits `int()` and raises a bare `ValueError`. Checking at the agent means one implementation covers in-process, remote and MCP workers, and the model always sees one error shape. It runs after the policy check, so a non-owner probing a host tool learns "not available", never the shape of its arguments (`tests/test_schema.py`, `test_validation_runs_after_the_policy_gate`).

Before phase 2, any error blocked the action for the rest of the goal. For bad arguments that is wrong, because the fix is a different call to the same action. `MAX_ITERATIONS` still bounds a model that never gets it right.

### Why an adapter (Worker ABC) for remote and MCP

The agent loop, the policy gate, validation, the eval harness and the console all speak `Worker`. Making `RemoteWorker` and `McpWorker` implement that ABC means none of them changed: no new branch in the loop and no second policy table. MCP and remote workers are simply not on the non-owner allow-list, so default-deny covers them (`klaus/core/policy.py:25`). The cost is that the ABC is synchronous, so `McpWorker` runs an asyncio loop on a background thread and bridges calls into it (`mcp_worker.py:86`, `:142`).

### Why heartbeats instead of TCP liveness

A process can be alive with an open socket and still unable to work: deadlocked, stuck on a browser, out of memory. A half-open TCP connection to a machine that lost power can look fine for minutes. A heartbeat is the worker saying "I can still run" every `timeout/3` seconds, carrying its own health (`app.py:393`). The app never calls out to check health, so one hung worker can't slow `GET /api/workers`. Reaping happens on every registry read (`registry.py:167`) instead of in a background thread. That leaves nothing to keep in sync, and the clock can be injected for the unit test.

### MCP trust boundary

An MCP server is third-party code that Klaus starts. What it gets: a minimal environment (the SDK default, not Klaus's env, so `OPENAI_API_KEY` stays home: `mcp_worker.py:72`), its config directory as cwd, and only the arguments the agent sends after policy and schema checks. What Klaus trusts from it: its output is handled like any other tool output. Klaus has no injection defence beyond the policy gate yet (that is phase 6). Its tool descriptions also go into the planner prompt, so a malicious server can attempt prompt injection through them. That is why MCP tools are owner-only, and why config is a local file the owner writes, not something a user can add from chat. In the other direction, `mcp-serve` applies the non-owner policy unless `--owner`, and an unlisted tool is also uncallable (`klaus/mcp_server.py:56`).

### Trade-offs

- Strict schemas (`additionalProperties: false`) catch typos but reject harmless extra arguments a model might add. Each rejection costs one extra planner round.
- Schemas in the prompt cost tokens. The catalog went from about 4.3k to about 8.0k characters. On the same 45 live tasks, tokens in rose from 287164 to 467542 (+63%) and cost from $0.031945 to $0.045946 for the whole 90-run suite.
- Remote calls are not retried on transport errors (`remote.py:107`) because Klaus can't know they are idempotent. Phase 4's queue with idempotent task IDs is where retry belongs.
- A call to a worker that died since its last heartbeat fails, for at most one timeout, until the reaper drops it.
- `mcp` is pinned to 1.30.0 with starlette 0.41.3 because newer versions need a FastAPI upgrade. Upgrading FastAPI is a separate change.
- Prompt format matters as much as content. The first version put schemas into the prompt as compact nested JSON. gpt-4o-mini then called a worker named `help` (st05_help failed 2/2) and the live suite fell to 73.3% on the old tasks. One line per action that names both worker and action fixed it (`planner.py:240`).

### Numbers (results/history.md)

| | before | after |
|---|---|---|
| live, same 45 tasks x2 (gpt-4o-mini, temp 0) | 75.6% | 82.2% |
| live, whole after suite (48 tasks x2, incl. MCP) | n/a | [83.3%](results/2026-12-13-all-openai-phase2-after.json) |
| live tokens in, same 45 tasks | 287164 | 467542 |
| live $ cost, same 45 tasks | $0.031945 | $0.045946 |
| mock (demo planner) | [25.0%](results/2026-12-13-mock-demo-phase2-before.json) (40 tasks) | [30.2%](results/2026-12-13-mock-demo-phase2-after.json) (43 tasks; the 40 old ones unchanged) |
| MCP tasks | n/a | mock 3/3, live 6/6 |

Read the live gain with care. Rerunning unchanged code gave 80.0% and then 75.6%, so single runs move by about 4 points. In the after run no call was rejected by validation, so the gain comes from the model reading clearer tool definitions, not from the retry path. The SIGKILL test drops a dead worker in at most timeout + 1 s, with a 2 s timeout in the test (`tests/test_heartbeat.py:158`).

### Interview questions

1. **Where exactly does argument validation run, and why there?**
   In `KlausAgent._execute_step`, after the policy gate in the loop and before `worker.run()` (`klaus/core/agent.py:266`). After policy, so a non-owner never learns a host tool's argument shape. Before run, so a bad call never has side effects. In the agent, so in-process, remote and MCP workers all get the same check and the model sees one error format: tool, action, field, expected (`klaus/core/schema.py:44`).

2. **A validation error doesn't block the action, but other errors do. Why?**
   A tool error ("Outlook is down") means calling the same action again is pointless, so it's blocked. A validation error means the same action with different arguments will work, so blocking it would make the error useless (`agent.py:232`). An endless loop is prevented by `MAX_ITERATIONS`, which caps total steps.

3. **How do you test the heartbeat timeout without sleeping 15 seconds?**
   The registry takes a `clock` callable. The unit test passes a list-backed clock and moves it to 15.0 s (kept), then 15.1 s (dropped) (`tests/test_heartbeat.py:34`). The integration test then proves it for real: a live uvicorn app with a 2 s timeout, a real `klaus worker` process, SIGKILL, and `/api/workers` must lose it within 3 s (`tests/test_heartbeat.py:158`).

4. **Why is reaping done on read instead of in a background thread?**
   Each read (`list_all`, `snapshot`, `get`) calls `reap()` first (`klaus/core/registry.py:167`), so the dead-worker guarantee holds at the moment it matters: listing, planning, calling. A background thread would add a second timer to keep in step with the setting and a shutdown path, and it still wouldn't give a stronger guarantee. The cost is that a dead worker stays in memory until the next read, which is harmless.

5. **What stops someone from registering a fake `utility` worker?**
   Three things. Registration needs `KLAUS_WORKER_TOKEN`, compared with `hmac.compare_digest`, and it is refused outright when the token is unset (`klaus/web/app.py:81`, `klaus/workers/remote.py:41`). A remote worker can't take an in-process worker's name (409, `registry.py:80`), so it can't inherit `utility`'s non-owner allow-list. And remote and MCP workers are not on `PUBLIC_TOOLS`, so non-owners can't use them at all (`klaus/core/policy.py:25`).
