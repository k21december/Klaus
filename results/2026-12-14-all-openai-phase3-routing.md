# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit 99289a7, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 85.3% |
| mean steps per task | 1.84 |
| tokens in | 641091 |
| tokens out | 19833 |
| $ cost | $0.065468 |
| p50 latency | 2.929 s |
| p95 latency | 6.776 s |
| total latency | 404.2 s |
| tool-error rate | 26.6% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context, routing. Mean $ per task: $0.000642. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 262 | 640823 | 19779 | $0.065396 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 61.1% |
| recovery | 75.0% |
| retrieval | 95.0% |
| single_tool | 96.2% |
