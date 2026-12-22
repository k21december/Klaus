#!/usr/bin/env bash
# Roadmap phase 4 (distributed runtime) done-when, judged alone. Exits 0 only if:
#  - redis-server is installed;
#  - tests/test_queue.py passes against a real redis-server, and
#    test_queue_kill_worker_mid_task passes by node id, with nothing skipped;
#  - the newest committed results/loadtest-*.json has measured rows for 1, 2 and 4
#    workers (every goal ok, throughput and p95 > 0) and its .png is committed;
#  - results/history.md has a load-test row linking that file whose numbers equal
#    what scripts/history_row.py --loadtest generates from it.
# Tracing, costs and the run viewer (roadmap phase 5) are checked by check_tracing.sh.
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
run_tests "kill worker mid-task" "tests/test_queue.py::test_queue_kill_worker_mid_task"

echo "== committed load test and its history.md row"
"$PY" - <<'PYEOF'
import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, "scripts")
from history_row import loadtest_row

tracked = set(subprocess.run(["git", "ls-files", "results"], capture_output=True, text=True,
                             check=True).stdout.split())
loads = sorted(p for p in Path("results").glob("loadtest-*.json") if str(p) in tracked)
if not loads:
    sys.exit("FAIL: no committed results/loadtest-*.json")
path = loads[-1]
fail = []
rows = {r["workers"]: r for r in json.loads(path.read_text())["rows"]}
for w in (1, 2, 4):
    r = rows.get(w)
    if r is None:
        fail.append(f"{path}: no {w}-worker row")
        continue
    print(f"{path.name}: {w} workers  {r['throughput_tasks_per_s']:.1f} tool tasks/s  "
          f"p95 {r['p95_latency_s']:.2f} s  {r['goals_ok']}/{r['goals']} ok")
    if not (r["throughput_tasks_per_s"] > 0 and r["p95_latency_s"] > 0 and r["goals_ok"] == r["goals"]):
        fail.append(f"{path}: {w}-worker row is not a clean measured run")
if str(path.with_suffix(".png")) not in tracked:
    fail.append(f"{path.with_suffix('.png')} not committed")
history = Path("results/history.md").read_text().splitlines()
linked = [line for line in history if f"]({path.name})" in line]
if not linked:
    fail.append(f"results/history.md has no row linking {path.name}")
elif not any(line.split(" | ")[2:] == loadtest_row(str(path), "").split(" | ")[2:] for line in linked):
    fail.append(f"results/history.md row for {path.name} does not match the file")
for f in fail:
    print("FAIL:", f)
sys.exit(1 if fail else 0)
PYEOF

echo "check_p4: all done-when items hold"
