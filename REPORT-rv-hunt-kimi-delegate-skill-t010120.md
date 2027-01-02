Branch: lane/rv-hunt-kimi-delegate-skill-t010120-swarm, reviewed e99cdb184b..aac73d689ff1b104133c36dc46cc81264d152d55.
Asked thing: all five claimed fixes are present and work, but 5af2cfc regresses a documented relative launcher invocation.
Defect (leave): pi-wrapper-binary.py `_ancestor_is_skill_launcher` requires token.endswith("/scripts/delegate.py") and pi-shim.bash requires `== */scripts/delegate.py`; a parent `python3 scripts/delegate.py` (README:25 form, no leading slash) is no longer recognized. Wrapper/shim then intercept and double-delegate instead of forwarding.
Repro: `python3 /tmp/repro_wrapper.py` -> old relative-launcher REAL, new KD; `/tmp/repro_shim.sh` -> old relative-parent REAL, new intercept. Abs-launcher works in both.
Base check: new detect_bypass tests fail 3/84 on e99; new pi-wrapper tests pass 7/7 on e99, but old wrapper with KIMI_DELEGATE_ACTIVE=1 forwards `--provider kimi-coding` to REAL while new calls KD.
Hook: broken .git old rc0 status no_git, new rc1 status git_error (manual --workspace-root run).
Grid old vs new (e99 vs HEAD) on generated env -S/--split-string/quoted-decoy/chained-help/protocol cases: parse changes only false->true for real invocations (env -S/-iS/-uS, --split-string= blank, quoted decoy followed by real env, help-probe chain masking raw call); no true->false in parse.
Tests run (whole files): python3 -m pytest scripts/tests/test_detect_bypass.py scripts/tests/test_detect_bypass_cli.py scripts/tests/test_pi_wrapper_binary.py scripts/tests/test_install_git_hooks.py scripts/tests/test_setup_sh.py -q -p no:cacheprovider -> 112 passed.
Not run: full suite via boxrun (boxrun not installed on host). test_pi_wrapper_binary only covers absolute launcher via bash -c, not relative paths; no pi-shim recursion test.
Missing report note: cdefa71 added REPORT-rv-trainpr...md, c24fe52 removed it; not used for verdict.
Diff adds no address, host, user or key file names.
VERDICT: fix, relative-path launcher regression in 5af2cfc left unfixed; commands: pytest 5 files above, /tmp/repro_wrapper.py, /tmp/repro_shim.sh, old/new parse-grid, hook broken-.git run.
