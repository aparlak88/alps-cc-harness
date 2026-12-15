# shellcheck shell=bash
# Alps CC Harness - stamp-gate.sh: unified external review and clear-pr-audit subcommands.
# Sourced by scripts/stamp-gate.sh; relies on its globals (SCRIPT_DIR, WORKSPACE).

cmd_review() {
  local kind=""
  local provider=""
  local model=""
  local effort=""
  local plan_path=""
  local auto_stamp="false"
  local reset_rounds="false"
  local targets=()
  local allow_files=()

  while [ $# -gt 0 ]; do
    case "$1" in
      --kind)
        [ $# -ge 2 ] || { echo "Error: --kind requires spec-plan, pre-pr, or tdd" >&2; exit 1; }
        kind="$2"
        shift 2
        ;;
      --kind=*)
        kind="${1#--kind=}"
        shift
        ;;
      --provider)
        [ $# -ge 2 ] || { echo "Error: --provider requires agy or openrouter (omit for the HARNESS_REVIEW_PROVIDER_ORDER default)" >&2; exit 1; }
        provider="$2"
        shift 2
        ;;
      --provider=*)
        provider="${1#--provider=}"
        shift
        ;;
      --model)
        [ $# -ge 2 ] || { echo "Error: --model requires a model identifier" >&2; exit 1; }
        model="$2"
        shift 2
        ;;
      --model=*)
        model="${1#--model=}"
        shift
        ;;
      --effort)
        [ $# -ge 2 ] || { echo "Error: --effort requires an effort level" >&2; exit 1; }
        effort="$2"
        shift 2
        ;;
      --effort=*)
        effort="${1#--effort=}"
        shift
        ;;
      --plan)
        [ $# -ge 2 ] || { echo "Error: --plan requires a path" >&2; exit 1; }
        local norm_p="$2"
        while [[ "$norm_p" == ./* ]]; do norm_p="${norm_p#./}"; done
        plan_path="$norm_p"
        shift 2
        ;;
      --plan=*)
        local norm_p="${1#--plan=}"
        while [[ "$norm_p" == ./* ]]; do norm_p="${norm_p#./}"; done
        plan_path="$norm_p"
        shift
        ;;
      --allow-file)
        [ $# -ge 2 ] || { echo "Error: --allow-file requires a relative file path" >&2; exit 1; }
        local norm_af="$2"
        while [[ "$norm_af" == ./* ]]; do norm_af="${norm_af#./}"; done
        allow_files+=("$norm_af")
        shift 2
        ;;
      --allow-file=*)
        local norm_af="${1#--allow-file=}"
        while [[ "$norm_af" == ./* ]]; do norm_af="${norm_af#./}"; done
        allow_files+=("$norm_af")
        shift
        ;;
      --target)
        [ $# -ge 2 ] || { echo "Error: --target requires a relative file path" >&2; exit 1; }
        local norm_t="$2"
        while [[ "$norm_t" == ./* ]]; do norm_t="${norm_t#./}"; done
        targets+=("$norm_t")
        shift 2
        ;;
      --target=*)
        local norm_t="${1#--target=}"
        while [[ "$norm_t" == ./* ]]; do norm_t="${norm_t#./}"; done
        targets+=("$norm_t")
        shift
        ;;
      --auto-stamp)
        auto_stamp="true"
        shift
        ;;
      --reset-rounds)
        reset_rounds="true"
        shift
        ;;
      *)
        echo "Error: unknown argument for review: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ "$kind" != "spec-plan" ] && [ "$kind" != "pre-pr" ] && [ "$kind" != "tdd" ]; then
    echo "Error: review --kind must be spec-plan, pre-pr, or tdd (got '$kind')" >&2
    exit 1
  fi

  local py_args=(external-review --workspace="$WORKSPACE" --kind="$kind" --provider="$provider" --model="$model" --effort="$effort" --plan="$plan_path")
  if [ "$auto_stamp" = "true" ]; then
    py_args+=(--auto-stamp)
  fi
  if [ "$reset_rounds" = "true" ]; then
    py_args+=(--reset-rounds)
  fi
  local t af
  for t in ${targets[@]+"${targets[@]}"}; do
    py_args+=(--target="$t")
  done
  for af in ${allow_files[@]+"${allow_files[@]}"}; do
    py_args+=(--allow-file="$af")
  done

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}

cmd_clear_pr_audit() {
  if [ $# -gt 0 ]; then
    echo "Error: unexpected arguments for clear-pr-audit: $*" >&2
    exit 1
  fi
  python3 -B "$(harness_core_python)" clear-pr-audit --workspace "$WORKSPACE"
}
