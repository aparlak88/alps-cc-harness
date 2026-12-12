#!/usr/bin/env bash
# Alps CC Harness - Deterministic Stamp & Subagent Dispatch CLI (stamp-gate.sh)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/hooks/common.sh"

utc_now() {
  date -u +"%Y-%m-%dT%H:%M:%SZ"
}

atomic_write_json() {
  local state_dir="$1"
  local filename="$2"
  local content="$3"
  local tmp_file
  tmp_file="$(mktemp "$state_dir/.${filename}.tmp.XXXXXX")"
  if ! printf '%s\n' "$content" > "$tmp_file"; then
    rm -f "$tmp_file"
    return 1
  fi
  mv -f "$tmp_file" "$state_dir/$filename"
}

usage() {
  cat >&2 <<'EOF'
Usage:
  stamp-gate.sh tree-sha [--workspace <dir>]
  stamp-gate.sh security-tree-sha [--workspace <dir>]
  stamp-gate.sh security-scope [--workspace <dir>]
  stamp-gate.sh track --class quick_fix|bug_investigation|small_change|full_project|pr_review|entropy_sweep [--confidence <0.0-1.0>] [--workspace <dir>]
  stamp-gate.sh quick-fix [--confidence <0.0-1.0>] [--workspace <dir>]
  stamp-gate.sh pr-review --verdict PASS|FAIL --critical <n> --important <n> --provider agy-cli|openrouter|manual --model <id> [--effort <level>] [--plan <path>] [--allow-file <relpath> ...] [--round <n>] [--circuit-breaker-override --reason <text>] [--workspace <dir>]
  stamp-gate.sh pr-review --reset-rounds [--workspace <dir>]
  stamp-gate.sh canon --verdict PASS|FAIL [--plan <path>] [--allow-file <relpath> ...] [--workspace <dir>]
  stamp-gate.sh security --verdict PASS|FAIL --critical <n> --important <n> [--audited-head <commit>] [--workspace <dir>]
  stamp-gate.sh tdd --verdict PASS|FAIL --critical-gaps <n> --important-gaps <n> --provider agy-cli|openrouter|subagent --model <id> [--effort <level>] [--file <relpath> ...] [--workspace <dir>]
  stamp-gate.sh review --kind spec-plan|pre-pr|tdd [--provider agy|openrouter] [--model <id>] [--effort <level>] [--plan <path>] [--allow-file <relpath> ...] [--target <relpath> ...] [--reset-rounds] [--auto-stamp] [--workspace <dir>]
  stamp-gate.sh mutation [--auto-stamp] [--threshold <n>] [--llm-report <file>] [--reset-rounds] [--dry-run] [--full | --incremental] [--workspace <dir>]
  stamp-gate.sh lessons-suggest [--workspace <dir>]
  stamp-gate.sh retro [--last <n>] [--out <file>] [--workspace <dir>]
  stamp-gate.sh ui --verdict PASS|FAIL --p0 <n> --p1 <n> [--target <relpath> ...] [--workspace <dir>]
  stamp-gate.sh context7 --package <name> --version <ver> --source locked|greenfield-latest [--workspace <dir>]
  stamp-gate.sh dispatch --role <role> --type <typeName> --tier <tier> [--parent-model <modelName>] [--effort LOW|MEDIUM|HIGH|XHIGH|MAX] [--session-id <id>] [--workspace <dir>]
  stamp-gate.sh select-model --tier <tier> [--parent-model <modelName>] [--effort LOW|MEDIUM|HIGH|XHIGH|MAX] [--workspace <dir>]
  stamp-gate.sh verify-pr-stamps [--workspace <dir>]
  stamp-gate.sh clear-pr-audit [--workspace <dir>]
EOF
}

# Extract --workspace from any argument position
WORKSPACE="$PWD"
REMAINING_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --workspace)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "Error: --workspace requires a directory path" >&2
        exit 1
      fi
      WORKSPACE="$2"
      shift 2
      ;;
    --workspace=*)
      WORKSPACE="${1#--workspace=}"
      if [ -z "$WORKSPACE" ]; then
        echo "Error: --workspace requires a directory path" >&2
        exit 1
      fi
      shift
      ;;
    *)
      REMAINING_ARGS+=("$1")
      shift
      ;;
  esac
done

if [ ! -d "$WORKSPACE" ]; then
  echo "Error: workspace directory does not exist: $WORKSPACE" >&2
  exit 1
fi

if [ ${#REMAINING_ARGS[@]} -eq 0 ]; then
  usage
  exit 1
fi

SUBCMD="${REMAINING_ARGS[0]}"
SUB_ARGS=()
if [ ${#REMAINING_ARGS[@]} -gt 1 ]; then
  SUB_ARGS=("${REMAINING_ARGS[@]:1}")
fi


for _stamp_gate_part in "$SCRIPT_DIR"/lib/stamp-gate/*.sh; do
  # shellcheck source=/dev/null
  source "$_stamp_gate_part"
done
unset _stamp_gate_part


case "$SUBCMD" in
  track)
    cmd_track ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  quick-fix)
    cmd_quick_fix ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  pr-review)
    cmd_pr_review ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  tree-sha)
    cmd_tree_sha ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  security-tree-sha)
    cmd_security_tree_sha ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  security-scope)
    cmd_security_scope ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  canon)
    cmd_canon ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  security)
    cmd_security ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  tdd)
    cmd_tdd ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  review)
    cmd_review ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  mutation)
    cmd_mutation ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  lessons-suggest)
    cmd_lessons_suggest ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  retro)
    cmd_retro ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  ui)
    cmd_ui ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  context7)
    cmd_context7 ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  dispatch)
    cmd_dispatch ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  select-model)
    cmd_select_model ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  verify-pr-stamps)
    cmd_verify_pr_stamps ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  clear-pr-audit)
    cmd_clear_pr_audit ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
    ;;
  -h|--help|help)
    usage
    exit 0
    ;;
  *)
    echo "Error: unknown subcommand '$SUBCMD'" >&2
    usage
    exit 1
    ;;
esac
