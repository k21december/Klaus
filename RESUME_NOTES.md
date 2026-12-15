# Resume notes

Candidate bullets for Klaus. Every number comes from the committed file(s) linked on the same line, and `python scripts/check_numbers.py` checks that. "Live" means gpt-4o-mini at temperature 0 on mock tools, each task run twice; "baseline" is the phase 1 code on 2026-12-13, "final" the phase 9 code.

- Built an evaluation harness for an LLM agent (53 tasks on mock tools, exact-match scoring, per-run token and $ accounting, CI regression gate) and used it to measure every change; live task success went from 80.0% to 87.9%, or 86.7% on the baseline's own tasks, and tool-error rate from 29.5% to 22.5% ([baseline](results/baseline-live.json), [final](results/2026-12-15-all-openai-phase6-after.json), [mock suite](results/2026-12-14-mock-demo-phase6-after.json)).
- Designed an opt-in Redis Streams tool-worker runtime (consumer groups, leases, dead-letter queue, at-least-once delivery with idempotent results); 50 concurrent goals completed 50/50 at 36.3 tool tasks/s and 1.28 s goal p95 latency with 4 workers, up from 9.7 tasks/s with 1 ([loadtest-2026-12-14.json](results/loadtest-2026-12-14.json)).
- Added typed JSON Schema tools, MCP client and server support, a Docker code sandbox, per-action permission scopes and owner approval gates; live adversarial-task success went from 75.0% to 87.5% with injection resistance held at 100.0% ([baseline](results/baseline-live.json), [final](results/2026-12-15-all-openai-phase6-after.json)).
- Built embedding memory on SQLite and numpy with no vector database; on paraphrased queries recall@1 is 1.000 with OpenAI embeddings and 0.778 with the offline hash embedder ([memory-2026-12-14.json](results/memory-2026-12-14.json)).
- Instrumented every run with OpenTelemetry traces (LLM and tool spans with tokens and cost) and a run-replay viewer; the final live suite of 116 task runs cost $0.0895 in total, traced per call ([final](results/2026-12-15-all-openai-phase6-after.json)).
- Made onboarding testable: a fresh clone reaches a working custom tool by running only the commands in the docs, in 21 s against a 900 s limit, checked by a script in CI-style form ([fresh-clone-2026-12-14.json](results/fresh-clone-2026-12-14.json)).

## The roadmap's "What this should let Krishaan claim" lines

| roadmap line | filled with | status |
|---|---|---|
| eval harness of 40 agent tasks with CI regression gating | 40 tasks at baseline ([baseline](results/baseline-mock.json)), 53 now ([mock suite](results/2026-12-14-mock-demo-phase6-after.json)) | data exists |
| raised task success from X% to Y% | 80.0% to 87.9% live ([baseline](results/baseline-live.json), [final](results/2026-12-15-all-openai-phase6-after.json)) | data exists |
| while cutting tokens per task Z% | input tokens per task run went up, from 3175 to 7682 ([baseline](results/baseline-live.json), [final](results/2026-12-15-all-openai-phase6-after.json)): schemas, reflections and memory tools cost tokens | can't be claimed; the data says the opposite |
| N concurrent tasks at p95 latency of T s | 50 goals, p95 1.28 s with 4 workers ([loadtest-2026-12-14.json](results/loadtest-2026-12-14.json)) | data exists, one machine, sleeping mock tools |
| heartbeats | remote-worker heartbeats are tested in `tests/test_heartbeat.py`, no results file | no measured number |
| prompt-injection resistance from A% to B% | 100.0% to 100.0% ([baseline](results/baseline-live.json), [final](results/2026-12-15-all-openai-phase6-after.json)) | no gain to claim: already at ceiling in the baseline |
| OpenTelemetry tracing and per-task cost accounting | traces under `results/traces/`, cost per run in each results file | data exists |

Caveats to say out loud in an interview: live numbers are gpt-4o-mini on scripted mock tools; run-to-run noise is a few points; the suite grew between baseline and final, which is why the baseline-task number is given too.
