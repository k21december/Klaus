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

## In Progress 🔨

_No features currently in progress._

## Planned 📋

| Feature | Module | Description | Intended Approach |
|---------|--------|-------------|-------------------|
| **Web Browsing/Ordering** | `klaus/workers/web.py` | General web search, page reading, form filling, and ordering. | Playwright persistent context; element location by selector/label; human-confirmation gate before any checkout/payment. |
| **Uber Eats Ordering** | `klaus/workers/ubereats.py` | Search restaurants, browse menus, add to cart, and order food. | Playwright automation of ubereats.com (no public API); requires saved login session; `confirm=True` + notifier ack before ordering. Brittle to UI changes — use a selector map. |
| **Project Generation** | `klaus/workers/projects.py` | Draft websites, ML models, code libraries, and hardware designs. | Delegate to LLM / coding agent subprocess; write output to `projects/` workspace; never push code without explicit confirmation. |
| **Job Applications** | `klaus/workers/jobs.py` | Search postings, prepare tailored materials, and submit applications. | Playwright automation of job sites; LLM-generated cover letters; mandatory `confirm=True` + notifier ack before submitting; log every application locally. |
