# shellcheck shell=bash
# Alps CC Harness - hooks/common.sh: harness-daemon IPC and stdin parsing.
# Sourced by scripts/hooks/common.sh; relies on _HARNESS_PLUGIN_ROOT / _COMMON_SH_DIR.

# Return secure per-user, per-plugin-root AF_UNIX socket path (respecting HARNESS_DAEMON_SOCK).
# The 8-hex plugin-root hash matches harness_core.plugin_root_hash(): a plugin update gets a fresh daemon.
harness_daemon_socket_path() {
  if [ -n "${HARNESS_DAEMON_SOCK:-}" ]; then
    printf '%s\n' "$HARNESS_DAEMON_SOCK"
  else
    local root_hash
    root_hash="$(printf '%s' "$_HARNESS_PLUGIN_ROOT" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-8)"
    printf '/tmp/alps-cc-hd-%s-%s/d.sock\n' "$(id -u)" "$root_hash"
  fi
}

# Return 0 when socket path and parent dir pass UID, non-symlink, and strict 0700 checks.
harness_is_safe_daemon_socket() {
  local sock="${1:-}"
  [ -n "$sock" ] || return 1
  local sock_dir
  sock_dir="$(dirname "$sock")"
  [ -n "$sock_dir" ] || return 1
  [ ! -L "$sock_dir" ] && [ -d "$sock_dir" ] && [ -O "$sock_dir" ] || return 1
  local dir_mode
  dir_mode="$(stat -c '%a' "$sock_dir" 2>/dev/null || stat -f '%Lp' "$sock_dir" 2>/dev/null || true)"
  [[ "$dir_mode" =~ ^[0-7]+$ ]] || return 1
  [ "$(( 8#$dir_mode & 8#077 ))" -eq 0 ] || return 1
  [ ! -L "$sock" ] && [ -S "$sock" ] && [ -O "$sock" ] || return 1
  local sock_mode
  sock_mode="$(stat -c '%a' "$sock" 2>/dev/null || stat -f '%Lp' "$sock" 2>/dev/null || true)"
  [[ "$sock_mode" =~ ^[0-7]+$ ]] || return 1
  [ "$(( 8#$sock_mode & 8#077 ))" -eq 0 ] || return 1
  return 0
}

# Ensure the background harness-daemon is running when auto-start is enabled.
# Returns 0 if a safe, healthy socket is ready; 1 otherwise.
harness_ensure_daemon() {
  if [ "${HARNESS_DISABLE_DAEMON:-0}" = "1" ] || [ "${HARNESS_AUTO_START_DAEMON:-1}" != "1" ]; then
    return 1
  fi
  local sock="${1:-$(harness_daemon_socket_path)}"
  local mode="${2:-normal}"

  if [ "$mode" != "recover" ] && harness_is_safe_daemon_socket "$sock"; then
    return 0
  fi

  [ -n "$sock" ] && [ ! -L "$sock" ] || return 1
  if [ -e "$sock" ] && [ ! -O "$sock" ]; then
    return 1
  fi

  local sock_dir
  sock_dir="$(dirname "$sock")"
  [ -n "$sock_dir" ] && [ ! -L "$sock_dir" ] || return 1
  if [ -e "$sock_dir" ]; then
    [ -d "$sock_dir" ] && [ -O "$sock_dir" ] || return 1
    local dir_mode
    dir_mode="$(stat -c '%a' "$sock_dir" 2>/dev/null || stat -f '%Lp' "$sock_dir" 2>/dev/null || true)"
    [[ "$dir_mode" =~ ^[0-7]+$ ]] || return 1
    [ "$(( 8#$dir_mode & 8#077 ))" -eq 0 ] || return 1
  fi

  local daemon_py="$_HARNESS_PLUGIN_ROOT/sidecars/harness-daemon/daemon.py"
  [ -f "$daemon_py" ] || return 1

  HARNESS_DAEMON_SOCK="$sock" HARNESS_DAEMON_EXIT_ON_LOCK_BUSY=1 nohup python3 -B "$daemon_py" </dev/null >/dev/null 2>&1 &

  local max_ticks="${HARNESS_DAEMON_STARTUP_WAIT_TICKS:-8}"
  local tick=0
  while [ "$tick" -lt "$max_ticks" ]; do
    if harness_is_safe_daemon_socket "$sock" && \
       curl -fsS --max-time 0.05 --unix-socket "$sock" "http://localhost/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.025
    tick=$((tick + 1))
  done

  harness_is_safe_daemon_socket "$sock"
}

# Print this session's model/effort env as JSON; the shared daemon drops these vars and reads them per request.
harness_parent_env_json() {
  jq -nc --arg m "${ANTHROPIC_MODEL:-}" --arg e "${CLAUDE_EFFORT:-}" --arg l "${CLAUDE_CODE_EFFORT_LEVEL:-}" --arg p "${HARNESS_ROUTING_PROFILE:-}" \
    '{ANTHROPIC_MODEL: $m, CLAUDE_EFFORT: $e, CLAUDE_CODE_EFFORT_LEVEL: $l, HARNESS_ROUTING_PROFILE: $p}'
}

# Query the background harness-daemon over its Unix domain socket.
# Auto-starts the daemon when enabled and socket is missing; fails closed on unsafe/missing/error sockets.
harness_daemon_call() {
  local endpoint="${1:?endpoint required}"
  local payload="${2:?payload required}"
  if [ "${HARNESS_DISABLE_DAEMON:-0}" = "1" ]; then
    return 1
  fi
  local sock
  sock="$(harness_daemon_socket_path)"
  if ! harness_is_safe_daemon_socket "$sock"; then
    if [ ! -e "$sock" ] && [ ! -L "$sock" ]; then
      harness_ensure_daemon "$sock" || return 1
    else
      return 1
    fi
  fi
  local timeout_sec="${HARNESS_DAEMON_TIMEOUT_SEC:-0.35}"
  local resp=""
  local rc=0
  resp="$(printf '%s' "$payload" | curl -fsS --max-time "$timeout_sec" --unix-socket "$sock" \
    -H "Content-Type: application/json" \
    -X POST \
    --data-binary @- \
    "http://localhost${endpoint}" 2>/dev/null)" || rc=$?

  if [ "$rc" -eq 0 ]; then
    printf '%s\n' "$resp"
    return 0
  fi

  if [ "$rc" -eq 7 ] && harness_ensure_daemon "$sock" "recover"; then
    resp="$(printf '%s' "$payload" | curl -fsS --max-time "$timeout_sec" --unix-socket "$sock" \
      -H "Content-Type: application/json" \
      -X POST \
      --data-binary @- \
      "http://localhost${endpoint}" 2>/dev/null)" || return 1
    printf '%s\n' "$resp"
    return 0
  fi

  return 1
}

# Read hook JSON payload from stdin into HOOK_INPUT and resolve WORKSPACE_ROOT.
harness_read_stdin() {
  if [ -t 0 ]; then
    HOOK_INPUT="{}"
  else
    HOOK_INPUT="$(cat)"
  fi

  case "$HOOK_INPUT" in
    *[![:space:]]*) ;;
    *) HOOK_INPUT="{}" ;;
  esac

  local ws="${CLAUDE_PROJECT_DIR:-}"
  if [ -z "$ws" ]; then
    ws="$(printf '%s\n' "$HOOK_INPUT" | jq -r '.cwd // empty' 2>/dev/null || true)"
  fi
  WORKSPACE_ROOT="${ws:-$PWD}"

  # Keep HOOK_INPUT unexported: hooks pipe it via stdin, and exporting >= 128 KiB triggers E2BIG on Linux.
  export WORKSPACE_ROOT
}
