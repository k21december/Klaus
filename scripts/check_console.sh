#!/usr/bin/env bash
# Full check for the web console: lint, tests, eval, console build, and a
# real-server smoke test. Offline: forces the demo planner, never deploys.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "== bootstrapping .venv"
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt
fi
PY=.venv/bin/python
export KLAUS_PLANNER=demo

echo "== ruff"
"$PY" -m ruff check klaus tests scripts

echo "== pytest"
"$PY" -m pytest -q

echo "== eval gate (mock suite, max 5-point drop)"
"$PY" scripts/eval_gate.py

echo "== web console"
(
  cd web
  npm ci --no-audit --no-fund || npm install --no-audit --no-fund
  npx tsc --noEmit
  npm run build
)

echo "== smoke (real server over HTTP + WebSocket)"
"$PY" scripts/smoke.py

echo "== all console checks passed"
