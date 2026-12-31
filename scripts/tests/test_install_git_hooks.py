#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from unittest import mock


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location("hooks_mod", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_resolve_hooks_dir_honors_core_hookspath(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "-C", str(repo), "init"], check=True, capture_output=True, text=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "core.hooksPath", ".githooks"],
        check=True,
        capture_output=True,
        text=True,
    )

    hooks_dir = mod.resolve_hooks_dir(repo)
    assert hooks_dir is not None
    assert hooks_dir == (repo / ".githooks").resolve()


def test_install_hook_uses_resolved_hook_path(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    hooks_dir = tmp_path / "custom-hooks"
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    with mock.patch.object(mod, "resolve_hooks_dir", return_value=hooks_dir):
        result = mod.install_hook(repo, skill_root, dry_run=False)

    hook_path = hooks_dir / "pre-commit"
    assert result["status"] == "installed"
    assert result["hook_path"] == str(hook_path)
    assert hook_path.exists()
    content = hook_path.read_text(encoding="utf-8")
    assert mod.HOOK_MARKER in content
    assert str(skill_root) in content


def test_hook_script_escapes_skill_root(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    evil = tmp_path / 'skill"; touch PWNED; echo "'
    hook = tmp_path / "pre-commit"
    hook.write_text(mod.hook_script(str(evil)), encoding="utf-8")
    subprocess.run(
        ["bash", str(hook)], cwd=tmp_path, capture_output=True, text=True
    )
    assert not (tmp_path / "PWNED").exists()



def test_install_hook_skips_symlinked_hooks_dir(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    evil = tmp_path / "evil"
    evil.mkdir()
    hooks_dir = tmp_path / "hooks"
    hooks_dir.symlink_to(evil)
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    with mock.patch.object(mod, "resolve_hooks_dir", return_value=hooks_dir):
        result = mod.install_hook(repo, skill_root, dry_run=False)

    assert result["status"] == "unsafe_symlink_hooks_dir"
    assert result["action"] == "skipped"
    assert not (evil / "pre-commit").exists()


def test_install_hook_is_idempotent(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    hooks_dir = tmp_path / "hooks"
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    with mock.patch.object(mod, "resolve_hooks_dir", return_value=hooks_dir):
        first = mod.install_hook(repo, skill_root, dry_run=False)
        second = mod.install_hook(repo, skill_root, dry_run=False)

    assert first["status"] == "installed"
    assert second["status"] == "already_installed"


def test_install_hook_replaces_gate_on_skill_root_change(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    hooks_dir = tmp_path / "hooks"
    old_root = tmp_path / "old-skill-root"
    new_root = tmp_path / "new-skill-root"
    old_root.mkdir()
    new_root.mkdir()
    hooks_dir.mkdir()
    (hooks_dir / "pre-commit").write_text(
        "#!/bin/sh\necho keep-me\nexit 0\n", encoding="utf-8"
    )

    with mock.patch.object(mod, "resolve_hooks_dir", return_value=hooks_dir):
        mod.install_hook(repo, old_root, dry_run=False)
        result = mod.install_hook(repo, new_root, dry_run=False)

    content = (hooks_dir / "pre-commit").read_text(encoding="utf-8")
    assert result["status"] == "installed"
    assert content.count(mod.HOOK_MARKER) == 1
    assert str(new_root) in content
    assert str(old_root) not in content
    assert "echo keep-me" in content
    assert content.index(mod.HOOK_MARKER) < content.index("echo keep-me")


def test_hook_script_blocks_when_grep_lacks_perl_regex(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "-C", str(repo), "init"], check=True, capture_output=True, text=True
    )
    skill_root = tmp_path / "skill-root"
    scripts_dir = skill_root / "scripts"
    scripts_dir.mkdir(parents=True)
    detector = scripts_dir / "detect_bypass.py"
    detector.write_text(
        "#!/usr/bin/env bash\n"
        "cat <<'OUT'\n"
        "⚠️  Kimi Delegate Bypass Detected\n"
        "\n"
        "Raw Kimi calls (bypassing wrapper): 2\n"
        "OUT\n",
        encoding="utf-8",
    )
    detector.chmod(0o755)
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    fake_grep = fakebin / "grep"
    fake_grep.write_text(
        "#!/usr/bin/env bash\n"
        "for arg in \"$@\"; do\n"
        "  case \"$arg\" in\n"
        "    -*P*)\n"
        "      echo 'grep: invalid option -- P' >&2\n"
        "      exit 2\n"
        "      ;;\n"
        "  esac\n"
        "done\n"
        "exec /usr/bin/grep \"$@\"\n",
        encoding="utf-8",
    )
    fake_grep.chmod(0o755)
    hook = tmp_path / "pre-commit"
    hook.write_text(mod.hook_script(str(skill_root)), encoding="utf-8")

    proc = subprocess.run(
        ["bash", str(hook)],
        cwd=repo,
        env={"HOME": str(tmp_path), "PATH": f"{fakebin}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 1
    assert "COMMIT BLOCKED" in proc.stdout


def test_install_hook_rejects_symlinked_hooks_parent(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "-C", str(repo), "init"], check=True, capture_output=True, text=True
    )
    real = tmp_path / "real"
    real.mkdir()
    linkdir = tmp_path / "linkdir"
    linkdir.symlink_to(real, target_is_directory=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "core.hooksPath", str(linkdir / "hooks")],
        check=True,
        capture_output=True,
        text=True,
    )
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    result = mod.install_hook(repo, skill_root, dry_run=False)

    assert result["status"] == "unsafe_symlink_hooks_dir"
    assert result["action"] == "skipped"
    assert not (real / "hooks" / "pre-commit").exists()


def test_install_hook_marks_symlinked_core_hookspath_unsafe(tmp_path: Path) -> None:
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "-C", str(repo), "init"], check=True, capture_output=True, text=True
    )
    evil = tmp_path / "evil"
    evil.mkdir()
    hooks_link = tmp_path / "custom-hooks"
    hooks_link.symlink_to(evil, target_is_directory=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "core.hooksPath", str(hooks_link)],
        check=True,
        capture_output=True,
        text=True,
    )
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    result = mod.install_hook(repo, skill_root, dry_run=False)

    assert result["status"] == "unsafe_symlink_hooks_dir"
    assert result["action"] == "skipped"
    assert not (evil / "pre-commit").exists()


def test_hooks_cli_rejects_output_from_symlinked_cwd(tmp_path: Path) -> None:
    mod_path = Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    real = tmp_path / "real"
    real.mkdir()
    cwd_link = tmp_path / "cwd-link"
    cwd_link.symlink_to(real, target_is_directory=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    proc = subprocess.run(
        [
            sys.executable, str(mod_path),
            "--workspace-root", str(workspace),
            "--output", "report.json",
        ],
        cwd=cwd_link,
        env={
            "HOME": str(tmp_path),
            "PATH": "/usr/bin:/bin",
            "PWD": str(cwd_link),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode != 0
    assert not (real / "report.json").exists()


def test_hooks_cli_rejects_output_symlinked_parent(tmp_path: Path) -> None:
    mod_path = Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    real = tmp_path / "real"
    real.mkdir()
    parent_link = tmp_path / "parent-link"
    parent_link.symlink_to(real, target_is_directory=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    proc = subprocess.run(
        [
            sys.executable, str(mod_path),
            "--workspace-root", str(workspace),
            "--output", str(parent_link / "report.json"),
        ],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode != 0
    assert not (real / "report.json").exists()


def test_install_hook_accepts_repo_under_symlinked_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    real = tmp_path / "real"
    (real / "repo").mkdir(parents=True)
    subprocess.run(
        ["git", "-C", str(real / "repo"), "init"],
        check=True,
        capture_output=True,
        text=True,
    )
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    result = mod.install_hook(link / "repo", skill_root, dry_run=False)

    assert result["action"] != "skipped", result
    assert (real / "repo" / ".git" / "hooks" / "pre-commit").is_file()


def test_install_hook_rejects_hooks_path_through_symlinked_repo_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    mod = load_module(
        Path(__file__).resolve().parents[2] / "scripts" / "install_git_hooks.py"
    )
    real = tmp_path / "real"
    (real / "repo").mkdir(parents=True)
    subprocess.run(
        ["git", "-C", str(real / "repo"), "init"],
        check=True,
        capture_output=True,
        text=True,
    )
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    subprocess.run(
        [
            "git", "-C", str(link / "repo"), "config",
            "core.hooksPath", str(link / "shared-hooks"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    skill_root = tmp_path / "skill-root"
    skill_root.mkdir()

    result = mod.install_hook(link / "repo", skill_root, dry_run=False)

    assert result["status"] == "unsafe_symlink_hooks_dir"
    assert result["action"] == "skipped"
    assert not (real / "shared-hooks" / "pre-commit").exists()
