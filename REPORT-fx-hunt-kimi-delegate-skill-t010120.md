# Fix report — hunt-kimi-delegate-skill-t010120

Branch: `lane/fx-hunt-kimi-delegate-skill-t010120-swarm` (worktree).

## Merges
- `lane/hunt-kimi-delegate-skill-t010120-swarm` -> fast-forward to `aac73d6`
- `lane/rv-hunt-kimi-delegate-skill-t010120-swarm` -> fast-forward to `206c0ec` (adds REPORT only)
- `main` -> already up to date (`970b55f` merge of rv-trainpr)

## Finding fixed
Review verdict: relative-path launcher regression from `5af2cfc`. Both recursion guards matched only absolute `*/scripts/delegate.py` (and siblings), so a parent process running `python3 scripts/delegate.py` (README Quick Start form) was not recognized; wrapper/shim intercepted and double-delegated instead of forwarding.

Fix (`14ec047`):
- `scripts/pi-wrapper-binary.py`: `_is_launcher_token` accepts exact relative tokens `scripts/delegate.py`, `scripts/fallback.py`, `scripts/env_check.py`, `kimi-delegate` and their `/`-prefixed forms, in addition to absolute paths.
- `scripts/pi-shim.bash`: `__kd_recursion_ok` `case` matches the same relative and absolute tokens.
- `scripts/tests/test_pi_wrapper_binary.py`: added `test_relative_launcher_ancestor_forwarded_to_real_pi` (wrapper forwards to REAL with relative `scripts/delegate.py` ancestor) and `test_shim_relative_launcher_ancestor_forwarded_to_real_pi` (shim forwards to REAL with relative ancestor).

## Tests
Pass: `uvx pytest scripts/tests/test_pi_wrapper_binary.py -q -p no:cacheprovider` -> 9 passed (7 existing + 2 new relative-launcher tests). The new tests cover relative-path launcher recognition only for the single-token form `scripts/delegate.py`; they do not cover other relative spellings such as `./scripts/delegate.py` (already covered by suffix match), `cd scripts && python delegate.py`, or a full end-to-end delegate run.
Pass (pre-existing, run by reviewer not rerun here): 5-file pytest command below.

## Not run
- Full suite via `boxrun` (not installed on this host).
- `scripts/tests/test_detect_bypass.py`, `test_detect_bypass_cli.py`, `test_install_git_hooks.py`, `test_setup_sh.py` were not modified or rerun in this fix.
- `/tmp/repro_wrapper.py` and `/tmp/repro_shim.sh` were absent on this host.
- Python tests ran via `uvx pytest` because the repo has no `pyproject.toml`/`uv.lock`; no lockfile was added.
