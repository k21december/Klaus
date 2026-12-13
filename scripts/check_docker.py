#!/usr/bin/env python3
"""Validate the Docker setup statically, then build and run it if a daemon is up.

STATUS: functional

Static checks (stdlib only, no PyYAML):
- every COPY source in the Dockerfile exists in the repo
- .dockerignore keeps those sources and drops .env, .venv, node_modules, data/
- docker-compose.yml service ``klaus`` maps port 8000, mounts a named volume
  at /app/state, defaults PUBLIC_SIGNUPS to false, and has a healthcheck on
  /api/health

If ``docker info`` works (directly or via ``sudo -n``), it also builds
``klaus:check``, runs it with the demo planner, polls /api/health, runs the
compose healthcheck command inside the container, and stops it.

The last line is ``docker: built and ran`` or
``docker: daemon unavailable, static checks only``. Exits non-zero on any failure.
"""

from __future__ import annotations

import fnmatch
import glob
import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGE = "klaus:check"
MUST_IGNORE = [".env", ".venv", "web/node_modules", "data"]
failures: list[str] = []


def check(ok: bool, message: str) -> None:
    print(f"[docker] {'ok  ' if ok else 'FAIL'} {message}", flush=True)
    if not ok:
        failures.append(message)


def copy_sources(dockerfile: str) -> list[str]:
    """Return COPY sources from the build context (skips ``--from=`` stage copies)."""
    sources = []
    for line in dockerfile.splitlines():
        parts = line.split()
        if not parts or parts[0].upper() != "COPY":
            continue
        args = parts[1:]
        if any(arg.startswith("--from=") for arg in args):
            continue
        args = [arg for arg in args if not arg.startswith("--")]
        sources += args[:-1]
    return sources


def ignored(path: str, patterns: list[str]) -> bool:
    """Root-anchored match like Docker's, for a path or any parent directory.

    shortcut: ignores ``!`` exceptions; add them here if .dockerignore starts using them.
    """
    parts = path.strip("/").split("/")
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    for pattern in patterns:
        pattern = pattern.strip("/")
        for prefix in prefixes:
            if fnmatch.fnmatch(prefix, pattern):
                return True
            if pattern.startswith("**/") and fnmatch.fnmatch(prefix.split("/")[-1], pattern[3:]):
                return True
    return False


def service_block(compose: str, name: str) -> str:
    """Text of one service under ``services:``, found by indentation."""
    match = re.search(rf"^services:\n(?:.*\n)*?^(\s+){name}:\n((?:\1\s+.*\n|\s*\n)*)", compose, re.M)
    return match.group(2) if match else ""


def static_checks() -> list[str] | None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    patterns = [
        line.strip()
        for line in (ROOT / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    for source in copy_sources(dockerfile):
        exists = bool(glob.glob(str(ROOT / source)))
        check(exists, f"COPY source exists: {source}")
        check(not ignored(source.rstrip("*"), patterns), f".dockerignore keeps {source}")
    for path in MUST_IGNORE:
        check(ignored(path, patterns), f".dockerignore excludes {path}")

    compose = (ROOT / "docker-compose.yml").read_text()
    klaus = service_block(compose, "klaus")
    check(bool(klaus), "compose has service klaus")
    check(bool(re.search(r"""^\s+- ["']?(\$\{KLAUS_HTTP_PORT:-8000\}|\d*:?8000):8000["']?\s*$""", klaus, re.M)), "klaus maps port 8000")
    volume = re.search(r"^\s+- ([A-Za-z0-9_.-]+):/app/state\s*$", klaus, re.M)
    check(bool(volume), "klaus mounts a volume at /app/state")
    if volume:
        named = re.search(rf"^volumes:\n(?:\s+.*\n)*?\s+{re.escape(volume.group(1))}:", compose, re.M)
        check(bool(named), f"volume {volume.group(1)} is a declared named volume")
    check(
        bool(re.search(r"PUBLIC_SIGNUPS:\s*\$\{PUBLIC_SIGNUPS:-false\}", klaus)),
        "PUBLIC_SIGNUPS defaults to false",
    )
    test_line = re.search(r"^\s+test:\s*(\[.*\])\s*$", klaus, re.M)
    health = json.loads(test_line.group(1)) if test_line else []
    check("healthcheck:" in klaus and any("/api/health" in part for part in health), "healthcheck hits /api/health")
    return health or None


def docker_cmd() -> list[str] | None:
    for prefix in (["docker"], ["sudo", "-n", "docker"]):
        try:
            done = subprocess.run([*prefix, "info"], capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0:
            return prefix
    return None


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def build_and_run(docker: list[str], health: list[str]) -> None:
    print(f"[docker] building {IMAGE} (this can take a few minutes)", flush=True)
    subprocess.run([*docker, "build", "-q", "-t", IMAGE, str(ROOT)], check=True)
    port = free_port()
    container = subprocess.run(
        [
            *docker, "run", "-d", "--rm", "-p", f"127.0.0.1:{port}:8000",
            "-e", "KLAUS_PLANNER=demo",
            "-e", "KLAUS_OWNER_EMAIL=check@example.com",
            "-e", "KLAUS_OWNER_PASSWORD=docker-check-password",
            IMAGE,
        ],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    try:
        status = None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3) as resp:
                    status = json.load(resp).get("status")
                if status == "ok":
                    break
            except OSError:
                pass
            time.sleep(1)
        check(status == "ok", f"container /api/health is ok on port {port}")
        if status != "ok":
            subprocess.run([*docker, "logs", container])
        probe = subprocess.run([*docker, "exec", container, *health[1:]], capture_output=True, text=True)
        check(probe.returncode == 0, f"compose healthcheck command passes in the container {probe.stderr[-300:]}")
    finally:
        subprocess.run([*docker, "stop", container], capture_output=True)


def main() -> int:
    health = static_checks()
    if failures:
        print(f"[docker] {len(failures)} static check(s) failed")
        return 1
    docker = docker_cmd()
    if docker is None:
        print("docker: daemon unavailable, static checks only")
        return 0
    try:
        build_and_run(docker, health or [])
    except subprocess.CalledProcessError as exc:
        check(False, f"{' '.join(exc.cmd[:4])} failed ({exc.returncode})")
    if failures:
        return 1
    print("docker: built and ran")
    return 0


if __name__ == "__main__":
    sys.exit(main())
