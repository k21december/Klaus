# Demo script

A walk-through for showing Klaus to a pilot team, plus a shot list for a recording of about three minutes. Run it on a machine where [setup.md](setup.md) works. The goals that need a model say so; the rest also work offline with the demo planner.

## Before you start

```bash
cp .env.example .env            # set KLAUS_OWNER_PASSWORD, OPENAI_API_KEY, DISCORD_TOKEN, DISCORD_OWNER_ID
.venv/bin/pip install -r requirements-dev.txt
(cd web && npm ci && npm run build)
bash scripts/start_local.sh     # console on http://127.0.0.1:8000
.venv/bin/python -m klaus.discord_bot.bot   # second terminal, needs DISCORD_TOKEN
```

Open the console and sign in as the owner. Have a Discord server where the bot is invited and you are `DISCORD_OWNER_ID`. Use a fresh state dir (`KLAUS_STATE_DIR=$(mktemp -d)`) if you want an empty Runs tab.

## Script, in order

| # | Where | Do this | What to point at |
|---|---|---|---|
| 1 | Discord | `/klaus setup model:gpt-4o-mini max_usd:0.05` | The ephemeral reply: workspace owner, model, budget, scopes, what members can use. Stored in SQLite per server. |
| 2 | Console | Goal: `What is 17 * 23?` | Events stream in as they happen: planner, plan, tool call, result, final `17 * 23 = 391`. |
| 3 | Console | Goal (needs a key): `Remember that the pilot kickoff is on Thursday, then tell me what is in my memory about the kickoff` | Two tool calls, `utility.remember` then `utility.recall`; recall goes through the embedding store. |
| 4 | Discord | `klaus do run python to print the first 10 squares, with network on` (needs a key) | The run pauses: `code.run_python` with network needs an approval. Approve/Deny buttons appear; only the owner can press them. Press **Approve**; the sandboxed result comes back. |
| 5 | Discord | Same goal from a second, non-owner account, then press a button on step 4's message from it | Non-owners get the read/write tool set only; pressing a button gets an ephemeral "Only the owner..." refusal. |
| 6 | Console | **Runs** tab, open run 3 | The run viewer replays the trace step by step: plan, LLM calls with tokens and $, tool calls with args and results. |
| 7 | Terminal | `.venv/bin/klaus trace st01_multiply-r1 --dir results/traces/2026-12-14-all-openai-phase5-after2` | The same replay from a committed eval trace, no server needed. |
| 8 | Terminal | `.venv/bin/klaus eval` and then open `results/history.md` | The mock suite runs offline for free. history.md lists every measured run, baseline to final. |
| 9 | Terminal | `cat docs/custom-tool.md`, then `bash scripts/fresh_clone_test.sh` | A new tool, from template to eval task, tested from a fresh clone. |

## Recording outline (about 3 minutes)

| Time | Shot | Voice-over |
|---|---|---|
| 0:00-0:15 | README architecture diagram | "Klaus is an agent harness: a planner, tool workers behind one interface, and a policy checked at every step." |
| 0:15-0:45 | Console, step 2 then step 3 | "Each plan, tool call and result streams to the browser as it happens. This one remembers a fact and recalls it." |
| 0:45-1:25 | Discord, steps 1, 4, 5 | "A server gets its own config with one command. A risky call pauses for approval, and only the owner can approve." |
| 1:25-2:00 | Console Runs tab, step 6 | "Every run is an OpenTelemetry trace. The viewer replays it with tokens and cost per model call." |
| 2:00-2:40 | `results/history.md` and the README results table | "Every change was measured on the same task suite, before and after. These numbers come from committed result files; a script checks it." |
| 2:40-3:00 | `docs/custom-tool.md` and the fresh-clone test output | "Adding a tool takes one file and one environment variable, and a script proves it from a fresh clone." |

Recording tips: 1280x800 browser window, console and Discord side by side for steps 4-5, terminal font at 16pt or larger. Cut the model's thinking pauses rather than speeding them up, so the latency you show is honest.
