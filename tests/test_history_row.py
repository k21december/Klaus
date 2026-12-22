"""scripts/history_row.py: load-test rows and appending to the right table."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("history_row", ROOT / "scripts/history_row.py")
history_row = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history_row)


def test_loadtest_row_appends_to_load_table_only(tmp_path):
    report = {"date": "2026-01-01", "goals": 10, "tool_latency_s": 0.1, "planner": "demo",
              "rows": [{"workers": w, "goals": 10, "goals_ok": 10, "throughput_tasks_per_s": 5.0 * w,
                        "p50_latency_s": 1.0 / w, "p95_latency_s": 2.0 / w} for w in (1, 2, 4)]}
    path = tmp_path / "loadtest-2026-01-01.json"
    path.write_text(json.dumps(report))
    line = history_row.loadtest_row(str(path), "4")
    assert "| 1 / 2 / 4 |" in line and "| 5.0 / 10.0 / 20.0 |" in line and "| 2 / 1 / 0.5 s |" in line

    history = tmp_path / "history.md"
    eval_row = "| 2026-01-01 | 1 | x | mock | demo | 1% | 1 | 0 / 0 | $0 | 1 / 1 s | 0% | 100% | [f](f.json) |"
    history.write_text("| a |\n|---|\n" + eval_row + "\n\n## Load\n\n| " + " | ".join("h" * 9)
                       + " |\n" + "|---" * 9 + "|\n\n## After\n")
    history_row.append(line, history)
    history_row.append(eval_row, history)
    lines = history.read_text().splitlines()
    assert lines[2] == lines[3] == eval_row
    assert lines[lines.index("|---" * 9 + "|") + 1] == line
