#!/usr/bin/env bash
# Alps CC Harness - Environment & Setup Diagnostics (harness-doctor.sh)
# Usage:
#   harness-doctor.sh [--workspace <dir>] [--json]
#   harness-doctor.sh --fix [--dry-run] [--yes|-y] [--only plugins|gitignore|rules] [--workspace <dir>] [--json]
#   harness-doctor.sh setup-deps [--dry-run] [--yes|-y] [--only plugins|gitignore|rules] [--workspace <dir>] [--json]
set -euo pipefail

subcmd="doctor"
workspace=""
json_mode=false
fix_mode=false
dry_run=false
assume_yes=false
only_group=""

if [ $# -gt 0 ] && [ "$1" = "setup-deps" ]; then
  subcmd="setup-deps"
  shift
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --workspace)
      if [ $# -lt 2 ]; then
        echo "Option --workspace requires an argument" >&2
        exit 1
      fi
      workspace="$2"
      shift 2
      ;;
    --workspace=*)
      workspace="${1#--workspace=}"
      shift
      ;;
    --json)
      json_mode=true
      shift
      ;;
    --fix)
      fix_mode=true
      shift
      ;;
    --dry-run)
      dry_run=true
      shift
      ;;
    --yes|-y)
      assume_yes=true
      shift
      ;;
    --only)
      if [ $# -lt 2 ]; then
        echo "Option --only requires an argument" >&2
        exit 1
      fi
      only_group="$2"
      shift 2
      ;;
    --only=*)
      only_group="${1#--only=}"
      shift
      ;;
    -h|--help)
      cat <<'EOF'
Usage:
  harness-doctor.sh [--workspace <dir>] [--json]
  harness-doctor.sh --fix [--dry-run] [--yes|-y] [--only plugins|gitignore|rules] [--workspace <dir>] [--json]
  harness-doctor.sh setup-deps [--dry-run] [--yes|-y] [--only plugins|gitignore|rules] [--workspace <dir>] [--json]
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [ -z "$workspace" ]; then
  workspace="$PWD"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
args=("$subcmd" --workspace "$workspace")
if [ "$json_mode" = "true" ]; then
  args+=(--json)
fi
if [ "$subcmd" = "doctor" ] && [ "$fix_mode" = "true" ]; then
  args+=(--fix)
fi
if [ "$dry_run" = "true" ]; then
  args+=(--dry-run)
fi
if [ "$assume_yes" = "true" ]; then
  args+=(--yes)
fi
if [ -n "$only_group" ]; then
  args+=(--only "$only_group")
fi

exec python3 -B "$SCRIPT_DIR/lib/harness_core.py" "${args[@]}"
