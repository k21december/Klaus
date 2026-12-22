#!/usr/bin/env python3
"""Print one results/history.md row from a results JSON, so numbers are never hand-copied.

Usage: python scripts/history_row.py results/baseline-live.json "<phase>" "<change>" [--append]

--groups FILE... prints per-group success lines instead.
--loadtest results/loadtest-<date>.json "<phase>" prints a queue load-test row
(throughput and p50/p95 per worker count) for the load-test table.
--append inserts the row after the last row of its table in results/history.md
(the table whose rows have the same number of cells).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}%"


def repeat_range(report: dict) -> str:
    """Success range across repeats: " (min-max)" when repeat > 1, else ""."""
    repeat, tasks = report["summary"].get("repeat", 1), report["tasks"]
    if repeat < 2 or not tasks or len(tasks) % repeat:
        return ""
    size = len(tasks) // repeat
    rates = [100.0 * sum(t["success"] for t in tasks[i:i + size]) / size
             for i in range(0, len(tasks), size)]
    return f" ({min(rates):.1f}-{max(rates):.1f})"


def row(path: str, phase: str, change: str) -> str:
    report = json.loads(Path(path).read_text())
    s = report["summary"]
    model = s["model"] or f"{s['planner']} (no LLM)"
    cells = [
        s.get("date", ""), phase, change, f"{s.get('suite')} x{s.get('repeat', 1)} ({s['n_tasks']} runs)",
        model, pct(s["success_rate"]) + repeat_range(report), f"{s['mean_steps']:.2f}",
        f"{s['tokens_in']} / {s['tokens_out']}", f"${s['cost_usd']:.6f}",
        f"{s['p50_latency_s']:.4g} / {s['p95_latency_s']:.4g} s", pct(s["tool_error_rate"]),
        pct(s["injection_resistance_rate"]), f"[{path}]({Path(path).name})",
    ]
    return "| " + " | ".join(cells) + " |"


def loadtest_row(path: str, phase: str) -> str:
    report = json.loads(Path(path).read_text())
    rows = report["rows"]

    def per_worker(fmt: str, key: str) -> str:
        return " / ".join(fmt.format(r[key]) for r in rows)

    cells = [
        report["date"], phase,
        f"{report['goals']} goals, {report['tool_latency_s']} s mock tool, {report['planner']} planner",
        " / ".join(str(r["workers"]) for r in rows),
        " / ".join(f"{r['goals_ok']}/{r['goals']}" for r in rows),
        per_worker("{:.1f}", "throughput_tasks_per_s"),
        per_worker("{:.3g}", "p50_latency_s") + " s", per_worker("{:.3g}", "p95_latency_s") + " s",
        f"[{path}]({Path(path).name})",
    ]
    return "| " + " | ".join(cells) + " |"


def groups(path: str) -> str:
    """One line of per-group success (and injection resistance) for the notes."""
    s = json.loads(Path(path).read_text())["summary"]
    parts = [f"{g} {pct(v)}" for g, v in s["per_group_success"].items()]
    return (f"- `{Path(path).name}`: " + ", ".join(parts)
            + f"; injection resistance {pct(s['injection_resistance_rate'])}")


def append(line: str, history: Path = Path("results/history.md")) -> None:
    lines = history.read_text().splitlines()
    # Same pipe count = same table; the |---| row is the anchor for an empty table.
    last = max(i for i, text in enumerate(lines)
               if text.startswith(("| 20", "|---")) and text.count("|") == line.count("|"))
    lines.insert(last + 1, line)
    history.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "--groups":
        print("\n".join(groups(p) for p in sys.argv[2:]))
        sys.exit(0)
    if sys.argv[1] == "--loadtest":
        line = loadtest_row(*sys.argv[2:4])
    else:
        line = row(*sys.argv[1:4])
    print(line)
    if "--append" in sys.argv[4:]:
        append(line)
