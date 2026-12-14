#!/usr/bin/env bash
# Phase 3 (the loop) done-when. Exits 0 only if every item holds:
#  - results/history.md has a phase 3 row per loop change (structured, budgets,
#    retry, parallel, context, routing), mock and live, each pointing to a
#    committed results file;
#  - from the JSON files (not the markdown): phase3-final live success beats
#    the "3 before" live run on the same tasks, or ties within 0.5 points at a
#    lower mean $ per task;
#  - budget, retry, parallel and context unit tests run, pass, skip nothing;
#  - the mock eval gate passes and CI is green on the pushed HEAD.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3

tests() {
  local name=$1 out
  echo "== pytest tests/test_loop.py -k $name"
  out=$("$PY" -m pytest tests/test_loop.py -q -rs -k "$name" -p no:cacheprovider 2>&1) \
    || { echo "$out"; exit 1; }
  echo "$out" | tail -1
  if echo "$out" | grep -qiE '[0-9]+ skipped'; then echo "FAIL: $name tests were skipped"; exit 1; fi
  echo "$out" | grep -qE '[0-9]+ passed' || { echo "FAIL: no $name tests ran"; exit 1; }
}
tests budget
tests retry
tests parallel
tests context

echo "== history rows and final vs before (from JSON)"
"$PY" - <<'PYEOF'
import json, re, subprocess, sys
from pathlib import Path

fail = []
rows = []
for line in Path("results/history.md").read_text().splitlines():
    if line.startswith("| 20"):
        cells = [c.strip() for c in line.strip("|").split("|")]
        m = re.search(r"\(([^)]+\.json)\)", cells[-1])
        rows.append({"phase": cells[1], "suite": cells[3],
                     "file": Path("results") / m.group(1) if m else None})

tracked = set(subprocess.run(["git", "ls-files", "results"], capture_output=True, text=True,
                             check=True).stdout.split())
def rows_for(phase, suite):
    return [r for r in rows if r["phase"] == phase and r["suite"].startswith(suite)]

changes = ("structured", "budgets", "retry", "parallel", "context", "routing")
count = 0
for change in changes:
    for suite in ("mock", "all"):
        found = rows_for(f"3 {change}", suite)
        if not found:
            fail.append(f"history.md: no '3 {change}' row for suite {suite}")
        for r in found:
            count += 1
            if r["file"] is None or str(r["file"]) not in tracked:
                fail.append(f"history.md: '3 {change}' {suite} row points to uncommitted {r['file']}")
print(f"phase 3 change rows: {count}")
if count < 6:
    fail.append(f"expected at least 6 phase 3 change rows, found {count}")

def load(path):
    report = json.loads(Path(path).read_text())
    s = report["summary"]
    if s.get("planner") != "openai" or s.get("partial") is not False:
        fail.append(f"{path}: not a complete openai run")
    return report

before_rows = rows_for("3 before", "all")
final_path = Path("results/phase3-final-live.json")
if not before_rows or not final_path.exists():
    fail.append("need a '3 before' live row and results/phase3-final-live.json")
else:
    before, final = load(before_rows[0]["file"]), load(final_path)
    if str(final_path) not in tracked:
        fail.append(f"{final_path} is not committed")
    if not Path("results/phase3-final-mock.json").exists():
        fail.append("results/phase3-final-mock.json missing")
    common = {t["id"] for t in before["tasks"]} & {t["id"] for t in final["tasks"]}
    def stats(report):
        tasks = [t for t in report["tasks"] if t["id"] in common]
        rate = 100.0 * sum(t["success"] for t in tasks) / len(tasks)
        return rate, sum(t["cost_usd"] for t in tasks) / len(tasks)
    (b_rate, b_cost), (f_rate, f_cost) = stats(before), stats(final)
    print(f"same {len(common)} tasks: before {b_rate:.1f}% ${b_cost:.6f}/task, "
          f"final {f_rate:.1f}% ${f_cost:.6f}/task "
          f"(final overall {final['summary']['success_rate']:.1f}% on "
          f"{final['summary']['n_tasks']} runs)")
    if not (f_rate > b_rate or (abs(f_rate - b_rate) <= 0.5 and f_cost < b_cost)):
        fail.append("final live run does not beat phase 3 before on success, "
                    "nor tie within 0.5 points at lower cost per task")
for f in fail:
    print("FAIL", f)
sys.exit(1 if fail else 0)
PYEOF

echo "== eval gate"
"$PY" scripts/eval_gate.py
echo "== CI on pushed HEAD"
bash scripts/ci_green.sh
echo "check_p3: all done-when items hold"
