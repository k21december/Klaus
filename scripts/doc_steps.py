"""Extract the runnable steps from the setup and custom-tool docs.

Two kinds of fenced block are steps, in the order they appear:

    ```bash title=step        a shell command block, run as written
    ```python file=<path>     a file the reader creates, written verbatim

Every other block (output samples, optional commands, Docker) is prose, so a
doc can show things the fresh-clone test must not run. scripts/fresh_clone_test.sh
runs exactly what this prints; tests/test_doc_steps.py pins it, so the docs
and the script can't drift apart.

    python3 scripts/doc_steps.py docs/setup.md docs/custom-tool.md   # bash script on stdout

Standard library only: it runs before the venv exists.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

FENCE = re.compile(r"^```(\w+)([^\n]*)\n(.*?)^```\s*$", re.MULTILINE | re.DOTALL)
DOCS = ("docs/setup.md", "docs/custom-tool.md")
EOF_MARK = "KLAUS_DOC_EOF"


def steps(text: str) -> list[tuple[str, str, str]]:
    """``(kind, target, body)`` per marked block; kind is ``run`` or ``file``."""
    found = []
    for lang, info, body in FENCE.findall(text):
        attrs = dict(a.split("=", 1) for a in info.split() if "=" in a)
        if lang == "bash" and attrs.get("title") == "step":
            found.append(("run", "", body))
        elif "file" in attrs:
            found.append(("file", attrs["file"], body))
    return found


def script(paths: list[str]) -> str:
    lines = ["set -euo pipefail"]
    for path in paths:
        lines.append(f"echo '== {path}'")
        for kind, target, body in steps(Path(path).read_text()):
            if kind == "run":
                lines.append(body.rstrip("\n"))
            else:
                if EOF_MARK in body:
                    raise ValueError(f"{path}: {target} contains {EOF_MARK}")
                lines.append(f"mkdir -p \"$(dirname '{target}')\"")
                lines.append(f"cat > '{target}' <<'{EOF_MARK}'\n{body}{EOF_MARK}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.write(script(sys.argv[1:] or list(DOCS)))
