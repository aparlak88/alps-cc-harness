# shellcheck shell=bash
# Alps CC Harness - hooks/common.sh: model/effort routing, PreToolUse JSON emitters and command segment parsing.
# Sourced by scripts/hooks/common.sh; relies on _HARNESS_PLUGIN_ROOT / _COMMON_SH_DIR.

# Normalize a parent effort level (low..max) to LOW | MEDIUM | HIGH | XHIGH | MAX, or "".
harness_detect_parent_effort_hint() {
  local norm
  norm="$(printf '%s' "${1:-}" | LC_ALL=C tr '[:lower:]' '[:upper:]' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
  if harness_is_valid_effort_profile "$norm"; then
    printf '%s\n' "$norm"
  else
    printf '\n'
  fi
}

# Classify the parent session model: opus | sonnet | opusplan | haiku | fable | unset | custom
harness_classify_parent_model() {
  local norm family
  norm="$(printf '%s' "${1:-}" | LC_ALL=C tr '[:upper:]' '[:lower:]' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
  if [ -z "$norm" ]; then
    printf 'unset\n'
    return 0
  fi
  for family in fable opusplan opus sonnet haiku; do
    if [[ "$norm" == *"$family"* ]]; then
      printf '%s\n' "$family"
      return 0
    fi
  done
  printf 'custom\n'
}

# Return 0 when effort profile is one of LOW | MEDIUM | HIGH | XHIGH | MAX.
harness_is_valid_effort_profile() {
  case "${1:-}" in
    LOW|MEDIUM|HIGH|XHIGH|MAX) return 0 ;;
    *) return 1 ;;
  esac
}

# Default EFFORT_PROFILE for a dispatch complexity tier.
harness_default_effort_for_tier() {
  case "${1:-}" in
    trivial_lookup) printf 'LOW\n' ;;
    bounded_execution) printf 'MEDIUM\n' ;;
    multi_module_integration) printf 'HIGH\n' ;;
    critical_architecture_or_audit) printf 'MAX\n' ;;
    *) return 1 ;;
  esac
}

# Resolve the parent-aware Claude Code Agent model (inherit | haiku | sonnet | opus)
# from ($parent_model, $tier, $parent_effort, [$profile=quality|economy]). Mirrors ROUTING_TABLE in harness_core.
harness_resolve_subagent_model() {
  local parent_model="${1:-}"
  local tier="${2:-}"
  local parent_effort="${3:-}"
  local profile="${4:-quality}"
  local family column model
  family="$(harness_classify_parent_model "$parent_model")"
  case "$family" in
    opus|fable|custom) column=opus ;;
    sonnet) column=sonnet ;;
    opusplan) column=opusplan ;;
    *) column=haiku ;;
  esac
  if [ "$family" = "opus" ] && [ "$parent_effort" = "LOW" ]; then
    column=sonnet
  fi

  case "$tier:$column" in
    trivial_lookup:*) model=haiku ;;
    bounded_execution:opus) model=opus ;;
    bounded_execution:sonnet|bounded_execution:opusplan) model=inherit ;;
    bounded_execution:haiku) model=sonnet ;;
    multi_module_integration:opus|critical_architecture_or_audit:opus) model=inherit ;;
    multi_module_integration:*|critical_architecture_or_audit:*) model=opus ;;
    *) return 1 ;;
  esac
  # economy: only the opus/fable/custom column x bounded_execution cell changes (opus -> sonnet).
  if [ "$profile" = "economy" ] && [ "$tier:$column" = "bounded_execution:opus" ]; then
    model=sonnet
  fi
  if [ "$model" = "inherit" ] && [ "$family" = "fable" ]; then
    model=opus
  fi
  printf '%s\n' "$model"
}

# Claude Code PreToolUse JSON emitters
emit_allow() {
  printf '{}\n'
}

emit_deny() {
  local reason="${1:-}"
  jq -nc --arg reason "$reason" \
    '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $reason}}'
}

emit_ask() {
  local reason="${1:-}"
  jq -nc --arg reason "$reason" \
    '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "ask", permissionDecisionReason: $reason}}'
}

emit_updated_input() {
  local updated_input_json="${1:?emit_updated_input requires a JSON object string}"
  local reason="${2:-}"
  printf '%s\n' "$updated_input_json" | jq -c --arg reason "$reason" \
    '{hookSpecificOutput: ({hookEventName: "PreToolUse", permissionDecision: "allow", updatedInput: .}
      + (if $reason == "" then {} else {permissionDecisionReason: $reason} end))}'
}

# Parse a command line string into an array of argv token arrays, respecting quotes and stripping wrappers.
harness_parse_command_segments() {
  local cmd="${1:-}"
  if [ -z "$cmd" ]; then
    printf '[]\n'
    return 0
  fi
  printf '%s' "$cmd" | python3 -B "$(harness_core_python)" parse-segments
}

# Print "<profile>" for HARNESS_ROUTING_PROFILE (env, else settings env blocks); return 1 with a message on stderr when invalid.
harness_read_routing_profile() {
  local workspace="${1:-.}" json err
  json="$(python3 -B "$(harness_core_python)" routing-profile --workspace "$workspace")" || return 1
  err="$(printf '%s' "$json" | jq -r '.error')"
  if [ -n "$err" ]; then
    printf 'Error: %s\n' "$err" >&2
    return 1
  fi
  printf '%s' "$json" | jq -r '.profile'
}
