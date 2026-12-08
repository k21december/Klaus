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

`scripts/eval.py` runs a few demo-planner goals and prints success rate and latency. It does not call OpenAI.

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
