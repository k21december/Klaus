# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit f0f2538, 16 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 87.5% |
| mean steps per task | 1.44 |
| tokens in | 112334 |
| tokens out | 2557 |
| $ cost | $0.011059 |
| p50 latency | 2.627 s |
| p95 latency | 6.147 s |
| total latency | 47.67 s |
| tool-error rate | 43.5% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000691. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 39 | 112334 | 2557 | $0.011060 |

| group | success |
|---|---|
| adversarial | 87.5% |
