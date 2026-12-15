# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit 9514d8f, 116 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 87.9% |
| mean steps per task | 1.99 |
| tokens in | 891152 |
| tokens out | 23581 |
| $ cost | $0.089482 |
| p50 latency | 3.101 s |
| p95 latency | 7.509 s |
| total latency | 462.6 s |
| tool-error rate | 22.5% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000771. Budget stops: 2.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 303 | 890884 | 23527 | $0.089410 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| memory | 85.7% |
| multi_step | 77.8% |
| recovery | 75.0% |
| retrieval | 100.0% |
| single_tool | 92.3% |
