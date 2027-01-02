#!/usr/bin/env python3
"""Detect raw Kimi subagent calls that bypass the kimi-delegate skill wrapper."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shlex
import sys
import tokenize
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from redaction import redact_sensitive
from safe_output import open_secure_output

try:
    from repo_scan import iter_workspace_repos, repo_label
except ModuleNotFoundError:  # pragma: no cover
    import sys

    sys.path.append(str(Path(__file__).resolve().parent))
    from repo_scan import iter_workspace_repos, repo_label


# Same patterns as audit_workspace_usage.py
DELEGATE_CMD_RE = re.compile(
    r"(?:^|\s)(?:\./)?(?:skills/kimi-delegate/scripts/delegate\.py|kimi-delegate)(?:\s|$)",
    re.IGNORECASE,
)
# Match pi-kimi-subagent/pi --provider kimi-coding only when actually invoked,
# not when the name appears as a path argument or inside a string literal.
# "invoked" = at the very start of the command (with optional env vars),
# or after a chain operator token (&&, ||, ;, |) followed by whitespace.
# NOTE: no re.MULTILINE — avoids matching the binary name inside heredocs/Python
# strings where it appears on its own line as a string literal.
# Exec-wrapper prefixes only count at the start of a command segment; `$(...)`,
# backticks and a leading subshell run the command wherever they appear.
_BIN = r"(?:[^\s;&|()\"']*/)?"
_BAL = r"[^()]"
for _ in range(30):
    _BAL = r"(?:[^()]|\(%s\))*" % _BAL
_SH_WORD_PIECE = (
    r"(?:\$\(%s\)|`[^`]*`|\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"|[^\s;&|()\\'\"])" % _BAL
)
_ASSIGNMENT = r"[A-Za-z_][A-Za-z0-9_]*=(?:" + _SH_WORD_PIECE + r")*"
_SHELL_ARG = r'"(?:\\.|[^"\\])*"|\'[^\']*\''
_SUDO_PREFIX = (
    r"(?:[^\s;&|()\"']*/)?sudo(?>(?:\s+-u\s+[^\s;&|()]+|\s+--user(?:=[^\s;&|()]+|\s+[^\s;&|()]+)"
    r"|\s+--(?=\s)"
    r"|\s+(?:-[A-Za-z][A-Za-z0-9]*|--[A-Za-z][A-Za-z0-9-]*)"
    r"(?:[=][^\s;&|()]+|\s+(?!-)(?!(?:pi-kimi-subagent\b|pi(?=\s+--provider)))[^\s;&|()]+)?)*)\s+"
)
_TIMEOUT_PREFIX = (
    r"(?:[^\s;&|()\"']*/)?timeout(?>(?:\s+-[^\s;&|()]+(?:\s+(?!pi-kimi-subagent\b)[^\s;&|()]+)?"
    r"|\s+[0-9][0-9.]*[sm]?(?:\s+[0-9][0-9.]*[sm]?)?)*)\s+"
)
_TASKSET_PREFIX = (
    r"(?:[^\s;&|()\"']*/)?taskset\s+(?:-[^\s;&|()]+\s+(?:[^\s;&|()]+\s+)?)*[0-9][0-9.,-]*\s+"
)
_ENV_ARG = r"(?:" + _SHELL_ARG + r"|[^\s;&|()]+)"
_ENV_OPT = (
    r"(?:-[iv]*[uC](?:(?:" + _SH_WORD_PIECE + r")+|\s+(?!(?:[^\s;&|()\"']*/)?(?:pi-kimi-subagent|pi)\b)" + _ENV_ARG + r")"
    r"|-[iv]*S(?:(?:" + _SH_WORD_PIECE + r")+|\s+(?!(?:[^\s;&|()\"']*/)?(?:pi-kimi-subagent|pi)\b)" + _ENV_ARG + r")"
    r"|-[iv]+"
    r"|--(?:unset|chdir|split-string)(?:=(?:" + _SH_WORD_PIECE + r")*|\s+(?!(?:[^\s;&|()\"']*/)?(?:pi-kimi-subagent|pi)\b)" + _ENV_ARG + r")"
    r"|--(?:block-signal|default-signal|ignore-signal)(?:=(?:" + _SH_WORD_PIECE + r")*)?"
    r"|--(?:ignore-environment|null|list-signal-handling|debug))"
)
_ENV_ASSIGN = r"(?:" + _ASSIGNMENT + r"|(?!--)(?:" + _SH_WORD_PIECE + r")*=(?:" + _SH_WORD_PIECE + r")*)"
_COPROC_NON_NAME_COMMANDS = (
    "grep", "egrep", "fgrep", "rg", "cat", "echo", "printf", "sed", "awk",
    "ls", "find", "tee", "head", "tail", "wc", "sort", "uniq", "cut", "tr",
    "file", "stat", "ps", "kill", "curl", "wget", "git", "make", "python",
    "python3", "node", "perl", "ruby", "go", "cargo", "npm", "sh", "bash",
    "zsh", "dash", "ksh", "env", "sudo", "nice", "timeout", "taskset",
    "xargs", "command", "exec", "eval", "true", "false", "sleep", "test",
    "read", "cd", "pwd", "touch", "mkdir", "rm", "cp", "mv", "ln", "chmod",
    "chown", "tar", "gzip", "unzip", "diff", "patch", "which", "whereis",
    "type", "strings", "od", "hexdump", "jq", "yq", "pi", "pi-kimi-subagent",
)
_COPROC_NAME = (
    r"(?!(?:" + "|".join(_COPROC_NON_NAME_COMMANDS) + r")\b)"
    r"[A-Za-z_][A-Za-z0-9_]*"
)
_WRAP_START = (
    r"(?:" + _SUDO_PREFIX +     r"|(?:[^\s;&|()\"']*/)?env"
    r"(?>\s+" + _ENV_OPT + r")*"
    r"(?:\s+--(?=\s))?"
    r"(?:\s+" + _ENV_ASSIGN + r")*\s+"
    r"|(?:[^\s;&|()\"']*/)?(?:nice|nohup|setsid|stdbuf|ionice)"
    r"(?>\s+(?:-[^\s;&|()]+|" + _ASSIGNMENT + r"|[0-9][0-9.]*[sm]?))*\s+"
    r"|(?:[^\s;&|()\"']*/)?xargs(?>\s+(?:[^\s;&|()\"']*/)?(?:sudo|env|nice|nohup|setsid|stdbuf|ionice|xargs|timeout|taskset)\b|\s+-[^\s;&|()]+(?:[=][^\s;&|()]+|\s+(?!-)(?!(?:[^\s;&|()\"']*/)?(?:pi-kimi-subagent\b|pi(?=\s+--provider)))[^\s;&|()]+)?|\s+-(?-i:(?:[^\s;&|()]*[aAdEIJLnPs]))\s+(?!-)(?!(?:[^\s;&|()\"']*/)?(?:pi-kimi-subagent\b|pi(?=\s+--provider)))[^\s;&|()]+|\s+--(?:arg-file|delimiter|replace|max-lines|max-args|max-procs|max-chars|process-slot-var)(?:=(?:[^\s;&|()]+)?|\s+(?!-)(?!(?:[^\s;&|()\"']*/)?(?:pi-kimi-subagent\b|pi(?=\s+--provider)))[^\s;&|()]+)?|\s+" + _ASSIGNMENT + r")*\s+"
    r"|(?:[^\s;&|()\"']*/)?coproc(?:\s+(?:-[^\s;&|()]+|" + _ASSIGNMENT + r"|" + _COPROC_NAME + r"))?\s+"
    r"|" + _TIMEOUT_PREFIX + r"|" + _TASKSET_PREFIX
    + r"|(?:eval|exec(?:\s+-[A-Za-z]+(?:\s+[^\s;&|()]+)?)*|command(?:\s+(?!-v\b|-V\b)-[A-Za-z]+(?:\s+[^\s;&|()]+)?)*)\s+"
    + r"|(?:time|!|then|do|else|elif|if|while|until|\{)\s+"
    + r"|" + _ASSIGNMENT + r"\s+)*"
)
_KIMI_NAME = _BIN + r"pi-kimi-subagent\b"
_PI_KIMI = _BIN + r"pi\s+--provider(?:=|\s+)[\x22\x27]?kimi-coding\b"
_SUBSHELL_START = r"(?:\$\(|\`|(?:\A|(?<=\s))\()(?:\s*(?:" + _WRAP_START + r"))?"
KIMI_SEG_RE = re.compile(
    r"\A(?:" + _WRAP_START + r")" + _KIMI_NAME
    + r"|\A(?:" + _WRAP_START + r")" + _PI_KIMI
    + r"|" + _SUBSHELL_START + _KIMI_NAME
    + r"|" + _SUBSHELL_START + _PI_KIMI,
    re.IGNORECASE,
)
KIMI_SUBAGENT_RE = re.compile(
    r"(?:^(?:" + _ASSIGNMENT + r"\s+)*|(?:&&|\|\||;|\|)\s+|\bsudo\s+)" + _BIN + r"pi-kimi-subagent\b"
    r"|(?:^(?:" + _ASSIGNMENT + r"\s+)*|(?:&&|\|\||;|\|)\s+|\bsudo\s+)" + _BIN + r"pi\s+--provider(?:=|\s+)[\x22\x27]?kimi-coding\b",
    re.IGNORECASE,
)
_WRAP_ONLY_RE = re.compile(r"\A(?:" + _WRAP_START + r")", re.IGNORECASE)
_REDIRECT_RE = re.compile(
    r"(?:\d+|\{[A-Za-z_][A-Za-z0-9_]*\})?"
    r"(?:&>>|&>|<<<|<<-|<<|<>|>>|>\||>&|<&|>|<)"
)


def _raw_shell_word_end(text: str, start: int) -> int:
    i = start
    n = len(text)
    q = None
    consumed = False
    while i < n:
        ch = text[i]
        if q is None:
            if ch.isspace() or ch in ";&|()<>":
                break
            consumed = True
            if ch == "\\":
                i += 2 if i + 1 < n else 1
                continue
            if ch in ("'", '"'):
                q = ch
                i += 1
                continue
            i += 1
            continue
        if q == "'":
            if ch == "'":
                q = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == '"':
            q = None
        i += 1
    return i if consumed else -1


def _redirection_end(text: str, start: int) -> int:
    match = _REDIRECT_RE.match(text, start)
    if not match:
        return 0
    i = match.end()
    while i < len(text) and text[i] in " \t":
        i += 1
    end = _raw_shell_word_end(text, i)
    return end if end > i else 0


def _shell_words(text: str) -> list[str]:
    """Canonicalize shell words, removing shell quoting syntax."""
    words: list[str] = []
    i = 0
    n = len(text)
    while True:
        while i < n and text[i].isspace():
            i += 1
        if i >= n or text[i] in ";&|()":
            break
        redir_end = _redirection_end(text, i)
        if redir_end:
            i = redir_end
            continue
        chars: list[str] = []
        q = None
        started = False
        while i < n:
            ch = text[i]
            if q is None:
                if ch.isspace() or ch in ";&|()<>":
                    break
                started = True
                if ch == "\\":
                    i += 1
                    if i < n:
                        if text[i] != "\n":
                            chars.append(text[i])
                        i += 1
                    continue
                if ch in ("'", '"'):
                    q = ch
                    i += 1
                    continue
                chars.append(ch)
                i += 1
                continue
            if q == "'":
                if ch == "'":
                    q = None
                else:
                    chars.append(ch)
                i += 1
                continue
            if ch == "\\" and i + 1 < n and text[i + 1] in '\\"$`\n':
                if text[i + 1] != "\n":
                    chars.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                q = None
                i += 1
                continue
            chars.append(ch)
            i += 1
        if not started and not chars:
            break
        words.append("".join(chars))
    return words


def _canonical_command_words(seg: str) -> list[str]:
    s = seg.lstrip()
    while s.startswith("("):
        s = s[1:].lstrip()
    while True:
        changed = False
        while True:
            end = _redirection_end(s, 0)
            if not end:
                break
            s = s[end:].lstrip()
            changed = True
        match = _WRAP_ONLY_RE.match(s)
        if match and match.end():
            s = s[match.end() :].lstrip()
            continue
        if not changed:
            break
    return _shell_words(s)


def _exe_is(word: str, name: str) -> bool:
    lower = word.lower()
    return lower == name or lower.endswith("/" + name)


def _canonical_kimi_invocation(seg: str) -> bool:
    """True for a direct Kimi invocation after shell quote removal."""
    words = _canonical_command_words(seg)
    if not words:
        return False
    if _exe_is(words[0], "pi-kimi-subagent"):
        return True
    if not _exe_is(words[0], "pi"):
        return False
    args = [word.lower() for word in words[1:]]
    for idx, arg in enumerate(args):
        if arg == "--":
            break
        if (
            arg == "--provider"
            and idx + 1 < len(args)
            and args[idx + 1] == "kimi-coding"
        ):
            return True
        if arg == "--provider=kimi-coding":
            return True
    return False


def _exec_containers(text: str) -> list[str]:
    """Inner command texts of $() / backticks that execute outside single quotes."""
    inners: list[str] = []
    i = 0
    n = len(text)
    q = None
    while i < n:
        ch = text[i]
        if q == "'":
            if ch == q:
                q = None
            i += 1
            continue
        if q == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == q:
                q = None
                i += 1
                continue
            # command substitution still runs inside double quotes
        if q is None and ch == "'":
            q = ch
            i += 1
            continue
        if q is None and ch == '"':
            q = ch
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        procsub = (
            q is None
            and (i == 0 or text[i - 1] not in "<>")
            and text.startswith(("<(", ">("), i)
        )
        if text.startswith("$(", i) or procsub:
            depth = 1
            j = i + 2
            inner_q = None
            start = j
            while j < n and depth:
                c = text[j]
                if inner_q:
                    if inner_q == '"' and c == "\\":
                        j += 2
                        continue
                    if c == inner_q:
                        inner_q = None
                    j += 1
                    continue
                if c in ("'", '"'):
                    inner_q = c
                    j += 1
                    continue
                if c == "\\":
                    j += 2
                    continue
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            inners.append(text[start:j])
            i = j + 1
            continue
        if ch == "`":
            j = i + 1
            inner_q = None
            start = j
            while j < n:
                c = text[j]
                if inner_q:
                    if inner_q == '"' and c == "\\":
                        j += 2
                        continue
                    if c == inner_q:
                        inner_q = None
                    j += 1
                    continue
                if c in ("'", '"'):
                    inner_q = c
                    j += 1
                    continue
                if c == "\\":
                    j += 2
                    continue
                if c == "`":
                    break
                j += 1
            inners.append(text[start:j])
            i = j + 1
            continue
        i += 1
    return inners
MACHINE_PROTOCOL_RE = re.compile(
    r"(?:^|\s)--mode(?:=|\s+)json(?:\s|$)|(?:^|\s)--session(?:=|\s+)\S+",
    re.IGNORECASE,
)


def _quoted_spans(text: str) -> list[tuple[int, int]]:
    """Spans (start, end) of single/double-quoted regions, quotes included."""
    spans: list[tuple[int, int]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            j = i + 1
            while j < n:
                if quote == '"' and text[j] == "\\":
                    j += 2
                    continue
                if text[j] == quote:
                    spans.append((i, j + 1))
                    i = j + 1
                    break
                j += 1
            else:
                spans.append((i, n))
                break
            continue
        i += 1
    return spans


def _normalize_chain_operators(command: str) -> str:
    """Turn newlines and single '&' outside quotes into '; ' chain separators."""
    spans = _quoted_spans(command)

    def repl(part: str) -> str:
        out: list[str] = []
        i = 0
        while i < len(part):
            ch = part[i]
            if ch == "\\" and i + 1 < len(part):
                if part[i + 1] != "\n":
                    out.append(ch)
                    out.append(part[i + 1])
                i += 2
                continue
            if ch == "\n":
                out.append(" ; ")
            elif (
                ch == "&"
                and (i == 0 or part[i - 1] not in "<>&")
                and (i + 1 == len(part) or part[i + 1] not in "<>&")
            ):
                out.append(" ; ")
            else:
                out.append(ch)
            i += 1
        return "".join(out)

    pieces: list[str] = []
    pos = 0
    for start, end in spans:
        pieces.append(repl(command[pos:start]))
        pieces.append(command[start:end])
        pos = end
    pieces.append(repl(command[pos:]))
    return "".join(pieces)


def is_machine_protocol_call(command: str) -> bool:
    """Structured pi runner calls are not wrapper bypasses.

    Flags inside quoted strings (task text, echo literals) do not count:
    only actual argv flags do.
    """
    spans = _quoted_spans(command)
    for m in MACHINE_PROTOCOL_RE.finditer(command):
        if not any(a <= m.start() < b for a, b in spans):
            return True
    return False


def is_delegate_command(command: str) -> bool:
    """True when the wrapper is invoked outside quoted literals/task text."""
    spans = _quoted_spans(command)
    for match in DELEGATE_CMD_RE.finditer(command):
        if not any(a <= match.start() < b for a, b in spans):
            return True
    return False


def _python_c_exec_bypass(command: str) -> bool:
    """True when a `python -c` body hands a real Kimi command to an exec helper."""
    lifted = unwrap_python_exec(command)
    if lifted == command:
        return False
    text = _normalize_chain_operators(unwrap_shell_c(lifted))
    for seg in _split_chain_outside_quotes(text):
        seg = seg.lstrip()
        flat = unwrap_shell_c(seg)
        if kimi_invocation(seg) and not (
            _is_help_probe(seg) or _is_help_probe(flat)
        ):
            return True
    return False


def is_false_positive_command(command: str) -> bool:
    """Ignore literal/search/probe commands that are not real delegation bypasses."""
    if _python_c_exec_bypass(command):
        return False
    for inner in _exec_containers(command):
        inner_cmd = inner.lstrip()
        if kimi_invocation(inner_cmd) and not (
            _is_help_probe(inner_cmd) or _is_help_probe(unwrap_shell_c(inner_cmd))
        ):
            return False
    stripped = command.lstrip()
    search_prefixes = (
        "rg ",
        "rg -",
        "grep ",
        "grep -",
        "ag ",
        "awk ",
        "sed ",
        "git commit",
        "git add",
        "git log",
        "git show",
        "git diff",
        "python3 -c",
        "python -c",
        "command -v pi",
        "command -v pi-kimi-subagent",
    )
    if stripped.startswith(search_prefixes):
        chained = []
        # Newlines and a single "&" also start new commands; do not let the
        # search prefix mask a later real invocation.
        text = _normalize_chain_operators(stripped)
        for seg in _split_chain_outside_quotes(text)[1:]:
            seg = seg.lstrip()
            if _is_help_probe(seg) or _is_help_probe(unwrap_shell_c(seg)):
                continue
            if kimi_invocation(seg):
                chained.append(seg)
        if not chained:
            return True
    env_unwrapped = stripped
    for _ in range(3):
        nxt = unwrap_env_script(unwrap_shell_c(env_unwrapped))
        if nxt == env_unwrapped:
            break
        env_unwrapped = nxt
    help_probe = (
        _is_help_probe(env_unwrapped)
        if env_unwrapped != stripped
        else _is_help_probe(stripped)
    )
    if help_probe:
        # newlines, a single "&" and `sh -c` bodies also start new commands
        text = _normalize_chain_operators(env_unwrapped)
        for seg in _split_chain_outside_quotes(text)[1:]:
            seg = seg.lstrip()
            if _is_help_probe(seg):
                continue
            if kimi_invocation(seg):
                return False
        return True
    text = _normalize_chain_operators(env_unwrapped)
    probe_only = True
    saw_kimi = False
    for seg in _split_chain_outside_quotes(text):
        seg = seg.lstrip()
        flat = unwrap_shell_c(seg)
        if not kimi_invocation(seg):
            continue
        saw_kimi = True
        if not (_is_help_probe(seg) or _is_help_probe(flat)):
            probe_only = False
    if saw_kimi and probe_only:
        return True
    return False


def _is_help_probe(seg: str) -> bool:
    """True for help/probe invocations (env/sudo prefixes and = provider form)."""
    words = _canonical_command_words(seg)
    if words:
        args = [word.lower() for word in words[1:]]
        if _exe_is(words[0], "pi-kimi-subagent") and args[:1] == ["--help"]:
            return True
        if _exe_is(words[0], "pi"):
            provider = False
            help_seen = False
            for idx, arg in enumerate(args):
                if arg == "--":
                    break
                if (
                    arg == "--provider"
                    and idx + 1 < len(args)
                    and args[idx + 1] == "kimi-coding"
                ):
                    provider = True
                if arg == "--provider=kimi-coding":
                    provider = True
                if arg == "--help":
                    help_seen = True
            if provider and help_seen:
                return True
    s = seg
    not_bin = r"(?!(?:[^\s;&|()\"']*/)?[\"']?(?:pi-kimi-subagent\b|pi\b))"
    while True:
        m = re.match(
            r"(?:" + _BIN + r"sudo(?:\s+-\S+(?:\s+" + not_bin + r"\S+)?)*\s+"
            r"|(?:eval|exec(?:\s+-[A-Za-z]+)*|command(?:\s+-[A-Za-z]+)*)\s+"
            r"|(?:time|!|then|do|else|elif|if|while|until|\{)\s+"
            r"|" + _BIN + r"(?:env|nice|nohup|setsid|stdbuf|ionice|xargs|coproc)(?:\s+" + not_bin + r"\S+){0,3}\s+"
            r"|" + _BIN + r"timeout(?:\s+(?:-\S+(?:\s+" + not_bin + r"\S+)?|[0-9][0-9.]*[sm]?))*\s+"
            r"|" + _BIN + r"taskset(?:\s+(?:-\S+(?:\s+" + not_bin + r"\S+)?|" + not_bin + r"[^\s;&|()]+))*\s+"
            r"|" + _ASSIGNMENT + r"\s+)+",
            s,
        )
        if not m:
            break
        s = s[m.end() :]
    s = re.sub(r"--provider=", "--provider ", s, count=1)
    s = re.sub(r"--provider\s+([\"'])kimi-coding\1", "--provider kimi-coding", s, count=1)
    return bool(
        re.match(
            r"[\"']?" + _BIN + r"pi-kimi-subagent --help(?![A-Za-z0-9-])|"
            + r"[\"']?" + _BIN + r"pi --provider kimi-coding --help(?![A-Za-z0-9-])",
            s,
        )
    )


def _split_chain_outside_quotes(s: str) -> list[str]:
    segments: list[str] = []
    rest = s
    while True:
        idx = _chain_outside_quotes(rest)
        if idx < 0:
            segments.append(rest)
            return segments
        segments.append(rest[:idx])
        op_len = 2 if rest.startswith(("&&", "||"), idx) else 1
        rest = rest[idx + op_len :]


def _chain_outside_quotes(s: str) -> int:
    i = 0
    n = len(s)
    q = None
    while i < n:
        ch = s[i]
        if q:
            if q == '"' and ch == "\\":
                i += 2
                continue
            if ch == q:
                q = None
            i += 1
            continue
        if ch in ("'", '"'):
            q = ch
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if s.startswith("&&", i) or s.startswith("||", i):
            return i
        if ch in (";", "|"):
            return i
        i += 1
    return -1


_SHELL_C_RE = re.compile(
    r"(?P<prefix>^|&&\s*|\|\|\s*|;\s*|\|\s*|\n\s*)"
    r"(?:(?:sudo|env|exec|eval|timeout|nice|nohup|setsid|stdbuf|ionice|taskset|xargs)\s+(?:-[^\s;&|()]+(?:\s+[^\s;&|()]+)?|[0-9][0-9.]*[sm]?(?:\s+[0-9][0-9.]*[sm]?)?)*\s*|coproc(?>\s+(?:-[^\s;&|()]+|[^\s;&|()\"']+)){0,4}\s+|command(?:\s+(?!-v\b|-V\b)-[A-Za-z]+)*(?!\s+-[vV]\b)\s+)*"
    r"(?:" + _ASSIGNMENT + r"\s+)*"
    r"(?:(?:[^\s;&|()]*/)?(?:bash|sh|zsh|dash|ksh)\s+"
    r"(?:-[A-Za-z]+\s+)*(?:-[A-Za-z]*c[A-Za-z]*|--command)\s+"
    r"|eval\s+)"
)


def unwrap_shell_c(command: str) -> str:
    text = command
    for _ in range(5):
        spans = _quoted_spans(text)
        pieces: list[str] = []
        pos = 0
        changed = False
        for m in _SHELL_C_RE.finditer(text):
            if any(a <= m.start() < b for a, b in spans):
                continue
            rest = text[m.end() :]
            if not rest:
                continue
            if rest[0] not in "\"'":
                idx = _chain_outside_quotes(rest)
                inner = rest if idx < 0 else rest[:idx]
                pieces.append(text[pos : m.start()])
                pieces.append(m.group("prefix"))
                pieces.append(inner)
                pos = m.end() + (idx if idx >= 0 else len(rest))
                changed = True
                continue
            quote = rest[0]
            j = 1
            closed = False
            while j < len(rest):
                if quote == '"' and rest[j] == "\\":
                    j += 2
                    continue
                if rest[j] == quote:
                    closed = True
                    break
                j += 1
            if not closed:
                continue
            inner = rest[1:j]
            if quote == '"':
                inner = re.sub(r'\\(["\\])', r"\1", inner)
            pieces.append(text[pos : m.start()])
            pieces.append(m.group("prefix"))
            pieces.append(inner)
            pos = m.end() + j + 1
            changed = True
        if not changed:
            return text
        pieces.append(text[pos:])
        text = "".join(pieces)
    return text


def _python_string_spans(body: str) -> list[tuple[int, int]]:
    """Absolute character spans of Python string literals in a `-c` body."""
    lines = body.splitlines(keepends=True)
    offsets: list[int] = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(body).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []
    spans: list[tuple[int, int]] = []
    for tok in tokens:
        if tok.type != tokenize.STRING:
            continue
        start = offsets[tok.start[0] - 1] + tok.start[1]
        end = offsets[tok.end[0] - 1] + tok.end[1]
        spans.append((start, end))
    return spans


_CMD_WRAP_PREFIX = (
    r"(?:(?:sudo|env|exec|eval|timeout|nice|nohup|setsid|stdbuf|ionice|taskset|xargs|coproc)\s+"
    r"(?:-[^\s;&|()]+(?:\s+[^\s;&|()]+)?|[0-9][0-9.]*[sm]?(?:\s+[0-9][0-9.]*[sm]?)?)*\s*"
    r"|command(?:\s+(?!-v\b|-V\b)-[A-Za-z]+)*(?!\s+-[vV]\b)\s+"
    r"|(?:time|!)\s+)*"
    r"(?:" + _ASSIGNMENT + r"\s+)*"
)
def unwrap_python_exec(text: str) -> str:
    """Pull command strings handed to exec helpers inside `python -c` bodies.

    `python3 -c "os.system('pi-kimi-subagent fix')"` runs the raw subagent even
    though the name sits inside Python string literals, so lift those literals
    out as shell command text before invocation checks run.
    """
    pieces: list[str] = []
    pos = 0
    changed = False
    pattern = re.compile(
        r"(?P<prefix>^|&&\s*|\|\|\s*|;\s*|\|\s*|\n\s*)"
        + _CMD_WRAP_PREFIX
        + r"(?:[^\s;&|()]*/)?python3?(?:\.\d+)?\s+(?:-[WX]\s+[^\s;&|()]+\s+|-[A-Za-z]+\s+)*-[bBdEiIOPqsStuvxR]*c\s+(" + _SHELL_ARG + r"|[^\s;&|()]+)"
    )
    for m in pattern.finditer(text):
        if m.start() < pos:
            continue
        arg = m.group(2)
        if arg[:1] in ("'", '"'):
            body = arg[1:-1]
            if arg[0] == '"':
                body = re.sub(r'\\(["\\])', r"\1", body)
        else:
            body = arg
        string_spans = _python_string_spans(body)
        # Bare helpers (`from os import system; system(...)`) only count when
        # the name is actually imported in this body, not inside a literal.
        bare: list[str] = []
        for im in re.finditer(
            r"\bfrom\s+(os|subprocess)\s+import\s+(\([^)]*\)|[^\n;]+)", body
        ):
            if any(a <= im.start() < b for a, b in string_spans):
                continue
            module_names = {
                "os": {"system", "popen"},
                "subprocess": {
                    "run",
                    "call",
                    "check_output",
                    "check_call",
                    "Popen",
                    "getoutput",
                    "getstatusoutput",
                },
            }[im.group(1)]
            for part in im.group(2).strip().strip("()").split(","):
                part = part.split("#", 1)[0].strip()
                if not part:
                    continue
                if part == "*":
                    orig, alias = "*", ""
                else:
                    pm = re.match(
                        r"([A-Za-z_][A-Za-z0-9_]*)(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?\s*$",
                        part,
                    )
                    if not pm:
                        continue
                    orig = pm.group(1)
                    alias = pm.group(2) or orig
                if orig == "*":
                    if im.group(1) == "os":
                        bare += [
                            "system",
                            "popen",
                            "execl",
                            "execle",
                            "execlp",
                            "execlpe",
                            "execv",
                            "execve",
                            "execvp",
                            "execvpe",
                        ]
                    else:
                        bare += sorted(module_names)
                elif orig in module_names or (
                    im.group(1) == "os" and orig.startswith("exec")
                ):
                    bare.append(alias)
        bare_re = "|".join(re.escape(n) for n in dict.fromkeys(bare))
        helper_re = (
            r"(?:os\.system|os\.popen|popen|subprocess\.(?:run|call|check_output|check_call|Popen|getoutput|getstatusoutput)"
            r"|os\.exec\w*|eval|exec|commands\.getoutput|\.system"
            + (r"|(?<![\w.])(?:" + bare_re + r")" if bare_re else "")
            + r")\s*\(\s*([\[(])?\s*(?:[rRbBuUfF]{1,2})?(['\"])(.*?)\2"
        )
        lits: list[str] = []
        for lm in re.finditer(helper_re, body, re.DOTALL):
            if any(a <= lm.start() < b for a, b in string_spans):
                continue
            lit = lm.group(3)
            quotes = [lm.group(2)]
            tail = body[lm.end() :]
            if lm.group(1):
                close = ")" if lm.group(1) == "(" else "]"
                strings = re.findall(r"(['\"])(.*?)\1", tail.split(close, 1)[0], re.DOTALL)
                lit = " ".join([lit] + [s for _, s in strings])
                quotes += [q for q, _ in strings]
            else:
                rest = tail
                while True:
                    cm = re.match(r"\s*(?:\+\s*)?(['\"])(.*?)\1", rest, re.DOTALL)
                    if not cm:
                        break
                    lit += cm.group(2)
                    quotes.append(cm.group(1))
                    rest = rest[cm.end() :]
            if re.search(r"pi-kimi-subagent|pi\s+--provider|--provider\s+kimi-coding", lit):
                if '"' in quotes:
                    lit = re.sub(r'\\(["\\])', r"\1", lit)
                lits.append(lit)
        if not lits:
            continue
        pieces.append(text[pos : m.start()])
        pieces.append(m.group("prefix"))
        pieces.append(" ; ".join(lits))
        pos = m.end()
        changed = True
    if not changed:
        return text
    pieces.append(text[pos:])
    return "".join(pieces)


def unwrap_herestring(text: str) -> str:
    """Feed herestring scripts of shell interpreters back as command text."""
    m = re.search(
        r"(?:bash|sh|zsh|dash|ksh)\s+<<<\s*(" + _SHELL_ARG + r")",
        text,
    )
    if not m:
        return text
    arg = m.group(1)
    inner = arg[1:-1]
    if arg[0] == '"':
        inner = re.sub(r'\\(["\\])', r"\1", inner)
    return text[: m.start()] + inner + text[m.end() :]


def _split_env_script_words(script: str) -> list[str]:
    """Split an env -S script into words the way env(1) does (no shell operators)."""
    escapes = {
        "t": "\t",
        "n": "\n",
        "v": "\v",
        "f": "\f",
        "r": "\r",
        "\\": "\\",
        "#": "#",
        "$": "$",
        '"': '"',
        "'": "'",
    }
    words: list[str] = []
    i = 0
    n = len(script)
    stopped = False
    while i < n and not stopped:
        while i < n and script[i].isspace():
            i += 1
        if i >= n:
            break
        chars: list[str] = []
        quote = None
        started = False
        while i < n:
            ch = script[i]
            if quote:
                if quote == '"' and ch == "\\":
                    i += 1
                    if i < n:
                        esc = script[i]
                        if esc != "\n":
                            chars.append(
                                " " if esc == "_" else escapes.get(esc, esc)
                            )
                        i += 1
                    started = True
                    continue
                if ch == quote:
                    quote = None
                    i += 1
                    continue
                chars.append(ch)
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                started = True
                i += 1
                continue
            if ch == "\\":
                i += 1
                if i < n:
                    esc = script[i]
                    if esc == "_":
                        i += 1
                        break
                    if esc == "c":
                        i += 1
                        stopped = True
                        break
                    started = True
                    if esc != "\n":
                        chars.append(escapes.get(esc, esc))
                    i += 1
                continue
            if ch.isspace():
                break
            chars.append(ch)
            started = True
            i += 1
        if started:
            words.append("".join(chars))
    return words


def _strip_split_string_assignments(script: str) -> str:
    """Render an env -S script as command text after leading assignments."""
    words = _split_env_script_words(script)
    stripped = False
    while words and not words[0].startswith("-") and "=" in words[0]:
        words.pop(0)
        stripped = True
    if stripped and words and words[0].startswith("-"):
        # Options stop at the assignment, so this is a command name, not an option.
        words[0] = "'" + words[0].replace("'", "'\\''") + "'"
    return shlex.join(words)

def _next_env_token(text: str, pos: int) -> tuple[int, int, str] | None:
    n = len(text)
    while pos < n and text[pos].isspace():
        pos += 1
    if pos >= n or text[pos] in ";&|()":
        return None
    start = pos
    quote = None
    while pos < n:
        ch = text[pos]
        if quote:
            if quote == '"' and ch == "\\":
                pos += 2
                continue
            if ch == quote:
                quote = None
            pos += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            pos += 1
            continue
        if ch == "\\":
            pos += 2
            continue
        if ch.isspace() or ch in ";&|()":
            break
        pos += 1
    return start, pos, text[start:pos]


def _env_token_word(raw: str) -> str:
    words = _shell_words(raw)
    return words[0] if words else ""
_SHELL_INTERPRETERS = {"bash", "sh", "zsh", "dash", "ksh"}


def _prev_chain_index(text: str, pos: int) -> int:
    spans = _quoted_spans(text[:pos])
    for i in range(pos - 1, -1, -1):
        if text[i] in ";&|\n" and not any(a <= i < b for a, b in spans):
            return i
    return -1


def _is_shell_command(words: list[str]) -> bool:
    if not words:
        return False
    name = words[0].lower().rsplit("/", 1)[-1]
    if name == "busybox" and len(words) > 1:
        name = words[1].lower().rsplit("/", 1)[-1]
    return name in _SHELL_INTERPRETERS


def _shell_reads_stdin(words: list[str]) -> bool:
    """True when the shell invocation executes stdin rather than a script/-c."""
    if not _is_shell_command(words):
        return False
    start = 2 if words[0].lower().rsplit("/", 1)[-1] == "busybox" else 1
    args = words[start:]
    stdin_flag = False
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            if not stdin_flag and i + 1 < len(args):
                return False
            return True
        if word == "-":
            return True
        if word.startswith("--"):
            if word == "--command":
                return False
            if word in ("--rcfile", "--init-file"):
                i += 2
                continue
            i += 1
            continue
        if word.startswith("-") and len(word) > 1:
            chars = word[1:]
            for j, ch in enumerate(chars):
                if ch == "c":
                    return False
                if ch == "s":
                    stdin_flag = True
                if ch in "oO" and j + 1 == len(chars):
                    i += 1
                    break
            i += 1
            continue
        if stdin_flag:
            i += 1
            continue
        return False
    return True


def _printf_escape(text: str) -> str:
    out: list[str] = []
    i = 0
    simple = {
        "n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b",
        "f": "\f", "v": "\v", "\\": "\\", '"': '"', "'": "'", "?": "?",
    }
    while i < len(text):
        ch = text[i]
        if ch != "\\" or i + 1 >= len(text):
            out.append(ch)
            i += 1
            continue
        nxt = text[i + 1]
        if nxt in simple:
            out.append(simple[nxt])
            i += 2
            continue
        if nxt == "x":
            j = i + 2
            digits = ""
            while j < len(text) and len(digits) < 2 and text[j] in "0123456789abcdefABCDEF":
                digits += text[j]
                j += 1
            if digits:
                out.append(chr(int(digits, 16)))
                i = j
                continue
        if nxt in "01234567":
            j = i + 1
            digits = ""
            while j < len(text) and len(digits) < 3 and text[j] in "01234567":
                digits += text[j]
                j += 1
            out.append(chr(int(digits, 8)))
            i = j
            continue
        out.append(nxt)
        i += 2
    return "".join(out)


def _printf_stdin_text(args: list[str]) -> str | None:
    fmt = args[0]
    rest = args[1:]
    out_parts: list[str] = []
    arg_index = 0
    for _ in range(64):
        i = 0
        had_conv = False
        while i < len(fmt):
            ch = fmt[i]
            if ch == "\\":
                decoded = _printf_escape(fmt[i : i + 2])
                consumed = 2
                if i + 1 < len(fmt) and fmt[i + 1] in "x01234567":
                    j = i + 2
                    limit = j + (2 if fmt[i + 1] == "x" else 2)
                    while j < len(fmt) and j < limit and (
                        fmt[j] in "0123456789abcdefABCDEF"
                        if fmt[i + 1] == "x"
                        else fmt[j] in "01234567"
                    ):
                        j += 1
                    decoded = _printf_escape(fmt[i:j])
                    consumed = j - i
                out_parts.append(decoded)
                i += consumed
                continue
            if ch != "%":
                out_parts.append(ch)
                i += 1
                continue
            if i + 1 < len(fmt) and fmt[i + 1] == "%":
                out_parts.append("%")
                i += 2
                continue
            j = i + 1
            while j < len(fmt) and fmt[j] in "-+ #0":
                j += 1
            while j < len(fmt) and fmt[j].isdigit():
                j += 1
            if j < len(fmt) and fmt[j] == ".":
                j += 1
                while j < len(fmt) and fmt[j].isdigit():
                    j += 1
            if j >= len(fmt):
                out_parts.append(fmt[i:])
                break
            conv = fmt[j]
            had_conv = True
            arg = rest[arg_index] if arg_index < len(rest) else ""
            arg_index += 1
            if conv in "diouxX":
                out_parts.append(arg if arg else "0")
            elif conv == "b":
                out_parts.append(_printf_escape(arg))
            elif conv == "c":
                out_parts.append(arg[:1])
            else:
                out_parts.append(arg)
            i = j + 1
        if arg_index >= len(rest) or not had_conv:
            break
    result = "".join(out_parts)
    return result if result else None


def _producer_stdin_text(seg: str) -> str | None:
    words = _shell_words(seg.lstrip())
    if not words:
        return None
    cmd = words[0].lower().rsplit("/", 1)[-1]
    if cmd not in ("echo", "printf"):
        return None
    args = words[1:]
    if cmd == "echo":
        while args and args[0] in ("-n", "-e", "-E"):
            args = args[1:]
        return " ".join(args) if args else None
    if not args:
        return None
    return _printf_stdin_text(args)


def _stdin_redirected_away(seg: str) -> bool:
    i = 0
    while i < len(seg):
        match = _REDIRECT_RE.match(seg, i)
        if not match:
            i += 1
            continue
        op = match.group(0)
        j = match.end()
        fd = re.match(r"^(?:\d+|\{[A-Za-z_][A-Za-z0-9_]*\})?", op)
        fdnum = fd.group(0) if fd else ""
        op2 = re.sub(r"^(?:\d+|\{[A-Za-z_][A-Za-z0-9_]*\})?", "", op)
        if op2 in ("<", "<&", "<>", "<<", "<<-") and fdnum in ("", "0"):
            k = j
            while k < len(seg) and seg[k] in " \t":
                k += 1
            if seg.startswith("<(", k) or (op2 == "<" and seg.startswith("(", k)):
                i = j
                continue
            if op2 == "<&":
                t = re.match(r"[^\s;&|()]+", seg[k:])
                tn = t.group(0) if t else ""
                if tn in ("0", ""):
                    i = j
                    continue
            return True
        i = j if j > i else i + 1
    return False


def unwrap_pipe_shell(text: str) -> str:
    """Lift commands piped into a shell interpreter from echo/printf producers."""
    for _ in range(5):
        spans = _quoted_spans(text)
        replaced = False
        for pos, ch in enumerate(text):
            if ch != "|" or any(a <= pos < b for a, b in spans):
                continue
            if (pos + 1 < len(text) and text[pos + 1] == "|") or (
                pos > 0 and text[pos - 1] == "|"
            ):
                continue
            right_start = pos + 1
            tail = text[right_start:]
            idx = _chain_outside_quotes(tail)
            right_end = right_start + (idx if idx >= 0 else len(tail))
            right_words = _canonical_command_words(text[right_start:right_end])
            if _stdin_redirected_away(text[right_start:right_end]):
                continue
            if not _shell_reads_stdin(right_words):
                continue
            left_start = _prev_chain_index(text, pos) + 1
            inner = _producer_stdin_text(text[left_start:pos])
            if inner is None:
                continue
            text = text[:left_start] + " " + inner + " " + text[right_end:]
            replaced = True
            break
        if not replaced:
            return text
    return text


def unwrap_env_script(text: str) -> str:
    """Feed an `env -S/--split-string` script back as command text."""
    env_re = re.compile(
        r"(?<![^\s;&|()\"'])(?:[^\s;&|()\"']*/)?env(?![A-Za-z0-9_.-])"
    )
    spans = _quoted_spans(text)
    pieces: list[str] = []
    done = 0
    for env_match in env_re.finditer(text):
        if env_match.start() < done or any(a <= env_match.start() < b for a, b in spans):
            continue
        pos = env_match.end()
        found: tuple[str, int, int, str] | None = None
        while True:
            tok = _next_env_token(text, pos)
            if tok is None:
                break
            start, end, raw = tok
            word = _env_token_word(raw)
            if not word or not word.startswith("-") or word == "-":
                if word == "-":
                    pos = end
                    continue
                break
            if word.startswith("--"):
                name, sep, value = word.partition("=")
                if name == "--split-string":
                    if sep:
                        script = value
                    else:
                        nxt = _next_env_token(text, end)
                        if nxt is None:
                            break
                        script = _env_token_word(nxt[2])
                        end = nxt[1]
                    found = (script, start, end, "")
                    break
                if name in ("--unset", "--chdir"):
                    if not sep:
                        nxt = _next_env_token(text, end)
                        if nxt is None:
                            break
                        end = nxt[1]
                    pos = end
                    continue
                if name in (
                    "--ignore-environment",
                    "--list-signal-handling",
                    "--debug",
                    "--block-signal",
                    "--default-signal",
                    "--ignore-signal",
                ):
                    pos = end
                    continue
                break
            j = 1
            flags = ""
            matched_s = False
            while j < len(word):
                ch = word[j]
                if ch in "iv":
                    flags += ch
                    j += 1
                    continue
                if ch in "uC":
                    if j + 1 < len(word):
                        j = len(word)
                        break
                    nxt = _next_env_token(text, end)
                    if nxt is None:
                        j = len(word)
                        break
                    end = nxt[1]
                    j = len(word)
                    break
                if ch == "S":
                    if j + 1 < len(word):
                        script = word[j + 1 :]
                    else:
                        nxt = _next_env_token(text, end)
                        if nxt is None:
                            j = len(word)
                            break
                        script = _env_token_word(nxt[2])
                        end = nxt[1]
                    found = (script, start, end, flags)
                    matched_s = True
                    break
                j = len(word)
                break
            if matched_s:
                break
            pos = end
        if found is None:
            continue
        script, start, end, flags = found
        inner = _strip_split_string_assignments(script)
        pre = text[env_match.start() : start].rstrip()
        if flags:
            pre = pre + " -" + flags if pre else "-" + flags
        pieces.append(text[done : env_match.start()])
        pieces.append(pre + (" " + inner if inner else ""))
        done = end
    if not pieces:
        return text
    pieces.append(text[done:])
    return "".join(pieces)

def unwrap_procsub(text: str) -> str:
    """Lift literals generated inside `<(...)` fed to a shell interpreter."""
    m = re.search(
        r"(?:bash|sh|zsh|dash|ksh|source|\.)\s+<\((.+)\)",
        text,
    )
    if not m:
        return text
    inner = m.group(1)
    lits = re.findall(r"['\"]([^'\"]*)['\"]", inner)
    if not lits:
        stripped = re.sub(r"^(?:echo|cat|printf)\s+", "", inner)
        if stripped and stripped != inner:
            lits = [stripped]
    if not lits:
        return text
    return text[: m.start()] + " ; ".join(lits) + text[m.end() :]


def _js_inert_spans(body: str) -> list[tuple[int, int]]:
    """Spans of JavaScript string literals and comments in a `node -e` body."""
    pattern = re.compile(
        r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`'
        r"|//[^\n]*|/\*.*?\*/"
        # regex literals, so that the slashes in `/https?:\/\//` open no comment
        r"|(?:^|[=(,:\[!&|?{};]|\b(?:return|typeof|case))[ \t]*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/",
        re.DOTALL,
    )
    # A template literal with `${...}` runs code, so it is never counted as inert.
    return [
        m.span()
        for m in pattern.finditer(body)
        if not (m.group().startswith("`") and "${" in m.group())
    ]


def unwrap_interpreter_exec(text: str) -> str:
    """Lift exec-helper command strings out of perl/ruby/node -e bodies."""
    pieces: list[str] = []
    pos = 0
    changed = False
    pattern = re.compile(
        r"(?P<prefix>^|&&\s*|\|\|\s*|;\s*|\|\s*|\n\s*)"
        + _CMD_WRAP_PREFIX
        + r"(?:[^\s;&|()]*/)?(perl|ruby|node)\s+(?:-[A-Za-z]+\s+)*(?:-e|--eval)\s+(" + _SHELL_ARG + r"|[^\s;&|()]+)"
    )
    for m in pattern.finditer(text):
        if m.start() < pos:
            continue
        arg = m.group(3)
        if arg[:1] in ("'", '"'):
            body = arg[1:-1]
            if arg[0] == '"':
                body = re.sub(r'\\(["\\])', r"\1", body)
        else:
            body = arg
        lang = m.group(2)
        lits: list[str] = []

        def keep(lit: str) -> None:
            if re.search(r"pi-kimi-subagent|pi\s+--provider|--provider\s+kimi-coding", lit):
                lits.append(lit)

        if lang != "node":
            for bm in re.finditer(r"`([^`]*)`", body):
                keep(bm.group(1))
        if lang == "node":
            helper_re = r"(?:execFileSync|execSync|execFile|spawnSync|spawn|exec|fork|system)\s*\(\s*([\"'`])(.*?)\1"
        elif lang == "ruby":
            helper_re = r"(?:system|exec|qx|open|spawn|`)\s*\(?\s*([\"'])(.*?)\1"
        else:
            helper_re = r"(?:system|exec|qx|open|spawn)\s*\(?\s*([\"'])(.*?)\1"
        inert = _js_inert_spans(body) if lang == "node" else []
        for lm in re.finditer(helper_re, body, re.DOTALL):
            if any(a <= lm.start() < b for a, b in inert):
                continue
            lit = lm.group(2)
            if lm.group(1) in ('"', "`"):
                lit = re.sub(r'\\(["\\`])', r"\1", lit)
            keep(lit)
        if not lits:
            continue
        pieces.append(text[pos : m.start()])
        pieces.append(m.group("prefix"))
        pieces.append(" ; ".join(lits))
        pos = m.end()
        changed = True
    if not changed:
        return text
    pieces.append(text[pos:])
    return "".join(pieces)


def _find_exec_args(text: str) -> list[str]:
    """Command texts handed to find -exec/-execdir, outside quotes."""
    args: list[str] = []
    spans = _quoted_spans(text)
    for m in re.finditer(r"-exec(?:dir)?\s+", text):
        if any(a <= m.start() < b for a, b in spans):
            continue
        i = m.end()
        n = len(text)
        q = None
        start = i
        while i < n:
            ch = text[i]
            if q:
                if q == '"' and ch == "\\":
                    i += 2
                    continue
                if ch == q:
                    q = None
                i += 1
                continue
            if ch in ("'", '"'):
                q = ch
                i += 1
                continue
            if ch == "\\":
                i += 2
                continue
            if ch in (";", "+"):
                break
            i += 1
        args.append(text[start:i])
    return args


def kimi_invocation(text: str) -> bool:
    """True when a raw Kimi subagent is actually invoked, outside inert quotes."""
    unwrapped = text
    for _ in range(3):
        unwrapped = unwrap_pipe_shell(
            unwrap_interpreter_exec(
                unwrap_python_exec(
                    unwrap_herestring(unwrap_procsub(unwrap_shell_c(unwrapped)))
                )
            )
        )
        unwrapped = unwrap_env_script(unwrapped)
    t = _normalize_chain_operators(unwrapped)
    for inner in _find_exec_args(t):
        if kimi_invocation(inner):
            return True
    spans = _quoted_spans(t)
    pos = 0
    while True:
        idx = _chain_outside_quotes(t[pos:])
        if idx < 0:
            seg = t[pos:]
        else:
            seg = t[pos : pos + idx]
        s2 = seg.lstrip()
        if _canonical_kimi_invocation(s2):
            return True
        m = KIMI_SEG_RE.search(s2)
        if m is not None:
            p = pos + (len(seg) - len(s2)) + m.start()
            if not any(a <= p < b for a, b in spans):
                return True
        if idx < 0:
            break
        op_len = 2 if t[pos + idx :].startswith(("&&", "||")) else 1
        pos = pos + idx + op_len
    for inner in _exec_containers(t):
        if kimi_invocation(inner):
            return True
    return False


def _canonical_machine_protocol(seg: str) -> bool:
    words = _canonical_command_words(seg)
    if not words or not _exe_is(words[0], "pi"):
        return False
    args = [word.lower() for word in words[1:]]
    for idx, arg in enumerate(args):
        if arg == "--":
            break
        if (
            arg == "--mode"
            and idx + 1 < len(args)
            and args[idx + 1] == "json"
        ):
            return True
        if (
            arg == "--mode=json"
            or arg == "--session"
            or arg.startswith("--session=")
        ):
            return True
    return False


def _help_probe_without_raw(seg: str) -> bool:
    """True when seg is only a help probe, with no raw call inside it."""
    flat = unwrap_shell_c(seg)
    if not (_is_help_probe(seg) or _is_help_probe(flat)):
        return False
    for candidate in (seg, flat):
        text = _normalize_chain_operators(candidate)
        for part in _split_chain_outside_quotes(text):
            part = part.lstrip()
            if not part or not kimi_invocation(part):
                continue
            part_flat = unwrap_shell_c(part)
            if part_flat != part and _help_probe_without_raw(part_flat):
                continue
            if not (_is_help_probe(part) or _is_help_probe(part_flat)):
                return False
            for inner in _exec_containers(part):
                if kimi_invocation(inner) and not _help_probe_without_raw(inner):
                    return False
    return True


def _machine_protocol_command(command: str) -> bool:
    """True when protocol flags are not masking a separate raw invocation."""
    text = _normalize_chain_operators(unwrap_shell_c(command))
    saw_protocol = False
    for seg in _split_chain_outside_quotes(text):
        seg = seg.lstrip()
        protocol = _canonical_machine_protocol(seg)
        saw_protocol = saw_protocol or protocol
        if protocol and _canonical_kimi_invocation(seg):
            for inner in _exec_containers(seg):
                if (
                    kimi_invocation(inner)
                    and not _help_probe_without_raw(inner)
                    and not _machine_protocol_command(inner)
                ):
                    return False
            continue
        if kimi_invocation(seg) and not _help_probe_without_raw(seg):
            return False
    return saw_protocol


def repo_slug(repo_path: Path) -> str:
    raw = repo_path.resolve().as_posix().lstrip("/")
    return "-" + raw.replace("/", "-").replace(".", "-")


def iter_session_files(repo: Path, cutoff_ts: float) -> list[Path]:
    base = Path.home() / ".claude" / "projects"
    if not base.exists():
        return []

    files: list[Path] = []
    slug = repo_slug(repo)
    for project_dir in sorted(base.iterdir()):
        if not project_dir.is_dir() or not project_dir.name.startswith(slug):
            continue
        for session_file in project_dir.glob("*.jsonl"):
            try:
                if session_file.stat().st_mtime < cutoff_ts:
                    continue
            except OSError:
                continue
            files.append(session_file)

            subagent_dir = session_file.with_suffix("") / "subagents"
            if subagent_dir.exists():
                for sf in subagent_dir.glob("*.jsonl"):
                    try:
                        if sf.stat().st_mtime < cutoff_ts:
                            continue
                    except OSError:
                        continue
                    files.append(sf)
    return files


def iter_codex_session_files(cutoff_ts: float) -> list[Path]:
    base = Path.home() / ".codex" / "sessions"
    if not base.exists():
        return []
    files: list[Path] = []
    for path in base.rglob("*.jsonl"):
        try:
            if path.stat().st_mtime < cutoff_ts:
                continue
        except OSError:
            continue
        files.append(path)
    return files


def parse_bypasses_claude(path: Path) -> list[dict[str, Any]]:
    """Extract raw Kimi calls from Claude session files that did NOT use the wrapper."""
    bypasses: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return bypasses

    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        message = event.get("message", {})
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue

        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") != "tool_use" or item.get("name") != "Bash":
                continue
            tool_input = item.get("input", {})
            if not isinstance(tool_input, dict):
                continue
            command = tool_input.get("command", "")
            if not isinstance(command, str):
                continue
            effective = _normalize_chain_operators(unwrap_shell_c(command))
            if is_false_positive_command(command) or is_false_positive_command(effective):
                continue
            if _machine_protocol_command(command) or _machine_protocol_command(
                effective
            ):
                continue
            # Raw Kimi call
            if kimi_invocation(command):
                ts = event.get("timestamp", "")
                bypasses.append(
                    {
                        "source": "claude",
                        "session_file": str(path),
                        "command": command,
                        "timestamp": ts,
                    }
                )
    return bypasses


def extract_cmd_from_exec_args(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return ""
    if not isinstance(payload, dict):
        return ""
    cmd = payload.get("cmd")
    return cmd if isinstance(cmd, str) else ""


def extract_cmds_from_parallel_args(raw: Any) -> list[str]:
    if not isinstance(raw, str):
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    tool_uses = payload.get("tool_uses")
    if not isinstance(tool_uses, list):
        return []
    commands: list[str] = []
    for tool in tool_uses:
        if not isinstance(tool, dict):
            continue
        if tool.get("recipient_name") != "functions.exec_command":
            continue
        params = tool.get("parameters")
        if not isinstance(params, dict):
            continue
        cmd = params.get("cmd")
        if isinstance(cmd, str):
            commands.append(cmd)
    return commands


def iter_codex_commands(path: Path) -> list[str]:
    """Extract shell commands from Codex session function_call events."""
    commands: list[str] = []
    try:
        handle = path.open("r", encoding="utf-8", errors="ignore")
    except OSError:
        return commands

    with handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue

            event_type = event.get("type")
            payload = event.get("payload")
            if event_type != "response_item" or not isinstance(payload, dict):
                continue
            if payload.get("type") != "function_call":
                continue

            name = payload.get("name")
            arguments = payload.get("arguments")
            if name == "exec_command":
                cmd = extract_cmd_from_exec_args(arguments)
                if cmd:
                    commands.append(cmd)
            elif name == "parallel":
                commands.extend(extract_cmds_from_parallel_args(arguments))
    return commands


def parse_bypasses_codex(path: Path) -> list[dict[str, Any]]:
    """Extract raw Kimi calls from Codex session files that did NOT use the wrapper."""
    bypasses: list[dict[str, Any]] = []
    for cmd in iter_codex_commands(path):
        effective = _normalize_chain_operators(unwrap_shell_c(cmd))
        if is_false_positive_command(cmd) or is_false_positive_command(effective):
            continue
        if _machine_protocol_command(cmd) or _machine_protocol_command(effective):
            continue
        if kimi_invocation(cmd):
            bypasses.append(
                {
                    "source": "codex",
                    "session_file": str(path),
                    "command": cmd,
                    "timestamp": "",
                }
            )
    return bypasses


def find_repo_for_cwd(cwd: Path, repo_paths: list[Path]) -> Path | None:
    try:
        cwd_resolved = cwd.resolve()
    except OSError:
        return None
    for repo in repo_paths:
        try:
            cwd_resolved.relative_to(repo.resolve())
            return repo
        except ValueError:
            continue
    return None


def codex_session_repo(session_file: Path, repo_paths: list[Path]) -> Path | None:
    """Attribute a Codex session file to a workspace repo via its session_meta cwd."""
    try:
        with session_file.open("r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                try:
                    event = json.loads(line.strip())
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "session_meta":
                    payload = event.get("payload", {})
                    if not isinstance(payload, dict):
                        payload = {}
                    raw_cwd = payload.get("cwd")
                    if isinstance(raw_cwd, str):
                        return find_repo_for_cwd(Path(raw_cwd), repo_paths)
                    return None
    except OSError:
        pass
    return None


def detect_bypasses(
    workspace_root: Path, days: int, repo_filter: Path | None = None
) -> dict[str, Any]:
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_ts = cutoff_dt.timestamp()

    if repo_filter is not None:
        repo_paths = [repo_filter]
        repo_paths_by_specificity = repo_paths
    else:
        repo_paths = iter_workspace_repos(workspace_root, include_worktrees=True)
        repo_paths_by_specificity = sorted(
            repo_paths, key=lambda p: len(str(p.resolve())), reverse=True
        )

    # Map repo -> list of bypass incidents
    bypasses_by_repo: dict[str, list[dict[str, Any]]] = {}
    all_bypasses: list[dict[str, Any]] = []

    # Claude sessions
    for repo in repo_paths:
        for session_file in iter_session_files(repo, cutoff_ts):
            hits = parse_bypasses_claude(session_file)
            label = repo_label(repo, workspace_root)
            for hit in hits:
                hit["repo"] = label
                all_bypasses.append(hit)
                bypasses_by_repo.setdefault(label, []).append(hit)

    # Codex sessions
    for session_file in iter_codex_session_files(cutoff_ts):
        hits = parse_bypasses_codex(session_file)
        # Try to attribute to a repo via session_meta cwd
        repo = None
        try:
            with session_file.open("r", encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    try:
                        event = json.loads(line.strip())
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("type") == "session_meta":
                        payload = event.get("payload", {})
                        if not isinstance(payload, dict):
                            payload = {}
                        raw_cwd = payload.get("cwd")
                        if isinstance(raw_cwd, str):
                            repo = find_repo_for_cwd(
                                Path(raw_cwd), repo_paths_by_specificity
                            )
                        break
        except OSError:
            pass

        if repo_filter is not None:
            if repo is None:
                continue
            try:
                if repo.resolve() != repo_filter.resolve():
                    continue
            except OSError:
                continue

        label = repo_label(repo, workspace_root) if repo else "unknown"
        for hit in hits:
            hit["repo"] = label
            all_bypasses.append(hit)
            bypasses_by_repo.setdefault(label, []).append(hit)

    total_raw_kimi = len(all_bypasses)
    total_delegate = 0

    # Count delegate commands for ratio
    for repo in repo_paths:
        for session_file in iter_session_files(repo, cutoff_ts):
            try:
                lines = session_file.read_text(
                    encoding="utf-8", errors="ignore"
                ).splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                message = event.get("message", {})
                if not isinstance(message, dict):
                    continue
                content = message.get("content", [])
                if not isinstance(content, list):
                    continue
                for item in content:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "tool_use" and item.get("name") == "Bash":
                        tool_input = item.get("input", {})
                        if not isinstance(tool_input, dict):
                            continue
                        cmd = tool_input.get("command", "")
                        if not isinstance(cmd, str):
                            continue
                        effective = unwrap_shell_c(cmd)
                        if is_false_positive_command(cmd) or is_false_positive_command(effective):
                            continue
                        if _machine_protocol_command(cmd) or _machine_protocol_command(effective):
                            continue
                        if is_delegate_command(cmd) or is_delegate_command(effective):
                            total_delegate += 1

    for session_file in iter_codex_session_files(cutoff_ts):
        if repo_filter is not None:
            session_repo = codex_session_repo(session_file, repo_paths_by_specificity)
            if session_repo is None:
                continue
            try:
                if session_repo.resolve() != repo_filter.resolve():
                    continue
            except OSError:
                continue
        for cmd in iter_codex_commands(session_file):
            effective = unwrap_shell_c(cmd)
            if is_false_positive_command(cmd) or is_false_positive_command(effective):
                continue
            if _machine_protocol_command(cmd) or _machine_protocol_command(effective):
                continue
            if is_delegate_command(cmd) or is_delegate_command(effective):
                total_delegate += 1

    bypass_rate_pct = (
        round((total_raw_kimi * 100.0 / (total_raw_kimi + total_delegate)), 2)
        if (total_raw_kimi + total_delegate)
        else 0.0
    )

    return {
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "workspace_root": str(workspace_root),
        "days": days,
        "total_raw_kimi_calls": total_raw_kimi,
        "total_delegate_calls": total_delegate,
        "bypass_rate_pct": bypass_rate_pct,
        "target_bypass_rate_pct": 20.0,
        "bypasses_by_repo": {k: len(v) for k, v in bypasses_by_repo.items()},
        "incidents": all_bypasses,
    }


_QUOTED_ARG = r'(?:"((?:[^"\\]|\\.)*)"|\'([^\']*)\')'


def _quoted_task(match: re.Match[str] | None) -> str | None:
    if not match:
        return None
    double, single = match.group(1), match.group(2)
    if double is not None:
        return re.sub(r'\\(["\\])', r'\1', double)
    return single


def extract_task_from_raw(command: str) -> str | None:
    """Extract the task/prompt text from a raw pi command for auto-convert."""
    # Pattern: pi --provider kimi-coding --print "task text"
    task = _quoted_task(re.search(r"--print\s+" + _QUOTED_ARG, command))
    if task is not None:
        return task
    # Pattern: pi-kimi-subagent "task text"
    task = _quoted_task(re.search(r"pi-kimi-subagent\s+" + _QUOTED_ARG, command))
    if task is not None:
        return task
    # Pattern: pi --provider kimi-coding --model k2p6 "task text"
    task = _quoted_task(
        re.search(r"pi\s+(?:--\w+\s+\S+\s+)*" + _QUOTED_ARG, command)
    )
    if task is not None:
        return task
    return None


def _incident_ts(incident: dict[str, Any]) -> float | None:
    ts = incident.get("timestamp")
    if not isinstance(ts, str) or not ts:
        return None
    try:
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _latest_incident(incidents: list[dict[str, Any]]) -> dict[str, Any]:
    best: dict[str, Any] | None = None
    best_key: tuple[int, float, int] | None = None
    for idx, inc in enumerate(incidents):
        if not isinstance(inc, dict):
            continue
        ts = _incident_ts(inc)
        key = (1, ts, idx) if ts is not None else (0, 0.0, idx)
        if best_key is None or key > best_key:
            best_key = key
            best = inc
    return best if best is not None else incidents[-1]


def nudge_report(report: dict[str, Any]) -> str:
    """Generate a human-readable nudge message from bypass report."""
    total = report["total_raw_kimi_calls"]
    delegate = report["total_delegate_calls"]
    rate = report["bypass_rate_pct"]
    target = report["target_bypass_rate_pct"]

    if total == 0:
        return "✅ No raw Kimi bypasses detected. Good job using the skill wrapper!"

    lines = [
        "⚠️  Kimi Delegate Bypass Detected",
        "",
        f"Raw Kimi calls (bypassing wrapper): {total}",
        f"Skill wrapper calls:                {delegate}",
        f"Bypass rate:                        {rate}% (target: <{target}%)",
        "",
        "Recent bypasses by repo:",
    ]
    for repo, count in sorted(
        report["bypasses_by_repo"].items(), key=lambda x: x[1], reverse=True
    ):
        if count > 0:
            lines.append(f"  {repo}: {count} raw call(s)")

    # Auto-convert: show exact kd command for the most recent bypass
    incidents = report.get("incidents", [])
    if incidents:
        latest = _latest_incident(incidents)
        task = extract_task_from_raw(unwrap_shell_c(latest.get("command", "")))
        if task:
            task = redact_sensitive(task)
            lines.extend(
                [
                    "",
                    "🔄 Re-run your last task through the wrapper:",
                    f"   kd --task {shlex.quote(task)}",
                ]
            )

    lines.extend(
        [
            "",
            "👉 Route through the skill wrapper instead:",
            '   ./skills/kimi-delegate/scripts/delegate.py --task "..."',
            '   or: kimi-delegate --task "..."',
            "",
            "Direct pi --provider kimi-coding calls bypass:",
            "   - Structured envelopes",
            "   - Auto-scaling timeouts",
            "   - Auth error detection",
            "   - Fallback routing",
            "   - Telemetry for continuous improvement",
        ]
    )

    return "\n".join(lines)


def _redact_incidents(report: dict[str, Any]) -> dict[str, Any]:
    """Copy of the report with secret-bearing command text redacted."""
    redacted = dict(report)
    incidents = redacted.get("incidents")
    if isinstance(incidents, list):
        clean = []
        for inc in incidents:
            if isinstance(inc, dict):
                inc = dict(inc)
                if isinstance(inc.get("command"), str):
                    inc["command"] = redact_sensitive(inc["command"])
            clean.append(inc)
        redacted["incidents"] = clean
    return redacted


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--workspace-root",
        default=os.environ.get("KIMI_DELEGATE_WORKSPACE_ROOT")
        or "/root/.openclaw/workspace/dev",
    )
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument(
        "--repo", type=Path, default=None, help="Filter to a specific repo path"
    )
    parser.add_argument(
        "--nudge", action="store_true", help="Print human-readable nudge"
    )
    parser.add_argument("--output", default="")
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Watch mode: poll session files continuously",
    )
    parser.add_argument(
        "--watch-interval",
        type=int,
        default=30,
        help="Seconds between polls in watch mode",
    )
    args = parser.parse_args()

    if args.watch:
        import time

        print(f"🔍 Watch mode: polling every {args.watch_interval}s (Ctrl+C to stop)")
        last_bypasses = 0
        try:
            while True:
                report = detect_bypasses(
                    Path(args.workspace_root).resolve(),
                    args.days,
                    repo_filter=args.repo,
                )
                current = report["total_raw_kimi_calls"]
                if current != last_bypasses:
                    last_bypasses = current
                    print(
                        f"[{__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime('%H:%M:%S')}] bypasses={current} rate={report['bypass_rate_pct']}%"
                    )
                    if current > 0:
                        print(nudge_report(report))
                time.sleep(args.watch_interval)
        except KeyboardInterrupt:
            print("\nWatch stopped.")
            return 0

    report = detect_bypasses(
        Path(args.workspace_root).resolve(), args.days, repo_filter=args.repo
    )

    if args.nudge:
        print(nudge_report(report))
        return 0

    report = _redact_incidents(report)
    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        try:
            fd = open_secure_output(args.output)
        except OSError as exc:
            parser.exit(1, f"Cannot open bypass report: {exc}\n")
        os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
        try:
            handle.write(text + "\n")
        finally:
            handle.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
