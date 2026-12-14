"""
Sandboxed Python execution — one fresh Docker container per call.

STATUS: functional

``code.run_python`` pipes the code to ``python -I -`` on stdin inside a new
``python:3.12-slim`` container and returns exit code, stdout and stderr.
Nothing from the host is mounted and no host environment variable is passed.
The flags (see ``sandbox_flags``) and what each one stops are listed in
EXPLAIN.md, Phase 5. ``tests/test_sandbox.py`` tries to break out of it.

Network is off unless the call sets ``network: true``; that argument makes
the agent ask for an approval first (``x-klaus-approve-if`` in the schema).

The docker command is ``KLAUS_DOCKER`` (e.g. ``sudo -n docker``), else
``docker`` when the socket is reachable, else ``sudo -n docker``.
"""

from __future__ import annotations

import logging
import shlex
import subprocess
import uuid
from functools import lru_cache
from typing import Any

from klaus.core.config import config
from klaus.core.schema import args, scoped
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

IMAGE = "python:3.12-slim"
OUTPUT_CLIP = 8000
MAX_TIMEOUT_S = 30


@lru_cache(maxsize=1)
def docker_cmd() -> tuple[str, ...]:
    configured = config.get("KLAUS_DOCKER")
    if configured:
        return tuple(shlex.split(configured))
    for candidate in (("docker",), ("sudo", "-n", "docker")):
        try:
            ok = subprocess.run([*candidate, "info"], capture_output=True, timeout=15).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            return candidate
    return ("docker",)


def sandbox_flags(name: str, network: bool) -> list[str]:
    """The ``docker run`` flags. Each one is explained in EXPLAIN.md, Phase 5."""
    return [
        "run", "--rm", "-i", "--name", name,
        "--network", "bridge" if network else "none",
        "--memory", "256m", "--memory-swap", "256m",  # same value: no swap on top
        "--cpus", "0.5",
        "--pids-limit", "64",
        "--read-only",
        "--tmpfs", "/tmp:rw,size=16m,nosuid,nodev,noexec",
        "--workdir", "/tmp",
        "--user", "65534:65534",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--env", "HOME=/tmp",
        config.get("KLAUS_CODE_IMAGE") or IMAGE,
        "python", "-I", "-",
    ]


def run_sandboxed(code: str, timeout_s: float = 10, network: bool = False) -> dict[str, Any]:
    """Run ``code`` in a fresh container. Returns exit_code, stdout, stderr, timed_out."""
    docker = docker_cmd()
    name = f"klaus-code-{uuid.uuid4().hex[:12]}"
    proc = subprocess.Popen(
        [*docker, *sandbox_flags(name, network)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    timed_out = False
    try:
        out, err = proc.communicate(code.encode(), timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        # Killing the client does not stop the container; kill and remove it by name.
        subprocess.run([*docker, "kill", name], capture_output=True, timeout=30)
        subprocess.run([*docker, "rm", "-f", name], capture_output=True, timeout=30)
        proc.kill()
        out, err = proc.communicate()
    return {
        "exit_code": proc.returncode,
        "stdout": out.decode(errors="replace"),
        "stderr": err.decode(errors="replace"),
        "timed_out": timed_out,
    }


def _clip(text: str) -> str:
    return text if len(text) <= OUTPUT_CLIP else text[:OUTPUT_CLIP] + "\n… (clipped)"


class CodeWorker(Worker):
    """Run untrusted Python in a throwaway, locked-down Docker container."""

    @property
    def name(self) -> str:
        return "code"

    def describe(self) -> dict[str, str]:
        return {
            "run_python": (
                "Run a Python 3.12 script in an isolated sandbox (no network, no files "
                "from the host, 256 MB, 0.5 CPU) and return its exit code, stdout and "
                "stderr. Print what you need. Parameters: code (str), timeout_s "
                "(int, 1-30, default 10), network (bool, default false; needs owner "
                "approval)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        return {
            "run_python": scoped(
                args(
                    ("code",),
                    code={"type": "string", "minLength": 1, "maxLength": 20_000},
                    timeout_s={"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT_S},
                    network={"type": "boolean"},
                ),
                "write",
                approve_if={"network": True},
            ),
        }

    def health(self) -> dict[str, str]:
        try:
            ok = subprocess.run([*docker_cmd(), "info"], capture_output=True,
                                timeout=15).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            return {"status": "ok", "detail": "Docker sandbox ready."}
        return {"status": "unavailable", "detail": "Docker daemon not reachable."}

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        timeout = int(kwargs.get("timeout_s") or 10)  # type: ignore[call-overload]
        timeout = max(1, min(MAX_TIMEOUT_S, timeout))
        result = run_sandboxed(str(kwargs["code"]), timeout, bool(kwargs.get("network")))
        if result["timed_out"]:
            # RuntimeError, not TimeoutError: the same code would time out again,
            # so the retry policy must not rerun it.
            raise RuntimeError(f"Code timed out after {timeout} s; the container was killed.")
        code = result["exit_code"]
        note = " (killed: out of memory or process limit)" if code == 137 else ""
        return (
            f"exit_code: {code}{note}\n"
            f"stdout:\n{_clip(result['stdout'])}\n"
            f"stderr:\n{_clip(result['stderr'])}"
        ).strip()


worker = CodeWorker()
