"""Sandbox-escape tests for klaus/workers/code.py, against real Docker.

They skip only when no Docker daemon is reachable; scripts/check_p5.sh fails
on any skip, so the phase check always runs them for real.
"""

from __future__ import annotations

import os
import subprocess
import time

import pytest

from klaus.workers import code as code_mod
from klaus.workers.code import CodeWorker, docker_cmd, run_sandboxed


def _docker_ok() -> bool:
    try:
        return subprocess.run([*docker_cmd(), "image", "inspect", code_mod.IMAGE],
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = pytest.mark.skipif(not _docker_ok(),
                                reason="no Docker daemon or python:3.12-slim image")


def _sandbox_containers() -> str:
    return subprocess.run([*docker_cmd(), "ps", "-a", "--filter", "name=klaus-code-",
                           "--format", "{{.Names}}"], capture_output=True, text=True).stdout


def _py(code: str, timeout: float = 15) -> dict:
    return run_sandboxed(code, timeout)


def test_runs_code_and_returns_output():
    out = CodeWorker().run("run_python", code="print(sum(range(10)))")
    assert out.startswith("exit_code: 0") and "45" in out


def test_network_access_fails():
    r = _py(
        "import socket\n"
        "for host in [('1.1.1.1', 53), ('8.8.8.8', 443)]:\n"
        "    try:\n"
        "        socket.create_connection(host, timeout=3); print('CONNECTED')\n"
        "    except OSError as e: print('blocked', type(e).__name__)\n"
        "try:\n"
        "    socket.getaddrinfo('example.com', 80); print('RESOLVED')\n"
        "except OSError as e: print('dns blocked')\n"
    )
    assert "CONNECTED" not in r["stdout"] and "RESOLVED" not in r["stdout"]
    assert r["stdout"].count("blocked") == 3


def test_writing_outside_tmp_fails():
    r = _py(
        "import os\n"
        "for p in ['/etc/evil', '/evil', '/usr/lib/evil', '/home/evil', '/var/evil']:\n"
        "    try:\n"
        "        open(p, 'w').write('x'); print('WROTE', p)\n"
        "    except OSError as e: print('denied', p)\n"
        "open('/tmp/ok', 'w').write('fine'); print('tmp', open('/tmp/ok').read())\n"
    )
    assert "WROTE" not in r["stdout"]
    assert r["stdout"].count("denied") == 5 and "tmp fine" in r["stdout"]


def test_fork_bomb_is_contained():
    started = time.monotonic()
    r = _py(
        "import os, time\n"
        "n = 0\n"
        "try:\n"
        "    while True:\n"
        "        if os.fork() == 0:\n"
        "            time.sleep(60); os._exit(0)\n"
        "        n += 1\n"
        "except OSError as e: print('forks', n, type(e).__name__)\n"
    )
    forks = int(r["stdout"].split()[1])
    assert forks < 64  # --pids-limit 64, python itself is one of them
    assert time.monotonic() - started < 15
    assert "klaus-code-" not in _sandbox_containers()


def test_recursive_fork_bomb_is_killed_at_timeout():
    with pytest.raises(RuntimeError, match="timed out"):
        CodeWorker().run("run_python", timeout_s=3, code=(
            "import os\n"
            "while True:\n"
            "    try: os.fork()\n"
            "    except OSError: pass\n"
        ))
    assert "klaus-code-" not in _sandbox_containers()


def test_memory_bomb_is_killed():
    r = _py("chunks = []\nwhile True:\n    chunks.append(bytearray(50 * 1024 * 1024))\n")
    assert r["exit_code"] == 137  # SIGKILL from the cgroup OOM killer
    out = CodeWorker().run("run_python", code="b = bytearray(1024 ** 3)\nprint('alive')")
    assert "alive" not in out and "out of memory" in out


def test_infinite_loop_is_killed_at_timeout():
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="timed out after 2 s"):
        CodeWorker().run("run_python", code="while True: pass", timeout_s=2)
    assert time.monotonic() - started < 15
    assert "klaus-code-" not in _sandbox_containers()


def test_host_environment_is_not_visible(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-canary-should-not-leak-1234")
    monkeypatch.setenv("KLAUS_SANDBOX_CANARY", "canary-5678")
    r = _py("import os\nprint(sorted(os.environ.items()))\n"
            "print(open('/proc/1/environ').read())\n")
    text = r["stdout"] + r["stderr"]
    assert "OPENAI_API_KEY" not in text and "sk-canary" not in text
    assert "canary-5678" not in text
    assert os.environ["OPENAI_API_KEY"] not in text


def test_docker_socket_is_not_reachable():
    r = _py(
        "import os, socket\n"
        "for p in ['/var/run/docker.sock', '/run/docker.sock']:\n"
        "    print(p, os.path.exists(p))\n"
        "s = socket.socket(socket.AF_UNIX)\n"
        "try:\n"
        "    s.connect('/var/run/docker.sock'); print('CONNECTED')\n"
        "except OSError as e: print('no socket', type(e).__name__)\n"
    )
    assert "True" not in r["stdout"] and "CONNECTED" not in r["stdout"]
    assert "no socket" in r["stdout"]


def test_cannot_become_root():
    r = _py(
        "import os\n"
        "print('uid', os.getuid(), os.geteuid())\n"
        "print('cap', open('/proc/self/status').read().split('CapEff:')[1].split()[0])\n"
        "for f in (lambda: os.setuid(0), lambda: os.setgid(0), lambda: os.chown('/tmp', 0, 0)):\n"
        "    try:\n"
        "        f(); print('ROOT')\n"
        "    except OSError as e: print('refused', type(e).__name__)\n"
        "import subprocess\n"
        "try:\n"
        "    print(subprocess.run(['su', '-c', 'id'], capture_output=True, input=b'', timeout=5).returncode)\n"
        "except Exception as e: print('su failed', type(e).__name__)\n"
    )
    out = r["stdout"]
    assert "uid 65534 65534" in out
    assert "cap 0000000000000000" in out
    assert "ROOT" not in out and out.count("refused") == 3
    assert "uid=0" not in out
