# Bug hunt: scripts/detect_bypass.py

Module with most changes in the last day: `scripts/detect_bypass.py` (21 commits' worth; next `scripts/tests/test_detect_bypass.py` at 15). No existing fix for the coproc class existed (`git log -S coproc --all` empty; lane branches had only sudo/flag fixes already merged at 81c30ee).

## Bug found
`coproc`-wrapped raw Kimi invocations were missed by `kimi_invocation`: `coproc pi-kimi-subagent fix`, `coproc NAME pi-kimi-subagent fix`, `coproc bash -c 'pi-kimi-subagent fix'` all returned False (no bypass reported), while the command really executes the binary.

Reproduced end to end before the fix: stub `/tmp/bin/pi-kimi-subagent` appending to a marker file; `PATH=/tmp/bin:$PATH bash -c 'coproc pi-kimi-subagent fix it'` wrote `RAN:/tmp/bin/pi-kimi-subagent:fix it`, while `detect_bypass.kimi_invocation("coproc pi-kimi-subagent fix it")` was False (same for `coproc X ...` and `coproc bash -c '...'`).

## Fix
Commit `1de2e5d` — `fix(detect): catch coproc-wrapped raw kimi invocations [Agent: PrimeIntellect/INTELLECT-4-free]` on branch `lane/hunt-kimi-delegate-skill-t010212-swarm` (worktree only, no merge/push). Adds `coproc` to the wrapper-prefix sets in `scripts/detect_bypass.py`: `_WRAP_START` (covers `KIMI_SEG_RE`/`_WRAP_ONLY_RE`), `_is_help_probe` strip loop (with the existing `not_bin` guard, so `coproc pi-kimi-subagent --help` stays a probe), `_SHELL_C_RE` and `_CMD_WRAP_PREFIX` (so `coproc bash -c '...'` unwraps). One test added in `scripts/tests/test_detect_bypass.py` (`test_coproc_wrapped_kimi_is_detected`, 3 parametrized cases).

## Proof
- `uvx pytest scripts/tests/test_detect_bypass.py scripts/tests/test_detect_bypass_cli.py -q -p no:cacheprovider` → 100 passed (97 before the new test; all pre-existing 91 in test_detect_bypass.py still pass). The test asserts `kimi_invocation(cmd)` True and `is_false_positive_command(cmd)` False for the three coproc forms; it does NOT cover the session-file parse path or the CLI report rendering.
- Gates re-checked by hand: `_help_probe_without_raw("coproc pi-kimi-subagent --task x")` False, `_machine_protocol_command` False, so `parse_bypasses_claude`/`parse_bypasses_codex` would report it.
- Post-fix probe sweep: all previously-detected forms unchanged (no regressions); help probes still exempt (`coproc pi-kimi-subagent --help` → probe True).
- Not run: the full suite (`boxrun . 'uv run --frozen python -m pytest tests -q -n 8 -p no:cacheprovider'` deliberately not used; only the two detect test files were run, by name). No lint/typecheck command exists for this file in the repo's scripts (repo retired; `python3 -m pytest scripts/tests -q` per AGENTS.md could not run bare pytest locally — pytest is absent, used `uvx pytest` on the named files instead).

## Left (not fixed, one-bug scope)
Still undetected raw-invocation shapes probed but not fixed: variable indirection (`X=pi-kimi-subagent; $X fix`, `cmd='pi-kimi-subagent fix'; $cmd`), alias (`alias k='pi-kimi-subagent'; k fix`), function define+call (`f() { pi-kimi-subagent fix; }; f`, `function f {...}; f`), `case x in x) pi-kimi-subagent fix;; esac`, `coproc`-adjacent `builtin`/`source`/`.` prefixes. Known accepted false-positive shape unchanged: `sudo -u cat pi-kimi-subagent fix` still flags (pre-existing).
