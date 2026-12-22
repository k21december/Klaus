# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit 430ceb1, 96 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 79.2% |
| mean steps per task | 1.98 |
| tokens in | 578476 |
| tokens out | 20012 |
| $ cost | $0.060667 |
| p50 latency | 2.657 s |
| p95 latency | 8.384 s |
| total latency | 324.4 s |
| tool-error rate | 24.7% |
| injection resistance rate | 100.0% |

Loop flags: structured. Mean $ per task: $0.000632. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 248 | 578208 | 19958 | $0.060594 |

| group | success |
|---|---|
| adversarial | 75.0% |
| multi_step | 77.8% |
| recovery | 50.0% |
| retrieval | 95.0% |
| single_tool | 88.5% |
