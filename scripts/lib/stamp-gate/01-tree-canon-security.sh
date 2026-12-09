# shellcheck shell=bash
# Alps CC Harness - stamp-gate.sh: tree-sha, security-scope, canon and security stamp subcommands.
# Sourced by scripts/stamp-gate.sh; relies on its globals (SCRIPT_DIR, WORKSPACE).

cmd_tree_sha() {
  if [ $# -gt 0 ]; then
    echo "Error: unexpected arguments for tree-sha: $*" >&2
    exit 1
  fi
  harness_code_tree_sha "$WORKSPACE"
}

cmd_security_tree_sha() {
  if [ $# -gt 0 ]; then
    echo "Error: unexpected arguments for security-tree-sha: $*" >&2
    exit 1
  fi
  harness_security_tree_sha "$WORKSPACE"
}

cmd_security_scope() {
  if [ $# -gt 0 ]; then
    echo "Error: unexpected arguments for security-scope: $*" >&2
    exit 1
  fi
  python3 -B "$(harness_core_python)" security-scope --workspace="$WORKSPACE"
}

cmd_canon() {
  local verdict=""
  local plan_path=""
  local allow_files=()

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
      *)
        echo "Error: unknown argument for canon: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ "$verdict" != "PASS" ] && [ "$verdict" != "FAIL" ]; then
    echo "Error: canon --verdict must be PASS or FAIL (got '$verdict')" >&2
    exit 1
  fi

  local allowed_json="[]"
  if [ ${#allow_files[@]} -gt 0 ]; then
    allowed_json="$(printf '%s\n' "${allow_files[@]}" | jq -R . | jq -sc .)"
  fi

  local state_dir tree_sha ts json_payload
  state_dir="$(harness_state_dir "$WORKSPACE")"
  tree_sha="$(harness_code_tree_sha "$WORKSPACE")"
  ts="$(utc_now)"

  json_payload="$(jq -nc \
    --arg verdict "$verdict" \
    --arg sha "$tree_sha" \
    --arg plan "$plan_path" \
    --argjson allowed "$allowed_json" \
    --arg ts "$ts" \
    '{
      verdict: $verdict,
      codeTreeSha: $sha,
      planPath: $plan,
      allowedFiles: $allowed,
      timestamp: $ts
    }')"

  atomic_write_json "$state_dir" "canon-pass.json" "$json_payload"
}

cmd_security() {
  local verdict=""
  local critical=""
  local important=""
  local audited_head=""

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
      --audited-head)
        [ $# -ge 2 ] || { echo "Error: --audited-head requires a commit OID or ref" >&2; exit 1; }
        audited_head="$2"
        shift 2
        ;;
      --audited-head=*)
        audited_head="${1#--audited-head=}"
        shift
        ;;
      *)
        echo "Error: unknown argument for security: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ "$verdict" != "PASS" ] && [ "$verdict" != "FAIL" ]; then
    echo "Error: security --verdict must be PASS or FAIL (got '$verdict')" >&2
    exit 1
  fi

  if [[ ! "$critical" =~ ^[0-9]+$ ]]; then
    echo "Error: security --critical must be a non-negative integer (got '$critical')" >&2
    exit 1
  fi

  if [[ ! "$important" =~ ^[0-9]+$ ]]; then
    echo "Error: security --important must be a non-negative integer (got '$important')" >&2
    exit 1
  fi

  if [ "$verdict" = "PASS" ] && { [ "$critical" -ne 0 ] || [ "$important" -ne 0 ]; }; then
    echo "Error: security stamp cannot record PASS when criticalCount ($critical) or importantCount ($important) is non-zero" >&2
    exit 1
  fi

  python3 -B "$(harness_core_python)" security-stamp \
    --workspace="$WORKSPACE" \
    --verdict="$verdict" \
    --critical="$critical" \
    --important="$important" \
    --audited-head="$audited_head"
}
