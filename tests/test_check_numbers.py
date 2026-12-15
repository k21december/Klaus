"""scripts/check_numbers.py: a metric without a results/ link (or not in the linked file) fails."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_numbers  # noqa: E402


def errors(tmp_path: Path, text: str) -> list[str]:
    doc = tmp_path / "README.md"
    doc.write_text(text)
    return check_numbers.check_file(doc, derived=[])


def test_unlinked_percentage_fails(tmp_path: Path) -> None:
    out = errors(tmp_path, "Live success is 80.0% on the suite.\n")
    assert len(out) == 1 and "no results/ link" in out[0]


def test_linked_percentage_from_the_file_passes(tmp_path: Path) -> None:
    # baseline-live.json holds success_rate 80.0
    assert errors(tmp_path, "Live success is 80.0% ([run](results/baseline-live.json)).\n") == []


def test_number_missing_from_linked_file_fails(tmp_path: Path) -> None:
    out = errors(tmp_path, "Live success is 99.9% ([run](results/baseline-live.json)).\n")
    assert len(out) == 1 and "99.9%" in out[0]


def test_link_to_missing_file_fails(tmp_path: Path) -> None:
    out = errors(tmp_path, "Success 80.0% ([run](results/nope.json)).\n")
    assert len(out) == 1 and "does not exist" in out[0]


def test_allowlisted_numbers_and_code_are_exempt(tmp_path: Path) -> None:
    text = ("## Phase 9 results 100%\n"
            "Runs on Python 3.12 at port 8000 with gpt-4o-mini, viewport 390x844, on 2026-12-14.\n"
            "```\nklaus eval   # 53 tasks, 25%\n```\n"
            "Set `KLAUS_BUDGET_MAX_USD=0.25` to cap a run.\n")
    assert errors(tmp_path, text) == []


def test_digits_in_a_linked_file_name_are_not_metrics(tmp_path: Path) -> None:
    line = "| final | 80.0% | [2026-12-14-mock-demo-phase6-after.json](results/baseline-live.json) |\n"
    assert errors(tmp_path, line) == []


def test_both_sides_of_a_ratio_are_checked(tmp_path: Path) -> None:
    ok = "50/50 goals ok at 9.7 tasks/s ([run](results/loadtest-2026-12-14.json)).\n"
    assert errors(tmp_path, ok) == []
    assert len(errors(tmp_path, ok.replace("50/50", "50/51"))) == 1
