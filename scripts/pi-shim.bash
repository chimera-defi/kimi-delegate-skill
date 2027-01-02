# kimi-delegate pi shim — intercept raw Kimi calls at the shell level
# Source this in your .bashrc or .zshrc: source "$HOME/.local/share/kimi-delegate-pi-shim.sh"

# Fallback: if kimi-delegate binary is broken, use direct path
_KD_DELEGATE_SCRIPT="${KIMI_DELEGATE_SCRIPT:-$HOME/.agents/skills/kimi-delegate/scripts/delegate.py}"

__kd_option_value() {
    local name="$1"; shift
    local args=("$@")
    local i=0
    while [[ $i -lt ${#args[@]} ]]; do
        local arg="${args[$i]}"
        if [[ "$arg" == "$name" && $((i + 1)) -lt ${#args[@]} ]]; then
            echo "${args[$((i + 1))]}"
            return 0
        fi
        if [[ "$arg" == "$name="* ]]; then
            echo "${arg#*=}"
            return 0
        fi
        ((i++))
    done
    return 1
}

__kd_has_option() {
    local name="$1"; shift
    for arg in "$@"; do
        if [[ "$arg" == "$name" || "$arg" == "$name="* ]]; then
            return 0
        fi
    done
    return 1
}

__kd_is_machine_protocol_call() {
    local mode
    mode="$(__kd_option_value --mode "$@" 2>/dev/null || true)"
    if [[ "${mode,,}" == "json" ]]; then
        return 0
    fi
    if __kd_has_option --session "$@"; then
        return 0
    fi
    return 1
}

# Auto-detect repo scale and export PI_KIMI_TIMEOUT for non-intercepted calls
__kd_detect_repo_scale() {
    local repo_root
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null || echo "")
    if [[ -z "$repo_root" ]]; then
        return
    fi
    local mb
    mb=$(du -sm "$repo_root" 2>/dev/null | awk '{print $1}')
    if [[ -z "$mb" ]]; then
        return
    fi
    local current_timeout
    current_timeout="${PI_KIMI_TIMEOUT:-120s}"
    # Remove 's' suffix for comparison
    local current_sec="${current_timeout%s}"

    local target_sec
    if [[ "$mb" -ge 1000 ]]; then
        target_sec=360  # xlarge: 3x default
    elif [[ "$mb" -ge 500 ]]; then
        target_sec=240  # large: 2x default
    else
        target_sec=120  # normal
    fi

    # Only increase, never decrease
    if [[ "$target_sec" -gt "$current_sec" ]]; then
        export PI_KIMI_TIMEOUT="${target_sec}s"
    fi
}

# Run scale detection on shell startup and after every cd
__kd_detect_repo_scale

__kd_launcher_ok() {
    # True when one cmdline token is a skill launcher inside a real skill root
    # (or the installed kimi-delegate wrapper itself). Path mimicry elsewhere
    # on disk must not count, so tokens are realpath-checked against the roots.
    local tok real root root_real
    local roots=("$HOME/.agents/skills/kimi-delegate" "$HOME/.openclaw/skills/kimi-delegate" "$HOME/.codex/skills/kimi-delegate")
    local shim_root
    shim_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)" || shim_root=""
    if [[ -n "$shim_root" && -f "$shim_root/scripts/delegate.py" ]]; then
        roots+=("$shim_root")
    fi
    for tok in "$@"; do
        real="$(readlink -f -- "$tok" 2>/dev/null)" || continue
        [[ -z "$real" ]] && continue
        if [[ -n "${CODEX_HOME:-}" ]]; then
            local ch
            ch="$(readlink -f -- "${CODEX_HOME}" 2>/dev/null)" || ch=""
            if [[ -n "$ch" && ( "$ch" == "$HOME/.codex" || "$ch" == "$HOME/.codex"/* ) ]]; then
                roots+=("$ch/skills/kimi-delegate")
            fi
        fi
        for root in "${roots[@]}"; do
            root_real="$(readlink -f -- "$root" 2>/dev/null)" || continue
            [[ "$real" == "$root_real"/* ]] || continue
            case "$real" in
                */scripts/delegate.py|*/scripts/fallback.py|*/scripts/env_check.py) return 0 ;;
            esac
        done
        local wrapper_real
        wrapper_real="$(readlink -f -- "$HOME/.local/bin/kimi-delegate" 2>/dev/null)" || wrapper_real=""
        if [[ -n "$wrapper_real" && "$real" == "$wrapper_real" ]]; then
            return 0
        fi
    done
    return 1
}

__kd_recursion_ok() {
    # True when an ancestor process actually runs the skill launcher; the
    # KIMI_DELEGATE_ACTIVE env alone is caller-controlled and forging it
    # forwarded raw Kimi calls to the real binary un-intercepted.
    local pid=$$ i cmdline ppid tok
    for i in 1 2 3 4 5 6 7 8; do
        cmdline="$(tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null)"
        while IFS= read -r tok; do
            [[ -z "$tok" ]] && continue
            if __kd_launcher_ok "$tok"; then
                return 0
            fi
        done <<< "$cmdline"
        ppid="$(awk '/^PPid:/{print $2}' "/proc/$pid/status" 2>/dev/null)"
        if [[ -z "$ppid" || "$ppid" == "0" ]]; then
            break
        fi
        pid="$ppid"
    done
    return 1
}

pi() {
    # Recursion guard: forward only when a skill launcher ancestor proves the
    # call comes from inside the delegation chain; otherwise intercept below.
    if [[ -n "${KIMI_DELEGATE_ACTIVE:-}" ]] && __kd_recursion_ok; then
        command pi "$@"
        return $?
    fi

    # Check if this is a Kimi subagent call
    local is_kimi=false
    local task_arg=""
    local in_provider=false
    local provider_val=""
    local has_stdin=false

    for arg in "$@"; do
        if [[ "$in_provider" == true ]]; then
            provider_val="$arg"
            in_provider=false
            if [[ "$provider_val" == "kimi-coding" ]]; then
                is_kimi=true
            fi
        fi
        if [[ "$arg" == "--provider" ]]; then
            in_provider=true
        fi
        if [[ "$arg" == "--provider=kimi-coding" ]]; then
            is_kimi=true
        fi
    done

    # Also detect pi-kimi-subagent direct calls
    if [[ "$1" == "pi-kimi-subagent" || "$1" == *"/pi-kimi-subagent" ]]; then
        is_kimi=true
        shift
        task_arg="$*"
    fi

    # Also detect if the command itself is pi-kimi-subagent (not pi with --provider)
    if [[ "$(basename "$1" 2>/dev/null)" == "pi-kimi-subagent" ]]; then
        is_kimi=true
        shift
        task_arg="$*"
    fi

    if [[ "$is_kimi" == true ]]; then
        # Preserve native pi JSON/session protocol runs (e.g. takopi runner).
        if __kd_is_machine_protocol_call "$@"; then
            command pi "$@"
            return $?
        fi

        # Try to extract the actual prompt/task from the arguments
        if [[ -z "$task_arg" ]]; then
            # Look for quoted string or last positional arg
            for arg in "$@"; do
                if [[ "$arg" == --print=* ]]; then
                    task_arg="${arg#--print=}"
                elif [[ "$arg" != --* && "$arg" != "pi" && "$arg" != "pi-kimi-subagent" ]]; then
                    task_arg="$arg"
                fi
            done
        fi

        # If still no task arg, read from stdin (handles: cat <<'EOF' | pi-kimi-subagent)
        if [[ -z "$task_arg" && ! -t 0 ]]; then
            task_arg=$(cat)
            has_stdin=true
        fi

        if [[ -n "$task_arg" ]]; then
            echo "[kimi-delegate] Intercepted raw pi call → routing through kd" >&2
            # Strip surrounding quotes if present
            task_arg="${task_arg%\"}"
            task_arg="${task_arg#\"}"
            task_arg="${task_arg%\'}"
            task_arg="${task_arg#\'}"
            if command -v kimi-delegate >/dev/null 2>&1; then
                if [[ "$has_stdin" == true ]]; then
                    echo "$task_arg" | kimi-delegate --task -
                else
                    KIMI_DELEGATE_TASK="$task_arg" kimi-delegate --task -
                fi
            else
                if [[ "$has_stdin" == true ]]; then
                    echo "$task_arg" | python3 "$_KD_DELEGATE_SCRIPT" --task -
                else
                    KIMI_DELEGATE_TASK="$task_arg" python3 "$_KD_DELEGATE_SCRIPT" --task -
                fi
            fi
            return $?
        else
            echo "[kimi-delegate] Intercepted raw pi call but could not extract task. Pass explicitly:" >&2
            echo "  kd --task \"...\"" >&2
            return 2
        fi
    fi

    # Not a Kimi call — forward to real pi binary
    command pi "$@"
}

# Also intercept pi-kimi-subagent if called directly
pi-kimi-subagent() {
    # Recursion guard: forward only when a skill launcher ancestor proves the
    # call comes from inside the delegation chain; otherwise intercept below.
    if [[ -n "${KIMI_DELEGATE_ACTIVE:-}" ]] && __kd_recursion_ok; then
        command pi-kimi-subagent "$@"
        return $?
    fi

    echo "[kimi-delegate] Intercepted pi-kimi-subagent → routing through kd" >&2
    local task_arg="$*"
    local has_stdin=false

    # If no positional args, read from stdin
    if [[ -z "$task_arg" && ! -t 0 ]]; then
        task_arg=$(cat)
        has_stdin=true
    fi

    # Strip surrounding quotes
    task_arg="${task_arg%\"}"
    task_arg="${task_arg#\"}"
    task_arg="${task_arg%\'}"
    task_arg="${task_arg#\'}"
    if [[ -n "$task_arg" ]]; then
        if command -v kimi-delegate >/dev/null 2>&1; then
            if [[ "$has_stdin" == true ]]; then
                echo "$task_arg" | kimi-delegate --task -
            else
                KIMI_DELEGATE_TASK="$task_arg" kimi-delegate --task -
            fi
        else
            if [[ "$has_stdin" == true ]]; then
                echo "$task_arg" | python3 "$_KD_DELEGATE_SCRIPT" --task -
            else
                KIMI_DELEGATE_TASK="$task_arg" python3 "$_KD_DELEGATE_SCRIPT" --task -
            fi
        fi
    else
        echo "[kimi-delegate] No task provided. Usage: kd --task \"...\"" >&2
        return 2
    fi
}
