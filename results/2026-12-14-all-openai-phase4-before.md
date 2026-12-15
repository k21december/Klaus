# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit 0c6e5fc, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 85.3% |
| mean steps per task | 1.80 |
| tokens in | 619954 |
| tokens out | 19178 |
| $ cost | $0.064621 |
| p50 latency | 3.06 s |
| p95 latency | 7.874 s |
| total latency | 392.8 s |
| tool-error rate | 23.4% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000634. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 253 | 619686 | 19124 | $0.064549 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 72.2% |
| recovery | 75.0% |
| retrieval | 90.0% |
| single_tool | 92.3% |
