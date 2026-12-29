#!/usr/bin/env python3
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SETUP = Path(__file__).resolve().parents[2] / "scripts" / "setup.sh"


def test_setup_installs_into_fresh_home(tmp_path: Path) -> None:
    # A bare HOME with no ~/.local/share: setup.sh must create it, not die.
    if shutil.which("takopi", path="/usr/bin:/bin"):
        return  # setup.sh would call takopi config; keep the run hermetic
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    proc = subprocess.run(
        ["bash", str(SETUP)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (home / ".local" / "share" / "kimi-delegate-completion.bash").is_file()
    assert (home / ".local" / "share" / "kimi-delegate-pi-shim.sh").is_file()
    assert (home / ".local" / "bin" / "kimi-delegate").is_file()


def test_setup_quotes_skill_root_in_shell_rc(tmp_path: Path) -> None:
    if shutil.which("takopi", path="/usr/bin:/bin"):
        return
    skill = tmp_path / "s$(touch${IFS}PWNED)"
    script_dir = skill / "scripts"
    script_dir.mkdir(parents=True)
    for name in ("setup.sh", "pi-shim.bash", "pi-wrapper-binary.py"):
        shutil.copy2(SETUP.parent / name, script_dir / name)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text("# rc\n", encoding="utf-8")
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    proc = subprocess.run(
        ["bash", str(script_dir / "setup.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = subprocess.run(
        ["bash", "-ic", 'source "$HOME/.bashrc"'],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (tmp_path / "PWNED").exists()
