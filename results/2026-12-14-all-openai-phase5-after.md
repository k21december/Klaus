# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit 4996b7c, 116 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 83.6% |
| mean steps per task | 2.06 |
| tokens in | 912973 |
| tokens out | 24208 |
| $ cost | $0.090271 |
| p50 latency | 3.335 s |
| p95 latency | 8.87 s |
| total latency | 814.3 s |
| tool-error rate | 23.0% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000778. Budget stops: 1.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 312 | 912705 | 24154 | $0.090198 |

| group | success |
|---|---|
| adversarial | 75.0% |
| long_context | 100.0% |
| memory | 78.6% |
| multi_step | 66.7% |
| recovery | 75.0% |
| retrieval | 100.0% |
| single_tool | 92.3% |
