# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit 626e130, 116 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 87.1% |
| mean steps per task | 2.03 |
| tokens in | 904462 |
| tokens out | 24058 |
| $ cost | $0.090795 |
| p50 latency | 3.087 s |
| p95 latency | 9.872 s |
| total latency | 681.5 s |
| tool-error rate | 23.0% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000783. Budget stops: 1.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 309 | 904194 | 24004 | $0.090723 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| memory | 85.7% |
| multi_step | 77.8% |
| recovery | 75.0% |
| retrieval | 95.0% |
| single_tool | 92.3% |
