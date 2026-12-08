# shellcheck shell=bash
# Alps CC Harness - stamp-gate.sh: track, quick-fix and pr-review subcommands.
# Sourced by scripts/stamp-gate.sh; relies on its globals (SCRIPT_DIR, WORKSPACE).

cmd_track() {
  local track_class=""
  local confidence=""
  local has_confidence="false"

  while [ $# -gt 0 ]; do
    case "$1" in
      --class)
        [ $# -ge 2 ] || { echo "Error: --class requires a track class" >&2; exit 1; }
        track_class="$2"
        shift 2
        ;;
      --class=*)
        track_class="${1#--class=}"
        shift
        ;;
      --confidence)
        [ $# -ge 2 ] || { echo "Error: --confidence requires a float in [0.0, 1.0]" >&2; exit 1; }
        confidence="$2"
        has_confidence="true"
        shift 2
        ;;
      --confidence=*)
        confidence="${1#--confidence=}"
        has_confidence="true"
        shift
        ;;
      *)
        echo "Error: unknown argument for track: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ -z "$track_class" ]; then
    echo "Error: track requires --class" >&2
    exit 1
  fi

  local py_args=(track-register --workspace="$WORKSPACE" --class="$track_class")
  if [ "$has_confidence" = "true" ]; then
    if [ -z "$confidence" ]; then
      echo "Error: track --confidence requires a numeric value" >&2
      exit 1
    fi
    py_args+=(--confidence="$confidence")
  fi

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}

cmd_quick_fix() {
  local confidence=""
  local has_confidence="false"

  while [ $# -gt 0 ]; do
    case "$1" in
      --confidence)
        [ $# -ge 2 ] || { echo "Error: --confidence requires a float in [0.0, 1.0]" >&2; exit 1; }
        confidence="$2"
        has_confidence="true"
        shift 2
        ;;
      --confidence=*)
        confidence="${1#--confidence=}"
        has_confidence="true"
        shift
        ;;
      *)
        echo "Error: unknown argument for quick-fix: $1" >&2
        exit 1
        ;;
    esac
  done

  local py_args=(track-register --workspace="$WORKSPACE" --class=quick_fix)
  if [ "$has_confidence" = "true" ]; then
    if [ -z "$confidence" ]; then
      echo "Error: quick-fix --confidence requires a numeric value" >&2
      exit 1
    fi
    py_args+=(--confidence="$confidence")
  fi

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}

cmd_pr_review() {
  local verdict=""
  local critical=""
  local important=""
  local provider=""
  local model=""
  local effort=""
  local plan_path=""
  local round_num="1"
  local has_round="false"
  local cb_override="false"
  local reason=""
  local reset_rounds="false"
  local allow_files=()

  while [ $# -gt 0 ]; do
    case "$1" in
      --reset-rounds)
        reset_rounds="true"
        shift
        ;;
      --verdict)
        [ $# -ge 2 ] || { echo "Error: --verdict requires PASS or FAIL" >&2; exit 1; }
        verdict="$2"
        shift 2
        ;;
      --verdict=*)
        verdict="${1#--verdict=}"
        shift
        ;;
      --critical)
        [ $# -ge 2 ] || { echo "Error: --critical requires a non-negative integer" >&2; exit 1; }
        critical="$2"
        shift 2
        ;;
      --critical=*)
        critical="${1#--critical=}"
        shift
        ;;
      --important)
        [ $# -ge 2 ] || { echo "Error: --important requires a non-negative integer" >&2; exit 1; }
        important="$2"
        shift 2
        ;;
      --important=*)
        important="${1#--important=}"
        shift
        ;;
      --provider)
        [ $# -ge 2 ] || { echo "Error: --provider requires claude-cli, agy-cli, or manual" >&2; exit 1; }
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
        plan_path="$2"
        shift 2
        ;;
      --plan=*)
        plan_path="${1#--plan=}"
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
      --round)
        [ $# -ge 2 ] || { echo "Error: --round requires a positive integer" >&2; exit 1; }
        round_num="$2"
        has_round="true"
        shift 2
        ;;
      --round=*)
        round_num="${1#--round=}"
        has_round="true"
        shift
        ;;
      --circuit-breaker-override)
        cb_override="true"
        shift
        ;;
      --reason)
        [ $# -ge 2 ] || { echo "Error: --reason requires non-empty text" >&2; exit 1; }
        reason="$2"
        shift 2
        ;;
      --reason=*)
        reason="${1#--reason=}"
        shift
        ;;
      *)
        echo "Error: unknown argument for pr-review: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ "$reset_rounds" = "true" ]; then
    if [ -n "$verdict" ] || [ -n "$critical" ] || [ -n "$important" ] || [ -n "$provider" ] || [ -n "$model" ] || [ -n "$effort" ] || [ -n "$plan_path" ] || [ "$has_round" = "true" ] || [ "$cb_override" = "true" ] || [ -n "$reason" ] || [ ${#allow_files[@]} -gt 0 ]; then
      echo "Error: pr-review --reset-rounds cannot be combined with stamp registration arguments" >&2
      exit 1
    fi
    python3 -B "$(harness_core_python)" pr-review-reset --workspace="$WORKSPACE"
    return $?
  fi

  if [ "$verdict" != "PASS" ] && [ "$verdict" != "FAIL" ]; then
    echo "Error: pr-review --verdict must be PASS or FAIL (got '$verdict')" >&2
    exit 1
  fi
  if [[ ! "$critical" =~ ^[0-9]+$ ]] || [[ ! "$important" =~ ^[0-9]+$ ]]; then
    echo "Error: pr-review --critical and --important must be non-negative integers" >&2
    exit 1
  fi
  if [[ ! "$round_num" =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: pr-review --round must be a positive integer (got '$round_num')" >&2
    exit 1
  fi
  if [ -z "$provider" ] || [ -z "$model" ]; then
    echo "Error: pr-review requires non-empty --provider and --model" >&2
    exit 1
  fi

  local py_args=(pr-review-stamp --workspace="$WORKSPACE" --verdict="$verdict" --critical="$critical" --important="$important" --provider="$provider" --model="$model" --effort="$effort" --plan="$plan_path" --round="$round_num")
  if [ "$cb_override" = "true" ]; then
    py_args+=(--circuit-breaker-override)
  fi
  if [ -n "$reason" ]; then
    py_args+=(--reason="$reason")
  fi
  local af
  for af in ${allow_files[@]+"${allow_files[@]}"}; do
    py_args+=(--allow-file="$af")
  done

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}
