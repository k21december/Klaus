# Klaus

Klaus is a personal agent. You give it a goal in plain language. A planner turns that into tool calls, workers run them, and you can watch each step.

It started as an Outlook assistant on Discord. The same workers now sit behind a web console with an owner login. The data model already has a user on every task, so opening it to other people later is a flag, not a rewrite. That flag ships **off**.

Built by Krishaan Somwanshi.

## Architecture

```mermaid
flowchart LR
  discord[Discord bot]
  console[Web console]
  api[FastAPI]
  agent[KlausAgent]
  planner[Planner]
  registry[Worker registry]
  db[(SQLite users and tasks)]

  discord --> agent
  console --> api
  api --> agent
  api --> db
  agent --> planner
  agent --> registry
  registry --> utility[utility]
  registry --> email[email]
  registry --> notion[notion]
  registry --> web[web]
  registry --> projects[projects]
  registry --> jobs[jobs]
  registry --> ubereats[ubereats]
```

| Piece | Role |
| --- | --- |
| `klaus/core/agent.py` | Plans, runs steps, replans on failure, streams events |
| `klaus/core/planner.py` | OpenAI when `OPENAI_API_KEY` is set, otherwise a demo planner |
| `klaus/core/registry.py` | Workers register themselves and report health |
| `klaus/core/history.py` | Users, sessions, and tasks. Every task has a `user_id` |
| `klaus/discord_bot/bot.py` | Existing Discord front end |
| `klaus/web` | Session login and the console API |
| `web/` | React console |

Host tools (Outlook, Playwright, Notion via the server token, Uber Eats, Handshake, agenda) run for the **owner** only. Other accounts, if you turn signups on, get `utility` and `projects.list_templates`.

Uber Eats checkout and Handshake submit still stop before placing an order or sending an application.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd web && npm install && npm run build && cd ..
cp .env.example .env
```

Edit `.env` and set a real `KLAUS_OWNER_PASSWORD`. Then:

```bash
python -m klaus.web
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and sign in with `KLAUS_OWNER_EMAIL` and that password.

![Sign in](docs/screenshots/login.png)

![Console](docs/screenshots/console.png)

Without `OPENAI_API_KEY`, the demo planner handles prompts like “What is 17 * 23?” and “List project templates”. With a key, the OpenAI planner can use the rest of the owner’s workers.

Discord, unchanged:

```bash
python -m klaus.discord_bot.bot
```

That process needs `DISCORD_TOKEN`. Intent parsing uses OpenAI when a key is present and keywords otherwise.

One-command local run:

```bash
docker compose up --build
```

The sample password in Compose is `change-me-now`. Change `KLAUS_OWNER_PASSWORD` before anyone else can reach the port. State is the `klaus-state` volume.

## Deploy

One container serves the API and the built console. Put it on any host that runs Docker, set the variables in `.env.example`, and keep `PUBLIC_SIGNUPS=false`.

Use a persistent disk mounted at `/app/state` (or set `DATABASE_URL` later — today the database is SQLite in that directory). Put TLS in front of the container. Set `KLAUS_COOKIE_SECURE=true` once the site is on HTTPS.

Suggested env for a private URL:

- `KLAUS_OWNER_EMAIL`
- `KLAUS_OWNER_PASSWORD` (long, not the sample)
- `PUBLIC_SIGNUPS=false`
- `OPENAI_API_KEY` if you want open-ended planning
- `KLAUS_COOKIE_SECURE=true`

## Tests

```bash
pip install -r requirements-dev.txt
ruff check klaus tests scripts
pytest
python scripts/eval.py
```

`scripts/eval.py` runs a few demo-planner goals and prints success rate and latency. It does not call OpenAI, and it exits non-zero if any goal misses.

One command runs everything the console depends on:

```bash
bash scripts/check_console.sh
```

It creates `.venv` if missing, then runs ruff, pytest, the eval, `npm ci` + `tsc --noEmit` + `npm run build` in `web/`, and `scripts/smoke.py`. The smoke script starts the real server (`python -m klaus.web`) on a free port with the demo planner and a temp state dir, logs in over HTTP, drives the real WebSocket to `17 * 23 = 391`, sends bad JSON, drops a socket mid-goal, and checks `GET /` serves the built console. Nothing talks to OpenAI or Discord.

## Console streaming design

The full event list lives in one place, the docstring at the top of `klaus/core/events.py`. `web/src/types.ts` has the same list as a TypeScript union (`ServerMessage`), so the compiler flags a renamed field in the UI.

Why it is built this way:

- **Flat, typed events.** Each message is `{"type": ..., ...}`: `ready`, `task`, `planner`, `plan`, `tool_call`, `tool_result`, `final`, `error`. The UI switches on `type` and needs no unwrapping. `tool_result` carries `duration_ms`, so the console shows how long each worker call took.
- **Exactly one terminal event per goal.** A goal ends with `final` (it worked) or `error` (it was rejected or it failed). The agent writes its own `final`/`error` into the stored trace, but the server keeps those off the socket and sends one terminal message built from the finished task row. The UI can then unlock the Send button on the first terminal message without counting. This holds even when the planner raises or a worker raises.
- **When a goal counts as failed.** A goal is `error` if it raised, if the planner failed, or if every tool call it made failed. Before this change, a goal whose only step crashed was still saved as `success`.
- **Bad input never kills the socket.** Bad JSON, a missing goal, an empty goal, or a goal over 2000 characters gets an `error` message and the socket stays open. REST `POST /api/tasks` uses the same check and returns 422 with the same wording. 2000 characters is plenty for a task and keeps a pasted novel out of the planner prompt and the database.
- **Disconnects cancel cleanly.** Workers run in a thread, and Python cannot kill a thread safely. So the server sets a cancel flag when a send fails, and the runner checks that flag every time the agent emits an event. The worker call already running finishes, then the run stops and the row is saved as `cancelled`. On startup, any row still marked `running` (the process died mid-task) is also marked `cancelled`. A task row never stays `running` forever.
- **One socket per session, with reconnect.** The console used to open a new socket for every goal. Now it keeps one, shows its state in the top bar (Connecting, Connected, Reconnecting n/5, Offline + Retry), and reconnects after a drop with backoff of 1s, 2s, 4s, 8s, 15s before giving up. An `error` before `ready` means the session cookie is bad, and retrying won't fix that, so it stops there. If the socket drops mid-goal, that turn is marked as an error because the server has already cancelled it.
- **Demo planner fallback.** Any goal it has no rule for, like "write me a poem", gets the `utility.help` answer listing what the demo can do. A test runs every eval goal plus that one.

## Going public later

The switch is `PUBLIC_SIGNUPS=true`. New accounts can sign up. They are rate-limited (`KLAUS_RATE_LIMIT_PER_MINUTE`, default 12) and cannot run host tools.

Still to build before that is a real product for strangers:

- Encrypted per-user model keys, and a free tier on the server key
- Usage metering beyond the per-minute limit
- An onboarding flow
- OAuth
- A sandbox for browser tools, so they are not the operator’s machine
- A lawyer-reviewed privacy policy and terms

Details are in `klaus/ROADMAP.md`.

## Layout

```
klaus/core          planner, registry, accounts, task history
klaus/workers       utility, email, notion, agenda, web, projects, jobs, ubereats
klaus/discord_bot   Discord front end
klaus/web           FastAPI console
web/                React UI
outlook_worker/     Playwright scripts the email worker wraps
```

Secrets stay in `.env`. Personal mailbox data under `data/` is gitignored and is not read by the web app.
