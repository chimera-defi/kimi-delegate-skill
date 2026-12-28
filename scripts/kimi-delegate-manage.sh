#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

EXTRAS="${DELEGATE_EXTRAS_DIR:-$HOME/.claude/skills/delegate-skill/delegate-extras/kimi}"

require_extras() {
  if [ ! -x "$1" ]; then
    echo "error: delegate-extras tool not found: $1" >&2
    echo "hint: install/update the delegate-skill router → bash ~/.claude/skills/delegate-skill/setup.sh" >&2
    exit 3
  fi
}

usage() {
  cat <<'USAGE'
usage: ./scripts/kimi-delegate-manage.sh <command>

commands:
  setup             Install local skill links, command wrapper, and shell aliases
  check             Pre-flight env check (pi, codex, auth, repo scale)
  bypass            Detect raw Kimi calls that bypass the skill wrapper
  tune              Analyze telemetry and suggest timeout threshold tuning
  interactive|i     Interactive envelope builder
  dashboard         Generate HTML telemetry dashboard
  session-nudge     Print session-start nudge if bypass rate is high
  ci-gate           CI gate: fail if bypass rate exceeds threshold
  workspace-install Install skill + doc block across workspace repos
  workspace-audit   Audit workspace adoption
  usage-audit       Audit real usage across workspace repos
  workspace-sync    Install + compliance audit + usage audit + bypass audit
  shim              Install pi shell shim (intercepts raw Kimi calls)
  unshim            Remove pi shell shim
  git-hook          Install pre-commit hooks across workspace repos
  telemetry         Summarize recent telemetry
USAGE
}

cmd="${1:-}"
if [[ $# -gt 0 ]]; then
  shift
fi

case "$cmd" in
  setup)
    exec "$SCRIPT_DIR/setup.sh" "$@"
    ;;
  session-nudge|nudge)
    require_extras "$EXTRAS/session_nudge.py"
    exec "$EXTRAS/session_nudge.py" "$@"
    ;;
  ci-gate)
    require_extras "$EXTRAS/ci_gate.py"
    exec "$EXTRAS/ci_gate.py" "$@"
    ;;
  check)
    exec "$SCRIPT_DIR/env_check.py" "$@"
    ;;
  bypass)
    exec "$SCRIPT_DIR/detect_bypass.py" "$@"
    ;;
  tune)
    require_extras "$EXTRAS/tune_timeouts.py"
    exec "$EXTRAS/tune_timeouts.py" "$@"
    ;;
  interactive|i)
    require_extras "$EXTRAS/interactive.py"
    exec "$EXTRAS/interactive.py" "$@"
    ;;
  dashboard)
    require_extras "$EXTRAS/generate_dashboard.py"
    exec "$EXTRAS/generate_dashboard.py" "$@"
    ;;
  workspace-install)
    require_extras "$EXTRAS/install_workspace_skill.py"
    exec "$EXTRAS/install_workspace_skill.py" "$@"
    ;;
  workspace-audit)
    require_extras "$EXTRAS/audit_workspace_skills.py"
    exec "$EXTRAS/audit_workspace_skills.py" "$@"
    ;;
  usage-audit)
    require_extras "$EXTRAS/audit_workspace_usage.py"
    exec "$EXTRAS/audit_workspace_usage.py" "$@"
    ;;
  workspace-sync)
    WORKSPACE_ROOT="${KIMI_DELEGATE_WORKSPACE_ROOT:-/root/.openclaw/workspace/dev}"
    OUT_DIR="$SCRIPT_DIR/../artifacts/kimi-delegate"
    STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
    INSTALL_OUT="$OUT_DIR/workspace-install-$STAMP.json"
    AUDIT_OUT="$OUT_DIR/workspace-audit-$STAMP.json"
    USAGE_OUT="$OUT_DIR/workspace-usage-30d-$STAMP.json"
    BYPASS_OUT="$OUT_DIR/workspace-bypass-30d-$STAMP.json"
    HOOKS_OUT="$OUT_DIR/workspace-hooks-$STAMP.json"

    require_extras "$EXTRAS/install_workspace_skill.py"
    require_extras "$EXTRAS/audit_workspace_skills.py"
    require_extras "$EXTRAS/audit_workspace_usage.py"

    mkdir -p "$OUT_DIR"

    "$EXTRAS/install_workspace_skill.py" --workspace-root "$WORKSPACE_ROOT" >"$INSTALL_OUT"
    "$EXTRAS/audit_workspace_skills.py" --workspace-root "$WORKSPACE_ROOT" --output "$AUDIT_OUT" >/dev/null
    "$EXTRAS/audit_workspace_usage.py" --workspace-root "$WORKSPACE_ROOT" --days 30 --output "$USAGE_OUT" >/dev/null
    "$SCRIPT_DIR/detect_bypass.py" --workspace-root "$WORKSPACE_ROOT" --days 30 --output "$BYPASS_OUT" >/dev/null
    "$SCRIPT_DIR/install_git_hooks.py" --workspace-root "$WORKSPACE_ROOT" --output "$HOOKS_OUT" >/dev/null

    if command -v jq >/dev/null 2>&1; then
      repo_count="$(jq -r '.repo_count' "$AUDIT_OUT")"
      compliant_count="$(jq -r '.fully_compliant' "$AUDIT_OUT")"
      delegate_activity_repos="$(jq -r '.overall.repos_with_delegate_activity' "$USAGE_OUT")"
      telemetry_events="$(jq -r '.overall.telemetry_events' "$USAGE_OUT")"
      bypass_rate="$(jq -r '.overall.bypass_rate_pct' "$USAGE_OUT")"
      hooks_installed="$(jq -r '.installed' "$HOOKS_OUT")"
      hooks_already="$(jq -r '.already_installed' "$HOOKS_OUT")"
      hooks_skipped="$(jq -r '.skipped_no_git' "$HOOKS_OUT")"
    else
      repo_count="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["repo_count"])' "$AUDIT_OUT")"
      compliant_count="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["fully_compliant"])' "$AUDIT_OUT")"
      delegate_activity_repos="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["overall"]["repos_with_delegate_activity"])' "$USAGE_OUT")"
      telemetry_events="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["overall"]["telemetry_events"])' "$USAGE_OUT")"
      bypass_rate="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["overall"]["bypass_rate_pct"])' "$USAGE_OUT")"
      hooks_installed="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["installed"])' "$HOOKS_OUT")"
      hooks_already="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["already_installed"])' "$HOOKS_OUT")"
      hooks_skipped="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["skipped_no_git"])' "$HOOKS_OUT")"
    fi

    echo "workspace-sync summary"
    echo "  workspace_root: $WORKSPACE_ROOT"
    echo "  compliance: $compliant_count/$repo_count"
    echo "  delegate_activity_repos: $delegate_activity_repos"
    echo "  telemetry_events: $telemetry_events"
    echo "  bypass_rate_pct: $bypass_rate"
    echo "  hooks(installed/already/skipped): $hooks_installed/$hooks_already/$hooks_skipped"
    echo "  install_report: $INSTALL_OUT"
    echo "  audit_report:   $AUDIT_OUT"
    echo "  usage_report:   $USAGE_OUT"
    echo "  bypass_report:  $BYPASS_OUT"
    echo "  hooks_report:   $HOOKS_OUT"

    if [[ "$compliant_count" != "$repo_count" ]]; then
      echo "workspace-sync failed: non-compliant repos remain" >&2
      exit 1
    fi
    ;;
  shim)
    SHIM_SOURCE="$SCRIPT_DIR/pi-shim.bash"
    SHIM_TARGET="$HOME/.local/share/kimi-delegate-pi-shim.sh"
    mkdir -p "$(dirname "$SHIM_TARGET")"
    tmp_shim="$(mktemp "$SHIM_TARGET.XXXXXX")"
    cp "$SHIM_SOURCE" "$tmp_shim"
    chmod 644 "$tmp_shim"
    mv -fT "$tmp_shim" "$SHIM_TARGET"
    echo "pi shim installed to $SHIM_TARGET"
    echo "Add this to your shell rc:"
    echo "  source \"$SHIM_TARGET\""
    ;;
  unshim)
    SHIM_TARGET="$HOME/.local/share/kimi-delegate-pi-shim.sh"
    if [ -f "$SHIM_TARGET" ]; then
      rm "$SHIM_TARGET"
      echo "pi shim removed from $SHIM_TARGET"
    else
      echo "pi shim not found at $SHIM_TARGET"
    fi
    ;;
  git-hook)
    exec "$SCRIPT_DIR/install_git_hooks.py" "$@"
    ;;
  telemetry)
    exec "$SCRIPT_DIR/kimi_delegate_telemetry.py" summary "$@"
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
