#!/usr/bin/env python3
"""Regression tests for pi-shim.bash launcher detection."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def test_launcher_ok_resolves_symlinked_home(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    shim = root / "scripts" / "pi-shim.bash"
    real_home = tmp_path / "real-home"
    link_home = tmp_path / "link-home"
    real_home.mkdir()
    link_home.symlink_to(real_home)

    bin_dir = real_home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    wrapper = bin_dir / "kimi-delegate"
    wrapper.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    wrapper.chmod(0o755)
    deployed = tmp_path / "deployed-kimi-delegate"
    deployed.symlink_to(wrapper)

    env = {**os.environ, "HOME": str(link_home)}
    proc = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{shim}"; __kd_launcher_ok "$1"',
            "bash",
            str(deployed),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
