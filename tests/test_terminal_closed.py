from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("termios")

SRC = str(Path(__file__).resolve().parent.parent / "src")


def test_exits_when_terminal_closes(tmp_path: Path) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path),
        "PYTHONPATH": SRC,
        "TERM": "xterm",
    }
    controller, terminal = os.openpty()
    proc = subprocess.Popen(
        [sys.executable, "-m", "rex_ai_usage", "--providers", "go", "--no-alerts"],
        stdin=terminal,
        stdout=terminal,
        stderr=terminal,
        env=env,
    )
    os.close(terminal)
    try:
        time.sleep(1)
        assert proc.poll() is None, "dashboard should be running"
        os.close(controller)
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
