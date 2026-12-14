# Klaus eval: all suite, openai planner (gpt-4o)

Date 2026-12-14, commit bb54d5c, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 98.0% |
| mean steps per task | 1.70 |
| tokens in | 577249 |
| tokens out | 20230 |
| $ cost | $1.100445 |
| p50 latency | 2.076 s |
| p95 latency | 5.63 s |
| total latency | 285.5 s |
| tool-error rate | 14.5% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.010789. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o | 237 | 576981 | 20176 | $1.100372 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 100.0% |
| recovery | 100.0% |
| retrieval | 100.0% |
| single_tool | 100.0% |
