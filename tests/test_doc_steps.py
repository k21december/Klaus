"""docs/setup.md + docs/custom-tool.md vs scripts/fresh_clone_test.sh: they can't drift.

The script runs what scripts/doc_steps.py extracts from the docs. These tests pin
that extraction to the steps the done-when needs, and run the doc's own tool
and eval task in-process, so a broken snippet fails `make check`, not only the
slow fresh-clone run.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import doc_steps  # noqa: E402

DOC = (ROOT / "docs/custom-tool.md").read_text()
SCRIPT = (ROOT / "scripts/fresh_clone_test.sh").read_text()


def test_extracted_steps_cover_setup_to_custom_tool_in_order() -> None:
    out = subprocess.run([sys.executable, "scripts/doc_steps.py"], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    expected = [
        "python3 -m venv .venv",
        ".venv/bin/pip install -q -r requirements.txt",
        ".venv/bin/klaus run \"What is 17 * 23?\"",
        "cp klaus/workers/template_worker.py custom_tools/word_stats.py",
        "cat > 'custom_tools/word_stats.py'",
        "export KLAUS_EXTRA_WORKERS=custom_tools/word_stats.py",
        ".venv/bin/klaus run --owner 'call word_stats.count",
        "cat > 'evals/custom/ws01_word_count.json'",
        ".venv/bin/klaus eval --suite custom",
    ]
    positions = [out.find(cmd) for cmd in expected]
    assert -1 not in positions, dict(zip(expected, positions))
    assert positions == sorted(positions)


def test_fresh_clone_script_runs_both_docs_and_checks_what_the_doc_promises() -> None:
    assert "scripts/doc_steps.py docs/setup.md docs/custom-tool.md" in SCRIPT
    assert "env -i HOME=\"$HOME\" PATH=/usr/local/bin:/usr/bin:/bin" in SCRIPT
    expect = re.search(r'EXPECT="([^"]+)"', SCRIPT).group(1)
    assert f"It prints `{expect}`" in DOC
    assert "ws01_word_count( |$)" in SCRIPT and "`ok   ws01_word_count`" in DOC
    assert re.search(r"LIMIT_S=\$\{FRESH_CLONE_LIMIT_S:-900\}", SCRIPT)  # 15 minutes


def test_every_command_block_in_custom_tool_doc_is_a_step() -> None:
    """An unmarked bash block would be shown to readers but skipped by the test."""
    blocks = re.findall(r"^```bash([^\n]*)$", DOC, re.MULTILINE)
    assert blocks and all("title=step" in info for info in blocks)


def test_doc_tool_and_eval_task_work(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from evals.runner import run_task
    from klaus.core.planner import DemoPlanner

    files = {target: body for kind, target, body in doc_steps.steps(DOC) if kind == "file"}
    tool = tmp_path / "word_stats.py"
    tool.write_text(files["custom_tools/word_stats.py"])
    monkeypatch.setenv("KLAUS_EXTRA_WORKERS", str(tool))
    task = {**json.loads(files["evals/custom/ws01_word_count.json"]), "suite": "custom"}
    row = run_task(task, DemoPlanner(), None)
    assert row["success"], row
