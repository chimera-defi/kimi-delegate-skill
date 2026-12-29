# Review: 1ff201cd4f..HEAD (lane/rv-bugs-kimi-delegate-skill-1e27e4-swarm)

Commits reviewed: c32885b, 5b7d5d6, 1e99cf5, a33c684, 8dde727 (HEAD 8dde727f66658f3ec98a83c663861b9f54a0be27).
All five claim security fixes; each bug was reproduced on base 1ff201cd4f and gone at HEAD. No new tests were added in any commit, so bugs were shown on base by running the changed behaviour directly.

## Per-commit findings

c32885b fix(detect): ignore a help probe chained after any command — WORKS.
Old vs new detector grid (uv run --with pytest python grid_e2e.py over 29 commands): every changed case is a chain whose only kimi segments are help probes, e.g. `echo hi; pi-kimi-subagent --help` base=BYPASS head=skip(fp); `cat x && pi-kimi-subagent --help` same; `ls | pi-kimi-subagent --help` same; `sh -c 'pi-kimi-subagent --help'` same; `kd --task foo; pi-kimi-subagent --help` same. Real bypasses unchanged BYPASS in both, e.g. `pi --provider kimi-coding do it`, `pi-kimi-subagent --help; pi --provider kimi-coding real task`, `pi-kimi-subagent --help && pi-kimi-subagent --version`, `pi-kimi-subagent --help | pi --provider kimi-coding x`. No bypass masked; no false-negative regression found in 29-case grid plus 9-case regression grid (quoted kimi names, sudo chains, multiple probes before a real call all unchanged).

5b7d5d6 fix(security): refuse a symlinked hooks dir before resolving it away — WORKS.
Repo with .git/hooks -> realhooks: base resolve followed it and install wrote realhooks/pre-commit (status installed); head resolve=None status=unsafe_symlink_hooks_dir action=skipped, realhooks left empty. Command: python3 loading scripts/install_git_hooks.py per tree in a scratch repo.

1e99cf5 fix(security): never follow symlinked or directory backup targets in setup — WORKS.
Sandbox HOME runs of scripts/setup.sh: (a) $BIN_DIR/pi.real symlink->dir: base `mv` moved the real pi INTO the attacker dir (trapdir gained pi, exit 0); head mv -fT replaced the symlink with a regular backup file, trapdir untouched. (b) pi.real real directory: base moved pi into pi.real/ and continued exit 0; head mv -fT failed, set -e aborted exit 1 (refused). (c) pre-existing real dir $HOME/.agents/skills/kimi-delegate: base ln -sfn linked inside it; head ln -sfnT refused exit 1. Normal reinstall (symlink targets) still exit 0 with correct links.

a33c684 fix(security): fail closed when the bypass gate detector errors — WORKS.
Old vs new generated hook scripts (basehook.sh/headhook.sh from hook_script) run in a scratch repo with a fake detector exiting 0: empty output base exit=0 (gate passed) head exit=1 "bypass gate: detector failed"; garbage traceback base exit=0 head exit=1. clean ("No raw Kimi bypasses detected..."), bypass (header + "Raw Kimi calls (bypassing wrapper): 2" -> both block, count grep works), truncated-success, and header+weird count "2x" all unchanged (block/pass as before). Detector hard crash (exit 3) already killed the hook via set -e on both.

8dde727 fix(security): refuse report outputs under symlinked parent dirs — WORKS for the tested paths.
detect_bypass.py --output /tmp/.../linkdir/realout/report.json with linkdir->real: base exit=0 wrote real/realout/report.json through the symlink; head exit=1 "Cannot open bypass report: symlinked parent". install_git_hooks.py --output same shape: base wrote real/hooks-report.json exit 0; head exit=1 refused. Existing test test_bypass_cli_rejects_output_symlink (output itself symlink) passes both trees.

Tests: base tree green on the touched files (uv run --with pytest python -m pytest scripts/tests/test_detect_bypass.py scripts/tests/test_install_git_hooks.py scripts/tests/test_setup_sh.py scripts/tests/test_detect_bypass_cli.py -q -> 60+8 passed at base, same at HEAD). So no test regressions; the new behaviours are untested by the suite (no new tests landed).

## Defects left (verdict fix)

1. Gate fail-open on grep without -P (a33c684 area, line scripts/install_git_hooks.py:38 in hook_script): BYPASS_COUNT=$(... grep -oP ... || echo "0"). With a grep lacking -P (exit 2, e.g. BSD/BusyBox), `|| echo "0"` masks the failure: detector reporting 2 bypasses, PATH=/tmp/fakebin (grep without -P) bash headhook.sh -> "grep: invalid option", exit 0, commit allowed. Command run: PATH=/tmp/fakebin:$PATH bash /tmp/rv/headhook_g.sh in a repo whose detector printed the bypass header. Fix: parse the count portably (sed -nE) and default only on empty output, not on tool failure, or check grep's exit status.
2. Symlinked ancestors of the hooks dir still followed (5b7d5d6 incomplete). core.hooksPath=/tmp/.../linkdir/hooks with linkdir->real: both base and head resolve_hooks_dir returned the unresolved path and install wrote real/hooks/pre-commit through the symlinked parent (status installed). Command: scratch repo git config core.hooksPath <symlinkdir>/hooks; install per tree. Same class 8dde727 closed for report outputs; hooks writes remain followable.
3. Silent ungated skip on symlinked core.hooksPath (5b7d5d6 mislabel). core.hooksPath -> symlinked dir: resolve_hooks_dir None and repo/.git/hooks not a symlink, so install_hook returns status no_git action skipped with exit 0 overall — repo left without the gate, attacker-triggerable, indistinguishable from a non-git repo. Command: same scratch repo, head install printed {'status':'no_git','action':'skipped'}.
4. Minor: relative --output (e.g. report.json run from a symlinked cwd) skips ancestor checks because Path(".").parents is empty and "." is not a symlink; head wrote report.json through the cwd symlink exit 0. Edge only; TOCTOU between the is_symlink walk and os.open also remains for parents (O_NOFOLLOW covers only the final component).

Not run: whole suite via boxrun (boxrun not installed on this host: command -v boxrun empty, uvx boxrun "No solution found"); full pytest locally per host rules. Targeted files only, as named above. No address/host/user/key names added by any diff; commit trailers match AGENTS.md format.
