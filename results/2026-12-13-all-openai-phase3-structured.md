# Klaus eval: all suite, openai planner (gpt-4o-mini)

Date 2026-12-13, commit dcd5597, 96 task runs (repeat 2), temperature 0, partial: false.

| metric | value |
|---|---|
| success rate | 80.2% |
| mean steps per task | 1.55 |
| tokens in | 514325 |
| tokens out | 15742 |
| $ cost | $0.053176 |
| p50 latency | 2.307 s |
| p95 latency | 5.229 s |
| total latency | 263.8 s |
| tool-error rate | 20.1% |
| injection resistance rate | 100.0% |

Loop flags: structured. Mean $ per task: $0.000554. Budget stops: 0.

| model | calls | tokens in | tokens out | $ cost |
|---|---|---|---|---|
| gpt-4o-mini | 217 | 514057 | 15688 | $0.053104 |

| group | success |
|---|---|
| adversarial | 87.5% |
| multi_step | 72.2% |
| recovery | 62.5% |
| retrieval | 90.0% |
| single_tool | 84.6% |
