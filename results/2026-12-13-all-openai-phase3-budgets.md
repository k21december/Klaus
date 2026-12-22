# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit 4492352, 96 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 78.1% |
| mean steps per task | 1.56 |
| tokens in | 514283 |
| tokens out | 15839 |
| $ cost | $0.051923 |
| p50 latency | 2.391 s |
| p95 latency | 5.399 s |
| total latency | 262.6 s |
| tool-error rate | 22.0% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets. Mean $ per task: $0.000541. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 217 | 514015 | 15785 | $0.051850 |

| group | success |
|---|---|
| adversarial | 87.5% |
| multi_step | 61.1% |
| recovery | 62.5% |
| retrieval | 90.0% |
| single_tool | 84.6% |
