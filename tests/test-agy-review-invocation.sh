#!/usr/bin/env bash
# Alps CC Harness - agy -p headless invocation: per-run read-only --settings, permission-denial classification,
# and per-review model/effort configuration (HARNESS_AGY_MODEL_* / HARNESS_AGY_EFFORT_*)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

# Build a repo with a spec and a code+test change on a feature branch; prints the repo path
_agy_review_repo() {
  local repo
  repo=$(make_temp_repo)
  echo "# Init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/agy-settings" --quiet
  mkdir -p "$repo/src" "$repo/tests" "$repo/docs/superpowers/specs"
  echo "export const double = (n: number) => n * 2;" > "$repo/src/Math.ts"
  echo "test('double', () => expect(double(2)).toBe(4));" > "$repo/tests/Math.test.ts"
  echo "# Spec" > "$repo/docs/superpowers/specs/math-spec.md"
  git -C "$repo" add src tests docs
  git -C "$repo" commit -m "feat: add Math and test" --quiet
  printf '%s\n' "$repo"
}

# Write a fake agy to $1 that logs its argv (NUL-separated) to $2 and answers --help with/without --settings ($3=yes|no)
_write_fake_agy() {
  local bin="$1" log="$2" advertise="$3"
  local help_line="  --model <id>"
  [ "$advertise" = "yes" ] && help_line="  --settings <json|path>  Settings for this run only"
  cat << EOF > "$bin"
#!/usr/bin/env bash
if [ "\${1:-}" = "--help" ]; then
  printf 'Usage: agy [options]\n%s\n  --print=<prompt>\n' "$help_line"
  exit 0
fi
printf '%s\0' "\$@" > "$log"
echo "Looks fine."
echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"ok"}'
exit 0
EOF
  chmod +x "$bin"
}

# Print the value following flag $2 in the NUL-separated argv log $1 (empty when absent)
_argv_value() {
  python3 -B -c 'import sys
args = open(sys.argv[1], "rb").read().decode().split("\0")
flag = sys.argv[2]
for i, a in enumerate(args):
    if a == flag and i + 1 < len(args):
        print(args[i + 1]); break
    if a.startswith(flag + "="):
        print(a[len(flag) + 1:]); break' "$1" "$2"
}

_argv_has() {
  python3 -B -c 'import sys; sys.exit(0 if sys.argv[2] in open(sys.argv[1], "rb").read().decode().split("\0") else 1)' "$1" "$2"
}

test_agy_argv_passes_read_only_settings_and_never_skips_permissions() {
  local repo mock_dir bin log out settings
  repo=$(_agy_review_repo)
  mock_dir=$(mktemp -d)
  _TEST_TEMP_DIRS+=("$mock_dir")
  bin="$mock_dir/agy"
  log="$mock_dir/argv.log"
  _write_fake_agy "$bin" "$log" yes

  out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd)
  assert_json_field "$out" ".status" "ok"

  _argv_has "$log" "--settings" || { echo "agy argv must include --settings when agy --help advertises it" >&2; return 1; }
  settings=$(_argv_value "$log" "--settings")
  printf '%s' "$settings" | jq -e . >/dev/null || { echo "--settings value must be inline JSON: $settings" >&2; return 1; }
  assert_eq "true" "$(printf '%s' "$settings" | jq '.permissions.deny | index("mcp(*)") != null')" "settings must deny every MCP tool"
  local rule
  for rule in 'command(*)' 'write_file(*)' 'edit_file(*)'; do
    assert_eq "true" "$(printf '%s' "$settings" | jq --arg r "$rule" '.permissions.deny | index($r) != null')" "settings must deny $rule"
  done
  assert_eq "true" "$(printf '%s' "$settings" | jq '.permissions.allow | index("read_file(*)") != null')" "settings may allow read-only file reads"
  assert_eq "0" "$(printf '%s' "$settings" | jq '[.permissions.allow[] | select(test("^(mcp|command|write_file|edit_file)"))] | length')" "allow list must stay read-only"

  if _argv_has "$log" "--dangerously-skip-permissions"; then
    echo "agy argv must never include --dangerously-skip-permissions" >&2
    return 1
  fi
  assert_not_contains "$(tr '\0' ' ' < "$log")" "--dangerously-skip-permissions"
  if _argv_has "$log" "--mode"; then
    echo "--mode plan is inert with --disable-slash-commands and must be dropped" >&2
    return 1
  fi
  _argv_has "$log" "--disable-slash-commands" || { echo "--disable-slash-commands must stay" >&2; return 1; }
}

test_agy_without_settings_support_omits_flag() {
  local repo mock_dir bin log out
  repo=$(_agy_review_repo)
  mock_dir=$(mktemp -d)
  _TEST_TEMP_DIRS+=("$mock_dir")
  bin="$mock_dir/agy"
  log="$mock_dir/argv.log"
  _write_fake_agy "$bin" "$log" no

  out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd)
  assert_json_field "$out" ".status" "ok"
  if _argv_has "$log" "--settings"; then
    echo "--settings must not be passed to an agy whose --help does not list it" >&2
    return 1
  fi
  if _argv_has "$log" "--dangerously-skip-permissions"; then
    echo "agy argv must never include --dangerously-skip-permissions" >&2
    return 1
  fi
}

test_agy_headless_permission_denial_is_classified_and_keeps_exit_42() {
  local repo mock_dir bin out rc stream
  repo=$(_agy_review_repo)
  mock_dir=$(mktemp -d)
  _TEST_TEMP_DIRS+=("$mock_dir")
  bin="$mock_dir/agy"

  for stream in stderr stdout; do
    cat << EOF > "$bin"
#!/usr/bin/env bash
[ "\${1:-}" = "--help" ] && { echo "  --settings <json>"; exit 0; }
msg='warning: --mode plan has no effect while slash command expansion is disabled.
jetski: no output produced — a tool required the "mcp" permission that headless mode cannot prompt for, so it was auto-denied. Add an allow-rule under permissions.allow in settings.json (e.g. mcp(<target>)).'
if [ "$stream" = "stderr" ]; then printf '%s\n' "\$msg" >&2; exit 0; fi
printf '%s\n' "\$msg"; exit 1
EOF
    chmod +x "$bin"
    set +e
    out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd 2>/dev/null)
    rc=$?
    set -e
    assert_eq "42" "$rc" "permission auto-denial on $stream must keep the exit 42 contract"
    assert_json_field "$out" ".status" "agy_unavailable"
    assert_json_field "$out" ".fallback" "openrouter"
    assert_json_field "$out" ".openrouterEnv" "HARNESS_OPENROUTER_MODEL_TDD"
    assert_contains "$(printf '%s' "$out" | jq -r '.reason')" "agy headless permission denied (mcp/tool)" \
      "auto-denied permission on $stream must be classified"
  done

  # A plain empty-output failure keeps the generic summary
  cat << 'EOF' > "$bin"
#!/usr/bin/env bash
[ "${1:-}" = "--help" ] && exit 0
echo "Error: rate limit exceeded for agy" >&2
exit 1
EOF
  chmod +x "$bin"
  set +e
  out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd 2>/dev/null)
  set -e
  assert_contains "$(printf '%s' "$out" | jq -r '.reason')" "rate limit exceeded"
  assert_not_contains "$(printf '%s' "$out" | jq -r '.reason')" "permission denied"
}

test_agy_model_and_effort_default_and_per_review_settings_keys() {
  local repo mock_dir bin log out
  repo=$(_agy_review_repo)
  mock_dir=$(mktemp -d)
  _TEST_TEMP_DIRS+=("$mock_dir")
  bin="$mock_dir/agy"
  log="$mock_dir/argv.log"
  _write_fake_agy "$bin" "$log" yes

  # Defaults: every review runs gemini-4-neon-medium at medium effort
  out=$(env -u HARNESS_AGY_MODEL_TDD -u HARNESS_AGY_EFFORT_TDD HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd)
  assert_json_field "$out" ".model" "gemini-4-neon-medium"
  assert_eq "gemini-4-neon-medium" "$(_argv_value "$log" "--model")"
  assert_eq "medium" "$(_argv_value "$log" "--effort")"
  out=$(env -u HARNESS_AGY_MODEL_SPEC_PLAN -u HARNESS_AGY_EFFORT_SPEC_PLAN HARNESS_AGY_BIN="$bin" \
    "$STAMP_GATE" review --workspace "$repo" --kind spec-plan --target "docs/superpowers/specs/math-spec.md")
  assert_json_field "$out" ".model" "gemini-4-neon-medium"
  assert_eq "medium" "$(_argv_value "$log" "--effort")"

  local resolved
  resolved=$(env -u HARNESS_AGY_MODEL_PRE_PR -u HARNESS_AGY_EFFORT_PRE_PR python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core
print(";".join("/".join(harness_core._resolve_agy_model_effort(Path(sys.argv[2]), k, "", "")) for k in ("spec-plan", "pre-pr", "tdd")))' \
    "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "gemini-4-neon-medium/medium;gemini-4-neon-medium/medium;gemini-4-neon-medium/medium" "$resolved"

  # Each review has its own keys in .claude/settings.local.json env
  cat > "$repo/.claude/settings.local.json" << 'EOF'
{"env":{
  "HARNESS_AGY_MODEL_SPEC_PLAN":"gemini-4-carbon-high","HARNESS_AGY_EFFORT_SPEC_PLAN":"high",
  "HARNESS_AGY_MODEL_PRE_PR":"gemini-4-carbon-low","HARNESS_AGY_EFFORT_PRE_PR":"low",
  "HARNESS_AGY_MODEL_TDD":"gemini-4-neon-high","HARNESS_AGY_EFFORT_TDD":"high"
}}
EOF
  resolved=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core
print(";".join("/".join(harness_core._resolve_agy_model_effort(Path(sys.argv[2]), k, "", "")) for k in ("spec-plan", "pre-pr", "tdd")))' \
    "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "gemini-4-carbon-high/high;gemini-4-carbon-low/low;gemini-4-neon-high/high" "$resolved"

  out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd)
  assert_json_field "$out" ".model" "gemini-4-neon-high"
  assert_eq "gemini-4-neon-high" "$(_argv_value "$log" "--model")"
  assert_eq "high" "$(_argv_value "$log" "--effort")"

  # Explicit --model/--effort still win over settings
  out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd --model gemini-4-carbon-high --effort low)
  assert_json_field "$out" ".model" "gemini-4-carbon-high"
  assert_eq "low" "$(_argv_value "$log" "--effort")"

  # A settings value that looks like a flag is rejected, never passed to agy
  printf '{"env":{"HARNESS_AGY_MODEL_TDD":"--dangerously-skip-permissions"}}\n' > "$repo/.claude/settings.local.json"
  set +e
  out=$(HARNESS_AGY_BIN="$bin" "$STAMP_GATE" review --workspace "$repo" --kind tdd 2>/dev/null)
  local rc=$?
  set -e
  assert_eq "1" "$rc" "flag-shaped model from settings must be rejected"
  rm -f "$repo/.claude/settings.local.json"
}

run_tests "$@"
