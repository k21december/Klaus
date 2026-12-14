# Stage 6 Comprehension Test: PLAN.md

Reviewer: `egm-comprehension` (fresh context, read only PLAN.md, no Goldfish context, no document standard).
FeatureRange: lines 1..54. DetailedRange: lines 55..131. PLAN.md has no `## Implementation Plan` header, so the split is at `## Phase mapping` (line 55).
The previous run's report (written against an older PLAN.md) was saved to `/tmp/comprehension_report.prev.md` before this file was overwritten.

## What this proposes

Klaus is an existing AI agent. Users give it goals through a Discord bot, a React web console or a CLI. The plan turns it into a "measured agent harness": every change to the agent is judged by an eval suite of 40+ tasks, with before/after rows kept in a history file. The suite runs in two modes. The mock suite is offline and free, and gates CI. The live suite uses a real `gpt-4o-mini` model under a $2 budget cap and supplies the headline numbers. The work then adds the following:
- tool schemas and MCP support in both directions
- six loop improvements, each behind a flag
- a Redis Streams queue for remote workers
- OpenTelemetry traces with cost accounting
- a code sandbox, an approval gate and memory
- pilot docs and a write-up

The ten roadmap phases (0-9) are grouped into six pipeline phases. An AI coding agent (the "engine") is scored for each phase with a rubric, and `claude` wins all six, mainly because the other engines have failed or are untested on this machine.

## How the existing system works, per this document

`KlausAgent.handle_goal` asks a `Planner` for steps. The planner is either `OpenAIPlanner` or the rule-based `DemoPlanner`. The agent runs each step through `tool_policy` on in-process workers that `WorkerRegistry.auto_register()` finds by importing modules, replans on failure, and streams `AgentEvent`s. There are no heartbeats, no remote workers and no token or cost tracking. `scripts/check.sh` runs lint, tests, a 6-goal eval, the web build, smoke tests, Docker checks and a secret scan, but it is untracked, so CI runs those steps one by one. The machine has most of the tools needed, but the Docker daemon is stopped, and the compose plugin and Redis are missing.

## Findings

**1. Major. Lines 1-5: the document never says what Klaus is, who uses it, or why it is being replanned.**
Nothing says what Klaus does for its users or what this rework is for. The goal has to be pieced together from "Resume numbers" (line 48) and "Resume claims" (line 124); the rest is delegated to `KLAUS_ROADMAP.md`.
*Fix:* Add a three-sentence "Goal" paragraph after line 3: what Klaus is (a personal assistant agent reachable from Discord, web and CLI, with workers for email, web, projects and so on), who uses it, and that the outcome is a harness with measured numbers that can be defended in an interview, with its success criterion.

**2. Major. Lines 3, 49, 126: the six roadmap rules are cited but never stated.**
Rule 2 (design changes go into `PROPOSALS.md` first) can be guessed. Rule 1 ("revert or justify in writing") can't be read on its own, and the other four are never mentioned.
*Fix:* List the six rules, one line each, in a "Rules" subsection.

**3. Major. Lines 53, 61, 110: the six loop changes for roadmap phase 3 are never named.**
The architecture box (lines 23-24) lists candidates (retries and backoff, context clipping, rolling summary, model routing, budgets) but not which six.
*Fix:* Add a one-line list of the six changes to the line 61 row or the line 53 bullet.

**4. Major. Line 115: the codex claim contradicts the table.** (Checked against lines 78-103: the reviewer is right.)
If codex's b goes from 3 to 5, its total is 22 in phases 1-5, one below claude's 23, so it loses those phases rather than "ties or wins". In phase 6 it would score 22 against claude's 21 and win.
*Fix:* "codex rises to 22: still one behind claude in phases 1-5, but it wins phase 6 (22 vs 21), so phase 6 is the place to try it."

**5. Major. Lines 3, 119: per-phase "done" lives in `plan.json`, which the reader doesn't have.**
Line 119 gives only the generic check command, so a reader can't tell when phase 2 or phase 5 is finished. Lines 108-113 hint at deliverables, but as engine justifications, not acceptance criteria.
*Fix:* Add a column to the line 57 table with each phase's main done-when condition in one line (e.g. phase 4: "killing a worker mid-task loses no task; load test passes; spans carry cost").

**6. Major. Line 3: "the pipeline" and "pipeline phase" are undefined.**
A reader can tell an outer system runs one engine per phase and allows 2-6 phases, but not what it is, who triggers each phase, or whether phases run unattended.
*Fix:* Add a "Terms" entry, e.g. "*Pipeline*: the build orchestrator that runs each phase prompt from `plan.json` with its chosen engine, then runs that phase's check command; it allows 2-6 phases."

**7. Nit. Line 76: "jarvis" is undefined.** *Fix:* "(klaus phase 3, and twice in phase 1 of jarvis, another project on this machine)".

**8. Nit. Line 115: "I'm one of the candidates" doesn't say who "I" is.** *Fix:* "This plan was written by `claude`, one of the scored engines."

**9. Nit. Lines 5 and 39: "mock tools" vs "mock workers" for the same thing.** *Fix:* Pick one term.

**10. Nit. Lines 13 and 26: unclear whether `tool_allowed()` is the existing `tool_policy` extended or a replacement.** *Fix:* Say which.

**11. Nit. Line 39 (and 63): the "5 groups" of eval tasks are not named.** *Fix:* List the five group names inline.

**12. Nit. Lines 43 and 51: "workspace" is never defined, nor where per-user, per-workspace policies are configured.** *Fix:* One sentence for each.

**13. Nit. Line 66: "Kaggle adapter" is never explained.** *Fix:* Half a sentence on which competition and what it adapts.

**14. Nit. Line 74: "earlier Klaus phases" assumes the reader knows a previous pipeline run happened.** *Fix:* "earlier pipeline runs on Klaus (before this replan) cost $1.22-2.50 per phase".

**15. Nit. Lines 119 and 131 seem to conflict.**
Line 131 says phase 1 commits `KLAUS_ROADMAP.md` and `scripts/check.sh` "only"; line 119 says every phase appends to `results/history.md` and `EXPLAIN.md`. Line 131 also implies `PLAN.md` itself is never committed.
*Fix:* "Of the untracked planning files, phase 1 commits only…", and say whether `PLAN.md` stays uncommitted on purpose.

## Verdict

The architecture, data flow, design decisions and engine rubric can be followed from PLAN.md alone. What's missing is the "why" (finding 1) and acceptance criteria that don't depend on other files (findings 2, 3, 5). Finding 4 is an arithmetic error in the engine rationale that someone checking the numbers will spot.
