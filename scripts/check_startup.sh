#!/usr/bin/env bash
# Phase 3 check: lint, Discord bot tests, Docker checks, and a real local boot
# through start_local.sh answering /api/health. Offline; never deploys.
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

echo "== discord bot tests"
"$PY" -m pytest -q tests/test_discord_bot.py tests/test_discord_intent.py

echo "== docker checks"
"$PY" scripts/check_docker.py | tee /tmp/klaus-check-docker.$$
docker_line=$(tail -n 1 /tmp/klaus-check-docker.$$)
rm -f /tmp/klaus-check-docker.$$

echo "== local boot via start_local.sh"
state=$(mktemp -d)
log="$state/server.log"
port=$("$PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
server=""
cleanup() {
  if [ -n "$server" ]; then kill "$server" 2>/dev/null || true; wait "$server" 2>/dev/null || true; fi
  rm -rf "$state"
}
trap cleanup EXIT

KLAUS_ALLOW_SAMPLE_PASSWORD=1 KLAUS_STATE_DIR="$state" KLAUS_HOST=127.0.0.1 KLAUS_PORT="$port" \
  bash scripts/start_local.sh >"$log" 2>&1 &
server=$!

if ! "$PY" - "$port" <<'PYEOF'
import json, sys, time, urllib.request
url = f"http://127.0.0.1:{sys.argv[1]}/api/health"
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            body = json.load(resp)
            if resp.status == 200 and body.get("status") == "ok":
                print(f"[startup] {url} -> 200 {body['status']} (planner {body['planner']['name']})")
                sys.exit(0)
    except OSError:
        pass
    time.sleep(0.5)
print(f"[startup] {url} never answered ok within 20 s")
sys.exit(1)
PYEOF
then
  echo "== server log"; cat "$log"
  exit 1
fi
grep -q "Klaus console: http://127.0.0.1:$port" "$log" || { echo "server did not log its URL"; cat "$log"; exit 1; }

echo "$docker_line"
echo "== startup checks passed"
