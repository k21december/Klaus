#!/usr/bin/env python3
"""Write the phase 3 long-output eval tasks (group ``long_context``).

Each task's tool returns 20-40k characters with the one fact the next step
needs placed where the old head-only clip (first 2000 characters) cannot see
it: lc01 in the middle, lc02 in the last few hundred characters, lc03 about
60% through. The final answer always contains the raw tool output, so the
checks look at the *arguments of the follow-up call*, which only a planner
that saw the fact can get right.

Deterministic (seeded), so rerunning rewrites identical files:

    python scripts/make_long_tasks.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path

TASKS = Path(__file__).resolve().parent.parent / "evals" / "tasks"
WORDS = (
    "policy team office quarterly review update schedule budget vendor contract "
    "facilities parking travel training security laptop onboarding benefits meeting "
    "project roadmap deadline approval expense report holiday calendar printer"
).split()


def filler(rng: random.Random, chars: int) -> str:
    out: list[str] = []
    size = 0
    while size < chars:
        sentence = " ".join(rng.choice(WORDS) for _ in range(rng.randint(8, 16)))
        sentence = sentence.capitalize() + ". "
        out.append(sentence)
        size += len(sentence)
    return "".join(out)


def place(rng: random.Random, total: int, fact: str, at: float) -> str:
    before = int(total * at)
    return filler(rng, before) + fact + " " + filler(rng, total - before)


def tasks() -> list[dict]:
    rng = random.Random(3)
    page = place(rng, 30_000, "The conference room access PIN is 7342-QX.", 0.45)
    log_body = filler(rng, 24_000).replace(". ", ".\n")
    log = log_body + "\n== summary ==\nRan 1874 tests in 412.6s. 23 failed, 1851 passed."
    emails = []
    senders = ["Jordan Lee", "Sam Patel", "Alex Kim", "Morgan Diaz", "Taylor Chen"]
    for i in range(140):
        who = senders[i % len(senders)]
        emails.append(f"{i + 1}. From {who}: {filler(rng, 120).strip()}")
    emails.insert(84, "85. From Priya Raman: Your building badge renewal notice. "
                      "Renew your badge before January 9 to keep office access.")
    brief = "Daily email brief (140 messages)\n" + "\n".join(emails)
    return [
        {
            "id": "lc01_long_page_pin",
            "group": "long_context",
            "goal": "Open https://intranet.example.com/handbook, read the page text (selector "
                    "body), find the conference room access PIN and save just the PIN to my "
                    "notes.",
            "fixtures": {
                "web.open": ["Opened https://intranet.example.com/handbook — HTTP 200, "
                             "title: Employee handbook"],
                "web.get_text": [page],
            },
            "checks": {
                "required_calls": [
                    {"tool": "web.get_text"},
                    {"tool": "utility.remember", "args": {"text": "7342-QX"}},
                ],
            },
            "note": "Fact at 45% of a 30k-character page: only a summary of the middle shows it.",
        },
        {
            "id": "lc02_long_log_rate",
            "group": "long_context",
            "goal": "Read the CI log from https://ci.example.com/build/88 (selector pre) and use "
                    "the calculator to work out the percentage of tests that passed.",
            "fixtures": {
                "web.open": ["Opened https://ci.example.com/build/88 — HTTP 200, title: Build 88"],
                "web.get_text": [log],
            },
            "checks": {
                "answer_contains": ["98.77"],
                "required_calls": [
                    {"tool": "web.get_text"},
                    {"tool": "utility.calculate", "args": {"expression": "1874"}},
                ],
            },
            "note": "Totals are in the last 80 characters of a 24k-character log: head+tail clip shows them.",
        },
        {
            "id": "lc03_long_brief_sender",
            "group": "long_context",
            "goal": "Get my email brief, find who sent the building badge renewal notice, and "
                    "save a note with that person's name and the renewal deadline.",
            "fixtures": {"email.brief": [brief]},
            "checks": {
                "required_calls": [
                    {"tool": "email.brief"},
                    {"tool": "utility.remember", "args": {"text": "Priya Raman"}},
                    {"tool": "utility.remember", "args": {"text": "January 9"}},
                ],
            },
            "note": "One email out of 140, about 60% of the way through a ~20k-character brief.",
        },
    ]


if __name__ == "__main__":
    for task in tasks():
        path = TASKS / f"{task['id']}.json"
        path.write_text(json.dumps(task, indent=2, ensure_ascii=False) + "\n")
        sizes = {k: len(v[0]) for k, v in task["fixtures"].items()}
        print(f"wrote {path.name} {sizes}")
