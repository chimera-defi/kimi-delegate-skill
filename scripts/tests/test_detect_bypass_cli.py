#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "detect_bypass.py"


def test_bypass_cli_default_workspace_honors_env(tmp_path: Path) -> None:
    # README documents KIMI_DELEGATE_WORKSPACE_ROOT for workspace tooling; the
    # bypass CLI must read it instead of the hard-coded /root default.
    ws = tmp_path / "ws"
    ws.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "KIMI_DELEGATE_WORKSPACE_ROOT": str(ws)}
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--days", "7"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["workspace_root"] == str(ws.resolve())
