# Klaus roadmap: from side project to a measured agent harness

The architect plans the build from this file, and every phase follows it.

## Goal

Klaus is Krishaan's distributed agentic AI platform: a ReAct-loop LLM planner, self-registering tool workers and a Discord front end. The goal is to turn it into a well-engineered agent harness, the runtime around a model that makes it reliable: tools, context, memory, execution, safety and evaluation. Every improvement gets measured on a fixed benchmark. The result should support resume lines with real numbers and survive a deep technical interview.

It also doubles as the base for the Kaggle "Physical-Engineering's Last Exam" agent-harness competition (see the last phase).

## Rules for every phase

1. **Measure before and after.** Phase 1 builds the eval suite. Every later phase reruns it and records the before and after numbers in `results/history.md`. A change that makes the numbers worse gets reverted or justified in writing.
2. **Keep Krishaan's design.** Read the code first. Don't rewrite the planner, the worker protocol or the Discord flow just to restyle them. If a core design should change, write the proposal in `PROPOSALS.md` (problem, options, recommendation) and build around it until he decides.
3. **He must be able to explain it.** Each phase ends by adding a section to `EXPLAIN.md`: what changed, why, the trade-offs, and 5 interview questions with short answers drawn from the code.
4. **No made-up numbers.** Every metric in a README or results file comes from a run whose output file is committed under `results/`. If a run wasn't done, say so.
5. **Cheap by default.** Evals use the smallest model that's adequate plus mock tools. Live LLM-graded runs are capped per run (`KLAUS_EVAL_BUDGET_USD`, default $2). Keys come only from environment variables. Never commit them.
6. Each phase has a check command that exits 0 only when its done-when is met. Usually that's `make check` (lint + tests + eval smoke run).

## Phases

### Phase 0: Audit and baseline

- `ARCHITECTURE.md`: how Klaus actually works today, with a diagram covering components, message flow, the worker registration handshake and the planner loop.
- Test setup and CI (GitHub Actions), lint, `make check`.
- One-command local run (`docker compose up`) with a setup guide.
- **Done when:** CI is green, compose brings up the planner, one worker and the Discord bot (or a CLI stand-in), and a sample task completes.

### Phase 1: Eval harness (the most important phase)

- A suite of 40 tasks in `evals/tasks/`, in five groups of about 8:
  - single tool call
  - multi-step tool chains
  - retrieval and lookup
  - recovery from tool errors and timeouts
  - adversarial: prompt injection inside tool output, impossible tasks that should be refused or escalated
- Deterministic mock tools so results repeat, plus a small live set.
- A scorer, using exact checks where possible and an LLM judge only where it has to.
- `klaus eval` writes `results/<date>.json` and a summary table:
  - success rate
  - mean steps per task
  - tokens in and out
  - $ cost
  - p50 and p95 latency
  - tool-error rate
  - injection resistance rate
- A CI job runs the mock suite on every PR and fails if success drops more than 5 points.
- **Done when:** the baseline numbers are committed and CI runs the gate.

### Phase 2: Tool protocol and MCP

- Typed tool schemas (JSON Schema) with argument validation before execution, and clear errors the model can recover from.
- Hardened worker self-registration: heartbeats, health checks, deregistration on timeout, capability discovery, and versioned tool definitions.
- An MCP client, so Klaus can use any MCP server's tools, and an MCP server mode, so other agents can call Klaus's workers.
- **Done when:** a dead worker is dropped within the heartbeat window (tested), an MCP server's tools show up and pass an eval task, and the eval is rerun.

### Phase 3: The loop (planner, context, budgets)

- Explicit plan, act, observe, reflect steps with structured outputs.
- Per-task budgets (max steps, tokens, $) with graceful stop and summary.
- Retry policy with backoff and a reflection step after tool failures.
- Parallel tool calls where steps are independent.
- Context management: truncating and summarizing long tool outputs, and a rolling summary for long tasks.
- Model routing: a small model for simple steps, the large model for planning.
- **Done when:** each change has its own before/after row in `results/history.md`, and the final version beats baseline on success rate or on cost at equal success.

### Phase 4: Distributed runtime

- A task queue (Redis or similar) between the planner and workers, a worker pool, per-task timeouts, idempotent task IDs, a dead-letter queue and graceful shutdown.
- A load test: N concurrent tasks across 1, 2 and 4 workers, reporting throughput and p95 latency.
- **Done when:** the load-test results are committed and killing a worker mid-task doesn't lose the task (tested).

### Phase 5: Observability

- OpenTelemetry traces per run, with spans for each LLM call and tool call, carrying tokens, cost and errors.
- A run viewer: a small web page or a Discord command that replays a run step by step.
- Cost accounting per task, per user and per day.
- **Done when:** any eval run can be opened as a trace, and cost totals match the eval report.

### Phase 6: Safety and human-in-the-loop

- A sandboxed code-execution worker: Docker, no network by default, CPU, memory and time limits.
- Per-tool permission scopes (read, write, external, money) and per-workspace allowlists.
- Approval gates: risky actions pause and post Discord approve/deny buttons.
- Injection defenses: tool output is treated as data, and the system prompt and tool results are separated.
- **Done when:** the adversarial eval group improves on baseline, a sandbox-escape test suite passes, and approvals work end to end.

### Phase 7: Memory

- Short-term scratchpad plus long-term memory (vector store such as pgvector or SQLite with embeddings) with explicit write and recall tools.
- A retrieval eval: recall@k on a set of seeded facts.
- **Done when:** memory tasks are added to the suite and their scores are committed.

### Phase 8: Ready for a pilot team

- Workspace config per Discord server, an onboarding command, docs for adding a custom tool in under 15 minutes, and a demo script with a short screen-recording outline.
- **Done when:** a fresh machine can go from clone to a working custom tool by following the docs, tested by a script that does exactly that.

### Phase 9: Write-up

- README covering:
  - what Klaus is
  - the architecture diagram
  - an eval results table, baseline versus final, from `results/`
  - a load-test chart
  - design decisions
  - limitations
- `DESIGN.md`: a longer engineering write-up a reader could follow.
- `RESUME_NOTES.md`: 4-6 candidate resume bullets using only committed numbers, each with the results file it comes from.
- **Done when:** every number in the README links to a results file.

### Stretch phase: Kaggle harness adapter

- An adapter that runs the competition's tasks through Klaus's loop with its tools, plus a submission script, kept separate from core code.
- Only after phase 9. Check the competition's rules on external tools and models first.

## What this should let Krishaan claim (fill in real numbers only)

- Built an evaluation harness of 40 agent tasks with CI regression gating. Raised task success from X% to Y% while cutting tokens per task Z%.
- Designed a distributed tool-worker runtime (queue, heartbeats, idempotent retries) handling N concurrent tasks at p95 latency of T s.
- Added MCP client and server support, typed tool schemas, sandboxed code execution and human-approval gates. Prompt-injection resistance went from A% to B%.
- Instrumented every run with OpenTelemetry tracing and per-task cost accounting.

Skills these back up: agent harness engineering, LLM evaluation, tool calling and MCP, context management, distributed task queues, OpenTelemetry, Docker sandboxing, CI/CD.
