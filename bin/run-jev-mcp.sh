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

exec npx -y jev-mcp@0.5.1 "$@"
