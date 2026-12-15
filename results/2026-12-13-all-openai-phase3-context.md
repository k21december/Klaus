# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit ef6086e, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 88.2% |
| mean steps per task | 1.75 |
| tokens in | 627826 |
| tokens out | 18869 |
| $ cost | $0.064177 |
| p50 latency | 2.582 s |
| p95 latency | 5.95 s |
| total latency | 302.1 s |
| tool-error rate | 24.6% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000629. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 257 | 627558 | 18815 | $0.064104 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 72.2% |
| recovery | 81.2% |
| retrieval | 95.0% |
| single_tool | 96.2% |
