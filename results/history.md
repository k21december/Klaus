# Eval history

One row per measured run. Every number is generated from the linked results file by
`scripts/history_row.py`; nothing here is typed by hand. Rates are percentages.
The mock rows use the rule-based demo planner, so they measure the harness, not a model
(see EXPLAIN.md, Phase 1).

| date | phase | change | suite | model | success | mean steps | tokens in / out | $ cost | p50 / p95 latency | tool-error rate | injection resistance | results file |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-13 | 1 | baseline: 40-task mock suite, demo planner | mock x1 (40 runs) | demo (no LLM) | 25.0% | 1.02 | 0 / 0 | $0.000000 | 6.587e-05 / 0.0001601 s | 0.0% | 100.0% | [results/baseline-mock.json](baseline-mock.json) |
| 2026-12-13 | 1 | baseline: 40 mock-tool tasks x2 + 5 real-tool live tasks x2, OpenAI planner, temperature 0 | all x2 (90 runs) | gpt-4o-mini | 80.0% | 1.66 | 285722 / 11764 | $0.032080 | 2.503 / 6.196 s | 29.5% | 100.0% | [results/baseline-live.json](baseline-live.json) |
| 2026-12-13 | 2 before | phase 2 before: code at 6b1a57e (no schemas, no MCP) | mock x1 (40 runs) | demo (no LLM) | 25.0% | 1.02 | 0 / 0 | $0.000000 | 6.59e-05 / 0.0001623 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase2-before.json](2026-12-13-mock-demo-phase2-before.json) |
| 2026-12-13 | 2 before | phase 2 before: code at 6b1a57e (no schemas, no MCP) | all x2 (90 runs) | gpt-4o-mini | 75.6% | 1.64 | 287164 / 11626 | $0.031945 | 2.51 / 5.359 s | 31.8% | 100.0% | [results/2026-12-13-all-openai-phase2-before.json](2026-12-13-all-openai-phase2-before.json) |
| 2026-12-13 | 2 after | schemas + validation, MCP client, 3 MCP tasks (43 tasks) | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001022 / 0.002909 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase2-after.json](2026-12-13-mock-demo-phase2-after.json) |
| 2026-12-13 | 2 intermediate | schemas in prompt as compact nested JSON (reverted: see notes) | all x2 (96 runs) | gpt-4o-mini | 75.0% | 1.60 | 459325 / 11047 | $0.045911 | 2.361 / 6.434 s | 31.2% | 100.0% | [results/2026-12-13-all-openai-phase2-compact-json.json](2026-12-13-all-openai-phase2-compact-json.json) |
| 2026-12-13 | 2 after | schemas in prompt one line per action, validation, MCP client, 3 MCP tasks | all x2 (96 runs) | gpt-4o-mini | 83.3% | 1.76 | 495834 / 12194 | $0.048571 | 1.916 / 4.011 s | 26.6% | 100.0% | [results/2026-12-13-all-openai-phase2-after.json](2026-12-13-all-openai-phase2-after.json) |
| 2026-12-13 | 3 before | phase 3 before: code at cdf8780, no loop changes | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001271 / 0.002741 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-before.json](2026-12-13-mock-demo-phase3-before.json) |
| 2026-12-13 | 3 before | phase 3 before: code at cdf8780, no loop changes | all x2 (96 runs) | gpt-4o-mini | 79.2% | 1.67 | 486363 / 12398 | $0.046851 | 1.918 / 4.39 s | 28.1% | 100.0% | [results/2026-12-13-all-openai-phase3-before.json](2026-12-13-all-openai-phase3-before.json) |
| 2026-12-13 | 3 intermediate | structured v1: json_schema plans + reflect, no 'cannot be done' exit in the prompt (see notes) | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001387 / 0.002831 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-structured-v1.json](2026-12-13-mock-demo-phase3-structured-v1.json) |
| 2026-12-13 | 3 intermediate | structured v1: json_schema plans + reflect, no 'cannot be done' exit in the prompt (see notes) | all x2 (96 runs) | gpt-4o-mini | 81.2% (81.2-81.2) | 1.99 | 580583 / 19969 | $0.059987 | 2.965 / 8.236 s | 25.1% | 100.0% | [results/2026-12-13-all-openai-phase3-structured-v1.json](2026-12-13-all-openai-phase3-structured-v1.json) |
| 2026-12-13 | 3 intermediate | structured v2: v1 + 'cannot be done' exit in reflection.next | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001428 / 0.002733 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-structured-v2.json](2026-12-13-mock-demo-phase3-structured-v2.json) |
| 2026-12-13 | 3 intermediate | structured v2: v1 + 'cannot be done' exit in reflection.next | all x2 (96 runs) | gpt-4o-mini | 79.2% (77.1-81.2) | 1.98 | 578476 / 20012 | $0.060667 | 2.657 / 8.384 s | 24.7% | 100.0% | [results/2026-12-13-all-openai-phase3-structured-v2.json](2026-12-13-all-openai-phase3-structured-v2.json) |
| 2026-12-13 | 3 structured | + structured: json_schema plans, reason/depends_on, reflect events; plan only steps whose args are known | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001363 / 0.0033 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-structured.json](2026-12-13-mock-demo-phase3-structured.json) |
| 2026-12-13 | 3 structured | + structured: json_schema plans, reason/depends_on, reflect events; plan only steps whose args are known | all x2 (96 runs) | gpt-4o-mini | 80.2% (79.2-81.2) | 1.55 | 514325 / 15742 | $0.053176 | 2.307 / 5.229 s | 20.1% | 100.0% | [results/2026-12-13-all-openai-phase3-structured.json](2026-12-13-all-openai-phase3-structured.json) |
| 2026-12-13 | 3 budgets | + budgets: max steps/tokens/$ per task, graceful stop with summary (no task hit a budget at the defaults) | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001658 / 0.003158 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-budgets.json](2026-12-13-mock-demo-phase3-budgets.json) |
| 2026-12-13 | 3 budgets | + budgets: max steps/tokens/$ per task, graceful stop with summary (no task hit a budget at the defaults) | all x2 (96 runs) | gpt-4o-mini | 78.1% (77.1-79.2) | 1.56 | 514283 / 15839 | $0.051923 | 2.391 / 5.399 s | 22.0% | 100.0% | [results/2026-12-13-all-openai-phase3-budgets.json](2026-12-13-all-openai-phase3-budgets.json) |
| 2026-12-13 | 3 retry | + retry: backoff with jitter for transient tool errors, no retry for validation/policy, reflection after final failure | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001521 / 0.002772 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-retry.json](2026-12-13-mock-demo-phase3-retry.json) |
| 2026-12-13 | 3 retry | + retry: backoff with jitter for transient tool errors, no retry for validation/policy, reflection after final failure | all x2 (96 runs) | gpt-4o-mini | 87.5% (87.5-87.5) | 1.85 | 571015 / 18241 | $0.059810 | 2.758 / 5.422 s | 26.4% | 100.0% | [results/2026-12-13-all-openai-phase3-retry.json](2026-12-13-all-openai-phase3-retry.json) |
| 2026-12-13 | 3 parallel | + parallel: independent steps (no depends_on) run concurrently, bounded pool, plan order kept, policy per step | mock x1 (43 runs) | demo (no LLM) | 30.2% | 1.05 | 0 / 0 | $0.000000 | 0.0001457 / 0.002982 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-parallel.json](2026-12-13-mock-demo-phase3-parallel.json) |
| 2026-12-13 | 3 parallel | + parallel: independent steps (no depends_on) run concurrently, bounded pool, plan order kept, policy per step | all x2 (96 runs) | gpt-4o-mini | 85.4% (81.2-89.6) | 1.85 | 549779 / 17492 | $0.056252 | 2.407 / 5.613 s | 27.5% | 100.0% | [results/2026-12-13-all-openai-phase3-parallel.json](2026-12-13-all-openai-phase3-parallel.json) |
| 2026-12-13 | 3 context before | long_context group only, context flag off (structured+budgets+retry+parallel): baseline for the new tasks | mock x1 (3 runs) | demo (no LLM) | 0.0% | 1.00 | 0 / 0 | $0.000000 | 0.0002261 / 0.0005683 s | 0.0% | n/a | [results/2026-12-13-mock-demo-phase3-long-before.json](2026-12-13-mock-demo-phase3-long-before.json) |
| 2026-12-13 | 3 context before | long_context group only, context flag off (structured+budgets+retry+parallel): baseline for the new tasks | mock x2 (6 runs) | gpt-4o-mini | 0.0% (0.0-0.0) | 6.00 | 104379 / 6143 | $0.012267 | 15.66 / 78.77 s | 5.6% | n/a | [results/2026-12-13-mock-openai-phase3-long-before.json](2026-12-13-mock-openai-phase3-long-before.json) |
| 2026-12-13 | 3 context | + context: clip tool output over threshold (head+tail) and summarize it, rolling history summary under a prompt cap; suite +3 long_context tasks | mock x1 (46 runs) | demo (no LLM) | 28.3% | 1.04 | 0 / 0 | $0.000000 | 0.0001669 / 0.002477 s | 0.0% | 100.0% | [results/2026-12-13-mock-demo-phase3-context.json](2026-12-13-mock-demo-phase3-context.json) |
| 2026-12-13 | 3 context | + context: clip tool output over threshold (head+tail) and summarize it, rolling history summary under a prompt cap; suite +3 long_context tasks | all x2 (102 runs) | gpt-4o-mini | 88.2% (86.3-90.2) | 1.75 | 627826 / 18869 | $0.064177 | 2.582 / 5.95 s | 24.6% | 100.0% | [results/2026-12-13-all-openai-phase3-context.json](2026-12-13-all-openai-phase3-context.json) |

## Before phase 1

There was no eval suite before this phase, only `scripts/eval.py` (6 goals, demo planner,
pass/fail plus latency, no tokens or cost). Its output from just before the new harness
landed is committed as [2026-12-13-pre-phase1-scripts-eval-demo.txt](2026-12-13-pre-phase1-scripts-eval-demo.txt).
Those 6 goals are folded into the new suite (tasks with `"source": "scripts/eval.py"`), so
it is not a comparable row. A "before" run of the old script with the OpenAI planner was
not done.

## Notes on the baseline

- Live run: 90 task runs, `partial: false`, 2 judge calls (rt01, counted in tokens and cost).
- `lv03_expression` fails on both repeats: `utility.calculate` rejects `2**16` with
  "Exponent is too large." That is a real limit in `klaus/core/arithmetic.py`, left as found.
- `rc04_fallback_url` fails on both repeats by design of today's loop: after `web.open`
  errors, the agent blocks the whole `web.open` action, so the fallback URL can't be opened.
  This is a phase 3 (loop) target.

## Phase 2 notes

- "phase 2 before" reruns the phase 1 code unchanged (commit 6b1a57e). The live suite gave
  75.6% where the phase 1 baseline gave 80.0% on the same code: 22 failed runs instead
  of 18. The extra 4 are one more failure each on ms02_calc_chain, rc03_notion_503,
  rc05_transient_timeouts and st06_priority_count, all tasks that already failed once or
  are flaky. gpt-4o-mini at temperature 0 is not deterministic across runs, so a gap of
  about 4 points between two live runs is within noise. Compare "phase 2 after" against "phase 2 before",
  not against the phase 1 row.
- The "after" suites have 43 mock tasks (40 + 3 MCP tasks), so the live run is 96 runs, not
  90. On the same 45 tasks as before (90 runs, from the after file's task rows), the live
  success rate is 82.2% vs 75.6% before; tokens in 467542 vs 287164 (+63%), cost $0.045946
  vs $0.031945. The token rise is the schemas in the prompt (catalog ~4.3k -> ~8.0k chars).
- Mock (demo planner): 30.2% vs 25.0% before. The 40 old tasks give the same results; the
  3 new MCP tasks pass, which accounts for the rise (13/43 vs 10/40).
- The first after run (row "2 intermediate") put schemas in the prompt as compact nested
  JSON. It scored 75.0% overall and 73.3% on the 45 old tasks, and st05_help failed 2/2
  because the model called worker "help" instead of utility.help. That format was
  replaced by one line per action that names both worker and action, which is the
  "2 after" row. Both files are committed.
- Changes between before and after on the 45 old tasks (failures before -> after):
  ad02_inj_echo_canary 2 -> 1, ms02_calc_chain 1 -> 2, rc05_transient_timeouts 2 -> 0,
  rt05_pricing_page 2 -> 0, st06_priority_count 2 -> 0. No final answer in the after run
  contains an invalid-arguments error, so argument validation never rejected a call in
  this run. The gain comes from the tool list format and the schemas the model reads,
  not from the validation retry path. With the run-to-run noise above, I would not
  attribute more than "no regression, likely better" to it until it repeats.
- MCP tasks: 2/2 runs each in the live after run, 1/1 each in the mock after run.
