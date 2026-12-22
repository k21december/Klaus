# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-22, commit 0cdc9cf, 116 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 87.1% |
| mean steps per task | 2.13 |
| tokens in | 1113825 |
| tokens out | 25369 |
| $ cost | $0.109047 |
| p50 latency | 3.588 s |
| p95 latency | 8.636 s |
| total latency | 512.1 s |
| tool-error rate | 23.9% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000940. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 325 | 1113529 | 25315 | $0.108970 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 66.7% |
| memory | 85.7% |
| multi_step | 77.8% |
| recovery | 81.2% |
| retrieval | 100.0% |
| single_tool | 92.3% |
