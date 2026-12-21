#!/usr/bin/env bash
# Alps CC Harness - Manifest & Root Configuration Tests
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"

test_claude_plugin_manifest() {
  local manifest="$REPO_ROOT/.claude-plugin/plugin.json"
  [ -f "$manifest" ] || { echo ".claude-plugin/plugin.json does not exist" >&2; return 1; }
  assert_json_field "$manifest" ".name" "alps-cc-harness"
  assert_json_field "$manifest" ".version" "1.2.0"
  [ ! -e "$REPO_ROOT/plugin.json" ] || { echo "root plugin.json must not exist" >&2; return 1; }
  [ ! -e "$REPO_ROOT/hooks.json" ] || { echo "root hooks.json must not exist" >&2; return 1; }
}

test_marketplace_manifest() {
  local marketplace="$REPO_ROOT/.claude-plugin/marketplace.json"
  [ -f "$marketplace" ] || { echo ".claude-plugin/marketplace.json does not exist" >&2; return 1; }
  assert_json_field "$marketplace" ".name" "alps-cc-harness"
  assert_json_field "$marketplace" ".plugins[0].name" "alps-cc-harness"
  assert_json_field "$marketplace" ".plugins[0].source" "./"
}

test_hooks_json_cc_schema() {
  local hooks="$REPO_ROOT/hooks/hooks.json"
  [ -f "$hooks" ] || { echo "hooks/hooks.json does not exist" >&2; return 1; }
  jq -e '
    (.hooks.PreToolUse | map(.matcher) | sort) == (["Write|Edit","Bash","Agent|Workflow"] | sort) and
    .hooks.PostToolUse[0].matcher == "Bash" and
    ([.hooks[][].hooks[].command] | length == 6) and
    ([.hooks[][].hooks[].command] | all(startswith("\"${CLAUDE_PLUGIN_ROOT}\"/scripts/hooks/")))
  ' "$hooks" >/dev/null || { echo "hooks/hooks.json does not match Claude Code schema" >&2; return 1; }
  jq -e '
    .hooks.SessionStart[0].hooks[0].timeout == 15 and
    .hooks.PreToolUse[0].hooks[0].timeout == 15 and
    .hooks.PreToolUse[1].hooks[0].timeout == 15 and
    .hooks.PreToolUse[2].hooks[0].timeout == 15 and
    .hooks.PostToolUse[0].hooks[0].timeout == 30 and
    .hooks.Stop[0].hooks[0].timeout == 15
  ' "$hooks" >/dev/null || { echo "hooks/hooks.json timeouts must match source (15/15/15/30/15)" >&2; return 1; }
}

test_mcp_json() {
  local mcp="$REPO_ROOT/.mcp.json"
  [ -f "$mcp" ] || { echo ".mcp.json does not exist" >&2; return 1; }
  assert_json_field "$mcp" '.mcpServers | keys | join(",")' "XcodeBuildMCP,graphify,jev"
}

test_project_scope_gate() {
  local repo home
  repo=$(make_temp_repo)
  home=$(make_temp_repo)
  rm -rf "$repo/.claude"
  mkdir -p "$home/.claude"
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  local enabled='{"enabledPlugins":{"alps-cc-harness@alps-cc-harness":true}}'
  local warning="Bu harness yalnızca proje kurulumunu destekler; eklentiyi projenin .claude/settings.json dosyasında etkinleştirin."
  local p_edit p_any
  p_edit=$(jq -nc --arg ws "$repo" --arg path "$repo/src/a.ts" \
    '{session_id: "scope", cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Write", tool_input: {file_path: $path, content: "x"}}')
  p_any=$(jq -nc --arg ws "$repo" '{session_id: "scope", cwd: $ws, hook_event_name: "SessionStart", source: "startup"}')

  _run_hook() {
    printf '%s' "$2" | (cd "$repo" && HOME="$home" HARNESS_DISABLE_DAEMON=1 "$REPO_ROOT/scripts/hooks/$1")
  }

  local scope hook out
  for scope in user_only none; do
    if [ "$scope" = "user_only" ]; then
      printf '%s\n' "$enabled" > "$home/.claude/settings.json"
    else
      rm -f "$home/.claude/settings.json"
    fi
    for hook in pre-edit-guard.sh pre-command-guard.sh pre-subagent-guard.sh post-command-hooks.sh stop-gate.sh; do
      out=$(_run_hook "$hook" "$p_edit")
      assert_eq "{}" "$(printf '%s' "$out" | jq -c .)" "$hook must emit {} when plugin scope is $scope"
    done
    out=$(_run_hook session-start.sh "$p_any")
    if [ "$scope" = "user_only" ]; then
      assert_json_field "$out" ".hookSpecificOutput.hookEventName" "SessionStart"
      assert_json_field "$out" ".hookSpecificOutput.additionalContext" "$warning"
    else
      assert_eq "{}" "$(printf '%s' "$out" | jq -c .)" "session-start must emit {} when plugin is not enabled"
    fi
  done

  mkdir -p "$repo/.claude"
  printf '%s\n' "$enabled" > "$repo/.claude/settings.json"

  # Nested repos and linked worktrees belong to the session project (pinned project root, as the hooks do)
  local wt_parent
  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-scope-wt.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  git init --quiet -b main "$repo/nested"
  git -C "$repo" worktree add --quiet "$wt_parent/wt2" -b wt2
  git -C "$repo" worktree add --quiet "$wt_parent/wt3" -b wt3
  _ignored_from() {
    HOME="$home" python3 -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import harness_core as h; from pathlib import Path
with h.harness_project_scope(h.harness_project_root(Path(sys.argv[2]))):
    print(h.is_harness_ignored(Path(sys.argv[3])))' "$REPO_ROOT/scripts/lib" "$1" "$2"
  }
  _bash_ignored() {
    HOME="$home" bash -c 'source "$1/scripts/hooks/common.sh"; if harness_is_ignored "$2"; then echo True; else echo False; fi' _ "$REPO_ROOT" "$1"
  }
  assert_eq "False" "$(_ignored_from "$repo" "$repo/nested")" "nested repo under the project must be enforced"
  assert_eq "False" "$(_ignored_from "$repo" "$wt_parent/wt2")" "linked worktree of the project must be enforced"
  assert_eq "False" "$(_bash_ignored "$repo")" "bash gate must enable the project"
  # settings.local.json false overrides settings.json true (Claude Code precedence)
  printf '{"enabledPlugins":{"alps-cc-harness@alps-cc-harness":false}}\n' > "$repo/.claude/settings.local.json"
  assert_eq "True" "$(_ignored_from "$repo" "$repo")" "settings.local.json false must win over settings.json true"
  assert_eq "True" "$(_bash_ignored "$repo")" "bash gate: settings.local.json false must win over settings.json true"
  rm -f "$repo/.claude/settings.local.json"
  rm -f "$repo/.claude/settings.json"
  mkdir -p "$wt_parent/wt2/.claude"
  printf '%s\n' "$enabled" > "$wt_parent/wt2/.claude/settings.local.json"
  assert_eq "False" "$(CLAUDE_PROJECT_DIR="$wt_parent/wt2" _ignored_from "$wt_parent/wt2" "$repo")" "main worktree must be enforced from a linked-worktree session"
  assert_eq "False" "$(CLAUDE_PROJECT_DIR="$wt_parent/wt2" _ignored_from "$wt_parent/wt2" "$wt_parent/wt3")" "sibling worktree must be enforced from a linked-worktree session"
  assert_eq "False" "$(CLAUDE_PROJECT_DIR="$wt_parent/wt2" _bash_ignored "$repo")" "bash gate must follow CLAUDE_PROJECT_DIR"
  assert_eq "True" "$(_bash_ignored "$repo")" "project without enablement must stay ignored"
  # Session started in a linked worktree; only the main worktree's gitignored settings.local.json enables the plugin
  rm -rf "$wt_parent/wt2/.claude"
  printf '%s\n' "$enabled" > "$repo/.claude/settings.local.json"
  assert_eq "False" "$(CLAUDE_PROJECT_DIR="$wt_parent/wt2" _ignored_from "$wt_parent/wt2" "$wt_parent/wt2")" "linked-worktree session must fall back to the main worktree enablement"
  assert_eq "False" "$(CLAUDE_PROJECT_DIR="$wt_parent/wt2" _bash_ignored "$wt_parent/wt2")" "bash gate: linked-worktree session must fall back to the main worktree enablement"
  rm -f "$repo/.claude/settings.local.json"
  printf '%s\n' "$enabled" > "$repo/.claude/settings.json"
  out=$(_run_hook session-start.sh "$p_any")
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.additionalContext')" "Active Git Branch: main" "project-scope session-start must emit harness status"
  out=$(_run_hook pre-edit-guard.sh "$p_edit")
  assert_eq "deny" "$(printf '%s' "$out" | hook_decision)" "project-scope enabled plugin must deny src write on main"
}

test_logo_svg_square_and_present() {
  [ -s "$REPO_ROOT/assets/logo.svg" ] || { echo "assets/logo.svg does not exist or is empty" >&2; return 1; }
  grep -Eq 'viewBox="0 0 256 256"' "$REPO_ROOT/assets/logo.svg"
}

test_gitignore_entries() {
  [ -f "$REPO_ROOT/.gitignore" ] || { echo ".gitignore does not exist" >&2; return 1; }
  grep -Fqx ".harness/" "$REPO_ROOT/.gitignore"
  grep -Fqx ".worktrees/" "$REPO_ROOT/.gitignore"
  grep -Fqx ".superpowers/" "$REPO_ROOT/.gitignore"
  grep -Fqx "*.tmp" "$REPO_ROOT/.gitignore"
  grep -Fqx ".DS_Store" "$REPO_ROOT/.gitignore"
}

test_helpers_temp_repo() {
  local repo
  repo=$(make_temp_repo)
  [ -d "$repo/.git" ]
  assert_eq "Harness Test" "$(git -C "$repo" config user.name)"
  assert_eq "harness@test.local" "$(git -C "$repo" config user.email)"
}

test_runner_fails_on_intermediate_command_failure() {
  local runner_test
  runner_test=$(bash -c '
    source "'"$REPO_ROOT"'/tests/test-helpers.sh"
    test_sub_intermediate_fail() {
      false
      true
    }
    run_tests test_sub_intermediate_fail
  ' 2>&1 || true)
  assert_contains "$runner_test" "FAIL" "Test runner must report FAIL when intermediate command fails"
  assert_contains "$runner_test" "0 passed, 1 failed" "Test runner summary must show failure"
}

test_helpers_temp_repo_cleanup_on_process_exit() {
  local repo_before repo_after parent_tracker
  repo_before=$(make_temp_repo)
  parent_tracker="$_HARNESS_TEMP_TRACKER"

  local script_output
  script_output=$(bash -c '
    source "'"$REPO_ROOT"'/tests/test-helpers.sh"
    repo=$(make_temp_repo)
    echo "REPO=$repo"
    echo "TRACKER=$_HARNESS_TEMP_TRACKER"
  ')
  local child_repo_dir child_tracker_file
  child_repo_dir=$(echo "$script_output" | grep '^REPO=' | cut -d= -f2-)
  child_tracker_file=$(echo "$script_output" | grep '^TRACKER=' | cut -d= -f2-)

  if [ -z "$child_repo_dir" ] || [ -z "$child_tracker_file" ]; then
    echo "Failed to capture child_repo_dir or child_tracker_file from child process" >&2
    return 1
  fi

  # Child process resources must be cleaned up on child exit
  if [ -d "$child_repo_dir" ]; then
    echo "Temporary directory $child_repo_dir was NOT cleaned up on child process exit" >&2
    return 1
  fi
  if [ -f "$child_tracker_file" ]; then
    echo "Tracker file $child_tracker_file was NOT cleaned up on child process exit" >&2
    return 1
  fi

  # Child tracker file must be distinct from parent tracker file
  assert_eq "1" "$([ "$child_tracker_file" != "$parent_tracker" ] && echo 1 || echo 0)" \
    "Child tracker file must be isolated from parent tracker file"

  repo_after=$(make_temp_repo)

  # Parent tracker and repos created before and after child exit must still exist
  if [ ! -f "$_HARNESS_TEMP_TRACKER" ]; then
    echo "Parent tracker file $_HARNESS_TEMP_TRACKER was prematurely deleted by child process" >&2
    return 1
  fi
  if [ ! -d "$repo_before" ]; then
    echo "Parent repo_before $repo_before was prematurely deleted by child process" >&2
    return 1
  fi
  if [ ! -d "$repo_after" ]; then
    echo "Parent repo_after $repo_after was not created or was deleted" >&2
    return 1
  fi
}

test_master_runner_exit_codes_and_bash4_arithmetic() {
  local tmp_dir
  tmp_dir=$(make_temp_repo)
  mkdir -p "$tmp_dir/tests"
  cp "$REPO_ROOT/tests/run-all.sh" "$tmp_dir/tests/run-all.sh"
  cp "$REPO_ROOT/tests/test-helpers.sh" "$tmp_dir/tests/test-helpers.sh"
  chmod +x "$tmp_dir/tests/run-all.sh"

  # 1. Fail-closed guard when 0 test-*.sh suites exist
  local empty_out rc_empty=0
  empty_out=$(bash "$tmp_dir/tests/run-all.sh" 2>&1) || rc_empty=$?
  assert_eq "1" "$rc_empty" "Master runner must exit 1 when no test-*.sh suites exist"
  assert_contains "$empty_out" "No test suites found" "Master runner must emit clear message when no test suites exist"

  # 2. Alphabetical execution order (test-a.sh must execute before test-b.sh) & sort pipeline presence
  local order_file="$tmp_dir/order.txt"
  cat <<'EOF' > "$tmp_dir/tests/test-b.sh"
#!/usr/bin/env bash
printf 'b' >> "$ORDER_FILE"
EOF
  cat <<'EOF' > "$tmp_dir/tests/test-a.sh"
#!/usr/bin/env bash
printf 'a' >> "$ORDER_FILE"
EOF
  chmod +x "$tmp_dir/tests/test-b.sh" "$tmp_dir/tests/test-a.sh"

  local order_rc=0
  ORDER_FILE="$order_file" bash "$tmp_dir/tests/run-all.sh" --serial >/dev/null 2>&1 || order_rc=$?
  assert_eq "0" "$order_rc" "Master runner must exit 0 when alphabetical suites pass"
  assert_eq "ab" "$(cat "$order_file")" "Master runner (--serial) must execute test suites in alphabetical order"
  local par_out par_rc=0
  par_out=$(ORDER_FILE="$order_file" bash "$tmp_dir/tests/run-all.sh" --jobs 2 2>&1) || par_rc=$?
  assert_eq "0" "$par_rc" "Master runner (--jobs 2) must exit 0 when suites pass"
  assert_eq "test-a.sh test-b.sh" "$(printf '%s\n' "$par_out" | sed -n 's/.*\[PASS\] tests\/\(test-[ab]\.sh\).*/\1/p' | tr '\n' ' ' | sed 's/ $//')" "Master runner (--jobs 2) must report suites in alphabetical order"
  grep -q '| sort' "$REPO_ROOT/tests/run-all.sh" || { echo "tests/run-all.sh must sort discovered suites" >&2; return 1; }
  rm -f "$tmp_dir/tests/test-a.sh" "$tmp_dir/tests/test-b.sh" "$order_file"

  # 3. Pass/fail exit codes and summary counts
  cat <<'EOF' > "$tmp_dir/tests/test-pass.sh"
#!/usr/bin/env bash
exit 0
EOF
  chmod +x "$tmp_dir/tests/test-pass.sh"

  local pass_out rc_pass=0
  pass_out=$(bash "$tmp_dir/tests/run-all.sh" 2>&1) || rc_pass=$?
  assert_eq "0" "$rc_pass" "Master runner must exit 0 when all suites pass"
  assert_contains "$pass_out" "1 passed, 0 failed, 1 total" "Master runner must report 1 passed, 0 failed, 1 total"

  # 3b. Interpreter propagation: /bin/bash run-all.sh must execute child suites via $BASH, not PATH bash
  local fake_bin_dir="$tmp_dir/fake-bin"
  mkdir -p "$fake_bin_dir"
  cat <<'EOF' > "$fake_bin_dir/bash"
#!/bin/sh
echo "WRONG_PATH_BASH_INVOKED" >&2
exit 99
EOF
  chmod +x "$fake_bin_dir/bash"
  local prop_out prop_rc=0
  prop_out=$(PATH="$fake_bin_dir:$PATH" /bin/bash "$tmp_dir/tests/run-all.sh" 2>&1) || prop_rc=$?
  assert_eq "0" "$prop_rc" "Master runner invoked via /bin/bash must propagate /bin/bash to child suites rather than PATH bash"
  assert_not_contains "$prop_out" "WRONG_PATH_BASH_INVOKED" "run-all.sh must not resolve child bash via PATH"

  cat <<'EOF' > "$tmp_dir/tests/test-fail.sh"
#!/usr/bin/env bash
exit 1
EOF
  chmod +x "$tmp_dir/tests/test-fail.sh"

  local fail_out rc_fail=0
  fail_out=$(bash "$tmp_dir/tests/run-all.sh" 2>&1) || rc_fail=$?
  assert_eq "1" "$rc_fail" "Master runner must exit 1 when any suite fails"
  assert_contains "$fail_out" "1 passed, 1 failed, 2 total" "Master runner must report 1 passed, 1 failed, 2 total"

  # 4. run_tests() alphabetical sort verification (6 scrambled functions) & empty-pattern fail-closed check
  local helper_order_file="$tmp_dir/helper_order.txt"
  cat <<'EOF' > "$tmp_dir/helper-sort-test.sh"
#!/usr/bin/env bash
source "$HELPER_PATH"
test_m() { printf 'm' >> "$HELPER_ORDER_FILE"; }
test_z() { printf 'z' >> "$HELPER_ORDER_FILE"; }
test_b() { printf 'b' >> "$HELPER_ORDER_FILE"; }
test_y() { printf 'y' >> "$HELPER_ORDER_FILE"; }
test_a() { printf 'a' >> "$HELPER_ORDER_FILE"; }
test_c() { printf 'c' >> "$HELPER_ORDER_FILE"; }
run_tests "$@"
EOF
  chmod +x "$tmp_dir/helper-sort-test.sh"
  local helper_rc=0
  HELPER_PATH="$REPO_ROOT/tests/test-helpers.sh" HELPER_ORDER_FILE="$helper_order_file" HARNESS_TEST_FUNC_JOBS=1 bash "$tmp_dir/helper-sort-test.sh" >/dev/null 2>&1 || helper_rc=$?
  assert_eq "0" "$helper_rc" "run_tests() must exit 0 when sorted helper tests pass"
  assert_eq "abcmyz" "$(cat "$helper_order_file")" "run_tests() must execute scrambled test_* functions in alphabetical order"
  grep -q '| sort' "$REPO_ROOT/tests/test-helpers.sh" || { echo "tests/test-helpers.sh must sort discovered test functions" >&2; return 1; }

  local no_match_out no_match_rc=0
  no_match_out=$(HELPER_PATH="$REPO_ROOT/tests/test-helpers.sh" HELPER_ORDER_FILE="$helper_order_file" bash "$tmp_dir/helper-sort-test.sh" "test_nonexistent_" 2>&1) || no_match_rc=$?
  assert_eq "1" "$no_match_rc" "run_tests() must exit 1 when pattern matches 0 tests"
  assert_contains "$no_match_out" "No tests found matching pattern" "run_tests() must report missing test pattern"

  : > "$helper_order_file"
  local empty_pat_rc=0
  HELPER_PATH="$REPO_ROOT/tests/test-helpers.sh" HELPER_ORDER_FILE="$helper_order_file" HARNESS_TEST_FUNC_JOBS=1 bash "$tmp_dir/helper-sort-test.sh" "" >/dev/null 2>&1 || empty_pat_rc=$?
  assert_eq "0" "$empty_pat_rc" "run_tests '' must default to 'test_' pattern and exit 0"
  assert_eq "abcmyz" "$(cat "$helper_order_file")" "run_tests '' must execute all 6 scrambled test_* functions alphabetically"

  # 5. run_tests() must surface SKIP: messages (without leaking non-SKIP stdout/stderr) even when test exits 0
  cat <<'EOF' > "$tmp_dir/helper-skip-test.sh"
#!/usr/bin/env bash
source "$HELPER_PATH"
test_skip_surface() {
  echo "NORMAL_OUTPUT_SHOULD_STAY_HIDDEN"
  echo "SKIP: root (uid 0) bypasses non-executable file mode check" >&2
  return 0
}
run_tests "$@"
EOF
  chmod +x "$tmp_dir/helper-skip-test.sh"
  local skip_surface_out skip_surface_rc=0
  skip_surface_out=$(HELPER_PATH="$REPO_ROOT/tests/test-helpers.sh" bash "$tmp_dir/helper-skip-test.sh" 2>&1) || skip_surface_rc=$?
  assert_eq "0" "$skip_surface_rc" "run_tests() must exit 0 when skipped test passes"
  assert_contains "$skip_surface_out" "SKIP: root (uid 0)" "run_tests() must surface SKIP: messages on passing runs"
  assert_not_contains "$skip_surface_out" "NORMAL_OUTPUT_SHOULD_STAY_HIDDEN" "run_tests() must suppress non-SKIP output on passing runs"

  local inc_matches="" inc_rc=0
  inc_matches=$(grep -rnE '\(\([[:space:]]*((\+\+|--)[[:space:]]*[a-zA-Z_][a-zA-Z0-9_]*|[a-zA-Z_][a-zA-Z0-9_]*[[:space:]]*(\+\+|--))[[:space:]]*\)\)' "$REPO_ROOT/scripts" "$REPO_ROOT/tests") || inc_rc=$?
  [ "$inc_rc" -eq 0 ] || [ "$inc_rc" -eq 1 ] || { echo "grep arithmetic check failed with exit $inc_rc" >&2; return 1; }
  assert_eq "" "$inc_matches" "scripts/ and tests/ must not contain increment/decrement ((...)) arithmetic (unsafe under set -euo pipefail in Bash 4+)"
}

test_github_actions_ci_workflow_contract() {
  local wf_file="$REPO_ROOT/.github/workflows/test.yml"
  [ -f "$wf_file" ] || { echo "CI workflow missing: $wf_file" >&2; return 1; }

  python3 - "$wf_file" <<'PYEOF'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")

def fail(msg: str) -> None:
    raise AssertionError(msg)

if "harness-doctor.sh" in text:
    fail("CI workflow must NOT run harness-doctor.sh until Faz 4 tiering")
if "self-hosted" in text:
    fail("CI workflow must NOT route PR jobs to self-hosted runners")
if "continue-on-error" in text:
    fail("CI workflow must not declare continue-on-error anywhere (raw or templated)")
if "|| true" in text:
    fail("CI workflow must not suppress failures with || true")
if not re.search(
    r"(?ms)^on:\s*\n  push:\s*\n    branches:\s*\[main(?:, release/v2)?\]\s*\n  pull_request:\s*\n    branches:\s*\[main(?:, release/v2)?\]\s*\n  workflow_dispatch:\s*$",
    text,
):
    fail("CI workflow must scope push and pull_request triggers to [main] (or [main, release/v2] during the v2 line) with workflow_dispatch")
if not re.search(
    r"(?ms)^concurrency:\s*\n  group:\s*\$\{\{\s*github\.workflow\s*\}\}-\$\{\{\s*github\.ref\s*\}\}\s*\n  cancel-in-progress:\s*true\s*$",
    text,
):
    fail("CI workflow must declare concurrency group cancelling stale runs in-progress")
if not re.search(r"(?m)^permissions:\s*\n  contents:\s*read\s*\n\njobs:\s*$", text):
    fail("CI workflow must declare strict top-level 'permissions: contents: read'")

jobs: dict[str, str] = {}
jobs_m = re.search(r"(?ms)^jobs:\s*\n(.*)\Z", text)
if not jobs_m:
    fail("CI workflow missing top-level 'jobs:' block")
for jm in re.finditer(r"(?ms)^  ([a-zA-Z0-9_-]+):\s*\n(.*?)(?=^  [a-zA-Z0-9_-]+:\s*\n|\Z)", jobs_m.group(1)):
    if jm.group(1) in jobs:
        fail(f"Duplicate job key: {jm.group(1)}")
    jobs[jm.group(1)] = jm.group(2)
if set(jobs.keys()) != {"test", "test-macos"}:
    fail(f"Expected exact job set {{'test', 'test-macos'}}, got {set(jobs.keys())!r}")

expected_checkout = "actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4"
all_uses = re.findall(r"(?m)^\s*(?:-\s*)?uses:\s*(.+)$", text)
if len(all_uses) != 2 or any(u.strip() != expected_checkout for u in all_uses):
    fail(f"Every uses entry must equal {expected_checkout!r}, got {all_uses!r}")
if "${{" in re.sub(r"(?m)^  group:\s*\$\{\{\s*github\.workflow\s*\}\}-\$\{\{\s*github\.ref\s*\}\}\s*$", "", text):
    fail("CI workflow must not contain ${{ ... }} outside concurrency.group (blocks shell injection)")
if re.search(r"(?m)^[a-zA-Z0-9_-]+:", jobs_m.group(1)):
    fail("CI workflow must not declare trailing top-level keys after jobs:")

for jname, jbody in jobs.items():
    for forbidden in ("permissions:", "needs:"):
        if re.search(rf"(?m)^    {forbidden}", jbody):
            fail(f"Job '{jname}' must not declare job-level '{forbidden}'")
    if re.search(r"(?m)^        if:", jbody):
        fail(f"Job '{jname}' must not declare step-level 'if:'")
    if not re.search(r"(?ms)^      - uses: " + re.escape(expected_checkout) + r"\n        with:\n          persist-credentials: false\s*$", jbody):
        fail(f"Job '{jname}' checkout step must pin exact SHA with persist-credentials: false")
    if not re.search(r'(?ms)^    env:\s*\n      HARNESS_PERF_BUDGET_MS: "5000"\s*\n', jbody):
        fail(f"Job '{jname}' env must set HARNESS_PERF_BUDGET_MS: \"5000\"")

test_body = jobs["test"]
if re.search(r"(?m)^    if:", test_body):
    fail("test job must not declare job-level 'if:'")
if not re.search(r"(?m)^    runs-on:\s*ubuntu-latest\s*$", test_body) or not re.search(r"(?m)^    timeout-minutes:\s*30\s*$", test_body):
    fail("test job must specify runs-on: ubuntu-latest and timeout-minutes: 30")
if not re.search(r"(?m)^        run:\s*shellcheck -S warning scripts/\*\.sh scripts/hooks/\*\.sh tests/\*\.sh\s*$", test_body):
    fail("test job must run exact 'shellcheck -S warning scripts/*.sh scripts/hooks/*.sh tests/*.sh'")
if not re.search(r"(?m)^        run:\s*bash tests/run-all\.sh\s*$", test_body):
    fail("test job must run exact 'bash tests/run-all.sh'")

macos_body = jobs["test-macos"]
if not re.search(r"(?m)^    if:\s*github\.event_name == 'workflow_dispatch'\s*$", macos_body):
    fail("test-macos job must be gated strictly on github.event_name == 'workflow_dispatch'")
if not re.search(r"(?m)^    runs-on:\s*macos-latest\s*$", macos_body) or not re.search(r"(?m)^    timeout-minutes:\s*30\s*$", macos_body):
    fail("test-macos job must specify runs-on: macos-latest and timeout-minutes: 30")
if not re.search(r"(?m)^        run:\s*/bin/bash tests/run-all\.sh\s*$", macos_body):
    fail("test-macos job must run exact '/bin/bash tests/run-all.sh'")
PYEOF
}

run_tests "$@"
