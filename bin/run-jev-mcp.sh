#!/usr/bin/env bash
set -euo pipefail

if [ -z "${TYPESAFE_API_KEY:-}" ] && [ -f "$HOME/.config/typesafe/key" ]; then
  TYPESAFE_API_KEY="$(tr -d '[:space:]' < "$HOME/.config/typesafe/key")"
fi
if [ -z "${TYPESAFE_API_KEY:-}" ]; then
  echo "alps-cc-harness: TYPESAFE_API_KEY not configured; run harness doctor" >&2
  exit 1
fi
export TYPESAFE_API_KEY

# Node's built-in fetch ignores HTTPS_PROXY unless asked (Node >= 22.21); older
# Node ignores the variable. An explicit NODE_USE_ENV_PROXY is left as set.
if [ -n "${HTTPS_PROXY:-${https_proxy:-}}" ] && [ -z "${NODE_USE_ENV_PROXY+x}" ]; then
  export NODE_USE_ENV_PROXY=1
fi

exec npx -y jev-mcp@0.5.1 "$@"
