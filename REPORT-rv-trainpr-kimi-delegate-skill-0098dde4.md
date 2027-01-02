# Review: lane/rv-trainpr-kimi-delegate-skill-0098dde4-swarm, 26e9d7655c..HEAD (reviewed through 198460b)

Asked thing done: yes. The batch's five code changes work; I found and fixed one detector gap left by 15c519b.
- c3ab261 hook fail-closed: old/new grid on scratch repos changed only unsafe cases exit 0->1 (unsafe_symlink_hooks_dir, unsafe_symlink, hook_unreadable, hook_replace_failed); normal, git_error, dry-run unchanged.
- aee50ac mimicry guard: evil /tmp/.../scripts/delegate.py ancestor forwards to REAL on base, intercepted to KD at HEAD; shim __kd_launcher_ok and both relative-launcher tests pass.
- 15c519b bare imports: base parse misses all 3 new-test commands; new test fails 3/3 on base, passes at HEAD. Old/new parse grid: only false->true for real invocations (bare system/run/Popen aliases, star import, multiline import).
- eb6fa43 depth guard: new marker-lost test fails on base (KD) and passes at HEAD; symlinked-home wrapper test fails on base (helper absent) and passes at HEAD.
- 3f228ee env -S=: GNU env 9.1 `env -S=pi-kimi-subagent fix` tries command `fix`, not pi-kimi-subagent; moving it to benign is correct.
- 198460b (my fix): 15c519b's `partition(" as ")` missed valid tab-separated aliases and mis-parsed comments containing `as`; now regex-parsed, tab/comment/star/multiline grid passes and whole test files pass. No new test added.
- Residual observation: caller-controlled HOME can relocate standard roots; guard already trusts spoofable argv tokens (as tests do), not treated as a new defect.
Tests run: `uv run --with pytest python -m pytest scripts/tests/test_detect_bypass.py scripts/tests/test_detect_bypass_cli.py scripts/tests/test_pi_shim.py scripts/tests/test_pi_wrapper_binary.py scripts/tests/test_install_git_hooks.py -q -p no:cacheprovider` -> 115 passed. Also py_compile/bash -n, old/new parse grids, hook grid, mimicry/fake-HOME repros, and 3 new tests on base tree -> 3 failed.
Not run: whole suite via boxrun (boxrun not installed), public export check (no such tool found in checkout/home usual dirs), other suite files. Report file from c8a8456 was dropped by eb4551e (note only).
Diff adds no host/address/key names; adds user/path names: /root prefix check, ~/.agents, ~/.openclaw, ~/.codex, ~/.local/bin/kimi-delegate, /tmp, /var/tmp, /dev/shm.
VERDICT: land, one detector alias-parse defect fixed at 198460b; commands above.
