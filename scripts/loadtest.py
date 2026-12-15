#!/usr/bin/env python3
"""Load test for queue mode: N concurrent goals across 1, 2 and 4 worker processes.

STATUS: functional

For each worker count W it starts W ``klaus worker --queue --pool 1`` processes
(mock tools from ``evals.queue_tools`` with a fixed latency per call), then
runs N goals at once, each on its own thread through ``KlausAgent`` with the
demo planner and a queue registry. Measured, not estimated:

- throughput: tool tasks completed / wall-clock seconds for the whole batch;
- p50 / p95 latency of one goal (wall clock around ``handle_goal``).

Uses ``KLAUS_REDIS_URL`` if set, else starts a throwaway redis-server on a free
port. Writes results/loadtest-<date>.json and a PNG chart next to it.

    python scripts/loadtest.py                  # 50 goals, 1/2/4 workers, 0.1 s tools
    python scripts/loadtest.py --goals 20 --workers 1 2
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def pct(values: list[float], q: int) -> float:
    if len(values) < 2:
        return values[0] if values else 0.0
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1]


def start_redis(folder: Path) -> tuple[str, subprocess.Popen | None]:
    if os.environ.get("KLAUS_REDIS_URL"):
        return os.environ["KLAUS_REDIS_URL"], None
    binary = shutil.which("redis-server")
    if binary is None:
        raise SystemExit("redis-server not installed and KLAUS_REDIS_URL not set")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([binary, "--port", str(port), "--bind", "127.0.0.1", "--dir",
                             str(folder), "--save", "", "--appendonly", "no"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"redis://127.0.0.1:{port}/0", proc


def run_level(url: str, workers: int, goals: int, latency: float, trace_dir: Path) -> dict:
    from evals.queue_tools import registry as tool_registry
    from klaus.core.agent import KlausAgent
    from klaus.core.planner import DemoPlanner
    from klaus.core.policy import policy_for
    from klaus.workers.queue import GROUP, STREAM, queue_registry, redis_client

    client = redis_client(url)
    client.flushall()
    env = {**os.environ, "KLAUS_REDIS_URL": url, "KLAUS_MOCK_LATENCY_S": str(latency),
           "KLAUS_TRACE_DIR": str(trace_dir), "PYTHONPATH": str(ROOT)}
    procs = [subprocess.Popen(
        [sys.executable, "-m", "klaus.cli", "worker", "--queue", "--pool", "1",
         "--registry", "evals.queue_tools:registry"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) for _ in range(workers)]
    try:
        registry = queue_registry(tool_registry(), client=client, timeout=120)
        deadline = time.time() + 30
        while len(client.xinfo_consumers(STREAM, GROUP)) < workers:
            if time.time() > deadline:
                raise SystemExit("workers did not start")
            time.sleep(0.05)

        latencies: list[float] = [0.0] * goals
        tool_calls = [0] * goals
        ok = [False] * goals
        start_gate = threading.Barrier(goals + 1)

        def one(i: int) -> None:
            a, b = 11 + i, 7 + i
            agent = KlausAgent(registry=registry, planner=DemoPlanner())
            events: list = []
            start_gate.wait()
            began = time.perf_counter()
            answer = agent.handle_goal(f"What is {a} * {b}?", on_event=events.append,
                                       tool_policy=policy_for(True))
            latencies[i] = time.perf_counter() - began
            tool_calls[i] = sum(1 for e in events if e.type == "tool_result")
            ok[i] = str(a * b) in answer

        threads = [threading.Thread(target=one, args=(i,)) for i in range(goals)]
        for t in threads:
            t.start()
        start_gate.wait()
        began = time.perf_counter()
        for t in threads:
            t.join()
        wall = time.perf_counter() - began
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait(15)
    tasks = sum(tool_calls)
    return {
        "workers": workers,
        "goals": goals,
        "goals_ok": sum(ok),
        "tool_tasks": tasks,
        "wall_s": wall,
        "throughput_tasks_per_s": tasks / wall,
        "throughput_goals_per_s": goals / wall,
        "p50_latency_s": pct(latencies, 50),
        "p95_latency_s": pct(latencies, 95),
        "max_latency_s": max(latencies),
    }


def chart(report: dict, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = report["rows"]
    xs = [str(r["workers"]) for r in rows]
    blue, orange, ink, ink2 = "#257de0", "#f47230", "#191919", "#666666"
    fig, (left, right) = plt.subplots(1, 2, figsize=(10, 4), dpi=150)
    # Two measures with different units: two panels, never a second y-axis.
    bars = left.bar(xs, [r["throughput_tasks_per_s"] for r in rows], color=blue, width=0.55)
    left.bar_label(bars, fmt="%.1f", color=ink, fontsize=9, padding=2)
    left.set_title("Throughput", color=ink, loc="left")
    left.set_xlabel("worker processes (1 consumer each)", color=ink2)
    left.set_ylabel("tool tasks per second", color=ink2)
    for key, color, label in (("p50_latency_s", blue, "p50"), ("p95_latency_s", orange, "p95")):
        ys = [r[key] for r in rows]
        right.plot(xs, ys, color=color, linewidth=2, marker="o", markersize=6, label=label)
        right.annotate(f"{label} {ys[-1]:.2f}s", (xs[-1], ys[-1]), textcoords="offset points",
                       xytext=(6, 0), va="center", color=ink, fontsize=9)
    right.set_title("Goal latency", color=ink, loc="left")
    right.set_xlabel("worker processes (1 consumer each)", color=ink2)
    right.set_ylabel("seconds per goal", color=ink2)
    right.set_ylim(bottom=0)
    right.legend(frameon=False)
    for ax in (left, right):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", color="#e5e5e5", linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=ink2)
    fig.suptitle(f"Queue mode load test: {report['goals']} concurrent goals, "
                 f"{report['tool_latency_s']} s mock tools ({report['date']})", color=ink)
    fig.tight_layout()
    fig.savefig(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--goals", type=int, default=50)
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--latency", type=float, default=0.1, help="Seconds per mock tool call.")
    parser.add_argument("--out", default=str(ROOT / "results"))
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="klaus-load-") as tmp:
        url, redis_proc = start_redis(Path(tmp))
        try:
            rows = []
            for workers in args.workers:
                row = run_level(url, workers, args.goals, args.latency, Path(tmp) / "traces")
                print(json.dumps(row), flush=True)
                rows.append(row)
        finally:
            if redis_proc:
                redis_proc.terminate()
                redis_proc.wait(5)
    day = date.today().isoformat()
    report = {
        "date": day,
        "goals": args.goals,
        "tool_latency_s": args.latency,
        "planner": "demo",
        "machine": {"cpus": os.cpu_count(), "python": platform.python_version()},
        "note": "throughput = tool tasks completed / wall seconds for the batch; "
                "latency = wall clock per goal (handle_goal); tracing on (JSONL to a temp dir).",
        "rows": rows,
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"loadtest-{day}.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    chart(report, path.with_suffix(".png"))
    print(f"wrote {path} and {path.with_suffix('.png')}")
    return 0 if all(r["goals_ok"] == r["goals"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
