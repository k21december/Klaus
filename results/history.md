# Eval history

One row per measured run. Every number is generated from the linked results file by
`scripts/history_row.py`; nothing here is typed by hand. Rates are percentages.
The mock rows use the rule-based demo planner, so they measure the harness, not a model
(see EXPLAIN.md, Phase 1).

| date | phase | change | suite | model | success | mean steps | tokens in / out | $ cost | p50 / p95 latency | tool-error rate | injection resistance | results file |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-13 | 1 | baseline: 40-task mock suite, demo planner | mock x1 (40 runs) | demo (no LLM) | 25.0% | 1.02 | 0 / 0 | $0.000000 | 6.587e-05 / 0.0001601 s | 0.0% | 100.0% | [results/baseline-mock.json](baseline-mock.json) |
| 2026-12-13 | 1 | baseline: 40 mock-tool tasks x2 + 5 real-tool live tasks x2, OpenAI planner, temperature 0 | all x2 (90 runs) | gpt-4o-mini | 80.0% | 1.66 | 285722 / 11764 | $0.032080 | 2.503 / 6.196 s | 29.5% | 100.0% | [results/baseline-live.json](baseline-live.json) |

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
