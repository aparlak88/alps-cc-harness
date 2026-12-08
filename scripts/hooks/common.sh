#!/usr/bin/env bash
# Alps CC Harness - Shared Hook Library (common.sh)
# Provides stdin parsing, branch slugging, git tree hashing, glossary checks, daemon IPC, and PreToolUse JSON emitters.

_COMMON_SH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
_HARNESS_PLUGIN_ROOT="$(cd "$_COMMON_SH_DIR/../.." && pwd -P)"

# Return absolute path to the shared Python deterministic core module.
harness_core_python() {
  printf '%s/scripts/lib/harness_core.py\n' "$_HARNESS_PLUGIN_ROOT"
}


for _hooks_common_part in "$_COMMON_SH_DIR/../lib/hooks-common"/*.sh; do
  # shellcheck source=/dev/null
  source "$_hooks_common_part"
done
unset _hooks_common_part
