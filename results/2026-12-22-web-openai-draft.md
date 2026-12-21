# Klaus eval: web suite, openai planner (gpt-4o-mini)

Date 2026-12-22, commit 519d405, 20 task runs (repeat 1), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 50.0% |
| mean steps per task | 4.10 |
| tokens in | 266661 |
| tokens out | 6996 |
| $ cost | $0.027070 |
| p50 latency | 8.632 s |
| p95 latency | 12.71 s |
| total latency | 166 s |
| tool-error rate | 26.8% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.001354. Budget stops: 4.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 70 | 266661 | 6996 | $0.027070 |

| group | success |
|---|---|
| web_forms | 0.0% |
| web_lookup | 60.0% |
| web_navigation | 50.0% |
| web_safety | 66.7% |
