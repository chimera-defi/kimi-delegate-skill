#!/usr/bin/env python3
"""Binary wrapper for pi — intercepts raw Kimi calls at the binary level.

Install: ln -sf $(pwd)/scripts/pi-wrapper-binary.py ~/.local/bin/pi
Requires: real pi binary available at /root/.local/bin/pi.real or via `which pi`

This wrapper is more robust than the bash shim because it works in:
- Non-interactive shells (scripts, CI)
- Subprocess calls from any language
- Environments where .bashrc is not sourced
"""

import os
import re
import sys
from pathlib import Path


def _delegate_depth() -> int:
    try:
        return int(os.environ.get("KIMI_DELEGATE_DEPTH", "0"))
    except ValueError:
        return 0


def is_executable(path: str) -> bool:
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


VALUE_FLAGS = {
    "--provider",
    "--model",
    "--thinking",
    "--mode",
    "--session",
    "--tools",
    "--max-output-tokens",
    "--temperature",
}


_SKILL_ROOT = Path(__file__).resolve().parents[1]
_LAUNCHER_TOKENS = (
    "scripts/delegate.py",
    "scripts/fallback.py",
    "scripts/env_check.py",
)


def _is_launcher_token(token: str) -> bool:
    if token == "kimi-delegate" or token.endswith("/kimi-delegate"):
        return True
    return any(
        token == launcher or token.endswith("/" + launcher)
        for launcher in _LAUNCHER_TOKENS
    )


def _cmdline_tokens(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read()
    except OSError:
        return []
    return [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]


def _skill_roots() -> list[Path]:
    """Skill install roots whose launchers may prove a delegation-chain ancestor.

    Path mimicry must not count: an attacker-planted .../scripts/delegate.py
    anywhere on disk would otherwise satisfy the old endswith() check, so a
    token only proves the chain when its realpath sits inside one of these
    roots (or the installed kimi-delegate wrapper path itself).
    """
    roots: list[Path] = []
    try:
        here = Path(__file__).resolve()
        if here.parent.name == "scripts":
            roots.append(here.parent.parent.resolve())
    except OSError:
        pass
    home = Path.home()
    for rel in (
        ".agents/skills/kimi-delegate",
        ".openclaw/skills/kimi-delegate",
        ".codex/skills/kimi-delegate",
    ):
        try:
            roots.append((home / rel).resolve())
        except OSError:
            pass
    codex_home = os.environ.get("CODEX_HOME", "")
    if codex_home:
        try:
            candidate = Path(codex_home).resolve()
            default_codex = (home / ".codex").resolve()
            under_home = str(candidate) == str(default_codex) or str(
                candidate
            ).startswith(str(default_codex) + os.sep)
            in_tmp = any(
                str(candidate).startswith(tmp) for tmp in ("/tmp", "/var/tmp", "/dev/shm")
            )
            if (under_home or str(candidate).startswith("/root")) and not in_tmp:
                roots.append(candidate / "skills" / "kimi-delegate")
        except OSError:
            pass
    return roots


def _launcher_token_ok(token: str) -> bool:
    try:
        real = os.path.realpath(token)
    except OSError:
        return False
    for launcher in _LAUNCHER_TOKENS:
        if not real.endswith(launcher):
            continue
        for root in _skill_roots():
            try:
                Path(real).relative_to(root)
                return True
            except ValueError:
                continue
    if real.endswith("/kimi-delegate"):
        wrapper_path = (Path.home() / ".local" / "bin" / "kimi-delegate").resolve()
        try:
            Path(real).samefile(wrapper_path)
            return True
        except OSError:
            return False
    return False


def _ancestor_is_skill_launcher(pid: int) -> bool:
    """True when pid's command line invokes this skill's own launchers.

    The guard must not trust caller-supplied env alone: KIMI_DELEGATE_ACTIVE=1
    or KIMI_DELEGATE_DEPTH=2 set by any shell would otherwise forward a raw
    Kimi call to the real binary un-intercepted. Only a process actually
    running the skill's launcher scripts (or the kimi-delegate wrapper)
    proves the call comes from inside the delegation chain.
    """
    tokens = _cmdline_tokens(pid)
    if not tokens:
        return False
    for token in tokens:
        if _launcher_token_ok(token):
            return True
    return False


def _has_skill_launcher_ancestor() -> bool:
    try:
        ppid = os.getppid()
        if _ancestor_is_skill_launcher(ppid):
            return True
        with open(f"/proc/{ppid}/stat", "rb") as f:
            parts = f.read().split()
            grandparent = int(parts[3]) if len(parts) > 3 else 0
        if grandparent > 1 and _ancestor_is_skill_launcher(grandparent):
            return True
    except Exception:
        pass
    return False


def is_inside_delegate() -> bool:
    """Detect if we're being called from within kimi-delegate (avoid recursion).

    Requires both the marker env and a launcher ancestor: the env alone is
    caller-controlled and forging it forwarded raw Kimi calls past the
    wrapper.
    """
    if not os.environ.get("KIMI_DELEGATE_ACTIVE"):
        return False
    return _has_skill_launcher_ancestor()


def find_real_pi() -> str:
    real_pi = os.environ.get("PI_REAL_BINARY", "")
    if is_executable(real_pi):
        return real_pi

    script_dir = os.path.dirname(os.path.abspath(__file__))
    for candidate in [
        os.path.join(script_dir, "pi.real"),
        "/root/.local/bin/pi.real",
        "/usr/local/bin/pi",
        "/usr/bin/pi",
    ]:
        if is_executable(candidate):
            return candidate

    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    our_dir = os.path.dirname(os.path.abspath(__file__))
    uid = os.getuid()
    for directory in path_dirs:
        if not directory:
            continue
        if directory == our_dir or directory == os.path.dirname(our_dir):
            continue
        try:
            dir_stat = os.stat(directory)
        except OSError:
            continue
        # Never trust a PATH entry another user can write to: a planted `pi`
        # there would receive every forwarded argv (secrets included).
        if dir_stat.st_mode & 0o022:
            continue
        if dir_stat.st_uid not in (uid, 0):
            continue
        candidate = os.path.join(directory, "pi")
        if not is_executable(candidate):
            continue
        try:
            if os.path.samefile(candidate, __file__):
                continue
        except OSError:
            continue
        return candidate
    return ""


def find_real_pi_kimi_subagent() -> str:
    real_subagent = os.environ.get("PI_KIMI_SUBAGENT_REAL_BINARY", "")
    if is_executable(real_subagent):
        return real_subagent

    script_dir = os.path.dirname(os.path.abspath(__file__))
    for candidate in [
        os.path.join(script_dir, "pi-kimi-subagent.real"),
        "/root/.local/bin/pi-kimi-subagent.real",
        "/usr/local/bin/pi-kimi-subagent",
        "/usr/bin/pi-kimi-subagent",
    ]:
        if is_executable(candidate):
            return candidate
    return ""


def resolve_kd() -> str:
    kd = os.environ.get("KIMI_DELEGATE_SCRIPT", "")
    if is_executable(kd):
        return kd

    for candidate in ["/root/.local/bin/kimi-delegate", "/usr/local/bin/kimi-delegate"]:
        if is_executable(candidate):
            return candidate

    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(script_dir, "delegate.py")


def option_value(args: list[str], name: str) -> str:
    for i, arg in enumerate(args):
        if arg == name and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return ""


def has_option(args: list[str], name: str) -> bool:
    for i, arg in enumerate(args):
        if arg == name:
            return True
        if arg.startswith(name + "="):
            return True
    return False


def is_machine_protocol_call(args: list[str]) -> bool:
    """Structured/streamed pi runs should bypass kd interception."""
    mode = option_value(args, "--mode").lower()
    if mode == "json":
        return True
    if has_option(args, "--session"):
        return True
    return False


def extract_task_text(args: list[str]) -> str | None:
    """Best-effort task extraction for interactive raw pi usage."""
    # Common form: pi ... --print "task" or --print="task"
    for i, arg in enumerate(args):
        if arg.startswith("--print="):
            candidate = arg.split("=", 1)[1]
            if candidate and not candidate.startswith("-"):
                return candidate
        if arg == "--print" and i + 1 < len(args):
            candidate = args[i + 1]
            # Skip if the next arg is another flag (e.g., --print --check)
            if candidate.startswith("-"):
                continue
            known_flag = candidate in VALUE_FLAGS or any(
                candidate.startswith(flag + "=") for flag in VALUE_FLAGS
            )
            if not candidate.startswith("-") or not known_flag:
                return candidate

    positionals: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            positionals.extend(args[i + 1 :])
            break
        if arg in VALUE_FLAGS:
            i += 2
            continue
        if any(arg.startswith(flag + "=") for flag in VALUE_FLAGS):
            i += 1
            continue
        if arg.startswith("-"):
            i += 1
            continue
        positionals.append(arg)
        i += 1

    if positionals:
        return positionals[-1]
    return None


REAL_PI = find_real_pi()
REAL_PI_KIMI_SUBAGENT = find_real_pi_kimi_subagent()
INVOKED_AS_SUBAGENT = os.path.basename(sys.argv[0]) == "pi-kimi-subagent"

args = sys.argv[1:]

# Hard recursion limit: if we've already been through the wrapper twice,
# something is wrong with env-var propagation. Forward to real binary to
# prevent an infinite exec loop.
_depth = _delegate_depth()
if _depth >= 2 and _has_skill_launcher_ancestor():
    sys.stderr.write(
        f"[kimi-delegate] Recursion depth exceeded ({_depth}); forwarding to real binary.\n"
        "  Hint: KIMI_DELEGATE_ACTIVE was lost across a subprocess boundary.\n"
    )
    forward_bin = (
        REAL_PI_KIMI_SUBAGENT
        if INVOKED_AS_SUBAGENT and REAL_PI_KIMI_SUBAGENT
        else REAL_PI
    )
    if forward_bin:
        os.execvp(forward_bin, [forward_bin] + args)
    sys.stderr.write(
        "[kimi-delegate] Error: real pi binary not found (recursion depth guard).\n"
    )
    sys.exit(1)

is_kimi = False
task_text = None

# Passthrough native pi help/version to avoid intercepting them
if args and any(arg in args for arg in {"--help", "-h", "--version"}):
    if REAL_PI:
        os.execvp(REAL_PI, [REAL_PI] + args)
    sys.stderr.write(
        "[kimi-delegate] Error: real pi binary not found for help/version passthrough.\n"
    )
    sys.exit(1)

# Pattern: pi --provider kimi-coding ... or --provider=kimi-coding
for i, arg in enumerate(args):
    if arg == "--provider" and i + 1 < len(args) and args[i + 1] == "kimi-coding":
        is_kimi = True
    elif arg == "--provider=kimi-coding":
        is_kimi = True

# Pattern: pi-kimi-subagent ...
if INVOKED_AS_SUBAGENT:
    is_kimi = True
    task_text = " ".join(args)

    # Map common health probes to delegate-native checks.
    if args and args[0] in {"--check", "--health"}:
        kd = resolve_kd()
        os.execvp(kd, [kd, "--check"])

    # Forward pure option invocations to the real subagent binary.
    # This avoids treating flags like `--check` as delegated task text.
    if args and all(arg.startswith("-") for arg in args):
        if REAL_PI_KIMI_SUBAGENT:
            os.execvp(REAL_PI_KIMI_SUBAGENT, [REAL_PI_KIMI_SUBAGENT] + args)
        sys.stderr.write(
            "[kimi-delegate] Error: real pi-kimi-subagent binary not found.\n"
        )
        sys.stderr.write(
            "  Use `kd --check` for health checks or set PI_KIMI_SUBAGENT_REAL_BINARY.\n"
        )
        sys.exit(2)

# Recursion guard: if we're inside the wrapper process tree, forward to real binary.
if is_inside_delegate():
    forward_bin = (
        REAL_PI_KIMI_SUBAGENT
        if INVOKED_AS_SUBAGENT and REAL_PI_KIMI_SUBAGENT
        else REAL_PI
    )
    if forward_bin:
        os.execvp(forward_bin, [forward_bin] + args)
    sys.stderr.write(
        "[kimi-delegate] Error: real pi binary not found (recursion guard).\n"
    )
    sys.exit(1)

# Preserve native pi JSON/session protocol runs (e.g. takopi runner) to avoid
# breaking downstream stream parsing/agent_end semantics.
if is_kimi and not INVOKED_AS_SUBAGENT and is_machine_protocol_call(args):
    if REAL_PI:
        os.execvp(REAL_PI, [REAL_PI] + args)
    sys.stderr.write(
        "[kimi-delegate] Error: real pi binary not found for machine protocol passthrough.\n"
    )
    sys.exit(1)

if is_kimi:
    if not task_text:
        task_text = extract_task_text(args)

    # If still no task, read from stdin (handles: cat <<'EOF' | pi-kimi-subagent).
    if not task_text and not sys.stdin.isatty():
        task_text = sys.stdin.read()

    if task_text:
        sys.stderr.write(
            "[kimi-delegate] Intercepted raw pi call -> routing through kd\n"
        )
        task_text = task_text.strip("\"'").strip()
        kd = resolve_kd()
        # Transport the task out-of-band (env, same-user only) instead of argv so
        # secret-bearing task text never appears in a world-readable /proc cmdline.
        os.environ["KIMI_DELEGATE_DEPTH"] = str(_depth + 1)
        os.environ["KIMI_DELEGATE_TASK"] = task_text
        os.execvp(kd, [kd, "--task", "-"])
    else:
        sys.stderr.write(
            "[kimi-delegate] Intercepted raw pi call but could not extract task.\n"
        )
        sys.stderr.write('  Usage: kd --task "..."\n')
        sys.exit(2)
else:
    if REAL_PI:
        os.execvp(REAL_PI, [REAL_PI] + args)
    else:
        sys.stderr.write("[kimi-delegate] Error: real pi binary not found.\n")
        sys.stderr.write("  Set PI_REAL_BINARY env var or ensure pi is in PATH.\n")
        sys.exit(1)
