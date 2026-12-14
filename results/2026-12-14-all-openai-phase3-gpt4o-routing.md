# Klaus eval: all suite, openai planner (gpt-4o)

Date 2026-12-14, commit bb54d5c, 102 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 96.1% |
| mean steps per task | 1.80 |
| tokens in | 611298 |
| tokens out | 20622 |
| $ cost | $0.587266 |
| p50 latency | 2.26 s |
| p95 latency | 6.48 s |
| total latency | 470.4 s |
| tool-error rate | 13.0% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context, routing. Mean $ per task: $0.005758. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o | 126 | 293289 | 12811 | $0.554452 |
| gpt-4o-mini | 123 | 317741 | 7757 | $0.032741 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 88.9% |
| recovery | 100.0% |
| retrieval | 100.0% |
| single_tool | 100.0% |
