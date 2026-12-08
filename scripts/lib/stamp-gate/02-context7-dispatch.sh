# shellcheck shell=bash
# Alps CC Harness - stamp-gate.sh: context7 registration, subagent dispatch and model selection subcommands.
# Sourced by scripts/stamp-gate.sh; relies on its globals (SCRIPT_DIR, WORKSPACE).

cmd_context7() {
  local pkg=""
  local ver=""
  local src=""

  while [ $# -gt 0 ]; do
    case "$1" in
      --package)
        [ $# -ge 2 ] || { echo "Error: --package requires a package name" >&2; exit 1; }
        pkg="$2"
        shift 2
        ;;
      --package=*)
        pkg="${1#--package=}"
        shift
        ;;
      --version)
        [ $# -ge 2 ] || { echo "Error: --version requires a version string" >&2; exit 1; }
        ver="$2"
        shift 2
        ;;
      --version=*)
        ver="${1#--version=}"
        shift
        ;;
      --source)
        [ $# -ge 2 ] || { echo "Error: --source requires locked or greenfield-latest" >&2; exit 1; }
        src="$2"
        shift 2
        ;;
      --source=*)
        src="${1#--source=}"
        shift
        ;;
      *)
        echo "Error: unknown argument for context7: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ -z "$pkg" ] || [ -z "$ver" ]; then
    echo "Error: context7 requires non-empty --package and --version" >&2
    exit 1
  fi

  if [ "$src" != "locked" ] && [ "$src" != "greenfield-latest" ]; then
    echo "Error: context7 --source must be 'locked' or 'greenfield-latest' (got '$src')" >&2
    exit 1
  fi

  python3 -B "$(harness_core_python)" context7-register \
    --workspace "$WORKSPACE" \
    --package "$pkg" \
    --version "$ver" \
    --source "$src"
}

cmd_dispatch() {
  local role=""
  local type_name=""
  local tier=""
  local parent_model="${HARNESS_PARENT_MODEL:-}"
  local explicit_effort=""
  local conversation_id="${HARNESS_CONVERSATION_ID:-}"

  while [ $# -gt 0 ]; do
    case "$1" in
      --role)
        [ $# -ge 2 ] || { echo "Error: --role requires a role description" >&2; exit 1; }
        role="$2"
        shift 2
        ;;
      --role=*)
        role="${1#--role=}"
        shift
        ;;
      --type)
        [ $# -ge 2 ] || { echo "Error: --type requires a subagent typeName" >&2; exit 1; }
        type_name="$2"
        shift 2
        ;;
      --type=*)
        type_name="${1#--type=}"
        shift
        ;;
      --tier)
        [ $# -ge 2 ] || { echo "Error: --tier requires a tier name" >&2; exit 1; }
        tier="$2"
        shift 2
        ;;
      --tier=*)
        tier="${1#--tier=}"
        shift
        ;;
      --parent-model)
        [ $# -ge 2 ] || { echo "Error: --parent-model requires a model name" >&2; exit 1; }
        parent_model="$2"
        shift 2
        ;;
      --parent-model=*)
        parent_model="${1#--parent-model=}"
        shift
        ;;
      --effort)
        [ $# -ge 2 ] || { echo "Error: --effort requires LOW|MEDIUM|HIGH|XHIGH|MAX" >&2; exit 1; }
        explicit_effort="$2"
        shift 2
        ;;
      --effort=*)
        explicit_effort="${1#--effort=}"
        shift
        ;;
      --conversation-id)
        [ $# -ge 2 ] || { echo "Error: --conversation-id requires a conversation id" >&2; exit 1; }
        conversation_id="$2"
        shift 2
        ;;
      --conversation-id=*)
        conversation_id="${1#--conversation-id=}"
        shift
        ;;
      *)
        echo "Error: unknown argument for dispatch: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ -z "$role" ] || [ -z "$type_name" ]; then
    echo "Error: dispatch requires non-empty --role and --type" >&2
    exit 1
  fi

  local model=""
  local effort=""
  if ! effort="$(harness_default_effort_for_tier "$tier")"; then
    echo "Error: unknown dispatch --tier '$tier' (expected trivial_lookup|bounded_execution|multi_module_integration|critical_architecture_or_audit)" >&2
    exit 1
  fi

  if [ -n "$explicit_effort" ]; then
    if ! harness_is_valid_effort_profile "$explicit_effort"; then
      echo "Error: invalid dispatch --effort '$explicit_effort' (expected LOW|MEDIUM|HIGH|XHIGH|MAX)" >&2
      exit 1
    fi
    effort="$explicit_effort"
  fi

  model="$(harness_resolve_subagent_model "$parent_model" "$tier" "" "false")"

  python3 -B "$(harness_core_python)" dispatch-register \
    --workspace "$WORKSPACE" \
    --role "$role" \
    --type "$type_name" \
    --tier "$tier" \
    --model "$model" \
    --effort "$effort" \
    --conversation-id="$conversation_id"
}

cmd_select_model() {
  local tier=""
  local parent_model="${HARNESS_PARENT_MODEL:-}"
  local caller_model=""
  local explicit_effort=""

  while [ $# -gt 0 ]; do
    case "$1" in
      --tier)
        [ $# -ge 2 ] || { echo "Error: --tier requires a tier name" >&2; exit 1; }
        tier="$2"
        shift 2
        ;;
      --tier=*)
        tier="${1#--tier=}"
        shift
        ;;
      --parent-model)
        [ $# -ge 2 ] || { echo "Error: --parent-model requires a model name" >&2; exit 1; }
        parent_model="$2"
        shift 2
        ;;
      --parent-model=*)
        parent_model="${1#--parent-model=}"
        shift
        ;;
      --caller-model)
        [ $# -ge 2 ] || { echo "Error: --caller-model requires a model tier" >&2; exit 1; }
        caller_model="$2"
        shift 2
        ;;
      --caller-model=*)
        caller_model="${1#--caller-model=}"
        shift
        ;;
      --effort)
        [ $# -ge 2 ] || { echo "Error: --effort requires LOW|MEDIUM|HIGH|XHIGH|MAX" >&2; exit 1; }
        explicit_effort="$2"
        shift 2
        ;;
      --effort=*)
        explicit_effort="${1#--effort=}"
        shift
        ;;
      *)
        echo "Error: unknown argument for select-model: $1" >&2
        exit 1
        ;;
    esac
  done

  local effort=""
  if ! effort="$(harness_default_effort_for_tier "$tier")"; then
    echo "Error: unknown select-model --tier '$tier' (expected trivial_lookup|bounded_execution|multi_module_integration|critical_architecture_or_audit)" >&2
    exit 1
  fi

  if [ -n "$explicit_effort" ]; then
    if ! harness_is_valid_effort_profile "$explicit_effort"; then
      echo "Error: invalid select-model --effort '$explicit_effort' (expected LOW|MEDIUM|HIGH|XHIGH|MAX)" >&2
      exit 1
    fi
    effort="$explicit_effort"
  fi

  local family model effort_hint deprecated_flag="false"
  family="$(harness_classify_parent_model "$parent_model")"
  model="$(harness_resolve_subagent_model "$parent_model" "$tier" "$caller_model" "false")"
  effort_hint="$(harness_detect_parent_effort_hint "$parent_model")"
  if harness_is_deprecated_model "$parent_model"; then
    deprecated_flag="true"
  fi

  jq -nc \
    --arg tier "$tier" \
    --arg parentModel "$parent_model" \
    --arg parentFamily "$family" \
    --arg parentEffortHint "$effort_hint" \
    --argjson deprecated "$deprecated_flag" \
    --arg model "$model" \
    --arg effort "$effort" \
    '{tier: $tier, parentModel: $parentModel, parentFamily: $parentFamily, parentEffortHint: $parentEffortHint, deprecated: $deprecated, model: $model, effortProfile: $effort}'
}
