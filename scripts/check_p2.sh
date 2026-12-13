#!/usr/bin/env bash
# Phase 2 (tool protocol and MCP) done-when. Exits 0 only if every item holds.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3

# Each group must run at least one test, pass, and skip nothing.
tests() {
  local name=$1 out
  echo "== pytest -k $name"
  out=$("$PY" -m pytest -q -rs -k "$name" -p no:cacheprovider 2>&1) || { echo "$out"; exit 1; }
  echo "$out" | tail -1
  if echo "$out" | grep -qiE '[0-9]+ skipped'; then echo "FAIL: $name tests were skipped"; exit 1; fi
  echo "$out" | grep -qE '[0-9]+ passed' || { echo "FAIL: no $name tests ran"; exit 1; }
}
tests heartbeat
tests mcp_client
tests mcp_server
tests schema

echo "== proposals, history rows, MCP eval tasks"
"$PY" - <<'PYEOF'
import json, re, sys
from pathlib import Path

fail = []
if not re.search(r"^## Remote workers", Path("PROPOSALS.md").read_text(), re.M):
    fail.append("PROPOSALS.md has no '## Remote workers' section")

rows = [line for line in Path("results/history.md").read_text().splitlines()
        if line.startswith("| 20")]
def files(phase, suite):
    found = []
    for line in rows:
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells[1] == phase and cells[3].startswith(suite):
            m = re.search(r"\(([^)]+\.json)\)", cells[-1])
            found.append(Path("results") / m.group(1) if m else None)
    return found
for phase in ("2 before", "2 after"):
    for suite in ("mock", "all"):
        got = files(phase, suite)
        if not got:
            fail.append(f"history.md: no '{phase}' row for suite {suite}")
        for path in got:
            if path is None or not path.exists():
                fail.append(f"history.md: '{phase}' {suite} row points to missing {path}")

mcp_ids = {json.loads(p.read_text())["id"] for p in Path("evals/tasks").glob("*.json")
           if "mcp_config" in json.loads(p.read_text())}
if len(mcp_ids) < 2:
    fail.append(f"expected 2-3 MCP eval tasks, found {sorted(mcp_ids)}")
latest = (files("2 after", "mock") or [None])[-1]
if latest is not None and latest.exists():
    report = json.loads(latest.read_text())
    ran = {r["id"]: r["success"] for r in report["tasks"]}
    for task_id in sorted(mcp_ids):
        if not ran.get(task_id):
            fail.append(f"{latest}: MCP task {task_id} missing or failed")
    print(f"MCP tasks passed in {latest}: {sorted(mcp_ids)}")
live = (files("2 after", "all") or [None])[-1]
if live is not None and live.exists():
    report = json.loads(live.read_text())
    s = report["summary"]
    if s.get("planner") != "openai" or s.get("partial") is not False:
        fail.append(f"{live}: not a complete openai run")
    for task_id in sorted(mcp_ids):
        runs = [r["success"] for r in report["tasks"] if r["id"] == task_id]
        if not runs or not all(runs):
            fail.append(f"{live}: MCP task {task_id} runs {runs}")
for f in fail:
    print("FAIL", f)
sys.exit(1 if fail else 0)
PYEOF

echo "== eval gate"
"$PY" scripts/eval_gate.py
echo "== CI on pushed HEAD"
bash scripts/ci_green.sh
echo "check_p2: all done-when items hold"
