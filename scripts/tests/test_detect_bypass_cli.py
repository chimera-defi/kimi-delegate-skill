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


def test_bypass_cli_counts_wrapped_codex_delegates(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    home = tmp_path / "home"
    session = home / ".codex" / "sessions" / "2026" / "12" / "24" / "s.jsonl"
    session.parent.mkdir(parents=True)
    session.write_text(
        "\n".join(
            json.dumps(
                {
                    "type": "response_item",
                    "payload": {
                        "type": "function_call",
                        "name": "exec_command",
                        "arguments": json.dumps({"cmd": cmd}),
                    },
                }
            )
            for cmd in (
                "kimi-delegate --task 'wrapped call'",
                "pi --provider kimi-coding --print 'bypass'",
                "grep -r kimi-delegate .",
                "git commit -m 'kimi-delegate docs'",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "KIMI_DELEGATE_WORKSPACE_ROOT": str(ws),
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--days", "7"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["total_raw_kimi_calls"] == 1
    assert report["total_delegate_calls"] == 1
    assert report["bypass_rate_pct"] == 50.0


def test_bypass_cli_rejects_output_symlink(tmp_path: Path) -> None:
    target = tmp_path / "unrelated.txt"
    target.write_text("keep me", encoding="utf-8")
    output = tmp_path / "report.json"
    output.symlink_to(target)

    proc = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--workspace-root", str(tmp_path),
            "--output", str(output),
        ],
        env={"HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert target.read_text(encoding="utf-8") == "keep me"
    assert proc.returncode != 0
    assert str(output) in proc.stderr


def test_bypass_cli_rejects_output_from_symlinked_cwd(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    cwd_link = tmp_path / "cwd-link"
    cwd_link.symlink_to(real, target_is_directory=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    home.mkdir()

    proc = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--workspace-root", str(workspace),
            "--output", "report.json",
        ],
        cwd=cwd_link,
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "PWD": str(cwd_link),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode != 0
    assert not (real / "report.json").exists()


def test_bypass_cli_rejects_output_symlinked_parent(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    parent_link = tmp_path / "parent-link"
    parent_link.symlink_to(real, target_is_directory=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    home.mkdir()

    proc = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--workspace-root", str(workspace),
            "--output", str(parent_link / "report.json"),
        ],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode != 0
    assert not (real / "report.json").exists()


def test_bypass_cli_writes_output_in_new_nested_directory(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    output = tmp_path / "new" / "nested" / "report.json"

    proc = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--workspace-root", str(workspace),
            "--output", str(output),
        ],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode == 0, proc.stderr
    assert json.loads(output.read_text(encoding="utf-8"))["workspace_root"] == str(
        workspace.resolve()
    )
