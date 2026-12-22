#!/usr/bin/env bash
# One-command local run, checked for real: `docker compose up` builds and
# starts Klaus, /api/health is ok, and `klaus run` (the CLI stand-in for the
# Discord bot) completes a sample task inside the container. Always tears down.
set -euo pipefail
cd "$(dirname "$0")/.."

if docker info >/dev/null 2>&1; then DOCKER=(docker)
elif sudo -n docker info >/dev/null 2>&1; then DOCKER=(sudo -n docker)
else echo "check_compose: no reachable Docker daemon (try: sudo dockerd &)"; exit 1; fi

PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
export KLAUS_HTTP_PORT=$PORT
export KLAUS_OWNER_PASSWORD="check-$RANDOM-$RANDOM"   # throwaway, never written to disk
export KLAUS_PLANNER=demo
export OPENAI_API_KEY="" DISCORD_TOKEN=""
# `sudo` drops the environment unless told to keep these names.
if [ "${DOCKER[0]}" = sudo ]; then
  DOCKER=(sudo -n --preserve-env=KLAUS_HTTP_PORT,KLAUS_OWNER_PASSWORD,KLAUS_PLANNER,OPENAI_API_KEY,DISCORD_TOKEN docker)
fi
COMPOSE=("${DOCKER[@]}" compose -p "klaus-check-$$")

cleanup() { "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

"${COMPOSE[@]}" up -d --build --wait --wait-timeout 180

health=$(curl -fsS "http://127.0.0.1:$PORT/api/health")
echo "health: $health"
python3 -c 'import json,sys; sys.exit(json.loads(sys.argv[1])["status"] != "ok")' "$health"

answer=$("${COMPOSE[@]}" exec -T klaus klaus run "What is 17 * 23?")
echo "klaus run: $answer"
grep -q 391 <<<"$answer"
echo "check_compose: ok"
