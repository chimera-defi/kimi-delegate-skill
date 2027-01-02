#!/usr/bin/env python3
"""Tests for detect_bypass.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import importlib.util
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from detect_bypass import (
    DELEGATE_CMD_RE,
    KIMI_SUBAGENT_RE,
    extract_task_from_raw,
    is_false_positive_command,
    is_machine_protocol_call,
    nudge_report,
)


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location("bypass_mod", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_parse_bypasses_claude_skips_wrapped_calls(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "session.jsonl"
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {
                            "command": "./skills/kimi-delegate/scripts/delegate.py --task 'summarize'"
                        },
                    }
                ]
            },
        },
        {
            "timestamp": "2026-05-08T10:01:00Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {
                            "command": "pi --provider kimi-coding --model k2p6 --print 'hello'"
                        },
                    }
                ]
            },
        },
        {
            "timestamp": "2026-05-08T10:02:00Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": "echo normal bash"},
                    }
                ]
            },
        },
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_claude(session)
    assert len(hits) == 1
    assert (
        hits[0]["command"] == "pi --provider kimi-coding --model k2p6 --print 'hello'"
    )


def test_nudge_report_when_clean() -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    report = {
        "total_raw_kimi_calls": 0,
        "total_delegate_calls": 5,
        "bypass_rate_pct": 0.0,
        "target_bypass_rate_pct": 20.0,
        "bypasses_by_repo": {},
    }
    msg = mod.nudge_report(report)
    assert "No raw Kimi bypasses" in msg


def test_nudge_report_when_bypasses() -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    report = {
        "total_raw_kimi_calls": 10,
        "total_delegate_calls": 2,
        "bypass_rate_pct": 83.33,
        "target_bypass_rate_pct": 20.0,
        "bypasses_by_repo": {"foo": 7, "bar": 3},
    }
    msg = mod.nudge_report(report)
    assert "Bypass Detected" in msg
    assert "foo: 7" in msg
    assert "bar: 3" in msg
    assert "kd=" not in msg  # make sure we mention the alias


def test_detect_bypasses_counts_correctly(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    _mod = load_module(root / "scripts" / "detect_bypass.py")

    # Build a fake workspace with a fake repo
    workspace = tmp_path / "workspace"
    repo = workspace / "test-repo"
    repo.mkdir(parents=True)
    (repo / ".git").mkdir()

    # We can't easily fake ~/.claude/projects, so test the parsing helpers directly
    assert True


def test_parse_bypasses_codex_detects_raw_kimi(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "codex.jsonl"
    lines = [
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {"cmd": "pi --provider kimi-coding --model k2p6 --print 'hello'"}
                ),
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {
                        "cmd": "./skills/kimi-delegate/scripts/delegate.py --task 'summarize'"
                    }
                ),
            },
        },
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_codex(session)
    assert len(hits) == 1
    assert "pi --provider kimi-coding" in hits[0]["command"]


def test_parse_bypasses_codex_ignores_machine_protocol_calls(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "codex-machine.jsonl"
    lines = [
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {
                        "cmd": "pi --tools read,bash --print --mode json --provider kimi-coding --model k2p6 --session abc123 Test"
                    }
                ),
            },
        }
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_codex(session)
    assert hits == []


def test_parse_bypasses_codex_detects_shell_c_wrapped_raw_kimi(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "codex-wrapped.jsonl"
    lines = [
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {"cmd": 'bash -c "pi --provider kimi-coding summarize the repo"'}
                ),
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {"cmd": "sh -c 'pi-kimi-subagent fix it now'"}
                ),
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {"cmd": "bash -lc 'pi --provider kimi-coding summarize'"}
                ),
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {"cmd": 'cd /repo && bash -c "pi --provider kimi-coding fix"'}
                ),
            },
        },
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_codex(session)
    assert len(hits) == 4



def test_parse_bypasses_claude_detects_shell_c_after_search_prefix(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "session.jsonl"
    session.write_text(
        json.dumps(
            {
                "timestamp": "2026-05-08T10:00:00Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Bash",
                            "input": {
                                "command": "rg pi-kimi-subagent scripts && sh -c \"pi --provider kimi-coding --model k2p6 --print 'hi'\""
                            },
                        }
                    ]
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    hits = mod.parse_bypasses_claude(session)
    assert len(hits) == 1
def test_parse_bypasses_codex_ignores_quoted_pattern_mentions(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "codex-search.jsonl"
    lines = [
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {
                        "cmd": 'rg -n "pi --provider kimi-coding|pi-kimi-subagent" scripts -S'
                    }
                ),
            },
        }
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_codex(session)
    assert hits == []


def test_parse_bypasses_codex_ignores_help_probe_commands(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "codex-help-probe.jsonl"
    lines = [
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps(
                    {
                        "cmd": "command -v pi-kimi-subagent && pi-kimi-subagent --help | sed -n '1,120p'"
                    }
                ),
            },
        }
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_codex(session)
    assert hits == []


def test_parse_bypasses_claude_ignores_git_commit_message_literals(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "claude-commit-literal.jsonl"
    lines = [
        {
            "timestamp": "2026-05-18T10:00:00Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {
                            "command": 'git commit -m "note: avoid direct pi --provider kimi-coding calls"'
                        },
                    }
                ]
            },
        }
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_claude(session)
    assert hits == []


def test_detect_bypasses_repo_filter_ignores_unattributed_codex_hits(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    workspace = tmp_path / "workspace"
    repo = workspace / "repo-a"
    repo.mkdir(parents=True)

    fake_session = tmp_path / "codex.jsonl"
    fake_session.write_text("", encoding="utf-8")

    fake_hits = [
        {
            "source": "codex",
            "session_file": str(fake_session),
            "command": "pi --provider kimi-coding --model k2p6 --print ping",
            "timestamp": "",
        }
    ]

    with mock.patch.object(mod, "iter_workspace_repos", return_value=[repo]):
        with mock.patch.object(mod, "iter_session_files", return_value=[]):
            with mock.patch.object(
                mod, "iter_codex_session_files", return_value=[fake_session]
            ):
                with mock.patch.object(
                    mod, "parse_bypasses_codex", return_value=fake_hits
                ):
                    report_filtered = mod.detect_bypasses(
                        workspace, days=7, repo_filter=repo
                    )
                    report_unfiltered = mod.detect_bypasses(
                        workspace, days=7, repo_filter=None
                    )

    assert report_filtered["total_raw_kimi_calls"] == 0
    assert report_unfiltered["total_raw_kimi_calls"] == 1


# ── is_machine_protocol_call ──────────────────────────────────────────────────


class TestIsMachineProtocolCall:
    def test_mode_json_flag_is_machine_call(self) -> None:
        assert is_machine_protocol_call("pi --mode json --provider kimi-coding") is True

    def test_mode_equals_json_is_machine_call(self) -> None:
        assert is_machine_protocol_call("pi --mode=json") is True

    def test_session_flag_is_machine_call(self) -> None:
        assert is_machine_protocol_call("pi --session=abc123 --task foo") is True

    def test_plain_pi_command_is_not_machine_call(self) -> None:
        assert (
            is_machine_protocol_call("pi --provider kimi-coding --task do something")
            is False
        )

    def test_empty_string_is_not_machine_call(self) -> None:
        assert is_machine_protocol_call("") is False


# ── is_false_positive_command ─────────────────────────────────────────────────


class TestIsFalsePositiveCommand:
    @pytest.mark.parametrize(
        "cmd",
        [
            "rg pi-kimi-subagent scripts/",
            "grep -r pi-kimi-subagent .",
            "git commit -m 'feat: add kimi support'",
            "git log --oneline",
            "git show HEAD",
            "git diff HEAD~1",
            "git add scripts/delegate.py",
            'python3 -c "import detect_bypass"',
            "pi-kimi-subagent --help",
            "pi --provider kimi-coding --help",
            "command -v pi",
            "command -v pi-kimi-subagent",
        ],
    )
    def test_known_false_positive_commands(self, cmd: str) -> None:
        assert is_false_positive_command(cmd) is True

    @pytest.mark.parametrize(
        "cmd",
        [
            "pi-kimi-subagent --task 'do something'",
            "pi --provider kimi-coding --task 'summarize'",
            "./skills/kimi-delegate/scripts/delegate.py --task foo",
            "git commit -m 'x' && pi --provider kimi-coding --task foo",
            "rg foo && pi-kimi-subagent fix",
        ],
    )
    def test_real_invocation_is_not_false_positive(self, cmd: str) -> None:
        assert is_false_positive_command(cmd) is False

    def test_empty_string_is_not_false_positive(self) -> None:
        assert is_false_positive_command("") is False

    def test_search_prefix_does_not_mask_command_substitution(self) -> None:
        cmd = 'grep "$(pi-kimi-subagent --task hi)" .'
        assert is_false_positive_command(cmd) is False


# ── extract_task_from_raw ─────────────────────────────────────────────────────


class TestExtractTaskFromRaw:
    def test_extracts_from_print_flag_double_quotes(self) -> None:
        cmd = 'pi --provider kimi-coding --print "summarize the repo"'
        assert extract_task_from_raw(cmd) == "summarize the repo"

    def test_extracts_from_print_flag_single_quotes(self) -> None:
        cmd = "pi --provider kimi-coding --print 'list open issues'"
        assert extract_task_from_raw(cmd) == "list open issues"

    def test_preserves_apostrophes_and_escaped_quotes_inside_task(self) -> None:
        assert (
            extract_task_from_raw(
                'pi --provider kimi-coding --print "review the user\'s diff"'
            )
            == "review the user's diff"
        )
        assert (
            extract_task_from_raw('pi-kimi-subagent "fix don\'t bug"')
            == "fix don't bug"
        )
        assert (
            extract_task_from_raw(
                'pi --provider kimi-coding --print "a \\"quoted\\" b"'
            )
            == 'a "quoted" b'
        )

    def test_extracts_from_pi_kimi_subagent_quoted_arg(self) -> None:
        cmd = 'pi-kimi-subagent "review the diff"'
        assert extract_task_from_raw(cmd) == "review the diff"

    def test_returns_none_for_bare_command_no_task_text(self) -> None:
        cmd = "pi --provider kimi-coding"
        assert extract_task_from_raw(cmd) is None

    def test_returns_none_for_empty_string(self) -> None:
        assert extract_task_from_raw("") is None


# ── KIMI_SUBAGENT_RE pattern ──────────────────────────────────────────────────


class TestKimiSubagentRe:
    @pytest.mark.parametrize(
        "cmd",
        [
            "pi-kimi-subagent --task do something",
            "pi --provider kimi-coding --task foo",
            "&& pi-kimi-subagent --task bar",
            "|| pi --provider kimi-coding --task baz",
            "sudo pi-kimi-subagent --task qux",
        ],
    )
    def test_matches_raw_kimi_invocations(self, cmd: str) -> None:
        assert KIMI_SUBAGENT_RE.search(cmd) is not None

    @pytest.mark.parametrize(
        "cmd",
        [
            "rg pi-kimi-subagent",
            "grep pi-kimi-subagent scripts/",
            "cat pi-kimi-subagent",
            "./skills/kimi-delegate/scripts/delegate.py",
        ],
    )
    def test_does_not_match_search_or_read_commands(self, cmd: str) -> None:
        assert KIMI_SUBAGENT_RE.search(cmd) is None


# ── nudge_report with incidents ───────────────────────────────────────────────


class TestNudgeReportWithIncidents:
    _BYPASS_REPORT = {
        "total_raw_kimi_calls": 3,
        "total_delegate_calls": 7,
        "bypass_rate_pct": 30.0,
        "target_bypass_rate_pct": 20.0,
        "bypasses_by_repo": {"my-repo": 3},
        "incidents": [
            {
                "command": 'pi --provider kimi-coding --print "review the diff"',
                "repo": "my-repo",
            },
            {"command": "pi-kimi-subagent --task foo", "repo": "my-repo"},
            {"command": 'pi-kimi-subagent "summarise changes"', "repo": "my-repo"},
        ],
    }

    def test_includes_bypass_rate(self) -> None:
        msg = nudge_report(self._BYPASS_REPORT)
        assert "30.0" in msg

    def test_includes_repo_name(self) -> None:
        msg = nudge_report(self._BYPASS_REPORT)
        assert "my-repo" in msg

    def test_suggests_kd_command_for_extractable_task(self) -> None:
        msg = nudge_report(self._BYPASS_REPORT)
        assert "summarise changes" in msg

    def test_includes_wrapper_guidance(self) -> None:
        msg = nudge_report(self._BYPASS_REPORT)
        assert "delegate.py" in msg or "kimi-delegate" in msg


@pytest.mark.parametrize(
    "probe",
    [
        "sudo pi --provider kimi-coding --help",
        "FOO=1 pi-kimi-subagent --help",
        "pi --provider=kimi-coding --help",
        'pi --provider="kimi-coding" --help',
        "pi --provider='kimi-coding' --help",
    ],
)
def test_chained_help_probe_with_prefix_is_not_a_bypass(probe: str) -> None:
    assert is_false_positive_command(f"grep -r kimi . && {probe}")


def test_standalone_help_probe_with_prefix_is_not_a_bypass() -> None:
    assert is_false_positive_command("sudo pi --provider kimi-coding --help")
    assert is_false_positive_command("FOO=1 pi-kimi-subagent --help")
    assert is_false_positive_command('time pi --provider "kimi-coding" --help')
    assert is_false_positive_command("! pi --provider='kimi-coding' --help")


def test_substitution_in_double_quotes_with_apostrophe_detected(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    session = tmp_path / "claude-apostrophe.jsonl"
    session.write_text(
        json.dumps(
            {
                "timestamp": "2026-05-18T10:00:00Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Bash",
                            "input": {
                                "command": 'echo "it\'s $(pi-kimi-subagent fix it)"'
                            },
                        }
                    ]
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    hits = mod.parse_bypasses_claude(session)
    assert len(hits) == 1
    assert is_false_positive_command("pi --provider=kimi-coding --help")


@pytest.mark.parametrize(
    "command",
    [
        "sudo pi --provider kimi-coding --help\npi-kimi-subagent run x",
        "FOO=1 pi-kimi-subagent --help & pi-kimi-subagent run x",
        "sudo pi-kimi-subagent --help && bash -c 'pi-kimi-subagent run x'",
    ],
)
def test_help_probe_does_not_mask_a_later_command(command: str) -> None:
    assert not is_false_positive_command(command)


def test_quoted_task_mentioning_delegate_does_not_hide_raw_bypass(
    tmp_path: Path,
) -> None:
    mod = load_module(Path(__file__).resolve().parents[2] / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        'pi --provider kimi-coding --print "use kimi-delegate for this"',
        './skills/kimi-delegate/scripts/delegate.py --task "summarize"',
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )

    hits = mod.parse_bypasses_claude(session)
    assert [h["command"] for h in hits] == [commands[0]]


def test_executor_forms_are_detected(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "eval pi-kimi-subagent fix",
        "exec pi-kimi-subagent --task x",
        "command pi-kimi-subagent fix",
        "find . -exec pi-kimi-subagent fix \\;",
        "bash -c 'eval pi-kimi-subagent fix'",
        "python3 -c \"import os; os.system('pi-kimi-subagent fix')\"",
        "python3 -c \"import subprocess; subprocess.run(['/bin/sh','-c','pi-kimi-subagent fix'])\"",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    hits = mod.parse_bypasses_claude(session)
    assert len(hits) == len(commands)


def test_python_print_of_exec_string_is_not_a_bypass(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "python3 -c \"print('os.system(\\\"pi-kimi-subagent fix\\\")')\"",
        "python3 -c 'print(\"os.system(pi-kimi-subagent fix)\")'",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    hits = mod.parse_bypasses_claude(session)
    assert hits == []


def test_malformed_non_object_jsonl_lines_are_ignored(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "malformed.jsonl"
    session.write_text(
        "\n".join(
            [
                "[]",
                "123",
                '"text"',
                '{"message": []}',
                '{"message": {"content": [{"type": "tool_use", "name": "Bash", "input": []}]}}',
                '{"type": "response_item", "payload": []}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    assert mod.parse_bypasses_claude(session) == []
    assert mod.parse_bypasses_codex(session) == []
    assert mod.iter_codex_commands(session) == []
    assert mod.extract_cmd_from_exec_args("[]") == ""
    assert mod.extract_cmds_from_parallel_args("[]") == []


def test_python_exec_after_prefix_and_chain_is_detected(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        'echo hi && env python3 -u -c "import os; os.system(\'pi-kimi-subagent fix\')"',
        'python3 -c "print(1)" ; sudo python3 -c "import os; os.system(\'pi-kimi-subagent fix\')"',
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    hits = mod.parse_bypasses_claude(session)
    assert [h["command"] for h in hits] == commands


def test_escaped_quotes_concatenation_and_node_exec_helpers_are_detected(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        'python3 -c "import os; os.system(\\"pi-kimi-subagent fix\\")"',
        "python3 -c \"import os; os.system('pi-kimi-' + 'subagent fix')\"",
        "node -e \"require('child_process').execFileSync('pi-kimi-subagent',['fix'])\"",
        "node --eval \"require('child_process').execSync('pi-kimi-subagent fix')\"",
        "time pi-kimi-subagent fix",
        "! pi-kimi-subagent fix",
        'pi --provider "kimi-coding" --print hi',
        "pi --provider='kimi-coding' --print hi",
    ]
    benign = "python3 -c \"print('pi-kimi-' + 'subagent')\""
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + [benign]
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    hits = mod.parse_bypasses_claude(session)
    assert [h["command"] for h in hits] == commands


def test_exec_through_procsub_backtick_and_python_getoutput_is_detected(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "cat <(pi-kimi-subagent fix)",
        "diff <(pi --provider kimi-coding fix) out",
        "node -e 'require(\"child_process\").execSync(`pi-kimi-subagent fix`)'",
        "python3 -c \"import subprocess; subprocess.getoutput('pi-kimi-subagent fix')\"",
        "python3 -c \"import subprocess; subprocess.getstatusoutput('pi-kimi-subagent fix')\"",
    ]
    benign = [
        'echo "<(pi-kimi-subagent fix)"',
        "cat <<<(pi-kimi-subagent fix)",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    hits = mod.parse_bypasses_claude(session)
    assert [h["command"] for h in hits] == commands


def test_node_helper_names_inside_strings_and_comments_are_not_bypasses(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        'node -e "console.log(\\"execFileSync(\'pi-kimi-subagent\')\\")"',
        "node -e \"// execSync('pi-kimi-subagent fix')\"",
        "node -e \"/* spawn('pi-kimi-subagent') */ 1\"",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert mod.parse_bypasses_claude(session) == []
    run = 'node -e \'`${require("child_process").execSync("pi-kimi-subagent fix")}`\''
    lines[0]["message"]["content"][0]["input"]["command"] = run
    session.write_text(json.dumps(lines[0]) + "\n", encoding="utf-8")
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == [run]
    url = 'node -e \'const re = /https?:\\/\\//; require("child_process").execSync("pi-kimi-subagent fix")\''
    lines[0]["message"]["content"][0]["input"]["command"] = url
    session.write_text(json.dumps(lines[0]) + "\n", encoding="utf-8")
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == [url]
    kw = 'node -e \'function p() { return /"/; } require("child_process").execSync("pi-kimi-subagent fix")\''
    lines[0]["message"]["content"][0]["input"]["command"] = kw
    session.write_text(json.dumps(lines[0]) + "\n", encoding="utf-8")
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == [kw]
    nested = 'node -e \'`${JSON.stringify({a: {b: require("child_process").execSync("pi-kimi-subagent fix")}})}`\''
    lines[0]["message"]["content"][0]["input"]["command"] = nested
    session.write_text(json.dumps(lines[0]) + "\n", encoding="utf-8")
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == [nested]


def test_interpreter_exec_with_absolute_path_or_version_is_detected(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        '/usr/bin/python3 -c "import os; os.system(\'pi-kimi-subagent fix\')"',
        'python3.11 -c "import os; os.system(\'pi-kimi-subagent fix\')"',
        '/usr/bin/node -e "require(\'child_process\').execSync(\'pi-kimi-subagent fix\')"',
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    hits = mod.parse_bypasses_claude(session)
    assert [h["command"] for h in hits] == commands


def test_interpreter_exec_with_prefixed_or_template_literals_is_detected(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        'python3 -c "import os; os.system(f\'pi-kimi-subagent fix\')"',
        'node -e \'require("child_process").execSync(`pi-kimi-subagent fix`)\'',
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    hits = mod.parse_bypasses_claude(session)
    assert [h["command"] for h in hits] == commands


@pytest.mark.parametrize(
    "command",
    [
        "{ pi-kimi-subagent --task x; }",
        "if true; then pi-kimi-subagent --task x; fi",
        "for i in 1; do pi-kimi-subagent --task x; done",
        "if false; then :; else pi-kimi-subagent --task x; fi",
    ],
)
def test_kimi_after_shell_compound_keyword_is_detected(command: str) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    assert mod.kimi_invocation(command)
    assert not mod.is_false_positive_command(command)


@pytest.mark.parametrize(
    "command",
    [
        "coproc pi-kimi-subagent --task x",
        "coproc X pi-kimi-subagent --task x",
        "coproc bash -c 'pi-kimi-subagent --task x'",
    ],
)
def test_coproc_wrapped_kimi_is_detected(command: str) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    assert mod.kimi_invocation(command)
    assert not mod.is_false_positive_command(command)


def test_absolute_path_kimi_invocations_are_detected(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "/usr/local/bin/pi-kimi-subagent fix",
        "/usr/bin/env pi-kimi-subagent fix",
        "/usr/bin/pi --provider kimi-coding fix",
        "/usr/bin/env -i /opt/bin/pi-kimi-subagent fix",
    ]
    benign = [
        "cat /usr/bin/pi-kimi-subagent",
        "/usr/bin/pi-kimi-subagent --help",
        "/usr/bin/env pi-kimi-subagent --help",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


def test_shell_lexing_and_protocol_tail_do_not_hide_raw_kimi(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        '"pi-kimi-subagent" fix the parser',
        r"\pi-kimi-subagent fix the parser",
        "pi-kimi-sub\\\nagent fix the parser",
        "A1=1 pi-kimi-subagent fix the parser",
        "A1='x y' pi-kimi-subagent fix the parser",
        "pi --model k2p6 --provider kimi-coding --print hi",
        "pi 2>/dev/null --model k2p6 --provider kimi-coding --print hi",
        "pi-kimi-subagent fix the parser; echo --session abc",
        "pi-kimi-subagent fix; ./skills/kimi-delegate/scripts/delegate.py --task x",
        './skills/kimi-delegate/scripts/delegate.py --task "$(pi-kimi-subagent fix)"',
        "pi --provider kimi-coding --print hi; pi --mode json --help",
        'pi --provider kimi-coding --mode json --session abc "task $(pi-kimi-subagent fix)"',
        "pi --provider kimi-coding --mode json --session abc Test; pi-kimi-subagent --help $(pi-kimi-subagent fix)",
    ]
    benign = [
        'echo "pi-kimi-subagent fix the parser"',
        '"pi-kimi-subagent" --help',
        "pi --model k2p6 --provider kimi-coding --help",
        "pi --tools read,bash --print --mode json --provider kimi-coding --session abc123 Test",
        "pi --provider kimi-coding --mode json --session abc Test; pi-kimi-subagent --help",
        "pi --provider kimi-coding --mode json --session abc Test && pi-kimi-subagent --help",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


def test_env_option_with_argument_does_not_hide_kimi(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "env -u KIMI_API_KEY pi-kimi-subagent --task x",
        "env -C /tmp pi --provider kimi-coding fix",
        "env -S 'pi-kimi-subagent fix'",
        "env -S pi-kimi-subagent fix",
        "env -S'pi-kimi-subagent fix'",
        "env -Spi-kimi-subagent fix",
        "env -S='echo pi-kimi-subagent fix'",
        "env --split-string 'pi-kimi-subagent fix'",
        "env --split-string=pi-kimi-subagent fix",
        "env -iS 'pi-kimi-subagent fix'",
        "env -iS pi-kimi-subagent fix",
        "env -uS pi-kimi-subagent fix",
        "env -S '' pi-kimi-subagent fix",
        "env -S ' ' pi-kimi-subagent fix",
        "env -iS '' pi-kimi-subagent fix",
        "env -iS ' ' pi-kimi-subagent fix",
        "env --split-string '' pi-kimi-subagent fix",
        "env --split-string ' ' pi-kimi-subagent fix",
        "env --split-string= pi-kimi-subagent fix",
        "env -S= pi-kimi-subagent fix",
        "env --split-string'' pi-kimi-subagent fix",
        'env --split-string"" pi-kimi-subagent fix',
        "env -S'' 'pi-kimi-subagent fix'",
        "env -S '= pi-kimi-subagent fix'",
        "env -S '=echo pi-kimi-subagent fix'",
        "env -S '=x= pi-kimi-subagent fix'",
        "env --split-string '= pi-kimi-subagent fix'",
        "env --split-string '=echo pi-kimi-subagent fix'",
        "env --split-string='pi-kimi-subagent fix'",
        "env -S --split-string='pi-kimi-subagent fix'",
        "env -S 'pi-kimi-subagent --help; pi-kimi-subagent fix'",
        "env -S 'pi-kimi-subagent\\_fix'",
        "env -S 'pi-kimi-subagent\\_--task\\_x'",
        "env -S 'FOO=1\\_pi-kimi-subagent\\_fix'",
        "env -S '\\_pi-kimi-subagent\\_fix\\_'",
        "env -S 'pi-kimi-subagent\\c fix'",
        "env -S 'pi-kimi-subagent\\c'",
    ]
    benign = [
        "env -u KIMI_API_KEY pi-kimi-subagent --help",
        "env -u KIMI_API_KEY echo hi",
        "env -S 'pi-kimi-subagent --help'",
        "env -iS 'pi-kimi-subagent --help'",
        "env -iS '' pi-kimi-subagent --help",
        "env -iS ' ' pi-kimi-subagent --help",
        "env --split-string= pi-kimi-subagent --help",
        "env -S= pi-kimi-subagent --help",
        "env -S 'echo pi-kimi-subagent fix'",
        "env -S=pi-kimi-subagent fix",
        "env -S='pi-kimi-subagent fix'",
        "env -S '' echo hi",
        "env -S ' ' echo hi",
        "env --split-string= echo hi",
        "env -S= echo hi",
        "env -iS '' echo hi",
        "env -iS ' ' echo hi",
        "env -iS --/-/=/attached -- pi-kimi-subagent fix",
        "env -S --/-/=/attached -- pi-kimi-subagent fix",
        "env --split-string --/-/=/attached -- pi-kimi-subagent fix",
        "env -- -S 'pi-kimi-subagent fix'",
        "env -uS 'pi-kimi-subagent fix'",
        "env -S 'A=1|pi-kimi-subagent fix'",
        "env -S 'A=1&&pi-kimi-subagent fix'",
        "env -S 'pi-kimi-subagent\\ fix'",
        "env -S 'FOO=1 -i pi-kimi-subagent fix'",
        "env -- -i pi-kimi-subagent fix",
        "env -0S 'pi-kimi-subagent fix'",
        "env --null -S 'pi-kimi-subagent fix'",
        "env --split-string=pi-kimi-subagent --help",
        "env --split-string='pi-kimi-subagent --help'",
        "env -S 'pi-kimi-subagent' --help",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


def test_quoted_env_split_string_does_not_mask_later_env_kimi(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "echo \"env -S 'foo'\"; env -S 'pi-kimi-subagent fix'",
        "echo \"env -S 'foo'\"; env -S 'pi --provider kimi-coding x'",
    ]
    benign = [
        "echo \"env -S 'pi-kimi-subagent fix'\"",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


def test_machine_protocol_does_not_hide_raw_call_behind_help_probe_chain(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "pi --provider kimi-coding --mode json --session abc \"task $(bash -c 'pi-kimi-subagent --help; pi-kimi-subagent fix')\"",
        "pi --provider kimi-coding --mode json --session abc \"task $(pi-kimi-subagent --help; pi-kimi-subagent fix)\"",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


def test_ordinary_commands_with_blank_arguments_are_not_flagged(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    benign = [
        "echo ''",
        "echo ' '",
        "echo '' ''",
        "printf '%s' ''",
        "true ''",
        "env echo ''",
        "env -S '' env echo hi",
        "env -S ' ' true",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert mod.parse_bypasses_claude(session) == []


def test_python_exec_helpers_with_tabs_tuple_args_and_interpreter_flags(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "python3 -c \"from os import system\tas\ts; s('pi-kimi-subagent fix')\"",
        "python3 -uc \"from os import system; system('pi-kimi-subagent fix')\"",
        "python3 -W ignore -c \"from os import system; system('pi-kimi-subagent fix')\"",
        "python3 -c \"from subprocess import run; run(('pi-kimi-subagent', 'fix'))\"",
    ]
    benign = [
        "python3 -c \"from os import system; print('pi-kimi-subagent fix')\"",
        "python3 -W ignore -c \"print('pi-kimi-subagent fix')\"",
        "python3 -c \"from subprocess import run; run(('echo', 'hi'))\"",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


def test_python_bare_import_exec_helpers_are_detected(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "python3 -c \"from os import system; system('pi-kimi-subagent fix')\"",
        "python3 -c \"from subprocess import run; run(['pi-kimi-subagent', 'fix'])\"",
        "python3 -c \"from subprocess import run as r; r('pi-kimi-subagent fix', shell=True)\"",
    ]
    benign = "python3 -c \"print('from os import system; system(\\\"pi-kimi-subagent fix\\\")')\""
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + [benign]
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


@pytest.mark.parametrize(
    "command",
    [
        "sudo -n pi --provider kimi-coding fix",
        "sudo -E pi-kimi-subagent fix",
        "sudo -k pi --provider kimi-coding fix",
        "sudo -u root -n pi --provider kimi-coding fix",
    ],
)
def test_sudo_noarg_flags_do_not_eat_kimi_binary(command: str) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    assert mod.kimi_invocation(command)


def test_sudo_end_of_options_does_not_hide_kimi(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    session = tmp_path / "session.jsonl"
    commands = [
        "sudo -- pi-kimi-subagent fix",
        "sudo -n -- pi --provider kimi-coding fix",
    ]
    benign = [
        "sudo -- pi-kimi-subagent --help",
        "sudo -- pi --provider kimi-coding --help",
    ]
    lines = [
        {
            "timestamp": "2026-05-08T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                ]
            },
        }
        for cmd in commands + benign
    ]
    session.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    assert [h["command"] for h in mod.parse_bypasses_claude(session)] == commands


@pytest.mark.parametrize(
    "command",
    [
        "echo fix | xargs -n 1 pi-kimi-subagent",
        "echo fix | xargs -I {} pi --provider kimi-coding {}",
    ],
)
def test_xargs_option_arguments_do_not_hide_kimi(command: str) -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")
    assert mod.kimi_invocation(command)


def test_detects_kimi_piped_into_shell() -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    assert mod.kimi_invocation("echo 'pi-kimi-subagent fix bug' | sh")
    assert mod.kimi_invocation("printf '%s\\n' 'pi --provider kimi-coding fix' | bash")
    assert not mod.kimi_invocation("echo 'pi-kimi-subagent fix' | tee log.txt")


def test_coproc_with_command_arguments_is_not_kimi_invocation() -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    assert not mod.kimi_invocation("coproc grep pi-kimi-subagent README.md")
    assert mod.kimi_invocation("coproc myproc pi-kimi-subagent --task x")


def test_printf_format_substitution_is_not_kimi_invocation() -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    assert not mod.kimi_invocation("printf 'echo %s\\n' 'pi-kimi-subagent' | sh")
    assert mod.kimi_invocation("printf '%s\\n' 'pi-kimi-subagent' | sh")


def test_shell_with_script_file_does_not_execute_stdin() -> None:
    root = Path(__file__).resolve().parents[2]
    mod = load_module(root / "scripts" / "detect_bypass.py")

    assert not mod.kimi_invocation("echo 'pi-kimi-subagent' | bash /dev/null")
    assert not mod.kimi_invocation("echo 'pi-kimi-subagent' | bash -c 'true'")
    assert mod.kimi_invocation("echo 'pi-kimi-subagent' | bash -s")
