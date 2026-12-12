# Klaus — Roadmap

## Working ✅

| Feature | Module | Description | Approach |
|---------|--------|-------------|----------|
| **Agentic Harness** | `klaus/core/agent.py` | LLM-based goal planning and multi-step execution with retry/replan. | OpenAI API for planning → registry dispatch → result-fed replanning loop. |
| **Worker Registry** | `klaus/core/registry.py` | Central catalog of all workers with auto-discovery. | Import-time registration; workers expose a uniform `describe()` + `run()` interface. |
| **Notifier** | `klaus/core/notifier.py` | Fan-out notifications: Discord DM + phone push via ntfy.sh. | Direct Discord client DMs; HTTP POST to ntfy.sh. |
| **Config** | `klaus/core/config.py` | Centralized env-var loading. Never prints secrets. | `python-dotenv` + `os.getenv` with `require()` for mandatory keys. |
| **Email — Read/Scan/Brief** | `klaus/workers/email.py` | Outlook inbox scanning, priority scoring, daily brief. | Wraps existing `outlook_worker/` Playwright scripts behind the Worker interface. |
| **Email — Send** | `klaus/workers/email.py` | Compose and send email via Outlook web UI. | Playwright persistent browser context → compose → fill → send. |
| **Notion — Agenda** | `klaus/workers/notion.py` | List and add items in a Notion database. | `notion-client` SDK with `NOTION_TOKEN` from env. |
| **Daily Agenda** | `klaus/workers/agenda.py` | Combine top emails + Notion items into a formatted daily brief. | Calls email + notion workers, formats result, optionally triggers notifier. |
| **Discord Bot** | `klaus/discord_bot/bot.py` | Chat interface with intent parsing and agentic goal routing. | Preserves original Outlook flow; adds `klaus do <goal>` → harness. |
| **Web Browsing** | `klaus/workers/web.py` | Shared browser-automation foundation: open pages, get text, click, fill, screenshot. | Playwright persistent context (lazy-init, configurable headless). Other browser workers reuse this context. |
| **Public-signup gate** | `klaus/core/policy.py`, `klaus/web/` | `PUBLIC_SIGNUPS` opens signup; non-owners get only `utility.*` and `projects.list_templates`. | Policy checked in `KlausAgent` before every step (default-deny); per-user goal limit and per-IP signup/login limits; `DISCORD_OWNER_ID` gate. |
| **Project Generation** | `klaus/workers/projects.py` | Generate project scaffolds (websites, ML models, code, APIs, hardware) from specs. | OpenAI generates file tree + contents; written to `projects/<name>/`. Fully functional. |

## In Progress 🔨

| Feature | Module | Description | Status |
|---------|--------|-------------|--------|
| **Uber Eats Ordering** | `klaus/workers/ubereats.py` | Search restaurants, browse menus, add to cart. | Search / menu / add-to-cart flows are implemented but **selectors require live verification**. Checkout is **gated, not complete**: on confirmation it sends a notifier alert and stops — there is no code path that places the order (no reply-based confirmation yet), so ordering cannot complete automatically. Requires one-time manual login. |
| **Job Applications** | `klaus/workers/jobs.py` | Search Handshake postings and prepare tailored materials via OpenAI. | Posting search and OpenAI cover-letter preparation are implemented but **selectors require live verification**. Submission is **gated, not complete**: on confirmation it sends a notifier alert, logs a `pending_confirmation` entry, and stops — the application form is never filled or submitted (no reply-based confirmation yet). Requires one-time school SSO login. |

## Planned 📋

_All previously planned features have been built.  Future ideas:_

| Feature | Description |
|---------|-------------|
| **Reply-based confirmation** | Allow the notifier to receive replies from Discord/ntfy so hard-gated actions (checkout, submit) can proceed automatically after human acknowledgement. |
| **PDF resume parsing** | Add proper PDF text extraction for the jobs worker's `prepare_application` action. |
| **Selector auto-repair** | Use LLM + screenshot analysis to detect and suggest selector fixes when browser workers fail. |
| **Bring-your-own model key** | Encrypt a per-account OpenAI key. Today every account uses the server `OPENAI_API_KEY` or the demo planner. |
| **Shared rate limits** | Move the in-memory limit counters to Redis before running more than one replica. |
| **Usage metering** | A per-account counter and a free-tier cap. A per-minute rate limit for non-owners already exists. |
| **Onboarding** | A short setup after public signup (key, tools, example task). |
| **OAuth** | GitHub or Google sign-in beside email and password. |
| **Hosted browser sandbox** | Run Playwright somewhere other than the operator's machine before offering those tools to non-owners. |
