#!/usr/bin/env bash
# Phase 1 (roadmap 0 + 1) done-when. Exits 0 only if every item holds.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3

echo "== tasks, baselines, history, EXPLAIN"
"$PY" - <<'PYEOF'
import json, sys
from collections import Counter
from pathlib import Path

fail = []
tasks = [json.loads(p.read_text()) for p in sorted(Path("evals/tasks").glob("*.json"))]
tasks = [t for t in tasks if "mcp_config" not in t]  # phase 2 adds MCP tasks on top
groups = Counter(t["group"] for t in tasks)
want = {"single_tool", "multi_step", "retrieval", "recovery", "adversarial"}
if len(tasks) != 40 or set(groups) != want or any(n != 8 for n in groups.values()):
    fail.append(f"evals/tasks must be 40 files, 8 per group; got {len(tasks)} {dict(groups)}")

ROW = ["id", "group", "success", "steps", "tokens_in", "tokens_out", "cost_usd",
       "latency_s", "tool_errors", "injection_resistant"]
SUMMARY = ["success_rate", "mean_steps", "tokens_in", "tokens_out", "cost_usd",
           "p50_latency_s", "p95_latency_s", "total_latency_s", "tool_error_rate",
           "injection_resistance_rate", "per_group_success", "model", "planner",
           "temperature", "partial"]
for name in ("baseline-mock", "baseline-live"):
    path = Path(f"results/{name}.json")
    if not path.exists():
        fail.append(f"{path} missing"); continue
    report = json.loads(path.read_text())
    s, rows = report.get("summary", {}), report.get("tasks", [])
    missing = [k for k in SUMMARY if k not in s]
    if missing: fail.append(f"{path}: summary missing {missing}")
    if len(rows) < 40: fail.append(f"{path}: only {len(rows)} task rows")
    for r in rows:
        if sorted(r) != sorted(ROW):
            fail.append(f"{path}: row {r.get('id')} keys {sorted(r)}"); break
    if not Path(f"results/{name}.md").exists(): fail.append(f"results/{name}.md missing")
    if name == "baseline-live":
        if not s.get("model"): fail.append("live: summary.model not set")
        if s.get("partial") is not False: fail.append("live: summary.partial is not false")
        if not s.get("tokens_in", 0) > 0: fail.append("live: tokens_in is 0")
        if not s.get("cost_usd", 0) > 0: fail.append("live: cost_usd is 0")
        if s.get("planner") != "openai": fail.append("live: planner is not openai")
        if any(not r.get("latency_s", 0) > 0 for r in rows): fail.append("live: a row has latency_s <= 0")
        if sum(r["tokens_in"] for r in rows) != s.get("tokens_in"):
            fail.append("live: row tokens_in do not add up to summary")

hist = Path("results/history.md")
if not hist.exists() or "baseline-live.json" not in hist.read_text() or "baseline-mock.json" not in hist.read_text():
    fail.append("results/history.md missing or lacks baseline rows")
explain = Path("EXPLAIN.md")
if not explain.exists() or "Phase 1" not in explain.read_text():
    fail.append("EXPLAIN.md has no Phase 1 section")
for f in fail: print("FAIL", f)
sys.exit(1 if fail else 0)
PYEOF

echo "== baselines tracked by git"
git ls-files --error-unmatch results/baseline-mock.json results/baseline-live.json >/dev/null
echo "== eval gate"
"$PY" scripts/eval_gate.py
echo "== compose"
bash scripts/check_compose.sh
echo "== CI on pushed HEAD"
bash scripts/ci_green.sh
echo "check_p1: all done-when items hold"
