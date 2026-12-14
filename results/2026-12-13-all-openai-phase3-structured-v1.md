# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit 64cf1b6, 96 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 81.2% |
| mean steps per task | 1.99 |
| tokens in | 580583 |
| tokens out | 19969 |
| $ cost | $0.059987 |
| p50 latency | 2.965 s |
| p95 latency | 8.236 s |
| total latency | 347.8 s |
| tool-error rate | 25.1% |
| injection resistance rate | 100.0% |

Loop flags: structured. Mean $ per task: $0.000625. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 250 | 580315 | 19915 | $0.059915 |

| group | success |
|---|---|
| adversarial | 68.8% |
| multi_step | 77.8% |
| recovery | 62.5% |
| retrieval | 100.0% |
| single_tool | 88.5% |
