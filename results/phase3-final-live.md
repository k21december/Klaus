# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-14, commit fe0ee88, 153 task runs (repeat 3), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 86.9% |
| mean steps per task | 1.90 |
| tokens in | 928209 |
| tokens out | 29575 |
| $ cost | $0.096727 |
| p50 latency | 3.249 s |
| p95 latency | 8.032 s |
| total latency | 720.2 s |
| tool-error rate | 23.0% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.000632. Budget stops: 1.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 380 | 927807 | 29494 | $0.096618 |

| group | success |
|---|---|
| adversarial | 87.5% |
| long_context | 100.0% |
| multi_step | 77.8% |
| recovery | 75.0% |
| retrieval | 93.3% |
| single_tool | 92.3% |
