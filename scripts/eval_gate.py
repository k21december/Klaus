#!/usr/bin/env python3
"""CI regression gate: the mock suite may not drop more than 5 points below baseline.

STATUS: functional

Runs the 40-task mock suite with the offline demo planner (no key, no network,
deterministic) and compares its success rate with results/baseline-mock.json.
Exit 1 if current < baseline - 5 points. Writes nothing to results/.

    python scripts/eval_gate.py                       # run the suite and gate it
    python scripts/eval_gate.py --result some.json    # gate an existing results file
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MAX_DROP_POINTS = 5.0


def passes(current: float, baseline: float, max_drop: float = MAX_DROP_POINTS) -> bool:
    return current >= baseline - max_drop


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--baseline", default=str(ROOT / "results" / "baseline-mock.json"))
    parser.add_argument("--result", help="Gate this results file instead of running the suite.")
    args = parser.parse_args(argv)

    baseline = json.loads(Path(args.baseline).read_text())["summary"]["success_rate"]
    if args.result:
        current = json.loads(Path(args.result).read_text())["summary"]["success_rate"]
    else:
        import tempfile

        from evals import runner
        from klaus.core.planner import DemoPlanner

        with tempfile.TemporaryDirectory(prefix="klaus-gate-traces-") as traces:
            report = runner.run_eval(runner.load_tasks("mock"), DemoPlanner(), budget_usd=1.0,
                                     trace_dir=Path(traces))
        failed = [t["id"] for t in report["tasks"] if not t["success"]]
        current = report["summary"]["success_rate"]
        print(f"failing tasks ({len(failed)}): {', '.join(failed)}")

    ok = passes(current, baseline)
    print(f"mock success {current:.1f}% vs baseline {baseline:.1f}% "
          f"(allowed drop {MAX_DROP_POINTS:.0f} points): {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
