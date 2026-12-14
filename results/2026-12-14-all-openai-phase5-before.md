# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit ba45239, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 86.3% |
| mean steps per task | 1.90 |
| tokens in | 637974 |
| tokens out | 19954 |
| $ cost | $0.067195 |
| p50 latency | 2.85 s |
| p95 latency | 6.584 s |
| total latency | 340.1 s |
| tool-error rate | 25.8% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000659. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 261 | 637706 | 19900 | $0.067122 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 72.2% |
| recovery | 75.0% |
| retrieval | 95.0% |
| single_tool | 92.3% |
