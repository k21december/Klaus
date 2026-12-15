#!/usr/bin/env bash
# Start the Klaus web console locally: venv, built console, .env, then the server.
# Refuses the sample password unless KLAUS_ALLOW_SAMPLE_PASSWORD=1 (used by checks).
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "== bootstrapping .venv"
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt
fi
PY=.venv/bin/python

if [ ! -f web/dist/index.html ]; then
  echo "== building web console"
  (cd web && { npm ci || npm install; } && npm run build)
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "== created .env from .env.example; edit KLAUS_OWNER_PASSWORD before real use"
fi

# Ask Python for the password so env vars and .env resolve exactly as the server sees them.
password=$("$PY" -c 'from klaus.core.config import config; print(config.get("KLAUS_OWNER_PASSWORD") or "")')
if [ "${KLAUS_ALLOW_SAMPLE_PASSWORD:-0}" != "1" ]; then
  if [ "$password" = "change-me-now" ] || [ "${#password}" -lt 12 ]; then
    echo "Refusing to start: set KLAUS_OWNER_PASSWORD in .env to 12+ characters (not the sample value)." >&2
    exit 1
  fi
fi

exec "$PY" -m klaus.web
