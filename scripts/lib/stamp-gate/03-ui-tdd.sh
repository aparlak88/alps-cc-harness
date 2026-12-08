# shellcheck shell=bash
# Alps CC Harness - stamp-gate.sh: verify-pr-stamps, ui and tdd stamp subcommands.
# Sourced by scripts/stamp-gate.sh; relies on its globals (SCRIPT_DIR, WORKSPACE).

cmd_verify_pr_stamps() {
  if [ $# -gt 0 ]; then
    echo "Error: unexpected arguments for verify-pr-stamps: $*" >&2
    exit 1
  fi

  python3 -B "$(harness_core_python)" verify-pr-stamps --workspace "$WORKSPACE"
}

cmd_ui() {
  local verdict=""
  local p0="0"
  local p1="0"
  local targets=()

  while [ $# -gt 0 ]; do
    case "$1" in
      --verdict)
        [ $# -ge 2 ] || { echo "Error: --verdict requires PASS or FAIL" >&2; exit 1; }
        verdict="$2"
        shift 2
        ;;
      --verdict=*)
        verdict="${1#--verdict=}"
        shift
        ;;
      --p0)
        [ $# -ge 2 ] || { echo "Error: --p0 requires a non-negative integer" >&2; exit 1; }
        p0="$2"
        shift 2
        ;;
      --p0=*)
        p0="${1#--p0=}"
        shift
        ;;
      --p1)
        [ $# -ge 2 ] || { echo "Error: --p1 requires a non-negative integer" >&2; exit 1; }
        p1="$2"
        shift 2
        ;;
      --p1=*)
        p1="${1#--p1=}"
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
      *)
        echo "Error: unknown argument for ui: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ "$verdict" != "PASS" ] && [ "$verdict" != "FAIL" ]; then
    echo "Error: ui --verdict must be PASS or FAIL (got '$verdict')" >&2
    exit 1
  fi
  if [[ ! "$p0" =~ ^[0-9]+$ ]]; then
    echo "Error: ui --p0 must be a non-negative integer (got '$p0')" >&2
    exit 1
  fi
  if [[ ! "$p1" =~ ^[0-9]+$ ]]; then
    echo "Error: ui --p1 must be a non-negative integer (got '$p1')" >&2
    exit 1
  fi

  local py_args=(ui-stamp --workspace "$WORKSPACE" --verdict "$verdict" --p0 "$p0" --p1 "$p1")
  local t
  for t in ${targets[@]+"${targets[@]}"}; do
    py_args+=(--target "$t")
  done

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}

cmd_tdd() {
  local verdict=""
  local critical_gaps=""
  local important_gaps=""
  local provider=""
  local model=""
  local effort=""
  local files=()

  while [ $# -gt 0 ]; do
    case "$1" in
      --verdict)
        [ $# -ge 2 ] || { echo "Error: --verdict requires PASS or FAIL" >&2; exit 1; }
        verdict="$2"
        shift 2
        ;;
      --verdict=*)
        verdict="${1#--verdict=}"
        shift
        ;;
      --critical-gaps)
        [ $# -ge 2 ] || { echo "Error: --critical-gaps requires a non-negative integer" >&2; exit 1; }
        critical_gaps="$2"
        shift 2
        ;;
      --critical-gaps=*)
        critical_gaps="${1#--critical-gaps=}"
        shift
        ;;
      --important-gaps)
        [ $# -ge 2 ] || { echo "Error: --important-gaps requires a non-negative integer" >&2; exit 1; }
        important_gaps="$2"
        shift 2
        ;;
      --important-gaps=*)
        important_gaps="${1#--important-gaps=}"
        shift
        ;;
      --provider)
        [ $# -ge 2 ] || { echo "Error: --provider requires claude-cli, agy-cli, or subagent" >&2; exit 1; }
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
      --file)
        [ $# -ge 2 ] || { echo "Error: --file requires a relative file path" >&2; exit 1; }
        local norm_f="$2"
        while [[ "$norm_f" == ./* ]]; do norm_f="${norm_f#./}"; done
        files+=("$norm_f")
        shift 2
        ;;
      --file=*)
        local norm_f="${1#--file=}"
        while [[ "$norm_f" == ./* ]]; do norm_f="${norm_f#./}"; done
        files+=("$norm_f")
        shift
        ;;
      *)
        echo "Error: unknown argument for tdd: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ "$verdict" != "PASS" ] && [ "$verdict" != "FAIL" ]; then
    echo "Error: tdd --verdict must be PASS or FAIL (got '$verdict')" >&2
    exit 1
  fi
  if [[ ! "$critical_gaps" =~ ^[0-9]+$ ]] || [[ ! "$important_gaps" =~ ^[0-9]+$ ]]; then
    echo "Error: tdd --critical-gaps and --important-gaps must be non-negative integers" >&2
    exit 1
  fi
  if [ -z "$provider" ] || [ -z "$model" ]; then
    echo "Error: tdd requires non-empty --provider and --model" >&2
    exit 1
  fi

  local py_args=(tdd-stamp --workspace="$WORKSPACE" --verdict="$verdict" --critical-gaps="$critical_gaps" --important-gaps="$important_gaps" --provider="$provider" --model="$model" --effort="$effort")
  local f
  for f in ${files[@]+"${files[@]}"}; do
    py_args+=(--file="$f")
  done

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}
