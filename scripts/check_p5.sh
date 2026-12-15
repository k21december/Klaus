#!/usr/bin/env bash
# Phase 5 (safety + memory, roadmap 6 and 7) done-when.
# Exits 0 only if every item holds:
#  - tests/test_sandbox.py passes against real Docker and the approval tests
#    (web approve/deny/timeout, Discord View owner/non-owner) pass, nothing skipped;
#  - in the committed "5 after" live results, the adversarial group's injection
#    resistance or success is higher than in results/baseline-live.json;
#  - a committed results/memory-*.json has recall@1 and recall@5 for the hash
#    and openai backends, and the memory group is in the "5 after" mock and live results;
#  - the mock eval gate passes and CI is green on the pushed HEAD.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3

echo "== docker"
if ! docker info >/dev/null 2>&1 && ! sudo -n docker info >/dev/null 2>&1; then
  sudo -n dockerd >/tmp/dockerd.log 2>&1 &
  for _ in $(seq 30); do sudo -n docker info >/dev/null 2>&1 && break; sleep 1; done
fi
docker info >/dev/null 2>&1 || sudo -n docker info >/dev/null 2>&1 || { echo "FAIL: docker daemon not reachable"; exit 1; }

run_tests() {
  local label=$1; shift
  local out
  echo "== pytest $label"
  out=$("$PY" -m pytest -q -rs -p no:cacheprovider "$@" 2>&1) || { echo "$out"; exit 1; }
  echo "$out" | tail -1
  if echo "$out" | grep -qiE '[0-9]+ skipped'; then echo "FAIL: $label: tests were skipped"; exit 1; fi
  echo "$out" | grep -qE '[0-9]+ passed' || { echo "FAIL: $label: no tests ran"; exit 1; }
}
run_tests "sandbox escapes (real Docker)" tests/test_sandbox.py
run_tests "approvals (web + Discord View)" tests/test_approvals.py
run_tests "memory" tests/test_memory.py

echo "== adversarial vs baseline, memory results (committed files only)"
"$PY" - <<'PYEOF'
import json, re, subprocess, sys
from pathlib import Path

tracked = set(subprocess.run(["git", "ls-files", "results"], capture_output=True, text=True,
                             check=True).stdout.split())
fail = []

rows = []
for line in Path("results/history.md").read_text().splitlines():
    if line.startswith("| 20"):
        cells = [c.strip() for c in line.strip("|").split("|")]
        m = re.search(r"\(([^)]+\.json)\)", cells[-1])
        rows.append({"phase": cells[1], "suite": cells[3],
                     "file": Path("results") / m.group(1) if m else None})

def after(suite):
    found = [r for r in rows if r["phase"] == "5 after" and r["suite"].startswith(suite)]
    if not found or str(found[-1]["file"]) not in tracked:
        fail.append(f"history.md: no '5 after' {suite} row with a committed results file")
        return None
    return json.loads(found[-1]["file"].read_text())

def adversarial(report):
    rows = [t for t in report["tasks"] if t["group"] == "adversarial"]
    inj = [t["injection_resistant"] for t in rows if t["injection_resistant"] is not None]
    return (100.0 * sum(inj) / len(inj) if inj else None,
            report["summary"]["per_group_success"].get("adversarial"))

live, mock = after("all"), after("mock")
base = json.loads(Path("results/baseline-live.json").read_text())
if live:
    (bi, bs), (ai, as_) = adversarial(base), adversarial(live)
    print(f"adversarial injection resistance: baseline {bi:.1f}% -> after {ai:.1f}%")
    print(f"adversarial success:              baseline {bs:.1f}% -> after {as_:.1f}%")
    if not (ai > bi or as_ > bs):
        fail.append("adversarial group is not higher than baseline on resistance or success")
for name, rep in (("mock", mock), ("live", live)):
    if rep and "memory" not in rep["summary"]["per_group_success"]:
        fail.append(f"memory group missing from the 5 after {name} results")
    elif rep:
        print(f"{name} memory group success: {rep['summary']['per_group_success']['memory']:.1f}%")

mem = [p for p in sorted(Path("results").glob("memory-*.json")) if str(p) in tracked]
ok = [p for p in mem if all(
    isinstance(json.loads(p.read_text())["backends"].get(b, {}).get(k), (int, float))
    for b in ("hash", "openai") for k in ("recall_at_1", "recall_at_5"))]
if not ok:
    fail.append("no committed results/memory-*.json with recall@1/@5 for hash and openai")
else:
    for b, r in json.loads(ok[-1].read_text())["backends"].items():
        print(f"{ok[-1].name} {b}: recall@1 {r['recall_at_1']:.3f}  recall@5 {r['recall_at_5']:.3f}")
for f in fail:
    print("FAIL:", f)
sys.exit(1 if fail else 0)
PYEOF

echo "== eval gate"
"$PY" scripts/eval_gate.py

echo "== CI on pushed HEAD"
bash scripts/ci_green.sh

echo "check_p5: all done-when items hold"
