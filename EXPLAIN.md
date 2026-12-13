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
