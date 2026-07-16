# Klaus

Klaus is an agentic personal assistant. You give it a natural-language goal, and a central planning loop decomposes that goal into a sequence of tool calls, executes them across a set of pluggable workers, feeds results back into context, and recovers when a step fails.

Today Klaus reads and prioritizes your Outlook inbox, sends email, builds a daily agenda from your inbox and Notion, and pushes notifications to Discord and your phone — all driven through a Discord chat interface. Its architecture is built to extend: new capabilities are added as self-registering workers that the agent can immediately plan around.

## Architecture

Klaus is organized around a small agentic core and a set of workers:

    klaus/
      core/
        agent.py       # the planning/execution harness (the brain)
        registry.py    # workers self-register; the agent discovers them here
        notifier.py    # fan-out notifications: Discord DM + phone push (ntfy.sh)
        config.py      # centralized, secret-safe env loading
      workers/
        base.py        # uniform Worker interface (name / describe / run)
        email.py       # Outlook scan, priority brief, and send  [functional]
        notion.py      # read/write Notion agenda items           [functional]
        agenda.py      # combine top emails + Notion into a brief [functional]
        web.py         # general web browsing/ordering            [planned]
        ubereats.py    # food ordering                            [planned]
        projects.py    # generate sites/models/code/hardware      [planned]
        jobs.py        # automated job-application workflow        [planned]
      discord_bot/
        bot.py         # chat interface; routes goals to the agent
    outlook_worker/    # low-level Playwright Outlook scripts the email worker wraps

The agentic harness (core/agent.py): KlausAgent.handle_goal(goal) builds a system prompt from every registered worker's describe() output, asks an LLM to produce an ordered plan of worker actions, then executes step by step — feeding each result back into context and re-planning on failure, bounded by a max-iteration and per-step-retry guard. Steps for not-yet-implemented workers are handled gracefully rather than crashing the run.

The worker interface (workers/base.py): every worker exposes name, describe() (its available actions), and run(action, **kwargs). Because the interface is uniform, the agent calls any worker the same way, and adding a feature is just writing a new worker that registers itself — no changes to the core.

## What works today

- Email (read): scans the Outlook inbox via Playwright, scores messages against a learned priority profile + override rules, and produces a prioritized daily brief.
- Email (send): composes and sends mail through the Outlook web UI, reusing the existing browser session.
- Notion: lists and adds agenda items via the Notion API.
- Agenda: merges top-priority emails and Notion items into one formatted daily brief.
- Notifier: fans a message out to a Discord DM and/or a phone push via ntfy.sh.
- Discord bot: natural-language chat interface — parses intent, runs the Outlook brief, and routes open-ended goals ("klaus do ...") through the agentic harness.

## Roadmap

Planned workers are scaffolded with full interfaces and implementation blueprints (see klaus/ROADMAP.md): general web browsing/ordering, Uber Eats ordering, project generation (sites/models/code/hardware), and an automated job-application workflow. Each action that spends money or submits something is designed behind an explicit human-confirmation gate.

## Tech stack

Python 3.13, OpenAI (planning), Playwright (browser automation), discord.py, Notion API, ntfy.sh (phone push), MSAL, python-dotenv.

## Getting started

    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    playwright install chromium

Create a .env in the project root with the keys Klaus needs:

    DISCORD_TOKEN=...
    OPENAI_API_KEY=...
    NTFY_TOPIC=...          # your ntfy.sh topic for phone push
    NOTION_TOKEN=...        # optional, for the Notion worker

Then run the Discord bot:

    python -m klaus.discord_bot.bot

In Discord, message "klaus check my outlook" for a brief, or "klaus do <goal>" to invoke the agentic harness.

## Notes

- Secrets live in .env and are never committed; personal data under data/ is gitignored.
- AGENTS.md defines the safety rules any AI agent working in this repo must follow.

---

Built by Krishaan Somwanshi.
