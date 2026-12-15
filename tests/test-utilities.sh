#!/usr/bin/env bash
# Alps CC Harness - Context Shield, Mobile Logs & Doctor Tests (test-utilities.sh)
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"

test_run_quiet_swallows_3000_lines_on_pass_and_counts_warnings() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"

  # Run quiet on a passing command producing 3000 normal lines and 2 compiler warnings
  local output
  output=$("$REPO_ROOT/scripts/run-quiet.sh" --workspace "$tmp_repo" test-pass -- bash -c '
    for i in $(seq 1 1500); do echo "Building alps core module line $i"; done
    echo "warning CS0168: The variable varName is declared but never used"
    for i in $(seq 1 1500); do echo "Compiling test fixtures line $i"; done
    echo "warning CS0219: The variable is assigned but never used"
  ')
  local rc=$?
  assert_eq "0" "$rc" "run-quiet must return exit 0 on success"

  # Stdout must be EXACTLY 1 line
  local line_count
  line_count=$(printf '%s\n' "$output" | sed '/^$/d' | wc -l | tr -d ' ')
  assert_eq "1" "$line_count" "run-quiet stdout must be exactly 1 line on success"

  # Verify single-line format: ✅ PASS [<label>] (süre: <N>s, warnings: <W> — log: .harness/logs/last.log)
  assert_contains "$output" "✅ PASS [test-pass]"
  assert_contains "$output" "warnings: 2"
  assert_contains "$output" "log: .harness/logs/last.log"

  # Verify last.log contains all 3002 lines
  local log_file="$tmp_repo/.harness/logs/last.log"
  [ -f "$log_file" ] || { echo "last.log was not created in $tmp_repo/.harness/logs" >&2; return 1; }
  local total_log_lines
  total_log_lines=$(wc -l < "$log_file" | tr -d ' ')
  assert_eq "3002" "$total_log_lines" "last.log must preserve all 3002 stdout/stderr lines"

  # Verify timestamped log file also exists
  local ts_logs
  ts_logs=$(find "$tmp_repo/.harness/logs" -maxdepth 1 -name "*-test-pass.log" | wc -l | tr -d ' ')
  assert_eq "1" "$ts_logs" "Timestamped log file matching *-test-pass.log must exist"
}

test_run_quiet_preserves_nonzero_exit_code_and_caps_failure_output() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"

  set +e
  local output
  output=$("$REPO_ROOT/scripts/run-quiet.sh" --workspace "$tmp_repo" test-fail -- bash -c '
    for i in $(seq 1 300); do
      echo "System.InvalidOperationException: Failure at step $i in AlpsPipeline"
    done
    exit 7
  ')
  local rc=$?
  set -e

  assert_eq "7" "$rc" "run-quiet must preserve exact non-zero exit code (7)"

  # Stdout line count must be strictly <= 85 lines
  local line_count
  line_count=$(printf '%s\n' "$output" | wc -l | tr -d ' ')
  if [ "$line_count" -gt 85 ]; then
    echo "Failure output too verbose: expected <= 85 lines, got $line_count" >&2
    return 1
  fi

  # Header must contain FAIL, label, exit code, and log path
  assert_contains "$output" "❌ FAIL [test-fail]"
  assert_contains "$output" "exit: 7"
  assert_contains "$output" "log: .harness/logs/last.log"

  # Verify last.log contains all 300 lines
  local log_file="$tmp_repo/.harness/logs/last.log"
  [ -f "$log_file" ] || { echo "last.log missing on failure" >&2; return 1; }
  local total_log_lines
  total_log_lines=$(wc -l < "$log_file" | tr -d ' ')
  assert_eq "300" "$total_log_lines" "last.log must preserve all 300 error lines"
}

test_run_quiet_workspace_flag_positions() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"

  # Test --workspace passed after label before --
  local output
  output=$("$REPO_ROOT/scripts/run-quiet.sh" post-flag --workspace "$tmp_repo" -- echo "ok post flag")
  local rc=$?
  assert_eq "0" "$rc"
  assert_contains "$output" "✅ PASS [post-flag]"
  [ -f "$tmp_repo/.harness/logs/last.log" ] || { echo "last.log missing" >&2; return 1; }
}

test_run_quiet_nested_summary_and_hyphenated_codes_zero_warnings() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"

  # 1. Outer run-quiet wrapping inner run-quiet plus hyphenated codes and warning-like identifiers -> warnings: 0
  local output_zero
  output_zero=$("$REPO_ROOT/scripts/run-quiet.sh" --workspace "$tmp_repo" outer-nested -- bash -c "
    \"$REPO_ROOT/scripts/run-quiet.sh\" --workspace \"$tmp_repo\" inner-step -- echo 'inner build ok'
    echo '❌ FAIL [simulated-summary] (exit: 1 — log: .harness/logs/last.log)'
    echo 'Ticket TS-1050 and CS-2040 processed'
    echo 'warnings_disabled=true MY_WARNING_VAR=1'
  ")
  local rc_zero=$?
  assert_eq "0" "$rc_zero" "Nested run-quiet must exit 0"
  assert_contains "$output_zero" "✅ PASS [outer-nested]"
  assert_contains "$output_zero" "warnings: 0" "Nested summary lines and hyphenated codes must yield warnings: 0"

  # 2. Outer run-quiet wrapping inner run-quiet plus 2 genuine compiler/runtime warnings -> warnings: 2
  local output_two
  output_two=$("$REPO_ROOT/scripts/run-quiet.sh" --workspace "$tmp_repo" outer-real-warns -- bash -c "
    \"$REPO_ROOT/scripts/run-quiet.sh\" --workspace \"$tmp_repo\" inner-step -- echo 'inner build ok'
    echo 'src/Service.cs(10,3): warning CS0168: Variable unused'
    echo 'WARN: slow query detected'
  ")
  local rc_two=$?
  assert_eq "0" "$rc_two" "Nested run-quiet with real warnings must exit 0"
  assert_contains "$output_two" "✅ PASS [outer-real-warns]"
  assert_contains "$output_two" "warnings: 2" "Real warnings alongside nested summary must count exactly 2"
}

test_mobile_logs_ios_and_android_mocked_binaries() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"

  local mock_bin_dir="$tmp_repo/mock-bin"
  local mock_diag_dir="$tmp_repo/mock-diag"
  mkdir -p "$mock_bin_dir" "$mock_diag_dir"

  # 1. Mock xcrun
  cat <<'EOF' > "$mock_bin_dir/xcrun"
#!/usr/bin/env bash
if [ "$1" = "simctl" ] && [ "$2" = "spawn" ] && [ "$3" = "booted" ] && [ "$4" = "log" ]; then
  # Emit noisy system logs and app logs
  echo "2026-11-12 12:00:01 runningboardd: [com.apple.runningboard] monitor check"
  echo "2026-11-12 12:00:02 SpringBoard: [com.apple.springboard] scene layout active"
  echo "2026-11-12 12:00:03 mDNSResponder: [com.apple.mdns] cache response"
  echo "2026-11-12 12:00:04 CoreAnalytics: [com.apple.analytics] event batch queued"
  echo "2026-11-12 12:00:05 symptomsd: [com.apple.symptoms] network condition good"
  echo "2026-11-12 12:00:06 MyApp[9876]: [com.alps.app] Database initialized"
  echo "2026-11-12 12:00:07 MyApp[9876]: [com.alps.app] Critical: Network timeout during auth"
  exit 0
elif [ "$1" = "simctl" ] && [ "$2" = "io" ] && [ "$3" = "booted" ] && [ "$4" = "screenshot" ]; then
  printf "FAKE_SCREENSHOT_DATA" > "$5"
  exit 0
fi
echo "Unexpected xcrun invocation: $*" >&2
exit 1
EOF
  chmod +x "$mock_bin_dir/xcrun"

  # 2. Mock Apple .ips crash file in mock_diag_dir
  cat <<'EOF' > "$mock_diag_dir/MyApp-2026-11-12-120000.ips"
{"app_name":"MyApp","timestamp":"2026-11-12 12:00:07 +0300","bundleID":"com.alps.app","slice_uuid":"1234-5678"}
{
  "exception": {"type": "EXC_CRASH", "signal": "SIGABRT"},
  "termination": {"namespace": "SIGNAL", "code": 6, "indicator": "Abort trap: 6"},
  "threads": [
    {
      "id": 1,
      "triggered": true,
      "name": "Crashing Thread",
      "frames": [
        {"imageIndex": 0, "symbol": "fatalError(_:file:line:)", "symbolLocation": 48},
        {"imageIndex": 0, "symbol": "AuthService.login()", "symbolLocation": 210}
      ]
    }
  ]
}
EOF

  # Execute iOS mobile logs
  local ios_out
  ios_out=$(HARNESS_XCRUN_BIN="$mock_bin_dir/xcrun" \
            HARNESS_DIAG_REPORTS_DIR="$mock_diag_dir" \
            "$REPO_ROOT/scripts/mobile-logs.sh" \
              --platform ios \
              --bundle-id "com.alps.app" \
              --screenshot "$tmp_repo/ios-screen.png" \
              --workspace "$tmp_repo")

  # Assert system daemon noise filtered out
  assert_not_contains "$ios_out" "runningboardd" "iOS daemon noise runningboardd must be filtered"
  assert_not_contains "$ios_out" "SpringBoard" "iOS daemon noise SpringBoard must be filtered"
  assert_not_contains "$ios_out" "mDNSResponder" "iOS daemon noise mDNSResponder must be filtered"

  # Assert app logs and crash info preserved
  assert_contains "$ios_out" "Critical: Network timeout during auth"
  assert_contains "$ios_out" "SIGABRT"
  assert_contains "$ios_out" "AuthService.login"

  # Assert stdout <= 100 lines
  local ios_line_count
  ios_line_count=$(printf '%s\n' "$ios_out" | wc -l | tr -d ' ')
  if [ "$ios_line_count" -gt 100 ]; then
    echo "iOS stdout exceeds 100 lines: $ios_line_count" >&2
    return 1
  fi

  # Assert log file and screenshot created
  [ -s "$tmp_repo/.harness/logs/mobile-ios-last.log" ] || { echo "mobile-ios-last.log missing" >&2; return 1; }
  [ -s "$tmp_repo/ios-screen.png" ] || { echo "ios-screen.png missing" >&2; return 1; }

  # 3. Mock adb
  cat <<'EOF' > "$mock_bin_dir/adb"
#!/usr/bin/env bash
if [ "$1" = "shell" ] && [ "$2" = "pidof" ]; then
  # Return PID with \r\n
  printf "3456\r\n"
  exit 0
elif [ "$1" = "logcat" ] && [ "$2" = "-d" ]; then
  # 500 lines of logcat noise + fatal crash
  for i in $(seq 1 200); do
    echo "D/WindowManager: animateWindowToken line $i"
    echo "V/SurfaceFlinger: swapBuffers display $i"
  done
  echo "E/com.alps.app: AlpsWorker encountered network exception"
  for i in $(seq 1 100); do
    echo "D/WifiService: scan results updated $i"
  done
  exit 0
elif [ "$1" = "logcat" ] && [ "$2" = "-b" ] && [ "$3" = "crash" ] && [ "$4" = "-d" ]; then
  echo "FATAL EXCEPTION: main"
  echo "Process: com.alps.app, PID: 3456"
  echo "java.lang.NullPointerException: Attempt to invoke virtual method on null object"
  echo "    at com.alps.app.AuthManager.authenticate(AuthManager.kt:42)"
  exit 0
elif [ "$1" = "exec-out" ] && [ "$2" = "screencap" ] && [ "$3" = "-p" ]; then
  printf "FAKE_ANDROID_PNG_DATA"
  exit 0
fi
echo "Unexpected adb invocation: $*" >&2
exit 1
EOF
  chmod +x "$mock_bin_dir/adb"

  # Execute Android mobile logs
  local android_out
  android_out=$(HARNESS_ADB_BIN="$mock_bin_dir/adb" \
                "$REPO_ROOT/scripts/mobile-logs.sh" \
                  --platform android \
                  --package "com.alps.app" \
                  --screenshot "$tmp_repo/android-screen.png" \
                  --workspace "$tmp_repo")

  # Assert system daemon noise filtered out
  assert_not_contains "$android_out" "SurfaceFlinger" "Android system chatter SurfaceFlinger must be filtered"
  assert_not_contains "$android_out" "WifiService" "Android system chatter WifiService must be filtered"

  # Assert crash trace preserved
  assert_contains "$android_out" "FATAL EXCEPTION: main"
  assert_contains "$android_out" "NullPointerException"
  assert_contains "$android_out" "AuthManager.authenticate"

  # Assert stdout <= 100 lines
  local android_line_count
  android_line_count=$(printf '%s\n' "$android_out" | wc -l | tr -d ' ')
  if [ "$android_line_count" -gt 100 ]; then
    echo "Android stdout exceeds 100 lines: $android_line_count" >&2
    return 1
  fi

  # Assert log file and screenshot created
  [ -s "$tmp_repo/.harness/logs/mobile-android-last.log" ] || { echo "mobile-android-last.log missing" >&2; return 1; }
  [ -s "$tmp_repo/android-screen.png" ] || { echo "android-screen.png missing" >&2; return 1; }
}

_write_mock_uv() {
  local bin_dir="$1"
  cat <<'EOF' > "$bin_dir/uv"
#!/usr/bin/env bash
echo "uv 0.5.0"
EOF
  chmod +x "$bin_dir/uv"
}

# Build a healthy Claude Code doctor environment for repo $1: stub gh/uv/claude, isolated HOME, git-ignored
# harness outputs, installed rules, OpenRouter variables. Exports what the doctor reads (tests run in isolated subshells).
_doctor_env() {
  local repo="$1" bin="$1/doctor-bin" stub="$1/claude-stub"
  mkdir -p "$bin" "$stub" "$repo/home/.claude" "$repo/.claude/rules"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/gh"
  chmod +x "$bin/gh"
  _write_mock_uv "$bin"
  cat <<'EOF' > "$bin/claude"
#!/usr/bin/env bash
d="${CLAUDE_STUB_DIR:?}"
case "$1 $2 ${3:-}" in
  "plugin list --json") cat "$d/plugins.json" ;;
  "plugin marketplace list") cat "$d/marketplaces.json" ;;
  "plugin marketplace add")
    echo "$*" >> "$d/calls.log"
    jq --arg n "${4##*/}" '. + [{name: $n}]' "$d/marketplaces.json" > "$d/m.tmp" && mv "$d/m.tmp" "$d/marketplaces.json" ;;
  "plugin install "*)
    echo "$*" >> "$d/calls.log"
    if [ "$3" = "${CLAUDE_STUB_FAIL_ID:-}" ]; then echo "Error: install failed for $3" >&2; exit 1; fi
    jq --arg id "$3" '. + [{id: $id, enabled: true}]' "$d/plugins.json" > "$d/p.tmp" && mv "$d/p.tmp" "$d/plugins.json" ;;
  *) exit 1 ;;
esac
EOF
  chmod +x "$bin/claude"
  python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print("\n".join(d["id"] for d in harness_core.PLUGIN_DEPENDENCIES))' "$REPO_ROOT/scripts/lib" \
    | jq -R '{id: ., enabled: true, scope: "project"}' | jq -s . > "$stub/plugins.json"
  echo '[{"name":"claude-plugins-official"},{"name":"knowledge-work-plugins"}]' > "$stub/marketplaces.json"
  : > "$stub/calls.log"
  printf 'docs/\n.harness/\n' >> "$repo/.git/info/exclude"
  cp "$REPO_ROOT"/rules/*.md "$repo/.claude/rules/"
  export HOME="$repo/home" HARNESS_CONFIG_DIR="$repo/home/.claude" CLAUDE_STUB_DIR="$stub"
  export HARNESS_CLAUDE_BIN="$bin/claude" HARNESS_GH_BIN="$bin/gh" PATH="$bin:$PATH"
  export TYPESAFE_API_KEY="test_key" OPENROUTER_API_KEY="or_secret_key_5151"
  export HARNESS_OPENROUTER_MODEL_SPEC_PLAN="vendor/spec" HARNESS_OPENROUTER_MODEL_PRE_PR="vendor/pre" HARNESS_OPENROUTER_MODEL_TDD="vendor/tdd"
}

_doctor_json() {
  "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$1" --json
}

test_harness_doctor_json_and_zero_secret_leakage() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"
  _doctor_env "$tmp_repo"
  export TYPESAFE_API_KEY="ts_live_secret_98765"

  local text_out rc_text=0
  text_out=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo") || rc_text=$?
  assert_eq "0" "$rc_text" "Doctor should exit 0 on fully healthy environment"
  assert_not_contains "$text_out" "ts_live" "TYPESAFE_API_KEY must never be printed"
  assert_not_contains "$text_out" "or_secret_key_5151" "OPENROUTER_API_KEY must never be printed"
  assert_contains "$text_out" "present" "Key status must be reported as present"

  local json_out rc_json=0
  json_out=$(_doctor_json "$tmp_repo") || rc_json=$?
  assert_eq "0" "$rc_json" "Doctor --json should exit 0 on healthy environment"
  assert_not_contains "$json_out" "ts_live" "TYPESAFE_API_KEY must never be in JSON output"
  assert_not_contains "$json_out" "or_secret_key_5151" "OPENROUTER_API_KEY must never be in JSON output"
  assert_json_field "$json_out" ".healthy" "true"
  assert_json_field "$json_out" '.checks[] | select(.name=="typesafe_api_key") | .key_status' "present"
  assert_json_field "$json_out" '.checks[] | select(.name=="jev") | .status' "OK"
  assert_json_field "$json_out" '.checks[] | select(.name=="graphify") | select(.group=="mcp") | .status' "OK"
  assert_json_field "$json_out" '.checks[] | select(.name=="filesystem") | .name' ""

  local missing_json rc_missing=0
  missing_json=$(env -u TYPESAFE_API_KEY HARNESS_TYPESAFE_KEY_FILE="$tmp_repo/nonexistent-key" \
                 "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_missing=$?
  assert_eq "1" "$rc_missing" "Doctor must exit 1 when TYPESAFE_API_KEY is missing"
  assert_json_field "$missing_json" '.checks[] | select(.name=="typesafe_api_key") | .status' "FAIL"
  assert_json_field "$missing_json" '.checks[] | select(.name=="typesafe_api_key") | .key_status' "missing"

  local missing_gh_out
  missing_gh_out=$(HARNESS_GH_BIN="/nonexistent/gh" "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" || true)
  assert_contains "$missing_gh_out" "Fix: brew install gh" "CLI remediation must start with Fix:"
}

test_harness_doctor_mobile_workspace_detection() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"
  _doctor_env "$tmp_repo"
  mkdir -p "$tmp_repo/ios-app/App.xcodeproj"

  local ios_fail_out rc_ios=0
  ios_fail_out=$(HARNESS_XCRUN_BIN="/nonexistent/xcrun" "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo") || rc_ios=$?
  assert_eq "1" "$rc_ios" "Missing xcrun in iOS workspace must fail doctor"
  assert_contains "$ios_fail_out" "xcrun"
  assert_contains "$ios_fail_out" "Fix:"

  local android_json
  android_json=$(_doctor_json "$tmp_repo" || true)
  assert_json_field "$android_json" '.checks[] | select(.name=="android_cli") | .status' "WARN"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$tmp_repo/doctor-bin/android"
  chmod +x "$tmp_repo/doctor-bin/android"
  android_json=$(_doctor_json "$tmp_repo" || true)
  assert_json_field "$android_json" '.checks[] | select(.name=="android_cli") | .status' "OK"
}

test_harness_doctor_impeccable_ui_states() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"
  _doctor_env "$tmp_repo"
  unset HARNESS_IMPECCABLE_BIN HARNESS_IMPECCABLE_SKILL_DIR

  local backend_json
  backend_json=$(_doctor_json "$tmp_repo")
  assert_json_field "$backend_json" ".healthy" "true"
  assert_json_field "$backend_json" '.checks[] | select(.name=="impeccable_ui") | .status' "INFO"

  mkdir -p "$tmp_repo/src"
  echo "export const App = () => <main />;" > "$tmp_repo/src/App.tsx"
  local warn_json rc_warn=0
  warn_json=$(_doctor_json "$tmp_repo") || rc_warn=$?
  assert_eq "0" "$rc_warn" "Missing Impeccable on UI workspace must warn without failing doctor"
  assert_json_field "$warn_json" ".healthy" "true"
  assert_json_field "$warn_json" '.checks[] | select(.name=="impeccable_ui") | .status' "WARN"
  assert_contains "$(printf '%s\n' "$warn_json" | jq -r '.checks[] | select(.name=="impeccable_ui") | .fix')" "npx impeccable install --scope=global"

  mkdir -p "$HARNESS_CONFIG_DIR/skills/impeccable"
  echo "# Impeccable" > "$HARNESS_CONFIG_DIR/skills/impeccable/SKILL.md"
  local ok_json
  ok_json=$(_doctor_json "$tmp_repo")
  assert_json_field "$ok_json" ".healthy" "true"
  assert_json_field "$ok_json" '.checks[] | select(.name=="impeccable_ui") | .status' "OK"
}

test_harness_doctor_plugin_list_detection() {
  local tmp_repo
  tmp_repo=$(make_temp_repo)
  _doctor_env "$tmp_repo"

  # 1. All dependencies reported by `claude plugin list --json`
  local ok_json
  ok_json=$(_doctor_json "$tmp_repo")
  assert_json_field "$ok_json" '.checks[] | select(.name=="superpowers") | .status' "OK"
  assert_json_field "$ok_json" '.checks[] | select(.name=="chrome-devtools-mcp") | .status' "OK"
  assert_json_field "$ok_json" '.checks[] | select(.name=="engineering") | .status' "OK"

  # 2. A missing plugin FAILs with the project-scope install command
  jq '[.[] | select(.id != "firebase@claude-plugins-official")]' "$CLAUDE_STUB_DIR/plugins.json" > "$CLAUDE_STUB_DIR/p.tmp"
  mv "$CLAUDE_STUB_DIR/p.tmp" "$CLAUDE_STUB_DIR/plugins.json"
  local fail_json rc_fail=0
  fail_json=$(_doctor_json "$tmp_repo") || rc_fail=$?
  assert_eq "1" "$rc_fail" "Missing required plugin must fail doctor"
  assert_json_field "$fail_json" '.checks[] | select(.name=="firebase") | .status' "FAIL"
  assert_json_field "$fail_json" '.checks[] | select(.name=="firebase") | .fix' "Fix: claude plugin install firebase@claude-plugins-official --scope project"

  # 3. Broken claude CLI falls back to enabledPlugins in settings
  printf '#!/usr/bin/env bash\necho not-json\nexit 1\n' > "$tmp_repo/doctor-bin/claude-broken"
  chmod +x "$tmp_repo/doctor-bin/claude-broken"
  jq -n '{enabledPlugins: {"superpowers@claude-plugins-official": true, "alps-cc-harness@alps-cc-harness": true}}' > "$tmp_repo/.claude/settings.json"
  local fb_json
  fb_json=$(HARNESS_CLAUDE_BIN="$tmp_repo/doctor-bin/claude-broken" _doctor_json "$tmp_repo" || true)
  assert_json_field "$fb_json" '.checks[] | select(.name=="superpowers") | .status' "OK"
  assert_json_field "$fb_json" '.checks[] | select(.name=="postman") | .status' "FAIL"
}

test_harness_doctor_project_scope_and_openrouter_checks() {
  local tmp_repo
  tmp_repo=$(make_temp_repo)
  _doctor_env "$tmp_repo"

  local ok_json
  ok_json=$(_doctor_json "$tmp_repo")
  assert_json_field "$ok_json" '.checks[] | select(.name=="project_scope") | .status' "OK"
  assert_json_field "$ok_json" '.checks[] | select(.name=="openrouter_key") | .status' "OK"
  assert_json_field "$ok_json" '.checks[] | select(.name=="openrouter_models") | .status' "OK"

  # project_scope: user-scope-only enablement FAILs
  rm -f "$tmp_repo/.claude/settings.json"
  jq -n '{enabledPlugins: {"alps-cc-harness@alps-cc-harness": true}}' > "$HOME/.claude/settings.json"
  local scope_json rc_scope=0
  scope_json=$(_doctor_json "$tmp_repo") || rc_scope=$?
  assert_eq "1" "$rc_scope" "User-scope-only enablement must fail doctor"
  assert_json_field "$scope_json" '.checks[] | select(.name=="project_scope") | .status' "FAIL"
  assert_contains "$(printf '%s' "$scope_json" | jq -r '.checks[] | select(.name=="project_scope") | .fix')" "--scope project"

  # openrouter_key FAILs when missing (never echoing the value); openrouter_models always OK because a default model exists
  local or_json rc_or=0
  or_json=$(env -u OPENROUTER_API_KEY -u HARNESS_OPENROUTER_MODEL_PRE_PR "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_or=$?
  assert_eq "1" "$rc_or" "Missing OpenRouter configuration must fail doctor"
  assert_json_field "$or_json" '.checks[] | select(.name=="openrouter_key") | .status' "FAIL"
  assert_json_field "$or_json" '.checks[] | select(.name=="openrouter_models") | .status' "OK"
  assert_contains "$(printf '%s' "$or_json" | jq -r '.checks[] | select(.name=="openrouter_models") | .message')" "meta/muse-ember-1.1:free"
  assert_json_field "$or_json" '.checks[] | select(.name=="review_provider_order") | .status' "OK"
  assert_contains "$(printf '%s' "$or_json" | jq -r '.checks[] | select(.name=="review_provider_order") | .message')" "agy > openrouter"
  assert_not_contains "$or_json" "or_secret_key_5151"

  # project .claude/settings.json env block satisfies the checks
  jq -n '{enabledPlugins: {"alps-cc-harness@alps-cc-harness": true}, env: {OPENROUTER_API_KEY: "settings_secret_77", HARNESS_OPENROUTER_MODEL_PRE_PR: "vendor/pre"}}' \
    > "$tmp_repo/.claude/settings.json"
  local env_json
  env_json=$(env -u OPENROUTER_API_KEY -u HARNESS_OPENROUTER_MODEL_PRE_PR "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json)
  assert_json_field "$env_json" '.checks[] | select(.name=="openrouter_key") | .status' "OK"
  assert_json_field "$env_json" '.checks[] | select(.name=="openrouter_models") | .status' "OK"
  assert_not_contains "$env_json" "settings_secret_77"
}

test_harness_doctor_gitignore_and_rules_checks_and_fix() {
  local tmp_repo
  tmp_repo=$(make_temp_repo)
  _doctor_env "$tmp_repo"
  : > "$tmp_repo/.git/info/exclude"
  rm -rf "$tmp_repo/.claude/rules"
  # A tracked legacy output must still count as ignored once .gitignore covers it
  mkdir -p "$tmp_repo/docs" && echo "lot" > "$tmp_repo/docs/parking-lot.md"
  git -C "$tmp_repo" add -f docs/parking-lot.md

  local bad_json rc_bad=0
  bad_json=$(_doctor_json "$tmp_repo") || rc_bad=$?
  assert_eq "1" "$rc_bad" "Missing gitignore lines and rules must fail doctor"
  assert_json_field "$bad_json" '.checks[] | select(.name=="harness_outputs_gitignored") | .status' "FAIL"
  assert_json_field "$bad_json" '.checks[] | select(.name=="rules_installed") | .status' "FAIL"

  # --fix appends missing lines and copies rules byte-for-byte
  local fix_json rc_fix=0
  fix_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only gitignore --yes --json) || rc_fix=$?
  assert_eq "0" "$rc_fix" "--fix --only gitignore must exit 0"
  local line
  for line in "docs/superpowers/specs/" "docs/superpowers/plans/" "docs/walkthroughs/" "docs/canon/" "docs/parking-lot.md" ".harness/"; do
    grep -qxF "$line" "$tmp_repo/.gitignore" || { echo "Missing .gitignore line: $line" >&2; return 1; }
  done
  assert_json_field "$fix_json" '.doctor.checks[] | select(.name=="harness_outputs_gitignored") | .status' "OK"
  "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only gitignore --yes --json >/dev/null
  assert_eq "6" "$(wc -l < "$tmp_repo/.gitignore" | tr -d ' ')" "Re-running --fix must not duplicate .gitignore lines"

  local rules_json rc_rules=0
  rules_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only rules --yes --json) || rc_rules=$?
  assert_eq "0" "$rc_rules" "--fix --only rules must exit 0"
  local rule
  for rule in "$REPO_ROOT"/rules/*.md; do
    cmp -s "$rule" "$tmp_repo/.claude/rules/$(basename "$rule")" || { echo "Rule copy differs: $rule" >&2; return 1; }
  done
  assert_json_field "$rules_json" '.doctor.checks[] | select(.name=="rules_installed") | .status' "OK"

  # A differing project copy WARNs and is not overwritten by --fix
  echo "local edit" >> "$tmp_repo/.claude/rules/ios-swift.md"
  local warn_json rc_warn=0
  warn_json=$(_doctor_json "$tmp_repo") || rc_warn=$?
  assert_eq "0" "$rc_warn" "A differing rules copy must only warn"
  assert_json_field "$warn_json" '.checks[] | select(.name=="rules_installed") | .status' "WARN"
  "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only rules --yes --json >/dev/null
  assert_contains "$(cat "$tmp_repo/.claude/rules/ios-swift.md")" "local edit" "--fix must not overwrite a differing project rule"
}

test_harness_doctor_git_hooks_and_core_hooks_path_check() {
  local tmp_repo
  tmp_repo="$(make_temp_repo)"
  _doctor_env "$tmp_repo"

  # 1. Before session-start: reference-transaction absent -> WARN, healthy: true
  local pre_json rc_pre=0
  pre_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_pre=$?
  assert_eq "0" "$rc_pre" "Doctor must exit 0 when hook is absent (WARN)"
  assert_json_field "$pre_json" ".healthy" "true"
  assert_json_field "$pre_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
  assert_contains "$(printf '%s' "$pre_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "not installed"
  assert_contains "$(printf '%s' "$pre_json" | jq -r '.checks[] | select(.name=="git_hooks") | .fix')" "session-start.sh"

  # 2. After session-start: standard harness hook installed -> OK, healthy: true
  HARNESS_DISABLE_DAEMON=1 bash -c 'jq -nc --arg ws "$1" "{cwd: \$ws, session_id: \"doctor\", hook_event_name: \"SessionStart\", source: \"startup\"}" | "$2"' _ "$tmp_repo" "$REPO_ROOT/scripts/hooks/session-start.sh" >/dev/null
  local ok_json rc_ok=0
  ok_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_ok=$?
  assert_eq "0" "$rc_ok" "Doctor must exit 0 when harness reference-transaction hook is installed"
  assert_json_field "$ok_json" ".healthy" "true"
  assert_json_field "$ok_json" '.checks[] | select(.name=="git_hooks") | .status' "OK"
  assert_contains "$(printf '%s' "$ok_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "installed"

  # 2b. Relative core.hooksPath pointing to .git/hooks itself must stay OK
  git -C "$tmp_repo" config core.hooksPath .git/hooks
  local rel_ok_json rc_rel_ok=0
  rel_ok_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_rel_ok=$?
  assert_eq "0" "$rc_rel_ok" "Doctor must allow relative core.hooksPath pointing to default .git/hooks"
  assert_json_field "$rel_ok_json" '.checks[] | select(.name=="git_hooks") | .status' "OK"
  git -C "$tmp_repo" config --unset core.hooksPath

  # 2c. Non-executable hook (chmod 0644) -> WARN with not executable message
  chmod 0644 "$tmp_repo/.git/hooks/reference-transaction"
  local nonexec_json rc_nonexec=0
  nonexec_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_nonexec=$?
  assert_eq "0" "$rc_nonexec" "Doctor must exit 0 with WARN on non-executable hook"
  assert_json_field "$nonexec_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
  assert_contains "$(printf '%s' "$nonexec_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "not executable"

  # 2d. Outdated/stale harness block, missing env-reset prefix, START-without-END, and inverted END-before-START -> WARN (no crash)
  local current_block_no_unset
  current_block_no_unset=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print("#!/usr/bin/env bash\n" + harness_core._build_reference_transaction_harness_block())' "$REPO_ROOT/scripts/lib")
  local corrupt_hook
  for corrupt_hook in \
    $'#!/usr/bin/env bash\n# >>> ALPS-CC-HARNESS-REF-TX-START\necho stale\n# <<< ALPS-CC-HARNESS-REF-TX-END\n' \
    "$current_block_no_unset" \
    $'#!/usr/bin/env bash\n# ALPS-CC-HARNESS-USER-CHAIN\n_HARNESS_REF_TX_BUFFERED=1\n'"$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core._build_reference_transaction_harness_block())' "$REPO_ROOT/scripts/lib")"$'\n' \
    $'#!/usr/bin/env bash\n# >>> ALPS-CC-HARNESS-REF-TX-START\necho missing_end\n' \
    $'#!/usr/bin/env bash\n# <<< ALPS-CC-HARNESS-REF-TX-END\n# >>> ALPS-CC-HARNESS-REF-TX-START\n'
  do
    printf '%s' "$corrupt_hook" > "$tmp_repo/.git/hooks/reference-transaction"
    chmod 0755 "$tmp_repo/.git/hooks/reference-transaction"
    local stale_json rc_stale=0
    stale_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_stale=$?
    assert_eq "0" "$rc_stale" "Doctor must exit 0 with WARN on outdated/corrupt hook block"
    assert_json_field "$stale_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
    assert_contains "$(printf '%s' "$stale_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "outdated"
  done

  # 2e. Linked worktree doctor check resolves common hooks dir -> OK
  local wt_dir wt_json rc_wt=0
  wt_dir="$tmp_repo/../doctor-wt-$$"
  echo "$wt_dir" >> "$_HARNESS_TEMP_TRACKER"
  echo "wt" > "$tmp_repo/init.txt"
  git -C "$tmp_repo" add init.txt
  git -C "$tmp_repo" commit -m "init" --quiet
  rm -f "$tmp_repo/.git/hooks/reference-transaction"
  HARNESS_DISABLE_DAEMON=1 bash -c 'jq -nc --arg ws "$1" "{cwd: \$ws, session_id: \"doctor\", hook_event_name: \"SessionStart\", source: \"startup\"}" | "$2"' _ "$tmp_repo" "$REPO_ROOT/scripts/hooks/session-start.sh" >/dev/null
  git -C "$tmp_repo" worktree add "$wt_dir" -b "feat/doc-wt" --quiet
  wt_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$wt_dir" --json) || rc_wt=$?
  assert_eq "0" "$rc_wt" "Doctor must exit 0 on linked worktree with common hook installed"
  assert_json_field "$wt_json" '.checks[] | select(.name=="git_hooks") | .status' "OK"
  git -C "$tmp_repo" worktree remove --force "$wt_dir" >/dev/null 2>&1 || true

  # 3. Chained user hook -> INFO, healthy: true
  rm -f "$tmp_repo/.git/hooks/reference-transaction"
  cat <<'EOF' > "$tmp_repo/.git/hooks/reference-transaction"
#!/usr/bin/env bash
exit 0
EOF
  chmod +x "$tmp_repo/.git/hooks/reference-transaction"
  HARNESS_DISABLE_DAEMON=1 bash -c 'jq -nc --arg ws "$1" "{cwd: \$ws, session_id: \"doctor\", hook_event_name: \"SessionStart\", source: \"startup\"}" | "$2"' _ "$tmp_repo" "$REPO_ROOT/scripts/hooks/session-start.sh" >/dev/null
  local chain_json rc_chain=0
  chain_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_chain=$?
  assert_eq "0" "$rc_chain" "Doctor must exit 0 with chained user hook (INFO)"
  assert_json_field "$chain_json" ".healthy" "true"
  assert_json_field "$chain_json" '.checks[] | select(.name=="git_hooks") | .status' "INFO"
  assert_contains "$(printf '%s' "$chain_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "chained"

  # 4. Relative, absolute, and empty core.hooksPath overrides -> FAIL, healthy: false
  local bad_hooks_path
  for bad_hooks_path in "/tmp/evil-hooks" "./evil-hooks" ""; do
    git -C "$tmp_repo" config core.hooksPath "$bad_hooks_path"
    set +e
    local fail_json rc_fail=0
    fail_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json)
    rc_fail=$?
    set -e
    assert_eq "1" "$rc_fail" "Doctor must exit 1 when core.hooksPath is overridden ($bad_hooks_path)"
    assert_json_field "$fail_json" ".healthy" "false"
    assert_json_field "$fail_json" '.checks[] | select(.name=="git_hooks") | .status' "FAIL"
    if [ -z "$bad_hooks_path" ]; then
      assert_contains "$(printf '%s' "$fail_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "empty string"
    else
      assert_contains "$(printf '%s' "$fail_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "$bad_hooks_path"
    fi
    assert_contains "$(printf '%s' "$fail_json" | jq -r '.checks[] | select(.name=="git_hooks") | .fix')" "--unset core.hooksPath"
  done

  # 5. Unset core.hooksPath and install non-POSIX python3 hook and empty executable hook -> WARN, healthy: true
  git -C "$tmp_repo" config --unset core.hooksPath
  : > "$tmp_repo/.git/hooks/reference-transaction"
  chmod 0755 "$tmp_repo/.git/hooks/reference-transaction"
  local warn_empty_json rc_empty=0
  warn_empty_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_empty=$?
  assert_eq "0" "$rc_empty" "Doctor must exit 0 with WARN on empty executable hook"
  assert_json_field "$warn_empty_json" ".healthy" "true"
  assert_json_field "$warn_empty_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
  assert_contains "$(printf '%s' "$warn_empty_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "Custom user"

  cat <<'EOF' > "$tmp_repo/.git/hooks/reference-transaction"
#!/usr/bin/env python3
import sys
sys.exit(0)
EOF
  chmod +x "$tmp_repo/.git/hooks/reference-transaction"
  local warn_py_json rc_py=0
  warn_py_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_py=$?
  assert_eq "0" "$rc_py" "Doctor must exit 0 with WARN on non-POSIX custom hook"
  assert_json_field "$warn_py_json" ".healthy" "true"
  assert_json_field "$warn_py_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
  assert_contains "$(printf '%s' "$warn_py_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "Custom user"

  # 5b. Symlinked reference-transaction hook -> WARN, healthy: true
  local sym_target="$tmp_repo/../sym-ref-tx.sh"
  echo "$sym_target" >> "$_HARNESS_TEMP_TRACKER"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$sym_target"
  chmod +x "$sym_target"
  ln -sf "$sym_target" "$tmp_repo/.git/hooks/reference-transaction"
  local warn_sym_json rc_sym=0
  warn_sym_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_sym=$?
  assert_eq "0" "$rc_sym" "Doctor must exit 0 with WARN on symlink hook"
  assert_json_field "$warn_sym_json" ".healthy" "true"
  assert_json_field "$warn_sym_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
  assert_contains "$(printf '%s' "$warn_sym_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "symlink"
  rm -f "$tmp_repo/.git/hooks/reference-transaction"

  # 5c. Symlinked .git/hooks directory -> WARN, healthy: true
  local sym_hooks_dir="$tmp_repo/../sym-hooks-dir"
  echo "$sym_hooks_dir" >> "$_HARNESS_TEMP_TRACKER"
  mkdir -p "$sym_hooks_dir"
  rm -rf "$tmp_repo/.git/hooks"
  ln -s "$sym_hooks_dir" "$tmp_repo/.git/hooks"
  local warn_symdir_json rc_symdir=0
  warn_symdir_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_symdir=$?
  assert_eq "0" "$rc_symdir" "Doctor must exit 0 with WARN on symlinked .git/hooks dir"
  assert_json_field "$warn_symdir_json" ".healthy" "true"
  assert_json_field "$warn_symdir_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
  assert_contains "$(printf '%s' "$warn_symdir_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "symlink"
  rm -f "$tmp_repo/.git/hooks"
  mkdir -p "$tmp_repo/.git/hooks"

  # 5d. Unreadable hook (chmod 0000) -> WARN, healthy: true; ~/evil hooksPath -> FAIL; absolute default hooksPath -> OK
  if ! _should_skip_nonexec_mode_for_root; then
    printf '#!/usr/bin/env bash\nexit 0\n' > "$tmp_repo/.git/hooks/reference-transaction"
    chmod 0000 "$tmp_repo/.git/hooks/reference-transaction"
    local warn_unreadable_json rc_unr=0
    warn_unreadable_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_unr=$?
    chmod 0755 "$tmp_repo/.git/hooks/reference-transaction"
    assert_eq "0" "$rc_unr" "Doctor must exit 0 with WARN on unreadable hook"
    assert_json_field "$warn_unreadable_json" ".healthy" "true"
    assert_json_field "$warn_unreadable_json" '.checks[] | select(.name=="git_hooks") | .status' "WARN"
    assert_contains "$(printf '%s' "$warn_unreadable_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "Unable to read"
    rm -f "$tmp_repo/.git/hooks/reference-transaction"
  fi

  # shellcheck disable=SC2088
  git -C "$tmp_repo" config core.hooksPath "~/evil-hooks"
  local fail_tilde_json rc_tilde=0
  fail_tilde_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_tilde=$?
  assert_eq "1" "$rc_tilde" "Doctor must exit 1 with FAIL on ~/evil-hooks core.hooksPath"
  assert_json_field "$fail_tilde_json" ".healthy" "false"
  assert_json_field "$fail_tilde_json" '.checks[] | select(.name=="git_hooks") | .status' "FAIL"

  jq -nc --arg ws "$tmp_repo" '{cwd: $ws, session_id: "doctor", hook_event_name: "SessionStart", source: "startup"}' | HARNESS_DISABLE_DAEMON=1 "$REPO_ROOT/scripts/hooks/session-start.sh" >/dev/null
  git -C "$tmp_repo" config core.hooksPath "$tmp_repo/.git/hooks"
  local ok_abs_json rc_abs=0
  ok_abs_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --json) || rc_abs=$?
  git -C "$tmp_repo" config --unset core.hooksPath
  assert_eq "0" "$rc_abs" "Doctor must exit 0 when absolute core.hooksPath matches default hooks dir"
  assert_json_field "$ok_abs_json" ".healthy" "true"
  assert_json_field "$ok_abs_json" '.checks[] | select(.name=="git_hooks") | .status' "OK"

  # 6. Non-git directory -> INFO, healthy: true
  local non_git_dir non_git_json
  non_git_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-doc-nongit.XXXXXX")
  echo "$non_git_dir" >> "$_HARNESS_TEMP_TRACKER"
  non_git_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$non_git_dir" --json) || true
  assert_json_field "$non_git_json" '.checks[] | select(.name=="git_hooks") | .status' "INFO"
  assert_contains "$(printf '%s' "$non_git_json" | jq -r '.checks[] | select(.name=="git_hooks") | .message')" "Not a git repository"
}

test_harness_doctor_fix_dry_run_idempotency_and_partial_failure() {
  local tmp_repo calls
  tmp_repo=$(make_temp_repo)
  _doctor_env "$tmp_repo"
  calls="$CLAUDE_STUB_DIR/calls.log"
  echo '[]' > "$CLAUDE_STUB_DIR/plugins.json"
  echo '[]' > "$CLAUDE_STUB_DIR/marketplaces.json"
  export TYPESAFE_API_KEY="ts_live_fix_secret_4242"

  # 1. --fix --dry-run --only plugins -> plans marketplace adds + 13 project-scope installs, executes nothing
  local dry_json rc_dry=0
  dry_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --dry-run --only plugins --json) || rc_dry=$?
  assert_eq "0" "$rc_dry" "Doctor --fix --dry-run must exit 0"
  assert_json_field "$dry_json" ".mode" "dry-run"
  assert_json_field "$dry_json" ".fixSummary.planned" "15"
  assert_json_field "$dry_json" ".fixSummary.installed" "0"
  assert_json_field "$dry_json" '.actions[] | select(.name=="superpowers") | .commandStr' "claude plugin install superpowers@claude-plugins-official --scope project"
  assert_json_field "$dry_json" '.actions[] | select(.name=="marketplace:claude-plugins-official") | .commandStr' "claude plugin marketplace add anthropics/claude-plugins-official"
  assert_json_field "$dry_json" '.actions[] | select(.name=="marketplace:knowledge-work-plugins") | .commandStr' "claude plugin marketplace add anthropics/knowledge-work-plugins"
  assert_eq "" "$(cat "$calls")" "Dry-run must not execute any claude command"
  assert_not_contains "$dry_json" "ts_live_fix_secret_4242" "Dry-run output must never leak TYPESAFE_API_KEY"

  # 2. Non-interactive --fix without --yes -> aborts cleanly without mutating
  local abort_json rc_abort=0
  abort_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only plugins --json </dev/null) || rc_abort=$?
  assert_eq "1" "$rc_abort" "Non-interactive --fix without --yes must exit 1"
  assert_json_field "$abort_json" ".fixSummary.aborted" "15"
  assert_eq "" "$(cat "$calls")" "Aborted --fix must not execute any install commands"

  # 3. --fix --only plugins --yes -> adds marketplaces, installs everything at project scope, doctor re-runs green
  local fix_json rc_fix=0
  fix_json=$("$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only plugins --yes --json) || rc_fix=$?
  assert_eq "0" "$rc_fix" "Doctor --fix --only plugins --yes must exit 0 when all plugins install"
  assert_json_field "$fix_json" ".fixSummary.installed" "15"
  assert_json_field "$fix_json" ".fixSummary.failed" "0"
  assert_json_field "$fix_json" ".doctor.healthy" "true"
  assert_json_field "$fix_json" '.doctor.checks[] | select(.name=="superpowers") | .status' "OK"
  assert_not_contains "$fix_json" "ts_live_fix_secret_4242" "Fix output must never leak TYPESAFE_API_KEY"
  assert_contains "$(cat "$calls")" "plugin marketplace add anthropics/claude-plugins-official"
  assert_contains "$(cat "$calls")" "plugin install engineering@knowledge-work-plugins --scope project"

  # 4. Idempotency: re-running setup-deps --yes skips everything and executes zero commands
  : > "$calls"
  local idem_json rc_idem=0
  idem_json=$("$REPO_ROOT/scripts/harness-doctor.sh" setup-deps --workspace "$tmp_repo" --yes --json) || rc_idem=$?
  assert_eq "0" "$rc_idem" "Idempotent setup-deps re-run must exit 0"
  assert_json_field "$idem_json" ".fixSummary.installed" "0"
  assert_json_field "$idem_json" ".fixSummary.skipped" "13"
  assert_eq "" "$(cat "$calls")" "Idempotent re-run must not invoke claude"

  # 5. Partial failure: one install fails with a manual hint, the others still install
  echo '[]' > "$CLAUDE_STUB_DIR/plugins.json"
  local partial_json rc_partial=0
  partial_json=$(CLAUDE_STUB_FAIL_ID="postman@claude-plugins-official" \
                 "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only plugins --yes --json) || rc_partial=$?
  assert_eq "1" "$rc_partial" "Partial failure must exit 1"
  assert_json_field "$partial_json" ".fixSummary.installed" "12"
  assert_json_field "$partial_json" ".fixSummary.failed" "1"
  assert_json_field "$partial_json" '.actions[] | select(.name=="postman") | .status' "failed"
  assert_contains "$(printf '%s' "$partial_json" | jq -r '.actions[] | select(.name=="postman") | .manualHint')" "claude plugin install postman@claude-plugins-official --scope project"
  assert_json_field "$partial_json" '.doctor.checks[] | select(.name=="postman") | .status' "FAIL"
  assert_json_field "$partial_json" '.doctor.checks[] | select(.name=="firebase") | .status' "OK"

  # 6. Invalid --only group -> exit 2
  local bad_only_rc=0
  "$REPO_ROOT/scripts/harness-doctor.sh" --workspace "$tmp_repo" --fix --only invalid-group --yes >/dev/null 2>&1 || bad_only_rc=$?
  assert_eq "2" "$bad_only_rc" "Invalid --only group must exit 2"
}

run_tests "${1:-test_}"
