#!/usr/bin/env python3
"""Install pre-commit hooks across workspace repos to block commits when bypasses detected."""

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from repo_scan import iter_workspace_repos
from safe_output import open_secure_output

HOOK_NAME = "pre-commit"
HOOK_MARKER = "# kimi-delegate bypass gate"


def hook_script(skill_root: str) -> str:
    """Return the pre-commit hook script content."""
    return f"""#!/usr/bin/env bash
{HOOK_MARKER}
# Blocks commits if raw Kimi calls bypassing the wrapper were detected in this repo.

set -euo pipefail

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo ".")
SKILL_ROOT={shlex.quote(skill_root)}
BYPASS_OUT=$("$SKILL_ROOT/scripts/detect_bypass.py" --repo "$REPO_ROOT" --days 1 --nudge 2>&1)
case "$BYPASS_OUT" in
  *"Kimi Delegate Bypass Detected"*|*"No raw Kimi bypasses"*) ;;
  *)
    echo "❌ bypass gate: detector failed, blocking commit"
    exit 1
    ;;
esac
BYPASS_COUNT=$(printf '%s\\n' "$BYPASS_OUT" | sed -n 's/^Raw Kimi calls (bypassing wrapper): \\([0-9][0-9]*\\)$/\\1/p' | sed -n '1p')
case "$BYPASS_COUNT" in
  ''|*[!0-9]*)
    case "$BYPASS_OUT" in
      *"No raw Kimi bypasses"*) BYPASS_COUNT=0 ;;
      *)
        echo "❌ bypass gate: detector output malformed, blocking commit"
        exit 1
        ;;
    esac
    ;;
esac

if [ "$BYPASS_COUNT" -gt 0 ]; then
    echo ""
    echo "❌ COMMIT BLOCKED by kimi-delegate bypass gate"
    echo ""
    echo "$BYPASS_OUT"
    echo ""
    echo "Fix: re-run your tasks through the wrapper before committing:"
    echo "  kd --task \"...\""
    echo ""
    echo "To bypass this check (not recommended):"
    echo "  git commit --no-verify"
    exit 1
fi

exit 0
"""


_GATE_RESTORE = ["set +e", "set +u", "set +o pipefail"]


def _gate_leads(content: str) -> bool:
    """True when the bypass gate is the first block of the hook."""
    lines = content.split("\n")
    try:
        marker_idx = next(
            i for i, line in enumerate(lines) if line.strip() == HOOK_MARKER
        )
    except StopIteration:
        return False
    for i, line in enumerate(lines[:marker_idx]):
        if i == 0 and line.strip() == "#!/usr/bin/env bash":
            continue
        if line.strip():
            return False
    return True


def _gate_is_ours(existing: str, skill_root: Path) -> bool:
    """True when the leading gate block is the installer's own working gate."""
    if HOOK_MARKER not in existing or not _gate_leads(existing):
        return False
    gate = hook_script(str(skill_root)).rstrip("\n")
    if existing.startswith(gate):
        return True
    lines = gate.split("\n")
    if lines and lines[-1] == "exit 0":
        lines = lines[:-1]
    combined = "\n".join(lines) + "\n\nset +e\nset +u\nset +o pipefail\n\n"
    return existing.startswith(combined)


def _drop_stale_gate(content: str) -> str:
    """Remove a gate-shaped marker block _strip_gate could not recognize."""
    lines = content.split("\n")
    try:
        marker_idx = next(
            i for i, line in enumerate(lines) if line.strip() == HOOK_MARKER
        )
    except StopIteration:
        return content
    if marker_idx != 0 and lines[marker_idx - 1].strip() != "#!/usr/bin/env bash":
        return content
    start = marker_idx
    if marker_idx > 0 and lines[marker_idx - 1].strip() == "#!/usr/bin/env bash":
        start -= 1
    end = None
    for i in range(marker_idx, len(lines)):
        if lines[i : i + len(_GATE_RESTORE)] == _GATE_RESTORE:
            end = i + len(_GATE_RESTORE) - 1
            break
        if i > marker_idx and lines[i].startswith("#!"):
            end = i - 1
            break
        if lines[i] == "exit 0":
            end = i
            break
    if end is None:
        return content
    return "\n".join(lines[:start] + lines[end + 1 :]).strip("\n")


def _strip_gate(content: str) -> str:
    """Remove a previously installed bypass gate block from hook content."""
    lines = content.split("\n")
    try:
        marker_idx = next(
            i for i, line in enumerate(lines) if line.strip() == HOOK_MARKER
        )
    except StopIteration:
        return content
    start = marker_idx
    if start > 0 and lines[start - 1].strip() == "#!/usr/bin/env bash":
        start -= 1
    end = None
    for i in range(marker_idx, len(lines)):
        if lines[i : i + len(_GATE_RESTORE)] == _GATE_RESTORE:
            end = i + len(_GATE_RESTORE) - 1
            break
        if i > marker_idx and lines[i].startswith("#!"):
            end = i - 1
            break
        if lines[i] == "exit 0":
            end = i
            break
    if end is None:
        return content
    block = "\n".join(lines[marker_idx : end + 1])
    if "detect_bypass.py" not in block or "BYPASS_COUNT=" not in block:
        return content
    return "\n".join(lines[:start] + lines[end + 1 :]).strip("\n")


def symlinked_path_component(path: Path, repo_path: Path) -> Path | None:
    """Return a symlinked component in path without resolving the path.

    The repo root and the directories above it are the host's layout
    (macOS /tmp, a symlinked home), so links there are not reported.
    """
    absolute = Path(os.path.abspath(path))
    repo = Path(os.path.abspath(repo_path))
    inside_repo = absolute == repo or repo in absolute.parents
    for component in list(reversed(absolute.parents)) + [absolute]:
        if inside_repo and (component == repo or component in repo.parents):
            continue
        if component.is_symlink():
            return component
    return None


def resolve_hooks_dir(repo_path: Path) -> Path | None:
    """Resolve the active hooks directory for a repo/worktree.

    Uses `git rev-parse --git-path hooks` so custom `core.hooksPath`
    and worktree setups are handled correctly.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "--git-path", "hooks"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = repo_path / path
    path = Path(os.path.abspath(path))
    # Refuse symlinked hooks paths before resolve() hides the symlink.
    if symlinked_path_component(path, repo_path) is not None:
        return path
    return path.resolve()


def install_hook(repo_path: Path, skill_root: Path, dry_run: bool = False) -> dict:
    """Install pre-commit hook into a single repo."""
    hooks_dir = resolve_hooks_dir(repo_path)
    if hooks_dir is None:
        if (repo_path / ".git").exists():
            # A repo entry with a broken git refuses silently no more: the
            # repo would be left without the gate, indistinguishable from a
            # non-git checkout.
            return {
                "repo": str(repo_path),
                "status": "git_error",
                "action": "error",
            }
        return {"repo": str(repo_path), "status": "no_git", "action": "skipped"}
    if symlinked_path_component(hooks_dir, repo_path) is not None:
        return {
            "repo": str(repo_path),
            "status": "unsafe_symlink_hooks_dir",
            "action": "skipped",
            "hook_path": str(hooks_dir / HOOK_NAME),
        }

    hook_path = hooks_dir / HOOK_NAME
    if hook_path.is_symlink():
        return {
            "repo": str(repo_path),
            "status": "unsafe_symlink",
            "action": "skipped",
            "hook_path": str(hook_path),
        }
    try:
        existing = (
            hook_path.read_text(encoding="utf-8", errors="ignore")
            if hook_path.is_file()
            else ""
        )
    except OSError:
        return {
            "repo": str(repo_path),
            "status": "hook_unreadable",
            "action": "skipped",
            "hook_path": str(hook_path),
        }

    if _gate_is_ours(existing, skill_root):
        return {
            "repo": str(repo_path),
            "status": "already_installed",
            "action": "skipped",
            "hook_path": str(hook_path),
        }

    if dry_run:
        return {
            "repo": str(repo_path),
            "status": "would_install",
            "action": "dry_run",
            "hook_path": str(hook_path),
        }

    hooks_dir.mkdir(parents=True, exist_ok=True)

    new_hook = hook_script(str(skill_root))
    if existing and HOOK_MARKER in existing:
        existing = _strip_gate(existing)
    if existing and HOOK_MARKER in existing:
        existing = _drop_stale_gate(existing)
    if existing:
        # Run the gate before any pre-existing hook content so an early
        # `exit 0` there cannot skip it; drop the gate's own exit 0 so the
        # pre-existing hook still runs, with shell options restored for it.
        lines = new_hook.rstrip("\n").split("\n")
        if lines and lines[-1] == "exit 0":
            lines = lines[:-1]
        gate = "\n".join(lines)
        new_hook = gate + "\n\nset +e\nset +u\nset +o pipefail\n\n" + existing.rstrip("\n")

    fd, tmp_path = tempfile.mkstemp(dir=str(hooks_dir), prefix=".pre-commit.", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new_hook)
        os.chmod(tmp_path, 0o755)
        try:
            os.replace(tmp_path, hook_path)
        except OSError:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return {
                "repo": str(repo_path),
                "status": "hook_replace_failed",
                "action": "skipped",
                "hook_path": str(hook_path),
            }
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return {
        "repo": str(repo_path),
        "status": "installed",
        "action": "installed",
        "hook_path": str(hook_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install kimi-delegate pre-commit hooks"
    )
    parser.add_argument(
        "--workspace-root",
        default=os.environ.get(
            "KIMI_DELEGATE_WORKSPACE_ROOT", "/root/.openclaw/workspace/dev"
        ),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", help="JSON output path")
    args = parser.parse_args()

    skill_root = Path(__file__).parent.parent.resolve()
    results = []

    for repo in iter_workspace_repos(Path(args.workspace_root)):
        result = install_hook(repo, skill_root, dry_run=args.dry_run)
        results.append(result)

    report = {
        "installed": sum(1 for r in results if r["action"] == "installed"),
        "already_installed": sum(
            1
            for r in results
            if r["action"] == "skipped" and r["status"] == "already_installed"
        ),
        "skipped_no_git": sum(1 for r in results if r["status"] == "no_git"),
        "dry_run": sum(1 for r in results if r["action"] == "dry_run"),
        "total": len(results),
        "results": results,
    }

    if args.output:
        try:
            fd = open_secure_output(args.output)
        except OSError as exc:
            parser.exit(1, f"Cannot open hooks report: {exc}\n")
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(report, indent=2))

    print(json.dumps(report, indent=2))
    unsafe_statuses = {
        "git_error",
        "unsafe_symlink_hooks_dir",
        "unsafe_symlink",
        "hook_unreadable",
        "hook_replace_failed",
    }
    if any(r.get("status") in unsafe_statuses for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
