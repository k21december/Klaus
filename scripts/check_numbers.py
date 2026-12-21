#!/usr/bin/env python3
"""Every metric in README.md, RESUME_NOTES.md and RESUME_FACTS.md must come from a committed results file.

For each line (a table row counts as one line) that holds a metric, the line
must link at least one file under results/ that exists, and each metric's
value must appear in one of the linked files, or be a value that
scripts/render_results.py computed from files that are all linked there.

A metric is: a percentage, a $ amount, a latency in ms or s, a rate in
tasks/s, a count of tokens/tasks/runs/goals/workers/facts/queries, a decimal
on a line about recall or MRR, and any number in a table row. Exempt, via
STRIP below: dates, versions, model names, ports, phone viewport sizes,
recall@k's k, p50/p95, xN repeat counts, phase numbers, config flags written
in inline code, link targets. Headings and fenced code are skipped.

    python scripts/check_numbers.py [FILE ...]   # default README.md RESUME_NOTES.md
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import render_results  # noqa: E402

FILES = ("README.md", "RESUME_NOTES.md", "RESUME_FACTS.md")
LINK = re.compile(r"\]\(((?:\.\./)?results/[^)#\s]+)\)")
# Removed before looking for metrics: the explicit allowlist of non-metric numbers.
STRIP = [
    r"\[[^\]]*\.(?:json|md|png|txt)(?=\])",  # link text that is a file name
    r"\]\([^)]*\)",                    # link targets (file names hold dates)
    r"`[^`]*`",                        # inline code: commands, flags, config values
    r"<!--.*?-->",                     # render markers
    r"\b\d{4}-\d{2}-\d{2}\b",          # dates
    r"\b(?:Python|Node|python|node|v)\s?\d+(?:\.\d+)*\b",  # versions
    r"\bgpt-4o(?:-mini)?\b|\btext-embedding-3-small\b|\bhash-512\b",
    r"\b(?:port|localhost|127\.0\.0\.1):?\s?\d{2,5}\b",
    r"\b\d{3,4}x\d{3,4}\b",            # viewport sizes
    r"\brecall@\d+\b|\bp50\b|\bp95\b|\bx\d+\b|\(x\d+\)",
    r"\b[Pp]hase \d+\b|\bphases? \d+(?: and \d+)?\b",
    r"\bstep \d+\b|\bstretch\b",
    r"\b\d+ minutes\b",                # the roadmap's 15-minute target, not a measurement
    r"\bJSON Schema\b|\bMCP\b|\bOpenTelemetry\b|\bjsonschema\b",
]
NUM = r"\d[\d,]*(?:\.\d+)?"
METRICS = [
    (re.compile(rf"\$({NUM})"), "$"),
    (re.compile(rf"({NUM})\s?%"), "%"),
    (re.compile(rf"({NUM})\s?ms\b"), "ms"),
    (re.compile(rf"({NUM})\s?s\b"), "s"),
    (re.compile(rf"({NUM})\s?tasks/s\b"), ""),
    (re.compile(rf"({NUM})(?:/{NUM})?\s(?:tokens?|tasks?|task runs|runs|goals|workers|facts|"
                rf"queries|calls)\b"), ""),
]
RECALL_LINE = re.compile(r"recall|MRR", re.I)


def file_numbers(path: Path) -> list[float]:
    if path.suffix == ".json":
        out: list[float] = []

        def walk(x: object) -> None:
            if isinstance(x, bool):
                return
            if isinstance(x, (int, float)):
                out.append(float(x))
            elif isinstance(x, dict):
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)

        walk(json.loads(path.read_text()))
        return out
    if path.suffix in (".md", ".txt"):
        return [float(n.replace(",", "")) for n in re.findall(NUM, path.read_text())]
    return []


def matches(shown: str, unit: str, candidates: list[float]) -> bool:
    value = float(shown.replace(",", ""))
    decimals = len(shown.split(".")[1]) if "." in shown else 0
    tol = 0.5 * 10 ** -decimals + 1e-9
    for v in candidates:
        for t in ((v, v * 100) if unit == "%" else (v * 1000,) if unit == "ms" else (v,)):
            if abs(t - value) <= tol:
                return True
    return False


def metrics_in(line: str) -> list[tuple[str, str]]:
    text = line
    for pattern in STRIP:
        text = re.sub(pattern, " ", text)
    found: list[tuple[str, str]] = []
    taken: list[tuple[int, int]] = []
    for pattern, unit in METRICS:
        for m in pattern.finditer(text):
            if any(a <= m.start(1) < b for a, b in taken):
                continue
            taken.append(m.span(1))
            found.append((m.group(1), unit))
            of = re.match(rf"{NUM}/({NUM})", m.group(0))  # "50/50 goals": both numbers
            if of:
                found.append((of.group(1), ""))
    if line.lstrip().startswith("|") or RECALL_LINE.search(line):
        for m in re.finditer(NUM, text):
            if not any(a <= m.start() < b for a, b in taken):
                taken.append(m.span())
                found.append((m.group(0), ""))
    return found


def check_file(path: Path, derived: list[tuple[float, frozenset[str]]]) -> list[str]:
    errors: list[str] = []
    in_fence = False
    cache: dict[str, list[float]] = {}
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or line.lstrip().startswith("#") or re.fullmatch(r"\|[-| :]+\|", line.strip()):
            continue
        found = metrics_in(line)
        if not found:
            continue
        links = sorted({m.lstrip("./") if m.startswith("../") else m for m in LINK.findall(line)})
        links = [lk[3:] if lk.startswith("../") else lk for lk in links]
        missing = [lk for lk in links if not (ROOT / lk).exists()]
        if not links:
            errors.append(f"{path.name}:{n}: metric {found[0][0]}{found[0][1]} but no results/ link")
            continue
        if missing:
            errors.append(f"{path.name}:{n}: linked file does not exist: {', '.join(missing)}")
            continue
        candidates = [v for lk in links for v in cache.setdefault(lk, file_numbers(ROOT / lk))]
        candidates += [v for v, files in derived if files <= set(links)]
        for shown, unit in found:
            if not matches(shown, unit, candidates):
                errors.append(f"{path.name}:{n}: {shown}{unit} not found in {', '.join(links)}")
    return errors


def main(argv: list[str]) -> int:
    paths = [ROOT / p for p in (argv or FILES)]
    derived = render_results.derived()
    errors = [e for p in paths for e in check_file(p, derived)]
    for e in errors:
        print("FAIL", e)
    if not errors:
        print(f"check_numbers: every metric in {', '.join(p.name for p in paths)} "
              "links to a results file that holds it")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
