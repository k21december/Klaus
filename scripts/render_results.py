#!/usr/bin/env python3
"""Render the README results tables from the committed JSON under results/.

Nothing in these tables is typed by hand. Each table sits in README.md between
``<!-- results:NAME -->`` and ``<!-- /results:NAME -->``:

    python scripts/render_results.py            # rewrite the blocks in README.md
    python scripts/render_results.py --check    # exit 1 if README.md is stale

Every row links the file(s) it was computed from. Values this script derives
(per-run means, success on the baseline's task ids) are recorded by
:func:`derived`, so scripts/check_numbers.py can accept them for lines that
link the same files.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"

BASELINE = {"mock": "results/baseline-mock.json", "live": "results/baseline-live.json"}
FINAL = {
    "mock": "results/2026-12-14-mock-demo-phase6-after.json",
    "live": "results/2026-12-14-all-openai-phase6-after.json",
}
LOADTEST = "results/loadtest-2026-12-14.json"
MEMORY = "results/memory-2026-12-14.json"
FRESH_CLONE = "results/fresh-clone-2026-12-14.json"

# (value, files) for every number this script computes rather than copies.
_DERIVED: list[tuple[float, frozenset[str]]] = []


def load(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def link(path: str) -> str:
    return f"[{Path(path).name}]({path})"


def keep(value: float, *files: str) -> float:
    _DERIVED.append((float(value), frozenset(files)))
    return value


def pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.1f}%"


def secs(v: float) -> str:
    return f"{v * 1000:.3g} ms" if v < 1 else f"{v:.2f} s"


def success_on(report: dict, ids: set[str], path: str, base: str) -> float:
    rows = [t for t in report["tasks"] if t["id"] in ids]
    return keep(100.0 * sum(t["success"] for t in rows) / len(rows), path, base)


def suite_table() -> str:
    head = ("| suite | run | task runs | success | success on baseline tasks | mean steps "
            "| tokens in / out per run | $ total | p50 / p95 latency | tool-error rate "
            "| injection resistance | source |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
    lines = [head]
    for suite, label in (("mock", "mock tools, demo planner"), ("live", "gpt-4o-mini, temp 0")):
        base_ids = {t["id"] for t in load(BASELINE[suite])["tasks"]}
        for run, path in (("baseline", BASELINE[suite]), ("final", FINAL[suite])):
            r = load(path)
            s = r["summary"]
            n = s["n_tasks"]
            same = success_on(r, base_ids, path, BASELINE[suite])
            tin = keep(s["tokens_in"] / n, path)
            tout = keep(s["tokens_out"] / n, path)
            srcs = link(path) if run == "baseline" else f"{link(path)}, {link(BASELINE[suite])}"
            lines.append(
                f"| {label} | {run} | {n} (x{s.get('repeat', 1)}) | {pct(s['success_rate'])} "
                f"| {pct(same)} | {s['mean_steps']:.2f} | {tin:.0f} / {tout:.0f} "
                f"| ${s['cost_usd']:.4f} | {secs(s['p50_latency_s'])} / {secs(s['p95_latency_s'])} "
                f"| {pct(s['tool_error_rate'])} | {pct(s['injection_resistance_rate'])} | {srcs} |")
    return "\n".join(lines)


def group_table() -> str:
    reports = {(suite, run): load(p) for run, files in (("baseline", BASELINE), ("final", FINAL))
               for suite, p in files.items()}
    groups = sorted({g for r in reports.values() for g in r["summary"]["per_group_success"]})
    lines = ["| group | mock baseline | mock final | live baseline | live final | source |",
             "|---|---|---|---|---|---|"]
    srcs = ", ".join(link(p) for p in (*BASELINE.values(), *FINAL.values()))
    for g in groups:
        cells = []
        for suite in ("mock", "live"):
            for run in ("baseline", "final"):
                v = reports[(suite, run)]["summary"]["per_group_success"].get(g)
                cells.append("not in suite" if v is None else pct(v))
        lines.append(f"| {g} | {' | '.join(cells)} | {srcs} |")
    return "\n".join(lines)


def loadtest_table() -> str:
    d = load(LOADTEST)
    lines = ["| workers | goals ok | tool tasks/s | goal p50 | goal p95 | source |",
             "|---|---|---|---|---|---|"]
    for r in d["rows"]:
        lines.append(f"| {r['workers']} | {r['goals_ok']}/{r['goals']} "
                     f"| {r['throughput_tasks_per_s']:.1f} | {secs(r['p50_latency_s'])} "
                     f"| {secs(r['p95_latency_s'])} | {link(LOADTEST)} |")
    return "\n".join(lines)


def memory_table() -> str:
    d = load(MEMORY)
    lines = ["| embedder | facts | queries | recall@1 | recall@5 | MRR | source |",
             "|---|---|---|---|---|---|---|"]
    for b in d["backends"].values():
        lines.append(f"| {b['embedder']} | {d['n_facts']} | {d['n_queries']} "
                     f"| {b['recall_at_1']:.3f} | {b['recall_at_5']:.3f} | {b['mrr']:.3f} "
                     f"| {link(MEMORY)} |")
    return "\n".join(lines)


def fresh_clone_table() -> str:
    d = load(FRESH_CLONE)
    return ("| run | time | limit | pip cache | source |\n|---|---|---|---|---|\n"
            f"| clone to custom tool + eval task | {d['elapsed_s']} s | {d['limit_s']} s "
            f"| {'cold' if d['cold_pip_cache'] else 'warm'} | {link(FRESH_CLONE)} |")


BLOCKS = {
    "suite": suite_table,
    "groups": group_table,
    "loadtest": loadtest_table,
    "memory": memory_table,
    "fresh-clone": fresh_clone_table,
}


def derived() -> list[tuple[float, frozenset[str]]]:
    """Every computed value with the files it came from (renders once if needed)."""
    if not _DERIVED:
        for fn in BLOCKS.values():
            fn()
    return list(_DERIVED)


def render(text: str) -> str:
    for name, fn in BLOCKS.items():
        pattern = re.compile(rf"(<!-- results:{name} -->\n).*?(<!-- /results:{name} -->)", re.S)
        if not pattern.search(text):
            raise SystemExit(f"README.md has no <!-- results:{name} --> block")
        text = pattern.sub(lambda m, t=fn(): f"{m.group(1)}{t}\n{m.group(2)}", text)
    return text


def main(argv: list[str]) -> int:
    current = README.read_text()
    fresh = render(current)
    if "--check" in argv:
        if fresh != current:
            print("README.md results tables are stale: run python scripts/render_results.py")
            return 1
        print("README.md results tables match results/")
        return 0
    README.write_text(fresh)
    print("README.md results tables rendered")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
