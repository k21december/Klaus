# Agent Rules for Klaus

## Hard security rules — never violate
- NEVER read, open, print, display, copy, move, or commit the file `.env`. It contains live secrets.
- NEVER read or commit anything under `data/` — especially `data/browser_profile/` (a live browser session) and any `data/*.json` (real personal email data).
- NEVER remove entries from `.gitignore`.
- Do not print secrets, tokens, or credentials in output or logs.

## Project intent
- Klaus is a personal-assistant agent. Preserve all existing working functionality
  (Outlook worker + Discord bot) when refactoring.
- New/unbuilt features must be honest stubs: real signatures, docstrings, and a STATUS
  line in the top docstring (functional vs. planned). Do not fake working integrations.

## Before finishing
- Do not stage or commit `.env`, `data/`, `.venv/`, `__pycache__/`, or `logs/`.
