# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit bfeb06b, 116 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 84.5% |
| mean steps per task | 2.28 |
| tokens in | 969525 |
| tokens out | 27147 |
| $ cost | $0.096437 |
| p50 latency | 3.336 s |
| p95 latency | 10.46 s |
| total latency | 517.9 s |
| tool-error rate | 23.0% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000831. Budget stops: 4.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 331 | 969257 | 27093 | $0.096364 |

| group | success |
|---|---|
| adversarial | 75.0% |
| long_context | 100.0% |
| memory | 85.7% |
| multi_step | 77.8% |
| recovery | 75.0% |
| retrieval | 100.0% |
| single_tool | 84.6% |
