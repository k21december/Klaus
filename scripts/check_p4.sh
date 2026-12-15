#!/usr/bin/env bash
# Phase 4 (distributed runtime + observability, roadmap 4 and 5) done-when.
# Exits 0 only if every item holds:
#  - redis-server is installed;
#  - the queue tests run against a real redis-server, the kill test by name,
#    with nothing skipped;
#  - a results/loadtest-*.json with 1, 2 and 4 worker rows and its .png are committed;
#  - the trace-cost == eval-report tests pass (fresh run, every committed
#    traced report, and /api/costs), nothing skipped;
#  - scripts/check_ui.py passes (run viewer at 390x844, no horizontal scroll);
#  - results/history.md has "4 before" and "4 after" rows for mock and live,
#    each pointing to a committed results file, and the "after" reports carry traces;
#  - the mock eval gate passes and CI is green on the pushed HEAD.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3

echo "== redis-server"
command -v redis-server >/dev/null || { echo "FAIL: redis-server not installed"; exit 1; }
redis-server --version

run_tests() {
  local label=$1; shift
  local out
  echo "== pytest $label"
  out=$("$PY" -m pytest -q -rs -p no:cacheprovider "$@" 2>&1) || { echo "$out"; exit 1; }
  echo "$out" | tail -1
  if echo "$out" | grep -qiE '[0-9]+ skipped'; then echo "FAIL: $label: tests were skipped"; exit 1; fi
  echo "$out" | grep -qE '[0-9]+ passed' || { echo "FAIL: $label: no tests ran"; exit 1; }
}
run_tests "queue (all)" tests/test_queue.py
run_tests "queue kill test" tests/test_queue.py -k test_queue_kill_worker_mid_task
run_tests "trace cost == report" tests/test_tracing.py -k "cost"

echo "== load test, history rows, traced after-reports (committed files only)"
"$PY" - <<'PYEOF'
import json, re, subprocess, sys
from pathlib import Path

tracked = set(subprocess.run(["git", "ls-files", "results"], capture_output=True, text=True,
                             check=True).stdout.split())
fail = []

loads = [p for p in sorted(Path("results").glob("loadtest-*.json")) if str(p) in tracked]
good = [p for p in loads
        if {1, 2, 4} <= {r["workers"] for r in json.loads(p.read_text())["rows"]}
        and str(p.with_suffix(".png")) in tracked]
if not good:
    fail.append("no committed results/loadtest-*.json with 1, 2 and 4 worker rows and a .png")
else:
    for r in json.loads(good[-1].read_text())["rows"]:
        print(f"{good[-1].name}: {r['workers']} workers  {r['throughput_tasks_per_s']:.1f} tasks/s  "
              f"p95 {r['p95_latency_s']:.2f} s  {r['goals_ok']}/{r['goals']} ok")

rows = []
for line in Path("results/history.md").read_text().splitlines():
    if line.startswith("| 20"):
        cells = [c.strip() for c in line.strip("|").split("|")]
        m = re.search(r"\(([^)]+\.json)\)", cells[-1])
        rows.append({"phase": cells[1], "suite": cells[3],
                     "file": Path("results") / m.group(1) if m else None})
for phase in ("4 before", "4 after"):
    for suite in ("mock", "all"):
        found = [r for r in rows if r["phase"] == phase and r["suite"].startswith(suite)]
        if not found:
            fail.append(f"history.md: no '{phase}' row for suite {suite}")
        for r in found:
            if r["file"] is None or str(r["file"]) not in tracked:
                fail.append(f"history.md: '{phase}' {suite} row points to uncommitted {r['file']}")
            elif phase == "4 after":
                trace_dir = json.loads(r["file"].read_text())["summary"].get("trace_dir")
                if not trace_dir or not any(t.startswith(trace_dir + "/") for t in
                        subprocess.run(["git", "ls-files", trace_dir], capture_output=True,
                                       text=True, check=True).stdout.split()):
                    fail.append(f"{r['file']}: traces not committed")
                else:
                    print(f"{r['file']}: traces in {trace_dir}")
for f in fail:
    print("FAIL:", f)
sys.exit(1 if fail else 0)
PYEOF

echo "== run viewer UI check (390x844)"
(cd web && npm run build >/dev/null)
"$PY" scripts/check_ui.py

echo "== eval gate"
"$PY" scripts/eval_gate.py

echo "== CI on pushed HEAD"
bash scripts/ci_green.sh

echo "check_p4: all done-when items hold"
