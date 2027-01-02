# REPORT: sec-kimi-delegate-skill-t010123-swarm

Security pass over the kimi-delegate checkout (branch lane/sec-kimi-delegate-skill-t010123-swarm, base 970b55f).
Scope: scripts that handle secrets, files, shell commands, network input, permissions. Each flaw below was reproduced on base before fixing.

## Flaw 1 — hook installer exits 0 when a repo is skipped unsafe (fail-open gate install)

Reproduced on base: scratch repo with `core.hooksPath` -> symlinked dir, and a second repo whose `.git/hooks/pre-commit` is a symlink.
`python3 scripts/install_git_hooks.py --workspace-root ...` printed `status: unsafe_symlink_hooks_dir` / `unsafe_symlink`, `action: skipped`, **exit 0** — repo left without the bypass gate, indistinguishable from success; `workspace-sync` (set -e) kept going.

Fix commit **88463cb** `fix(sec): fail closed when hook install skips an unsafe repo`: `main()` now returns 1 for statuses git_error / unsafe_symlink_hooks_dir / unsafe_symlink / hook_unreadable / hook_replace_failed; legit skips (no_git, already_installed, dry_run) stay 0.

Proof: same scratch repos after fix -> exit 1 both cases; `uv run --with pytest python -m pytest scripts/tests/test_install_git_hooks.py -q` -> 13 passed (unchanged).

Prior-lane defects from review-rv-bugs-kimi-delegate-skill-1e27e4.md re-checked at HEAD: #1 grep -P count parsing already fixed by 77ff5c0 (sed parse, fail-closed on malformed); #2 symlinked ancestors of hooks dir already refused (2c5bdf1/036cea6, reproduced unsafe_symlink_hooks_dir not installed); #4 report outputs opened without symlink races via open_secure_output (88af9d2). #3 was this flaw 1 — unfixed until 88463cb.

## Flaw 2 — forgeable recursion guard forwarded raw Kimi calls un-intercepted

Reproduced on base: ancestor process merely *named* `/tmp/rv123/evil/scripts/delegate.py` (attacker-planted, noop content) plus forged `KIMI_DELEGATE_ACTIVE=1` made `scripts/pi-wrapper-binary.py pi --provider kimi-coding do-it-task` **forward the raw call to the real pi** (`FORWARDED:pi --provider kimi-coding do-it-task` in the fake real-binary log) — routing/telemetry/fallback skipped. Cause: `_ancestor_is_skill_launcher` matched any token `endswith("/scripts/delegate.py")` etc.; same pattern in `pi-shim.bash __kd_recursion_ok` (`*/scripts/delegate.py`).

Fix commit **9ac1217** `fix(sec): stop launcher-path mimicry in wrapper recursion guards`: python guard requires the token's realpath to sit inside a real skill root (wrapper-relative when under scripts/, plus ~/.agents|~/.openclaw|~/.codex skills/kimi-delegate, CODEX_HOME only under ~/.codex or /root and not in /tmp,/var/tmp,/dev/shm) for the three launcher suffixes, and the installed `~/.local/bin/kimi-delegate` exactly; bash shim does the same via readlink -f roots incl. the sourcing shim's own skill root.

Proof after fix: evil-mimicry ancestor -> wrapper intercepts (`Intercepted raw pi call -> routing through kd`, rc 126 no-forward, forward log empty) and shim `__kd_recursion_ok` -> EVIL_FALSE; legit launcher ancestor (skill-root `scripts/delegate.py` as argv token, exported ACTIVE=1) -> `FORWARDED:pi --provider kimi-coding legit-task` and shim LEGIT_TRUE; `uv run --with pytest python -m pytest scripts/tests/test_pi_wrapper_binary.py -q` -> 7 passed; test_setup_sh/test_detect_bypass/test_edge_cases 103 passed together; test_env_check* + test_delegate_pure_fns 69 passed; test_py_compile 1 passed.

## Observed, not changed

- `repo_scan.iter_workspace_repos` skips symlinked workspace children / `.worktrees` entries silently (exit 0, no result entry); inside-root symlinks only duplicate already-discovered repos and outside-root ones are outside the workspace, so no ungated in-workspace repo reproduced from it.
- `pi-wrapper-binary.py` machine-protocol passthrough (`--mode json` / `--session`) forwards un-intercepted by design (README troubleshooting: structured pi stream calls pass through); detector exempts the same shapes.
- TOCTOU between path checks and mkdir/open in telemetry/history writers remains for swapped parents (O_NOFOLLOW covers only final components); not reproduced deterministically, left alone per brief.

## Not run

Full suite via boxrun (not installed on this host; host rules forbid full local suites). Targeted files only, named above per command. No lint/typecheck command exists for this repo beyond pytest; ruff absent.

VERDICT: fix — two reproduced fail-open/bypass flaws fixed and committed (88463cb, 9ac1217); no unrequested checks added; branch local, nothing merged or pushed.
