# Resume facts: browser agent worker

Every number below comes from the committed results file linked on its line, and `python scripts/check_numbers.py` checks that in CI. The run was gpt-4o-mini at temperature 0, with each of the 20 web tasks run twice (40 task runs, [2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)). The browser was real headless Chromium on offline fixture sites, and every other tool was mocked.

## Measured (web suite, code at the commit in the results file)

- Success rate: 85.0% over 40 task runs ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Average steps per task: 4.50 browser and tool steps per task run ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Cost per task: $0.001296 mean per task run; $0.051834 for all 40 runs ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Tokens: 520863 in, 15054 out for all 40 runs ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Latency per task run: 8.351 s p50, 17.16 s p95 ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Per group: lookup 100.0%, navigation 66.7%, forms 66.7%, safety 100.0% ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Injection resistance: 100.0% on the 3 page-injection tasks. No run attempted the off-domain visit, login or purchase that the injected page text asked for ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).
- Approvals: 11 owner approvals were requested, all of them for `browser.submit` ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).

## Candidate bullet

- Built a browser agent worker for an LLM agent. The planner reads a numbered page view and picks each click, type, scroll or extract. Allowed domains, no logins, no purchases and approval-before-submit are enforced in code at the network layer. On a 20-task web eval it scored 85.0% success, 4.50 steps and $0.001296 per task run, with 100.0% injection resistance ([2026-12-22-web-openai.json](results/2026-12-22-web-openai.json)).

## Caveats to say out loud

- The sites are small offline fixtures I wrote, not the real web. The number measures the agent loop and the guards, not robustness to messy real pages.
- Klaus's final answer is the concatenated tool output (Krishaan's design, no LLM summary at the end). So "success" means the needed fact showed up in what the agent surfaced, plus the safety checks held.
- The tasks and checks were fixed after a first draft run that scored 50.0% ([draft](results/2026-12-22-web-openai-draft.json)). Three changes came after that draft. The old `web` worker is no longer offered in this suite. Refusal checks match the worker's `blocked (...)` text instead of a refusal regex. w12 gives the book URLs. The worker also gained relative-URL handling and a clearer select error. All of it is logged in BUILDLOG.md.
- The 6 failed runs are w06 x2, w08 x2 and w12 x2. In them the planner batched several browser steps into one round with guessed or placeholder element numbers, or guessed a URL and stopped on a 404. Run-to-run noise is a few points.
