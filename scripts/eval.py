#!/usr/bin/env python3
"""Run a handful of sample goals and report success rate and latency.

STATUS: functional

The default run forces the offline demo planner and a throwaway state
directory, so it does not call OpenAI and does not read ``data/`` or ``.env``
values into the report. Pass ``--planner openai`` to measure the configured
model instead (requires ``OPENAI_API_KEY``).

Usage:
    python scripts/eval.py
    python scripts/eval.py --planner openai
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


TASKS: list[dict[str, str]] = [
    {"goal": "What time is it?", "expect": "at"},
    {"goal": "What is 17 * 23?", "expect": "391"},
    {"goal": "Calculate (12 + 8) / 4", "expect": "= 5"},
    {"goal": "List the project templates you can generate", "expect": "website"},
    {
        "goal": (
            "Remember that the demo passphrase is cedar-lantern "
            "and then tell me what you remember"
        ),
        "expect": "cedar-lantern",
    },
    {"goal": "What can you do?", "expect": "demo planner"},
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Klaus on sample goals.")
    parser.add_argument(
        "--planner",
        choices=("demo", "openai", "auto"),
        default="demo",
        help="Planner mode. Default is demo so the script runs without a key.",
    )
    args = parser.parse_args()
    os.environ["KLAUS_PLANNER"] = args.planner
    os.environ["KLAUS_STATE_DIR"] = tempfile.mkdtemp(prefix="klaus-eval-")

    from klaus.core.agent import KlausAgent

    agent = KlausAgent()
    print(f"planner: {agent.planner_name}")
    print(f"{'task':<62} {'ok':<5} {'ms':>8}")
    print("-" * 78)

    latencies: list[float] = []
    passed = 0
    for task in TASKS:
        started = time.perf_counter()
        try:
            answer = agent.handle_goal(task["goal"])
            error = ""
        except Exception as exc:
            answer = ""
            error = str(exc)
        elapsed_ms = (time.perf_counter() - started) * 1000
        latencies.append(elapsed_ms)
        ok = task["expect"].lower() in answer.lower() and "failed:" not in answer.lower()
        if ok:
            passed += 1
        label = task["goal"]
        if len(label) > 60:
            label = label[:57] + "..."
        print(f"{label:<62} {'yes' if ok else 'NO':<5} {elapsed_ms:8.1f}")
        if not ok:
            preview = (error or answer).replace("\n", " ")[:180]
            print(f"  expected {task['expect']!r} in: {preview}")

    total = len(TASKS)
    rate = 100.0 * passed / total if total else 0.0
    mean = statistics.fmean(latencies) if latencies else 0.0
    print("-" * 78)
    print(f"success: {passed}/{total} ({rate:.0f}%)")
    print(f"latency mean: {mean:.1f} ms")
    if len(latencies) >= 2:
        print(f"latency max:  {max(latencies):.1f} ms")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
