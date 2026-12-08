#!/usr/bin/env bash
# Alps CC Harness - PreToolUse Parent-Aware Agent / Workflow Model & Effort Lock (pre-subagent-guard.sh)
# Queries warm harness-daemon over Unix socket and fails closed to harness_core.py fallback.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common.sh"

harness_read_stdin

if harness_is_ignored "$WORKSPACE_ROOT"; then
  emit_allow
  exit 0
fi

req_payload="$(printf '%s\n' "$HOOK_INPUT" | jq -c \
  --arg ws "$WORKSPACE_ROOT" \
  --arg pr "$(harness_project_root "$WORKSPACE_ROOT")" \
  --argjson penv "$(harness_parent_env_json)" \
  '(if type == "object" then . else {} end) + {workspace: $ws, projectRoot: $pr, parentEnv: $penv}' 2>/dev/null || true)"

if [ -n "$req_payload" ] && \
   daemon_resp="$(harness_daemon_call "/hook/pre-subagent" "$req_payload")" && \
   printf '%s' "$daemon_resp" | jq -e 'type == "object" and ((keys | length == 0) or (.hookSpecificOutput.permissionDecision | IN("allow", "deny", "ask")))' >/dev/null 2>&1; then
  printf '%s\n' "$daemon_resp"
  exit 0
fi

printf '%s' "$HOOK_INPUT" | python3 -B "$(harness_core_python)" eval-pre-subagent --workspace "$WORKSPACE_ROOT"
