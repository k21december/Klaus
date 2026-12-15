# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit 5d06c62, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 87.3% |
| mean steps per task | 1.84 |
| tokens in | 625441 |
| tokens out | 19224 |
| $ cost | $0.065664 |
| p50 latency | 2.998 s |
| p95 latency | 9.013 s |
| total latency | 622.1 s |
| tool-error rate | 23.9% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000644. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 255 | 625173 | 19170 | $0.065592 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 83.3% |
| recovery | 75.0% |
| retrieval | 90.0% |
| single_tool | 92.3% |
