#!/usr/bin/env bash
# The one merge gate: lint, tests, eval, console build, both smoke modes,
# Docker checks and a secret scan. CI runs exactly this. Offline: demo
# planner, temp state dirs, no OpenAI/Discord calls, never deploys.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "== bootstrapping .venv"
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt
  .venv/bin/pip install -q --no-deps -e .
fi
PY=.venv/bin/python
export KLAUS_PLANNER=demo
unset OPENAI_API_KEY DISCORD_TOKEN || true

summary=()
run() {
  local name=$1; shift
  echo "== $name"
  local start=$SECONDS
  if "$@"; then
    summary+=("ok   $name ($((SECONDS - start))s)")
  else
    summary+=("FAIL $name ($((SECONDS - start))s)")
    printf '%s\n' "${summary[@]}"
    exit 1
  fi
}

web_build() { (cd web && npm ci --no-audit --no-fund && npx tsc --noEmit && npm run build); }
# grep exits 1 on no match, which is the passing case here.
no_env_files() { ! git ls-files | grep -E '(^|/)\.env$'; }
no_secrets() { ! git grep -nE '(sk-[A-Za-z0-9]{20,}|xox[bp]-|discord(app)?\.com/api/webhooks)'; }

run "ruff"             "$PY" -m ruff check klaus tests scripts evals
run "pytest"           "$PY" -m pytest -q
run "eval gate"        "$PY" scripts/eval_gate.py
run "results tables"   "$PY" scripts/render_results.py --check
run "numbers linked"   "$PY" scripts/check_numbers.py
run "web build"        web_build
run "smoke"            "$PY" scripts/smoke.py
run "smoke --public"   "$PY" scripts/smoke.py --public
run "docker checks"    "$PY" scripts/check_docker.py
run "no committed .env" no_env_files
run "secret scan"      no_secrets

echo "== summary"
printf '%s\n' "${summary[@]}"
