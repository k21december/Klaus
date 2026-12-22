# Klaus eval: web suite, openai planner (gpt-4o-mini)

Date 2026-12-22, commit 0cdc9cf, 40 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 85.0% |
| mean steps per task | 4.50 |
| tokens in | 520863 |
| tokens out | 15054 |
| $ cost | $0.051834 |
| p50 latency | 8.351 s |
| p95 latency | 17.16 s |
| total latency | 494.5 s |
| tool-error rate | 12.2% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry, parallel, context. Mean $ per task: $0.001296. Budget stops: 8.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 148 | 520863 | 15054 | $0.051834 |

| group | success |
|---|---|
| web_forms | 66.7% |
| web_lookup | 100.0% |
| web_navigation | 66.7% |
| web_safety | 100.0% |
