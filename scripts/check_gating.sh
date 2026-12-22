#!/usr/bin/env bash
# PUBLIC_SIGNUPS gating check: lint, gating tests, full tests, and a real
# server in public mode. Offline: demo planner, temp state, never deploys.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "== bootstrapping .venv"
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt
fi
PY=.venv/bin/python
export KLAUS_PLANNER=demo
unset OPENAI_API_KEY DISCORD_TOKEN || true

echo "== ruff"
"$PY" -m ruff check klaus tests scripts

echo "== gating tests"
"$PY" -m pytest -q tests/test_gating.py tests/test_accounts.py tests/test_api.py tests/test_discord_intent.py

echo "== full pytest"
"$PY" -m pytest -q

echo "== smoke --public (real server, PUBLIC_SIGNUPS=true)"
"$PY" scripts/smoke.py --public

echo "== gating checks passed"
