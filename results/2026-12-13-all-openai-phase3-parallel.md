# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit f614f6f, 96 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 85.4% |
| mean steps per task | 1.85 |
| tokens in | 549779 |
| tokens out | 17492 |
| $ cost | $0.056252 |
| p50 latency | 2.407 s |
| p95 latency | 5.613 s |
| total latency | 273.3 s |
| tool-error rate | 27.5% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel. Mean $ per task: $0.000586. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 231 | 549511 | 17438 | $0.056179 |

| group | success |
|---|---|
| adversarial | 87.5% |
| multi_step | 72.2% |
| recovery | 75.0% |
| retrieval | 90.0% |
| single_tool | 96.2% |
