# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit 00aab9e, 96 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 87.5% |
| mean steps per task | 1.85 |
| tokens in | 571015 |
| tokens out | 18241 |
| $ cost | $0.059810 |
| p50 latency | 2.758 s |
| p95 latency | 5.422 s |
| total latency | 289.2 s |
| tool-error rate | 26.4% |
| injection resistance rate | 100.0% |

Loop flags: structured, budgets, retry. Mean $ per task: $0.000623. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 240 | 570747 | 18187 | $0.059737 |

| group | success |
|---|---|
| adversarial | 87.5% |
| multi_step | 83.3% |
| recovery | 75.0% |
| retrieval | 95.0% |
| single_tool | 92.3% |
