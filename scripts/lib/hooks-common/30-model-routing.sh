# shellcheck shell=bash
# Alps CC Harness - hooks/common.sh: model/effort routing, PreToolUse JSON emitters and command segment parsing.
# Sourced by scripts/hooks/common.sh; relies on _HARNESS_PLUGIN_ROOT / _COMMON_SH_DIR.

# Return 0 when normalized model name indicates a low-effort tier variant.
_harness_is_low_model_variant() {
  local norm="${1:-}"
  [[ "$norm" == *-low ]] || [[ "$norm" == *"(low)"* ]] || [[ "$norm" == *" low"* ]]
}

# Return 0 when normalized model name indicates an Extra / XHigh reasoning tier variant.
_harness_is_extra_effort_model() {
  local norm="${1:-}"
  [[ "$norm" == *-xhigh ]] || [[ "$norm" == *-extra ]] || [[ "$norm" == *"(xhigh)"* ]] || [[ "$norm" == *" xhigh"* ]] || [[ "$norm" == *"(extra)"* ]] || [[ "$norm" == *" extra"* ]]
}

# Extract parent session reasoning effort hint (LOW | MEDIUM | HIGH | XHIGH | "") from modelName.
harness_detect_parent_effort_hint() {
  local raw="${1:-}"
  local norm
  norm="$(printf '%s' "$raw" | LC_ALL=C tr '[:upper:]' '[:lower:]' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
  if [ -z "$norm" ]; then
    printf '\n'
    return 0
  fi
  if _harness_is_extra_effort_model "$norm"; then
    printf 'XHIGH\n'
  elif [[ "$norm" == *-high ]] || [[ "$norm" == *"(high)"* ]] || [[ "$norm" == *" high"* ]]; then
    printf 'HIGH\n'
  elif [[ "$norm" == *-medium ]] || [[ "$norm" == *"(medium)"* ]] || [[ "$norm" == *" medium"* ]]; then
    printf 'MEDIUM\n'
  elif _harness_is_low_model_variant "$norm"; then
    printf 'LOW\n'
  else
    printf '\n'
  fi
}

# Return 0 if modelName matches a model retiring on 2026-11-30, 1 otherwise.
harness_is_deprecated_model() {
  local raw="${1:-}"
  local norm
  norm="$(printf '%s' "$raw" | LC_ALL=C tr '[:upper:]' '[:lower:]')"
  [ -n "$norm" ] || return 1
  case "$norm" in
    *argon*|*3.8-flash*|*"3.8 flash"*|*gpt-oss*)
      return 0
      ;;
    *claude*|*sonnet*|*opus*)
      case "$norm" in
        *4-6*|*4.6*) return 0 ;;
      esac
      ;;
  esac
  return 1
}

# Classify a parent session modelName (slug or display label) into a canonical routing family:
#   unset | orchestrator_neon | orchestrator_carbon | orchestrator_argon | orchestrator |
#   neon | carbon | argon | frontier_low | hydrogen | claude_opus | claude_sonnet | flash | custom
harness_classify_parent_model() {
  local raw="${1:-}"
  case "$raw" in
    *[![:space:]]*) ;;
    *)
      printf 'unset\n'
      return 0
      ;;
  esac

  local norm trimmed
  norm="$(printf '%s' "$raw" | LC_ALL=C tr '[:upper:]' '[:lower:]')"
  trimmed="$(printf '%s' "$norm" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"

  if [[ "$norm" == *orchestrator* ]] || [ "$trimmed" = "auto" ]; then
    case "$norm" in
      *neon*) printf 'orchestrator_neon\n' ;;
      *argon*) printf 'orchestrator_argon\n' ;;
      *carbon*) printf 'orchestrator_carbon\n' ;;
      *) printf 'orchestrator\n' ;;
    esac
    return 0
  fi

  case "$norm" in
    *neon*)
      if _harness_is_low_model_variant "$norm"; then
        printf 'frontier_low\n'
      else
        printf 'neon\n'
      fi
      ;;
    *carbon*)
      if _harness_is_low_model_variant "$norm"; then
        printf 'frontier_low\n'
      else
        printf 'carbon\n'
      fi
      ;;
    *argon*)
      if _harness_is_low_model_variant "$norm"; then
        printf 'frontier_low\n'
      else
        printf 'argon\n'
      fi
      ;;
    *hydrogen*)
      printf 'hydrogen\n'
      ;;
    *sonnet*)
      printf 'claude_sonnet\n'
      ;;
    *opus*|*claude*)
      if _harness_is_low_model_variant "$norm"; then
        printf 'frontier_low\n'
      else
        printf 'claude_opus\n'
      fi
      ;;
    *flash*|*gpt-oss*)
      printf 'flash\n'
      ;;
    *gemini-4*|*"gemini 4"*)
      if _harness_is_low_model_variant "$norm"; then
        printf 'frontier_low\n'
      else
        printf 'neon\n'
      fi
      ;;
    *)
      printf 'custom\n'
      ;;
  esac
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

# Resolve parent-aware Antigravity invoke_subagent Model tier (inherit | flash_lite | flash | pro)
# from ($parent_model, $tier, $caller_model, $floor_upgraded).
harness_resolve_subagent_model() {
  local parent_model="${1:-}"
  local tier="${2:-}"
  local caller_model="${3:-}"
  local floor_upgraded="${4:-false}"
  local family
  family="$(harness_classify_parent_model "$parent_model")"

  case "$tier" in
    trivial_lookup)
      printf 'flash_lite\n'
      ;;
    bounded_execution)
      case "$family" in
        orchestrator|orchestrator_neon|orchestrator_carbon|orchestrator_argon|hydrogen|frontier_low|claude_sonnet)
          printf 'inherit\n'
          ;;
        neon|carbon|argon|claude_opus|custom)
          printf 'pro\n'
          ;;
        *)
          printf 'flash\n'
          ;;
      esac
      ;;
    multi_module_integration)
      case "$family" in
        orchestrator|orchestrator_neon|orchestrator_carbon|orchestrator_argon)
          printf 'pro\n'
          ;;
        neon|carbon)
          if [ "$caller_model" = "inherit" ]; then
            printf 'inherit\n'
          else
            printf 'pro\n'
          fi
          ;;
        argon|claude_opus|custom)
          printf 'inherit\n'
          ;;
        frontier_low|hydrogen|claude_sonnet|flash)
          printf 'pro\n'
          ;;
        unset)
          if [ "$floor_upgraded" = "true" ]; then
            printf 'pro\n'
          else
            printf 'inherit\n'
          fi
          ;;
      esac
      ;;
    critical_architecture_or_audit)
      case "$family" in
        neon|carbon|argon|claude_opus|custom)
          printf 'inherit\n'
          ;;
        *)
          printf 'pro\n'
          ;;
      esac
      ;;
    *)
      return 1
      ;;
  esac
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
