#!/usr/bin/env bash
# Alps CC Harness - PreToolUse & PostToolUse Command Hook Tests (test-command-hooks-gates.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

PRE_COMMAND_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
POST_COMMAND_HOOKS="$REPO_ROOT/scripts/hooks/post-command-hooks.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

test_infinite_mobile_log_streams_blocked_but_snapshot_allowed() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # 1. adb logcat without -d -> deny
  local p_adb_deny
  p_adb_deny=$(jq -nc --arg ws "$repo" --arg cmd "adb logcat" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_adb_deny
  out_adb_deny=$(printf '%s' "$p_adb_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_adb_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "adb logcat must be denied"
  local reason_adb
  reason_adb=$(printf '%s' "$out_adb_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  assert_contains "$reason_adb" "scripts/mobile-logs.sh" "Reason must suggest scripts/mobile-logs.sh"

  # 2. adb with target device flag without -d -> deny
  local p_adb_dev
  p_adb_dev=$(jq -nc --arg ws "$repo" --arg cmd "adb -s emulator-5554 logcat" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_adb_dev
  out_adb_dev=$(printf '%s' "$p_adb_dev" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_adb_dev" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "adb -s emulator-5554 logcat must be denied"

  # 3. xcrun simctl spawn booted log stream without --timeout / --last -> deny
  local p_simctl_deny
  p_simctl_deny=$(jq -nc --arg ws "$repo" --arg cmd "xcrun simctl spawn booted log stream" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_simctl_deny
  out_simctl_deny=$(printf '%s' "$p_simctl_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_simctl_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "xcrun simctl log stream must be denied"
  local reason_simctl
  reason_simctl=$(printf '%s' "$out_simctl_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  assert_contains "$reason_simctl" "scripts/mobile-logs.sh" "Reason must suggest scripts/mobile-logs.sh"

  # 4. simctl log stream without xcrun -> deny
  local p_bare_simctl
  p_bare_simctl=$(jq -nc --arg ws "$repo" --arg cmd "simctl log stream" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_bare_simctl
  out_bare_simctl=$(printf '%s' "$p_bare_simctl" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_bare_simctl" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "simctl log stream must be denied"

  # 5. adb logcat with -d and --pid -> allow
  local p_adb_allow
  p_adb_allow=$(jq -nc --arg ws "$repo" --arg cmd "adb logcat -d --pid=123" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_adb_allow
  out_adb_allow=$(printf '%s' "$p_adb_allow" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_adb_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "adb logcat -d must be allowed"

  # 6. xcrun simctl with --timeout -> allow
  local p_simctl_allow
  p_simctl_allow=$(jq -nc --arg ws "$repo" --arg cmd "xcrun simctl spawn booted log stream --timeout 5" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_simctl_allow
  out_simctl_allow=$(printf '%s' "$p_simctl_allow" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_simctl_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "simctl log stream with --timeout must be allowed"

  # 7. simctl with --last -> allow
  local p_simctl_last
  p_simctl_last=$(jq -nc --arg ws "$repo" --arg cmd "simctl log stream --last 2m" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_simctl_last
  out_simctl_last=$(printf '%s' "$p_simctl_last" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_simctl_last" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "simctl log stream with --last must be allowed"
}

test_quoted_commit_message_does_not_trigger_gates() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # 1. Commit message mentioning dangerous commands in quotes
  local p_commit
  p_commit=$(jq -nc --arg ws "$repo" --arg cmd 'git commit -m "chore: ready for gh pr create and adb logcat"' \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_commit
  out_commit=$(printf '%s' "$p_commit" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_commit" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Quoted commit message mentioning gates must be allowed"

  # 2. Echo with npm install
  local p_echo
  p_echo=$(jq -nc --arg ws "$repo" --arg cmd 'echo "npm install foo"' \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_echo
  out_echo=$(printf '%s' "$p_echo" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_echo" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Echoing package install command must be allowed"

  # 3. Commit message mentioning push to main
  local p_commit2
  p_commit2=$(jq -nc --arg ws "$repo" --arg cmd 'git commit -m "git push origin main fixed"' \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_commit2
  out_commit2=$(printf '%s' "$p_commit2" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_commit2" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Quoted commit message mentioning push to main must be allowed"
}

test_chained_package_install_requires_context7_stamp() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feature/pkg-test" --quiet

  # 1. Bare npm ci and npm install are always allowed
  local p_bare_ci
  p_bare_ci=$(jq -nc --arg ws "$repo" --arg cmd "npm ci" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_bare_ci
  out_bare_ci=$(printf '%s' "$p_bare_ci" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_bare_ci" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Bare npm ci must be allowed"

  local p_bare_install
  p_bare_install=$(jq -nc --arg ws "$repo" --arg cmd "npm install" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_bare_install
  out_bare_install=$(printf '%s' "$p_bare_install" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_bare_install" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Bare npm install must be allowed"

  # 2. Chained npm install with version and flags without stamp -> deny
  local p_pkg_deny
  p_pkg_deny=$(jq -nc --arg ws "$repo" --arg cmd "cd app && npm install zod@^3.23.0 --save-dev" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_pkg_deny
  out_pkg_deny=$(printf '%s' "$p_pkg_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pkg_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unverified package install must be denied"
  local reason_pkg
  reason_pkg=$(printf '%s' "$out_pkg_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  assert_contains "$reason_pkg" "zod" "Reason must name unverified package 'zod'"
  assert_contains "$reason_pkg" "context7" "Reason must mention context7"
  assert_contains "$reason_pkg" "\"$REPO_ROOT/scripts/stamp-gate.sh\" context7" "Reason must give the quoted absolute stamp-gate.sh path"

  # 3. Stamp context7 for zod
  "$STAMP_GATE" context7 --package zod --version 3.23.8 --source greenfield-latest --workspace "$repo"

  # 4. Same chained npm install now allowed
  local out_pkg_allow
  out_pkg_allow=$(printf '%s' "$p_pkg_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pkg_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Verified package install must be allowed"

  # 5. Scoped package @angular/core@19.0.0
  local p_scoped_deny
  p_scoped_deny=$(jq -nc --arg ws "$repo" --arg cmd "pnpm add @angular/core@19.0.0" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_scoped_deny
  out_scoped_deny=$(printf '%s' "$p_scoped_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_scoped_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unverified scoped package must be denied"
  local reason_scoped
  reason_scoped=$(printf '%s' "$out_scoped_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  assert_contains "$reason_scoped" "@angular/core" "Reason must name unverified scoped package"

  # 6. Verify package via ## Global Constraints in docs/superpowers/specs/*.md
  mkdir -p "$repo/docs/superpowers/specs"
  cat << 'EOF' > "$repo/docs/superpowers/specs/01-auth-spec.md"
# Spec: Auth

## Global Constraints

- **Packages:**
  - `@angular/core`: Angular framework version 19
  - `express`: Minimalist web framework
- **Limits:** Query results return at most 100 rows per page.
EOF

  local out_scoped_allow
  out_scoped_allow=$(printf '%s' "$p_scoped_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_scoped_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Package declared in Global Constraints must be allowed"

  # 6b. Short package name 'ws' must NOT false-match 'rows' in Global Constraints
  local p_ws_deny
  p_ws_deny=$(jq -nc --arg ws "$repo" --arg cmd "npm install ws" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_ws_deny
  out_ws_deny=$(printf '%s' "$p_ws_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_ws_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Short package 'ws' must not substring-match 'rows' in Global Constraints"
  assert_contains "$(printf '%s' "$out_ws_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "ws"

  # 7. dotnet add package Foo -> deny, dotnet package add Foo -> deny, dotnet package search Foo -> allow
  local p_dotnet_search
  p_dotnet_search=$(jq -nc --arg ws "$repo" --arg cmd "dotnet package search Serilog" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_dotnet_search
  out_dotnet_search=$(printf '%s' "$p_dotnet_search" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_dotnet_search" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "dotnet package search Serilog must be allowed without context7 stamp"

  local p_dotnet_pkg_add
  p_dotnet_pkg_add=$(jq -nc --arg ws "$repo" --arg cmd "dotnet package add Serilog" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_dotnet_pkg_add
  out_dotnet_pkg_add=$(printf '%s' "$p_dotnet_pkg_add" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_dotnet_pkg_add" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "dotnet package add Serilog must be denied before Context7 stamp"
  assert_contains "$(printf '%s' "$out_dotnet_pkg_add" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Serilog"

  local p_dotnet_deny
  p_dotnet_deny=$(jq -nc --arg ws "$repo" --arg cmd "dotnet add app.csproj package Serilog.AspNetCore --version 8.0.0" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_dotnet_deny
  out_dotnet_deny=$(printf '%s' "$p_dotnet_deny" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_dotnet_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unverified dotnet package must be denied"
  assert_contains "$(printf '%s' "$out_dotnet_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Serilog.AspNetCore"

  # 8. I1 & I2: Wrapper commands + yarn/uv/cargo + leading/directory package-manager flags must require Context7
  local pkg_case pkg_cmd pkg_expected out_pkg_cmd
  for pkg_case in \
    "command npm install dayjs|dayjs" \
    "yarn add lodash|lodash" \
    "uv add requests|requests" \
    "cargo add serde|serde" \
    "npm --prefix app install axios|axios" \
    "pnpm add -w dayjs|dayjs" \
    "pnpm --dir app add dayjs|dayjs" \
    "yarn --cwd app add lodash|lodash" \
    "uv add --directory app requests|requests" \
    "uv --directory app add requests|requests" \
    "cargo add --manifest-path app/Cargo.toml serde|serde" \
    "sudo -u root npm install left-pad|left-pad" \
    "sudo -g wheel npm install left-pad|left-pad" \
    "exec -ca fake npm install left-pad|left-pad"
  do
    pkg_cmd="${pkg_case%%|*}"
    pkg_expected="${pkg_case#*|}"
    out_pkg_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$pkg_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_pkg_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unverified package install must be denied: $pkg_cmd"
    assert_contains "$(printf '%s' "$out_pkg_cmd" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "$pkg_expected"
  done

  PYTHONPATH="$REPO_ROOT/scripts/lib" python3 - << 'PYEOF'
import harness_core

cases = [
    (["npm", "--prefix", "app", "install", "axios"], ["axios"]),
    (["pnpm", "add", "-w", "zod"], ["zod"]),
    (["pnpm", "--dir", "app", "add", "zod"], ["zod"]),
    (["yarn", "--cwd", "app", "add", "lodash"], ["lodash"]),
    (["uv", "add", "--directory", "app", "requests"], ["requests"]),
    (["uv", "--directory", "app", "add", "requests"], ["requests"]),
    (["cargo", "add", "--manifest-path", "app/Cargo.toml", "serde"], ["serde"]),
]
for tokens, expected in cases:
    got = harness_core.extract_install_packages(tokens)
    assert got == expected, (tokens, got, expected)
PYEOF

  # 9. I1: Behavioural directory-flag resolution against linked worktree with distinct Context7 state
  local wt_pkg_root wt_pkg pkg_name wt_cmd out_wt
  wt_pkg_root=$(mktemp -d "${TMPDIR:-/tmp}/harness-pkg-wt.XXXXXX")
  echo "$wt_pkg_root" >> "$_HARNESS_TEMP_TRACKER"
  wt_pkg="$wt_pkg_root/wt"
  git -C "$repo" worktree add "$wt_pkg" -b "feat/pkg-wt" --quiet
  touch "$wt_pkg/Cargo.toml"
  for pkg_name in axios dayjs lodash requests serde; do
    "$STAMP_GATE" context7 --package "$pkg_name" --version 1.0.0 --source locked --workspace "$wt_pkg" >/dev/null
  done
  for wt_cmd in \
    "npm --prefix \"$wt_pkg\" install axios" \
    "npm --prefix=\"$wt_pkg\" install axios" \
    "pnpm --dir \"$wt_pkg\" add dayjs" \
    "pnpm --dir=\"$wt_pkg\" add dayjs" \
    "pnpm -C \"$wt_pkg\" add dayjs" \
    "yarn --cwd \"$wt_pkg\" add lodash" \
    "yarn --cwd=\"$wt_pkg\" add lodash" \
    "uv --directory \"$wt_pkg\" add requests" \
    "uv --directory=\"$wt_pkg\" add requests" \
    "uv add --project \"$wt_pkg\" requests" \
    "uv add --project=\"$wt_pkg\" requests" \
    "cargo add --manifest-path \"$wt_pkg/Cargo.toml\" serde" \
    "cargo add --manifest-path=\"$wt_pkg/Cargo.toml\" serde"
  do
    out_wt=$(jq -nc --arg ws "$repo" --arg cmd "$wt_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_wt" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Directory-flagged install stamped in linked worktree must be allowed: $wt_cmd"
  done
  out_wt=$(jq -nc --arg ws "$repo" --arg cmd "npm --prefix \"$wt_pkg\" install left-pad" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_wt" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unstamped package in linked worktree must still be denied"

  # TDD C2: Conditional cd after true || must not move npm install target to stamped linked worktree
  out_wt=$(jq -nc --arg ws "$repo" --arg cmd "cd \"$repo\"; true || cd \"$wt_pkg\"; npm install axios" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_wt" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Short-circuited cd into stamped worktree must not bypass Context7 on base repo"
}

test_pr_only_main_blocks_direct_push_and_local_merge_when_remote_exists() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # Add dummy origin remote
  git -C "$repo" remote add origin "https://github.com/example/alps-repo.git"

  # 1. git push origin main -> deny
  local p_push_main
  p_push_main=$(jq -nc --arg ws "$repo" --arg cmd "git push origin main" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_push_main
  out_push_main=$(printf '%s' "$p_push_main" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_main" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git push origin main must be denied"

  # 2. git push origin HEAD:main -> deny
  local p_push_refspec
  p_push_refspec=$(jq -nc --arg ws "$repo" --arg cmd "git push origin HEAD:main" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_push_refspec
  out_push_refspec=$(printf '%s' "$p_push_refspec" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_refspec" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git push origin HEAD:main must be denied"

  # 3. Active branch is main, bare git push -> deny
  local p_push_bare
  p_push_bare=$(jq -nc --arg ws "$repo" --arg cmd "git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_push_bare
  out_push_bare=$(printf '%s' "$p_push_bare" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_bare" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Bare git push while on main must be denied"

  # 4. Active branch is main, git merge feat-x -> deny
  local p_merge_feat
  p_merge_feat=$(jq -nc --arg ws "$repo" --arg cmd "git merge feat-x" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_merge_feat
  out_merge_feat=$(printf '%s' "$p_merge_feat" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_feat" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git merge into main must be denied when remote exists"

  # 5. Active branch is main, git merge --ff-only origin/main -> allow
  local p_merge_ff
  p_merge_ff=$(jq -nc --arg ws "$repo" --arg cmd "git merge --ff-only origin/main" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_merge_ff
  out_merge_ff=$(printf '%s' "$p_merge_ff" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_ff" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "git merge --ff-only must be allowed"

  # 5b. C1 & C2: Non-coordinator ANSI-C quote + command wrapper bypasses before git push origin main -> deny
  local bypass_push_cmd out_bypass_push
  for bypass_push_cmd in \
    "echo \$'\\''; git push origin main" \
    "sudo git push origin main" \
    "nohup git push origin main" \
    "time git push origin main" \
    "builtin git push origin main" \
    "time -p git push origin main" \
    "command -p git push origin main" \
    "/usr/bin/sudo git push origin main" \
    "/usr/bin/env git push origin main" \
    "sudo -u root git push origin main" \
    "sudo -g wheel git push origin main" \
    "sudo --user root git push origin main" \
    "sudo --group wheel git push origin main" \
    "sudo -h host1 git push origin main" \
    "sudo -- git push origin main" \
    "env -u HOME git push origin main" \
    "env --unset HOME git push origin main" \
    "env -C /tmp git push origin main" \
    "env --chdir /tmp git push origin main" \
    "env -P /usr/bin git push origin main" \
    "env -- git push origin main" \
    "time -- git push origin main" \
    "command -- git push origin main" \
    "nohup -- git push origin main" \
    "builtin -- git push origin main" \
    "sudo -nu root git push origin main" \
    "sudo -p 'pw:' git push origin main" \
    "sudo --prompt 'pw:' git push origin main" \
    "sudo --host host1 git push origin main" \
    "sudo -D /tmp git push origin main" \
    "sudo --chdir /tmp git push origin main" \
    'env -S "git push origin main"' \
    'env --split-string "git push origin main"' \
    'env --split-string="FOO=1 git push origin main"' \
    'env -iS "git push origin main"' \
    "env --ignore-signal git push origin main" \
    "env --block-signal git push origin main" \
    "env --default-signal git push origin main" \
    "env -vu HOME git push origin main" \
    "/usr/bin/time -o log git push origin main" \
    "/usr/bin/time -ao log git push origin main" \
    "/usr/bin/time --output log git push origin main" \
    "/usr/bin/time -f fmt git push origin main" \
    "/usr/bin/time --format fmt git push origin main" \
    "if npm test; then git push origin main; fi" \
    "{ git push origin main; }" \
    "! git push origin main" \
    "exec git push origin main" \
    "exec -a fake git push origin main" \
    "exec -ca fake git push origin main" \
    "exec -la fake git push origin main" \
    "sudo -U root git push origin main" \
    "sudo --other-user root git push origin main" \
    "for x in a; do git push origin main; done" \
    "if false; then echo x; else git push origin main; fi"
  do
    out_bypass_push=$(jq -nc --arg ws "$repo" --arg cmd "$bypass_push_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_bypass_push" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Wrapper/ANSI-C push to main must be denied: $bypass_push_cmd"
    local bypass_reason
    bypass_reason=$(printf '%s' "$out_bypass_push" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')
    [ -n "$bypass_reason" ] || { echo "Expected non-empty deny reason for '$bypass_push_cmd'" >&2; return 1; }
  done

  # 5c. I2: cd before '&' or '|' must not shift git push cwd into feature branch, plus cd -P/--/-/~/bare unit checks
  local wt_cd_root wt_cd out_cd_bg out_cd_pipe
  wt_cd_root=$(mktemp -d "${TMPDIR:-/tmp}/harness-cd-wt.XXXXXX")
  echo "$wt_cd_root" >> "$_HARNESS_TEMP_TRACKER"
  wt_cd="$wt_cd_root/wt-cd"
  git -C "$repo" worktree add "$wt_cd" -b "feat/cd-bg" --quiet
  out_cd_bg=$(jq -nc --arg ws "$repo" --arg cmd "cd \"$wt_cd\" & git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cd_bg" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "cd before '&' must not move git push off main"
  assert_contains "$(printf '%s' "$out_cd_bg" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "Direct push to main/master" "cd before '&' must trigger main push gate"
  out_cd_pipe=$(jq -nc --arg ws "$repo" --arg cmd "cd \"$wt_cd\" | git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cd_pipe" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "cd before '|' must not move git push off main"
  assert_contains "$(printf '%s' "$out_cd_pipe" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "Direct push to main/master" "cd before '|' must trigger main push gate"

  local cond_cd_cmd out_cond_cd
  mkdir -p "$wt_cd/sub" "$repo/sub"
  ln -s "$wt_cd/sub" "$repo/link_to_wt"
  for cond_cd_cmd in \
    "cd \"$repo\"; true || cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; false && cd \"$wt_cd\"; git push" \
    "if false; then cd \"$wt_cd\"; fi; git push" \
    "cd \"$repo\"; cd \"$wt_cd\" bogus; git push" \
    "cd \"$repo\"; cd -@ \"$wt_cd\"; git push" \
    "cd \"$repo\"; if false; then echo x; cd \"$wt_cd\"; fi; git push" \
    "cd \"$repo\"; if false; then echo \"fi\"; cd \"$wt_cd\"; fi; git push" \
    "cd \"$repo\"; while false; do echo \"done\"; cd \"$wt_cd\"; done; git push" \
    "cd \"$repo\"; false && { echo \"}\"; cd \"$wt_cd\"; }; git push" \
    "cd \"$repo\"; if false; then (case x in a) echo ok;; esac); cd \"$wt_cd\"; fi; git push" \
    "$(printf 'cd "%s"; if false; then\ncd "%s"\nfi\ngit push' "$repo" "$wt_cd")" \
    "cd \"$repo\"; false && { echo x; cd \"$wt_cd\"; }; git push" \
    "cd \"$repo\"; echo x | cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; true |& cd \"$wt_cd\" && git push" \
    "cd \"$wt_cd\"; time cd \"$repo\"; git push" \
    "cd \"$repo\"; time -- cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; time \"-p\" cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; time -p cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; builtin -- cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; FOO=bar time cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; \"time\" cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; \\time cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; command -v cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; command -V cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; command -p cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; command cd \"$wt_cd\"; git push" \
    "cd \"$wt_cd\"; command cd \"$repo\"; git push" \
    "cd \"$repo\"; time if false; then echo ok; cd \"$wt_cd\"; fi; git push" \
    "cd \"$wt_cd\"; ( cd \"$repo\"; case x in x) true ;& true) git push ;; esac )" \
    "cd \"$wt_cd\"; ( cd \"$repo\"; case x in x) true ;;& true) git push ;; esac )" \
    "$(printf 'echo ok\\\r\ngit push')" \
    "cd \"$repo/link_to_wt\" && cd .. && git push" \
    "cd \"$repo\" && cd -PL \"$repo/link_to_wt/..\" && git push" \
    "cd \"$repo\"; cd -e \"$wt_cd\"; git push" \
    "cd \"$repo\"; env cd \"$wt_cd\"; git push" \
    "cd \"$repo\"; nohup cd \"$wt_cd\"; git push" \
    "cd \"$wt_cd\"; cd -LP \"$repo\"; git push" \
    "cd \"$wt_cd\"; cd -q \"$repo\"; git push" \
    "cd \"$wt_cd\"; cd \"$repo\" bogus; git push"
  do
    out_cond_cd=$(jq -nc --arg ws "$repo" --arg cmd "$cond_cd_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cond_cd" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Conditional/invalid cd must not bypass main push gate: $cond_cd_cmd"
    local cond_cd_reason
    cond_cd_reason=$(printf '%s' "$out_cond_cd" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')
    if [[ "$cond_cd_reason" != *"Direct push to main/master"* && "$cond_cd_reason" != *"Blocked malformed"* ]]; then
      echo "Conditional/invalid cd unexpected reason for '$cond_cd_cmd': $cond_cd_reason" >&2
      return 1
    fi
  done

  local out_valid_cd_push out_phys_lp_push out_phys_p_push
  out_valid_cd_push=$(jq -nc --arg ws "$repo" --arg cmd "cd \"$wt_cd\" && git push origin feat/cd-bg" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_valid_cd_push" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Valid unconditional cd <wt> && git push feature-branch must stay allowed"
  out_phys_lp_push=$(jq -nc --arg ws "$repo" --arg cmd "cd -LP \"$repo/link_to_wt/..\" && git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_phys_lp_push" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "cd -LP through symlink/.. resolves physically to feature worktree"
  out_phys_p_push=$(jq -nc --arg ws "$repo" --arg cmd "cd \"$repo/link_to_wt\" && cd -P .. && git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_phys_p_push" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "cd -P .. inside symlinked dir resolves physically to symlink target parent"

  CD_BASE="$wt_cd_root" PYTHONPATH="$REPO_ROOT/scripts/lib" python3 - << 'PYEOF'
import os
from pathlib import Path
import harness_core

base = Path(os.environ["CD_BASE"])
sub1 = base / "sub1"
sub2 = base / "sub2"
sub1.mkdir(parents=True, exist_ok=True)
sub2.mkdir(parents=True, exist_ok=True)
real_base = Path(os.path.realpath(str(base)))
real_sub1 = Path(os.path.realpath(str(sub1)))
logical_sub2 = Path(os.path.normpath(str(sub2)))

segs = harness_core.iter_command_segments_with_cwd(
    f"cd -P {sub1} && cd -- {sub2} && cd - && cd ~ && cd && pwd",
    base,
)
cwds = [cwd for _, cwd in segs]
assert cwds == [real_base, real_sub1, logical_sub2, real_sub1, Path.home(), Path.home()], cwds
PYEOF

  # 6. On feature branch, git push origin feature-x -> allow
  git -C "$repo" checkout -b "feature-x" --quiet
  local p_push_feat
  p_push_feat=$(jq -nc --arg ws "$repo" --arg cmd "git push origin feature-x" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_push_feat
  out_push_feat=$(printf '%s' "$p_push_feat" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_feat" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "git push feature branch must be allowed"
}

test_hard_pr_gate_all_five_checks() {
  export HARNESS_WALKTHROUGH=on # walkthrough is opt-in (default OFF)
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  git -C "$repo" checkout -b "feature/hard-gate" --quiet

  local p_pr_create
  p_pr_create=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')

  # Check 1: Dirty working tree -> deny
  echo "uncommitted change" > "$repo/dirty.txt"
  local out_dirty
  out_dirty=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_dirty" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Dirty tree must deny gh pr create"
  assert_contains "$(printf '%s' "$out_dirty" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "dirty" "Reason must mention dirty tree"
  rm -f "$repo/dirty.txt"

  # Check 2: Missing walkthrough or < 2 Mermaid diagrams -> deny
  echo "console.log('work');" > "$repo/src.js"
  git -C "$repo" add src.js
  git -C "$repo" commit -m "feat: add src" --quiet

  local out_no_walkthrough
  out_no_walkthrough=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_no_walkthrough" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Missing walkthrough must deny gh pr create"
  assert_contains "$(printf '%s' "$out_no_walkthrough" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "walkthrough"

  # Add walkthrough with only 1 mermaid block -> deny
  mkdir -p "$repo/docs/walkthroughs"
  cat << 'EOF' > "$repo/docs/walkthroughs/01-feature.md"
# Feature Walkthrough

```mermaid
graph TD;
  A-->B;
```
EOF
  git -C "$repo" add docs/walkthroughs/01-feature.md
  git -C "$repo" commit -m "docs: 1 mermaid" --quiet

  local out_1_mermaid
  out_1_mermaid=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_1_mermaid" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Walkthrough with < 2 Mermaid blocks must deny"
  assert_contains "$(printf '%s' "$out_1_mermaid" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Mermaid"

  # Fix walkthrough with 2 mermaid blocks, deep per-file analysis, and glossary
  cat << 'EOF' > "$repo/docs/walkthroughs/01-feature.md"
# Pull Request Mühendislik Rehberi: Çekirdek Başlangıç ve Mimari Kanon

## 1. Problem Bağlamı ve Mimari Kararlar
Uygulama giriş noktasını ve kanon mimari dokümantasyonunu standartlaştırmak için temel modül ve mimari referans dosyası oluşturuldu.

## 2. Mimari ve Veri Akışı Diyagramları
```mermaid
flowchart LR
  Entry["src.js (Bootstrap)"] --> ArchDoc["docs/canon/arch.md"]
```

```mermaid
sequenceDiagram
  Developer->>Entry: node src.js
  Entry-->>Developer: stdout ("work")
```

## 3. Dosya Bazlı Değişiklik Analizi

### `src.js` — [ÜRETİLDİ] (`Presentation / Entry`)
- **Ne Değişti / Ne Üretildi?:** Uygulamanın çalışma zamanı başlangıç çıktısını üreten `src.js` giriş betiği eklendi ve standart çıktı akışı yapılandırıldı.
- **Neden Değişti / Neden Üretildi?:** PR kapısı doğrulama hattında çalıştırılabilir minimal bir kaynak dosya giriş noktası sağlamak için üretildi.

### `docs/canon/arch.md` — [ÜRETİLDİ] (`Domain Canon`)
- **Ne Değişti / Ne Üretildi?:** Sistemin katman sınırlarını ve temel mimari sözleşmelerini tanımlayan `docs/canon/arch.md` referans dokümanı eklendi.
- **Neden Değişti / Neden Üretildi?:** Geliştiricilerin ve denetçi ajanların katman kurallarını tek bir kanonik kaynaktan doğrulayabilmesi için üretildi.

## 4. Kritik İş Mantığı, Kenar Durumlar (Edge Cases) ve Hata Yönetimi
Başlangıç betiği yan etkisiz çalışır; eksik argüman durumunda sıfır çıkış kodu korunur.

## 5. Somut Doğrulama Kanıtları
`test-command-hooks.sh` altındaki 5 aşamalı PR kapısı senaryosu ile tüm kontroller doğrulandı.

## 6. Kapsam Dışı (`docs/parking-lot.md`) ve Operasyonel Notlar
Ek CLI bayrakları kapsam dışı bırakıldı.

## Technical Glossary

| Term | Definition |
| :--- | :--- |
| Flow | Sequential process |
EOF
  git -C "$repo" add docs/walkthroughs/01-feature.md
  git -C "$repo" commit -m "docs: 2 mermaids and deep analysis" --quiet

  # Check 3: Modified technical doc missing Technical Glossary -> deny
  mkdir -p "$repo/docs/canon"
  cat << 'EOF' > "$repo/docs/canon/arch.md"
# Architecture

Some architecture description without glossary.
EOF
  git -C "$repo" add docs/canon/arch.md
  git -C "$repo" commit -m "docs: add arch without glossary" --quiet

  local out_no_glossary
  out_no_glossary=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_no_glossary" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Doc without glossary must deny gh pr create"
  assert_contains "$(printf '%s' "$out_no_glossary" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  # Fix doc with Technical Glossary
  cat << 'EOF' >> "$repo/docs/canon/arch.md"

## Technical Glossary

| Term | Definition |
| :--- | :--- |
| API | Application Programming Interface |
EOF
  git -C "$repo" add docs/canon/arch.md
  git -C "$repo" commit -m "docs: fix glossary" --quiet

  # Check 4: Missing or stale stamps -> deny
  local out_no_stamps
  out_no_stamps=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_no_stamps" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Missing stamps must deny gh pr create"

  # Create valid pr-review-pass.json for current codeTreeSha
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --workspace "$repo"
  stamp_mutation_pass "$repo"

  # Check 5: Drive-by modified file outside allowedFiles -> deny (even if documented in walkthrough)
  mkdir -p "$repo/src"
  echo "drive by" > "$repo/src/unrelated.ts"
  python3 -c '
p = "'"$repo"'/docs/walkthroughs/01-feature.md"
s = open(p, encoding="utf-8").read()
entry = """
### `src/unrelated.ts` — [ÜRETİLDİ] (`Infrastructure`)
- **Ne Değişti / Ne Üretildi?:** Kapsam dışı eklenen `unrelated.ts` yardımcı dosyası oluşturuldu.
- **Neden Değişti / Neden Üretildi?:** `allowedFiles` kapsam kilidi kontrolünü izole olarak test etmek için eklendi.
"""
open(p, "w", encoding="utf-8").write(s.replace("## 4. Kritik İş Mantığı", entry + "\n## 4. Kritik İş Mantığı"))
'
  git -C "$repo" add src/unrelated.ts docs/walkthroughs/01-feature.md
  git -C "$repo" commit -m "drive by edit" --quiet
  # Restamp pr-review-pass.json with allowedFiles restricting to src.js (current sha, but unrelated.ts not in allowedFiles)
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src.js" --workspace "$repo"
  stamp_mutation_pass "$repo"

  local out_driveby
  out_driveby=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_driveby" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Drive-by file outside allowedFiles must deny"
  assert_contains "$(printf '%s' "$out_driveby" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "allowedFiles"

  # Now fix: revert drive-by commit, update pr-review-pass.json to match HEAD
  git -C "$repo" reset --hard HEAD~1 --quiet

  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src.js" --workspace "$repo"
  stamp_mutation_pass "$repo"

  # All 5 checks satisfied -> allow!
  local out_all_pass
  out_all_pass=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_all_pass" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "When all 5 checks pass, gh pr create must be allowed"
}

test_walkthrough_deep_file_coverage_and_local_merge_gate() {
  export HARNESS_WALKTHROUGH=on # walkthrough is opt-in (default OFF)
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  mkdir -p "$repo/src"
  echo "export const legacy = true;" > "$repo/src/LegacyHelper.ts"
  cat << 'EOF' > "$repo/README.md"
# Repo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Repo | Kod deposu |
EOF
  git -C "$repo" add README.md src/LegacyHelper.ts
  git -C "$repo" commit -m "chore: init with legacy helper" --quiet

  git -C "$repo" checkout -b "feat/order-processing" --quiet

  # Touch 1 new file, 1 another new file, 1 deleted file, plus exempt docs/parking-lot.md
  mkdir -p "$repo/docs/walkthroughs"
  echo "export class OrderService { submit() { return true; } }" > "$repo/src/OrderService.ts"
  echo "export class OrderRepository { save() { return true; } }" > "$repo/src/OrderRepository.ts"
  git -C "$repo" rm -f src/LegacyHelper.ts --quiet
  echo "- [ ] V2 batch order retry queue" > "$repo/docs/parking-lot.md"
  git -C "$repo" add src/OrderService.ts src/OrderRepository.ts docs/parking-lot.md
  git -C "$repo" commit -m "feat(orders): add order service/repo and remove legacy helper" --quiet

  local p_pr_create
  p_pr_create=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')

  # Stamp pr-review-pass.json upfront so walkthrough gate is isolated
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high \
    --allow-file "src/OrderService.ts" \
    --allow-file "src/OrderRepository.ts" \
    --allow-file "src/LegacyHelper.ts" \
    --workspace "$repo"
  stamp_mutation_pass "$repo"

  # Case 1: Walkthrough has 2 Mermaids + Glossary, but NO '## Dosya Bazlı Değişiklik Analizi' heading -> deny
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-12-orders.md"
# Sipariş İşleme Rehberi

```mermaid
flowchart LR
  OrderService --> OrderRepository
```

```mermaid
sequenceDiagram
  Client->>OrderService: submit()
  OrderService->>OrderRepository: save()
```

src/OrderService.ts, src/OrderRepository.ts ve src/LegacyHelper.ts güncellendi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| OrderService | Sipariş uygulama servisi |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-12-orders.md
  git -C "$repo" commit -m "docs: walkthrough without file analysis heading" --quiet

  local out_no_heading
  out_no_heading=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_no_heading" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Walkthrough missing Dosya Bazlı Değişiklik Analizi heading must be denied"
  assert_contains "$(printf '%s' "$out_no_heading" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Dosya Bazlı Değişiklik Analizi"

  # Case 2: Walkthrough omits src/OrderRepository.ts and deleted src/LegacyHelper.ts -> deny naming missing files
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-12-orders.md"
# Sipariş İşleme Rehberi

```mermaid
flowchart LR
  OrderService --> OrderRepository
```

```mermaid
sequenceDiagram
  Client->>OrderService: submit()
  OrderService->>OrderRepository: save()
```

## Dosya Bazlı Değişiklik Analizi

### `src/OrderService.ts` — [ÜRETİLDİ] (`Application`)
- **Ne Değişti / Ne Üretildi?:** Sipariş oluşturma iş akışını koordine eden `OrderService` sınıfı ve `submit()` metodu eklendi.
- **Neden Değişti / Ne Üretildi?:** Sunum katmanı ile veri erişim katmanı arasındaki sipariş doğrulama mantığını tek merkezde toplamak için üretildi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| OrderService | Sipariş uygulama servisi |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-12-orders.md
  git -C "$repo" commit -m "docs: walkthrough missing repository and deleted legacy file" --quiet

  local out_missing_files
  out_missing_files=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_missing_files" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Walkthrough omitting changed/deleted files must be denied"
  local reason_missing
  reason_missing=$(printf '%s' "$out_missing_files" | jq -r '.hookSpecificOutput.permissionDecisionReason')
  assert_contains "$reason_missing" "src/OrderRepository.ts" "Deny reason must explicitly name missing src/OrderRepository.ts"
  assert_contains "$reason_missing" "src/LegacyHelper.ts" "Deny reason must explicitly name missing deleted file src/LegacyHelper.ts"

  # Case 3: Walkthrough mentions all files under heading, but only with shallow 1-line bullets (no Ne/Neden depth) -> deny
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-12-orders.md"
# Sipariş İşleme Rehberi

```mermaid
flowchart LR
  OrderService --> OrderRepository
```

```mermaid
sequenceDiagram
  Client->>OrderService: submit()
  OrderService->>OrderRepository: save()
```

## Dosya Bazlı Değişiklik Analizi
- `src/OrderService.ts`: Sipariş servisi eklendi.
- `src/OrderRepository.ts`: Sipariş deposu eklendi.
- `src/LegacyHelper.ts`: Eski yardımcı dosya silindi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| OrderService | Sipariş uygulama servisi |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-12-orders.md
  git -C "$repo" commit -m "docs: shallow 1-liner walkthrough" --quiet

  local out_shallow
  out_shallow=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_shallow" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Shallow 1-line summary walkthrough without Ne/Neden explanations must be denied"

  # Case 3b: Partial laziness — 2 files have full H3 Ne/Neden, 3rd file has H3 heading with 1-word stub -> deny naming 3rd file
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-12-orders.md"
# Sipariş İşleme Rehberi

```mermaid
flowchart LR
  OrderService --> OrderRepository
```

```mermaid
sequenceDiagram
  Client->>OrderService: submit()
```

## Dosya Bazlı Değişiklik Analizi

### `src/OrderService.ts` — [ÜRETİLDİ] (`Application`)
- **Ne Değişti / Ne Üretildi?:** Sipariş oluşturma iş akışını koordine eden `OrderService` sınıfı ve `submit()` metodu eklendi.
- **Neden Değişti / Ne Üretildi?:** Sunum katmanı ile veri erişim katmanı arasındaki sipariş doğrulama mantığını izole etmek için üretildi.

### `src/OrderRepository.ts` — [ÜRETİLDİ] (`Infrastructure`)
- **Ne Değişti / Ne Üretildi?:** Kalıcı sipariş kaydını yöneten `OrderRepository` sınıfı ve `save()` metodu eklendi.
- **Neden Değişti / Ne Üretildi?:** Domain/Application katmanını veritabanı altyapısından soyutlamak için üretildi.

### `src/LegacyHelper.ts` — [SİLİNDİ] (`Legacy`)
- **Ne Silindi?:** Silindi.
- **Neden Silindi?:** Eskiydi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| OrderService | Sipariş uygulama servisi |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-12-orders.md
  git -C "$repo" commit -m "docs: partial stub on LegacyHelper" --quiet

  local out_partial_stub
  out_partial_stub=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_partial_stub" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Per-file block with 1-word stub must be denied"
  assert_contains "$(printf '%s' "$out_partial_stub" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "src/LegacyHelper.ts" "Deny reason must identify shallow file src/LegacyHelper.ts"

  # Case 4: Walkthrough contains unedited template placeholder -> deny
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-12-orders.md"
# Pull Request Mühendislik Rehberi: [Özellik / Düzeltme Başlığı]

```mermaid
flowchart LR
  OrderService --> OrderRepository
```

```mermaid
sequenceDiagram
  Client->>OrderService: submit()
```

## Dosya Bazlı Değişiklik Analizi

### `src/OrderService.ts` — [ÜRETİLDİ | GÜNCELLENDİ | SİLİNDİ] (`Application`)
- **Ne Değişti / Ne Üretildi?:** Sipariş oluşturma iş akışını koordine eden `OrderService` sınıfı ve `submit()` metodu eklendi.
- **Neden Değişti / Ne Üretildi?:** Sunum katmanı ile veri erişim katmanı arasındaki sipariş doğrulama mantığını izole etmek için üretildi.

### `src/OrderRepository.ts` — [ÜRETİLDİ] (`Infrastructure`)
- **Ne Değişti / Ne Üretildi?:** Kalıcı sipariş kaydını yöneten `OrderRepository` sınıfı ve `save()` metodu eklendi.
- **Neden Değişti / Ne Üretildi?:** Domain/Application katmanını veritabanı altyapısından soyutlamak için üretildi.

### `src/LegacyHelper.ts` — [SİLİNDİ] (`Legacy`)
- **Ne Silindi?:** Artık kullanılmayan `legacy` bayrağını taşıyan `LegacyHelper.ts` modülü tamamen kaldırıldı.
- **Neden Silindi?:** Yeni `OrderService` akışı devreye alındığından ölü kod (dead code) birikimini önlemek için silindi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| OrderService | Sipariş uygulama servisi |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-12-orders.md
  git -C "$repo" commit -m "docs: walkthrough with leftover template placeholder" --quiet

  local out_placeholder
  out_placeholder=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_placeholder" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Walkthrough with leftover template placeholders must be denied"

  # Also verify local git merge into main (no remote) denies before fixing walkthrough
  git -C "$repo" checkout main --quiet
  local p_local_merge
  p_local_merge=$(jq -nc --arg ws "$repo" --arg cmd "git merge feat/order-processing" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_merge_deny
  out_merge_deny=$(printf '%s' "$p_local_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge into main must also deny invalid/placeholder walkthrough"
  git -C "$repo" checkout feat/order-processing --quiet

  # Case 5: Complete, deep engineering walkthrough covering 100% of non-exempt files -> allow!
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-12-orders.md"
# Pull Request Mühendislik Rehberi: Sipariş İşleme Akışı ve Legacy Temizliği

## 1. Problem Bağlamı ve Mimari Kararlar
Dağınık yardımcı fonksiyonlarla yürütülen sipariş kaydı, katman sınırlarını koruyan `OrderService` ve `OrderRepository` bileşenlerine taşındı; eski `LegacyHelper` kaldırıldı.

## 2. Mimari ve Veri Akışı Diyagramları
```mermaid
flowchart LR
  OrderService["Application: OrderService"] --> OrderRepository["Infrastructure: OrderRepository"]
```

```mermaid
sequenceDiagram
  Client->>OrderService: submit()
  OrderService->>OrderRepository: save()
  OrderRepository-->>OrderService: true
```

## 3. Dosya Bazlı Değişiklik Analizi

### `src/OrderService.ts` — [ÜRETİLDİ] (`Application`)
- **Ne Değişti / Ne Üretildi?:** Sipariş gönderim adımlarını yöneten `OrderService` sınıfı ve `submit(): boolean` metodu oluşturuldu.
- **Neden Değişti / Ne Üretildi?:** İstemci çağrılarının doğrudan veri katmanına erişmesini engelleyip uygulama kurallarını merkezi katmanda yürütmek için üretildi.

### `src/OrderRepository.ts` — [ÜRETİLDİ] (`Infrastructure`)
- **Ne Değişti / Ne Üretildi?:** Sipariş varlıklarının kalıcı depoya yazılmasını sağlayan `OrderRepository` sınıfı ve `save(): boolean` metodu eklendi.
- **Neden Değişti / Ne Üretildi?:** Kalıcılık detaylarını uygulama mantığından ayırarak Clean Architecture bağımlılık yönünü korumak için üretildi.

### `src/LegacyHelper.ts` — [SİLİNDİ] (`Legacy`)
- **Ne Silindi?:** Eski statik `legacy = true` sabiti ve kullanılmayan yardımcı modül kod tabanından tamamen kaldırıldı.
- **Neden Silindi?:** Sipariş akışı `OrderService` üzerine taşındıktan sonra hiçbir çağrıcısı kalmayan ölü kodu temizlemek için silindi.

## 4. Kritik İş Mantığı, Kenar Durumlar (Edge Cases) ve Hata Yönetimi
Kayıt başarısız olduğunda `save()` hatası yutulmadan üst katmana iletilir.

## 5. Somut Doğrulama Kanıtları
Birim testleri `./scripts/run-quiet.sh unit -- npm test` komutuyla sıfır hata ile doğrulandı; `canon-pass.json` ve `security-pass.json` damgalandı.

## 6. Kapsam Dışı (`docs/parking-lot.md`) ve Operasyonel Notlar
Toplu sipariş tekrar deneme kuyruğu `docs/parking-lot.md` dosyasına aktarıldı.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **OrderService** | Sipariş oluşturma iş akışını koordine eden uygulama katmanı servisi. |
| **OrderRepository** | Sipariş verisinin kalıcı depoya yazılmasından sorumlu altyapı bileşeni. |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-12-orders.md
  git -C "$repo" commit -m "docs: complete deep walkthrough" --quiet

  # Check gh pr create -> allow!
  local out_pr_allow
  out_pr_allow=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Comprehensive walkthrough covering all diff files must allow gh pr create"

  # Check local merge into main (no remote) -> allow!
  git -C "$repo" checkout main --quiet
  local out_merge_allow
  out_merge_allow=$(printf '%s' "$p_local_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Comprehensive walkthrough covering all diff files must allow local merge when no remote exists"
}

test_post_command_sets_pr_audit_flag_and_triggers_graphify_on_merge() {
  [ -x "$POST_COMMAND_HOOKS" ] || { echo "post-command-hooks.sh missing or not executable: $POST_COMMAND_HOOKS" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feature/post-test" --quiet

  # 1. Successful gh pr create triggers pr-audit-pending.json
  local p_pr_create
  p_pr_create=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" --arg url "https://github.com/example/repo/pull/42" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}, tool_response: {stdout: $url}}')
  local out_pr_create
  out_pr_create=$(printf '%s' "$p_pr_create" | "$POST_COMMAND_HOOKS")
  assert_eq "{}" "$out_pr_create" "PostToolUse must output {} on stdout"

  local state_dir
  state_dir="$(cd "$REPO_ROOT" && ./scripts/stamp-gate.sh tree-sha --workspace "$repo" >/dev/null && source "$REPO_ROOT/scripts/hooks/common.sh" && harness_state_dir "$repo")"
  [ -f "$state_dir/pr-audit-pending.json" ] || { echo "Expected pr-audit-pending.json to be created" >&2; return 1; }
  assert_json_field "$state_dir/pr-audit-pending.json" ".stopRetries" "0"
  assert_json_field "$state_dir/pr-audit-pending.json" ".auditDispatched" "false"
  assert_json_field "$state_dir/pr-audit-pending.json" ".prUrl" "https://github.com/example/repo/pull/42"

  # 2. Quoted command string does NOT trigger pr-audit-pending.json
  rm -f "$state_dir/pr-audit-pending.json"
  local p_commit
  p_commit=$(jq -nc --arg ws "$repo" --arg cmd 'git commit -m "gh pr create"' \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}, tool_response: {stdout: "commit created"}}')
  local out_commit
  out_commit=$(printf '%s' "$p_commit" | "$POST_COMMAND_HOOKS")
  assert_eq "{}" "$out_commit" "PostToolUse must output {}"
  [ ! -f "$state_dir/pr-audit-pending.json" ] || { echo "Quoted command must not trigger pr-audit-pending.json" >&2; return 1; }

  # 3. Trigger graphify on gh pr merge
  local mock_log="$repo/.mock_graphify.log"
  local mock_graphify="$repo/mock-graphify.sh"
  cat << EOF > "$mock_graphify"
#!/usr/bin/env bash
echo "GRAPHIFY_CALLED: \$*" >> "$mock_log"
EOF
  chmod +x "$mock_graphify"

  mkdir -p "$repo/graphify-out"
  local p_merge
  p_merge=$(jq -nc --arg ws "$repo" --arg cmd "gh pr merge --auto --squash" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}, tool_response: {stdout: "Merged"}}')

  local out_merge
  out_merge=$(printf '%s' "$p_merge" | HARNESS_GRAPHIFY_BIN="$mock_graphify" "$POST_COMMAND_HOOKS")
  assert_eq "{}" "$out_merge" "PostToolUse must output {}"
  [ -f "$mock_log" ] || { echo "Expected mock graphify to have been called" >&2; return 1; }
  local log_content
  log_content=$(cat "$mock_log")
  assert_contains "$log_content" "--update --no-viz" "Graphify must be invoked with --update --no-viz"
  [ -f "$repo/.harness/logs/graphify-hook.log" ] || { echo "Expected graphify-hook.log to exist" >&2; return 1; }

  # 4b. PostToolUse parity for gh pr -R owner/repo create and bash -c 'gh pr create'
  local post_cmd
  for post_cmd in \
    "gh pr -R o/r create --fill" \
    "bash -c 'gh pr create --fill'"
  do
    rm -f "$state_dir/pr-audit-pending.json"
    local p_post_parity out_post_parity
    p_post_parity=$(jq -nc --arg ws "$repo" --arg cmd "$post_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}, tool_response: {stdout: "https://github.com/o/r/pull/99\n"}}')
    out_post_parity=$(printf '%s' "$p_post_parity" | HARNESS_GRAPHIFY_BIN="$mock_graphify" "$POST_COMMAND_HOOKS")
    assert_eq "{}" "$out_post_parity"
    [ -f "$state_dir/pr-audit-pending.json" ] || { echo "Expected pr-audit-pending.json for '$post_cmd'" >&2; return 1; }
    assert_json_field "$(cat "$state_dir/pr-audit-pending.json")" ".prUrl" "https://github.com/o/r/pull/99"
  done

  # 4. Respect plugin not enabled at project scope
  rm -rf "$repo/.claude"
  rm -f "$mock_log"
  local out_ignored
  out_ignored=$(printf '%s' "$p_merge" | HARNESS_GRAPHIFY_BIN="$mock_graphify" "$POST_COMMAND_HOOKS")
  assert_eq "{}" "$out_ignored"
  [ ! -f "$mock_log" ] || { echo "Ignored workspace must not invoke graphify" >&2; return 1; }
}

test_conditional_ui_pr_and_local_merge_gates_and_live_mode_guard() {
  export HARNESS_DISABLE_DAEMON=1
  local repo mock_dir mock_cfg mock_bin
  repo=$(make_temp_repo)
  mock_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-ui-gate.XXXXXX")
  echo "$mock_dir" >> "$_HARNESS_TEMP_TRACKER"
  mock_cfg="$mock_dir/mock-cfg"
  mock_bin="$mock_dir/mock-impeccable"
  mkdir -p "$mock_cfg"

  cat << 'EOF' > "$mock_bin"
#!/usr/bin/env bash
echo '[]'
exit 0
EOF
  chmod +x "$mock_bin"

  cat << 'EOF' > "$repo/README.md"
# UI Gate Demo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| UI Gate | Koşullu arayüz kalite kapısı |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  git -C "$repo" checkout -b "feat/ui-card" --quiet
  mkdir -p "$repo/src/ui" "$repo/docs/walkthroughs"
  echo "export const Card = () => '<div />'; " > "$repo/src/ui/Card.tsx"
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-26-ui-card.md"
# Pull Request Mühendislik Rehberi: UI Card Bileşeni

## 1. Problem Bağlamı ve Mimari Kararlar
Kullanıcı arayüzünde kart bileşeni sadeleştirildi ve deterministik UI doğrulama kapısına bağlandı.

## 2. Mimari ve Veri Akışı Diyagramları
```mermaid
flowchart LR
  Card["src/ui/Card.tsx"] --> Detector["impeccable detect"]
```

```mermaid
sequenceDiagram
  Dev->>StampGate: ui --verdict PASS
  StampGate-->>Dev: ui-pass.json
```

## 3. Dosya Bazlı Değişiklik Analizi

### `src/ui/Card.tsx` — [ÜRETİLDİ] (`Presentation`)
- **Ne Değişti / Ne Üretildi?:** `Card` sunum bileşeni ve temel JSX işaretlemesi eklendi.
- **Neden Değişti / Ne Üretildi?:** Koşullu `ui-pass.json` PR ve yerel merge kapısını gerçek Web UI dosyası üzerinde doğrulamak için üretildi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Presentation | Arayüz sunum katmanı |
EOF
  git -C "$repo" add src/ui/Card.tsx docs/walkthroughs/2026-11-26-ui-card.md
  git -C "$repo" commit -m "feat: add Card.tsx and walkthrough" --quiet

  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/ui/Card.tsx"
  stamp_mutation_pass "$repo"

  local p_pr p_merge out_pr_no_imp out_pr_deny out_merge_deny out_pr_allow out_merge_allow
  p_pr=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "gh pr create --fill"}}')
  p_merge=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/ui-card"}}')

  # 1. Without Impeccable installed -> gh pr create is allowed even without ui-pass.json
  out_pr_no_imp=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" env -u HARNESS_IMPECCABLE_BIN -u HARNESS_IMPECCABLE_SKILL_DIR "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_no_imp" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "gh pr create must allow without ui-pass.json when Impeccable is not installed"

  # 2. With Impeccable installed & missing ui-pass.json -> both gh pr create and local git merge are denied
  out_pr_deny=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "gh pr create must deny without ui-pass.json when Impeccable is installed"
  assert_contains "$(printf '%s' "$out_pr_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "ui stamp"

  git -C "$repo" checkout main --quiet
  out_merge_deny=$(printf '%s' "$p_merge" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge into main must deny without ui-pass.json when Impeccable is installed"
  assert_contains "$(printf '%s' "$out_merge_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "ui-pass.json"

  # 3. Stamp ui-pass.json on feat/ui-card -> both gh pr create and local git merge allow
  git -C "$repo" checkout feat/ui-card --quiet
  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0

  out_pr_allow=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "gh pr create must allow after ui-pass.json stamp"

  git -C "$repo" checkout main --quiet
  # Incomplete scannedWebFiles must be caught even on main checkout where Card.tsx only exists on target branch
  local ui_stamp_file ui_stamp_tmp out_merge_incomplete
  ui_stamp_file="$repo/.harness/state/feat-ui-card/ui-pass.json"
  ui_stamp_tmp=$(jq -c '.scannedWebFiles = []' "$ui_stamp_file")
  printf '%s\n' "$ui_stamp_tmp" > "$ui_stamp_file"
  out_merge_incomplete=$(printf '%s' "$p_merge" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_incomplete" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge into main must deny incomplete scannedWebFiles on newly added target-branch UI file"
  assert_contains "$(printf '%s' "$out_merge_incomplete" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "scannedWebFiles"

  git -C "$repo" checkout feat/ui-card --quiet
  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0
  git -C "$repo" checkout main --quiet
  out_merge_allow=$(printf '%s' "$p_merge" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Local merge into main must allow after ui-pass.json stamp"

  # 4. Gate 5: impeccable live unsandboxed fallback guard
  local out_live_npx out_live_bin out_live_chat out_live_off
  out_live_npx=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "npx impeccable live"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_live_npx" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "npx impeccable live without IMPECCABLE_LIVE_COPY_AGENT must be denied"
  assert_contains "$(printf '%s' "$out_live_npx" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "IMPECCABLE_LIVE_COPY_AGENT"

  out_live_bin=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: ".claude/skills/impeccable/scripts/impeccable live"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_live_bin" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Direct impeccable live without IMPECCABLE_LIVE_COPY_AGENT must be denied"

  out_live_chat=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "DO_NOT_TRACK=1 IMPECCABLE_LIVE_COPY_AGENT=chat npx impeccable live"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_live_chat" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "impeccable live with IMPECCABLE_LIVE_COPY_AGENT=chat must be allowed"

  out_live_off=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "export IMPECCABLE_LIVE_COPY_AGENT=off && impeccable live"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_live_off" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "impeccable live after export IMPECCABLE_LIVE_COPY_AGENT=off must be allowed"

  # 5. Live guard bypass hardening (npx -p, npm exec, pnpm dlx, unset, env -u, env -i)
  local bypass_cmd
  for bypass_cmd in \
    "npx -p impeccable impeccable live" \
    "npm exec impeccable -- live" \
    "pnpm dlx impeccable live" \
    "export IMPECCABLE_LIVE_COPY_AGENT=chat && unset IMPECCABLE_LIVE_COPY_AGENT && impeccable live" \
    "IMPECCABLE_LIVE_COPY_AGENT=chat env -u IMPECCABLE_LIVE_COPY_AGENT impeccable live" \
    "IMPECCABLE_LIVE_COPY_AGENT=chat env -i npx impeccable live"
  do
    local out_byp_cmd
    out_byp_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$bypass_cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_byp_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Live guard must deny bypass: $bypass_cmd"
  done
}

test_pr_review_pass_gate_and_tamper_checks_on_pr_and_local_merge() {
  local repo
  repo=$(make_temp_repo)
  cat << 'EOF' > "$repo/README.md"
# Unified Pre-PR Gate Test

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| pr-review-pass | Birleşik Pre-PR damga dosyası |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # 1. Code branch with ONLY legacy canon/security/tdd stamps (no pr-review-pass.json) -> both gh pr create and local merge denied
  git -C "$repo" checkout -b "feat/calc" --quiet
  mkdir -p "$repo/src" "$repo/docs/walkthroughs"
  echo "export const add = (a: number, b: number) => a + b;" > "$repo/src/Calc.ts"
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-26-calc.md"
# Walkthrough

```mermaid
flowchart LR
  Input --> Calc
```

```mermaid
sequenceDiagram
  Caller->>Calc: add(1, 2)
```

## Dosya Bazlı Değişiklik Analizi

### `src/Calc.ts` — [ÜRETİLDİ] (`Domain`)
- **Ne Değişti / Ne Üretildi?:** Toplama işlemini gerçekleştiren saf `add` fonksiyonu `src/Calc.ts` dosyasına eklendi.
- **Neden Değişti / Neden Üretildi?:** Kod değişikliği içeren dallarda birleşik `pr-review-pass.json` PR ve yerel merge kapısını doğrulamak için üretildi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| pr-review-pass | Birleşik Pre-PR damga dosyası |
EOF
  git -C "$repo" add src/Calc.ts docs/walkthroughs/2026-11-26-calc.md
  git -C "$repo" commit -m "feat: add Calc" --quiet
  "$STAMP_GATE" canon --workspace "$repo" --verdict PASS --allow-file "src/Calc.ts"
  "$STAMP_GATE" security --workspace "$repo" --verdict PASS --critical 0 --important 0
  "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --critical-gaps 0 --important-gaps 0 --provider agy-cli --model sonnet --effort high

  local p_pr p_merge out_pr_deny out_merge_deny out_pr_allow out_merge_allow
  p_pr=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "gh pr create --fill"}}')
  p_merge=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/calc"}}')

  out_pr_deny=$(printf '%s' "$p_pr" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "gh pr create must deny without pr-review-pass.json even when legacy canon/security/tdd exist"
  assert_contains "$(printf '%s' "$out_pr_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "pr-review stamp"

  git -C "$repo" checkout main --quiet
  out_merge_deny=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny without pr-review-pass.json"
  assert_contains "$(printf '%s' "$out_merge_deny" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "pr-review-pass.json"

  # 2. Remove legacy stamps and stamp ONLY pr-review-pass.json -> both gh pr create and local git merge allow
  rm -f "$repo/.harness/state/feat-calc/canon-pass.json" \
        "$repo/.harness/state/feat-calc/security-pass.json" \
        "$repo/.harness/state/feat-calc/tdd-pass.json"
  git -C "$repo" checkout feat/calc --quiet
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Calc.ts"
  stamp_mutation_pass "$repo"

  out_pr_allow=$(printf '%s' "$p_pr" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "gh pr create must allow with pr-review-pass.json alone (no legacy canon/security/tdd)"

  git -C "$repo" checkout main --quiet
  out_merge_allow=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Local merge must allow with pr-review-pass.json alone"

  # 3. Local merge must deny pr-review-pass.json tamper/non-zero/stale/allowedFiles states
  local pr_file="$repo/.harness/state/feat-calc/pr-review-pass.json"
  local valid_pr_json out_fail out_imp out_bool out_str out_stale out_missing
  valid_pr_json=$(cat "$pr_file")

  jq -c '.verdict = "FAIL" | .criticalCount = 0 | .importantCount = 0' <<<"$valid_pr_json" > "$pr_file"
  out_fail=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_fail" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny FAIL pr-review-pass.json"
  assert_contains "$(printf '%s' "$out_fail" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "pr-review-pass.json"

  jq -c '.verdict = "PASS" | .criticalCount = 0 | .importantCount = 1' <<<"$valid_pr_json" > "$pr_file"
  out_imp=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_imp" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny importantCount=1 pr-review-pass.json"

  jq -c '.verdict = "PASS" | .criticalCount = true | .importantCount = 0' <<<"$valid_pr_json" > "$pr_file"
  out_bool=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_bool" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny boolean criticalCount in pr-review-pass.json"

  jq -c '.verdict = "PASS" | .criticalCount = 0 | .importantCount = "0"' <<<"$valid_pr_json" > "$pr_file"
  out_str=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_str" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny string importantCount in pr-review-pass.json"

  jq -c '.verdict = "PASS" | .criticalCount = 0 | .importantCount = 0 | .codeTreeSha = "0000000000000000000000000000000000000000"' <<<"$valid_pr_json" > "$pr_file"
  out_stale=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_stale" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny stale codeTreeSha pr-review-pass.json"

  jq -c '.allowedFiles = ["src/OtherOnly.ts"]' <<<"$valid_pr_json" > "$pr_file"
  local out_merge_scope
  out_merge_scope=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_scope" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny file outside pr-review-pass.json allowedFiles"
  assert_contains "$(printf '%s' "$out_merge_scope" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "allowedFiles"

  rm -f "$pr_file"
  out_missing=$(printf '%s' "$p_merge" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_missing" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local merge must deny missing pr-review-pass.json"

  # 4. Doc-only branch with pr-review-pass.json -> gh pr create allows
  git -C "$repo" checkout -b "docs/notes-only" --quiet
  mkdir -p "$repo/docs/walkthroughs"
  cat << 'EOF' > "$repo/docs/guide.md"
# Guide

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Guide | Rehber |
EOF
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-26-guide.md"
# Doc Walkthrough

```mermaid
flowchart LR
  Docs --> Guide
```

```mermaid
sequenceDiagram
  Reader->>Guide: read()
```

## Dosya Bazlı Değişiklik Analizi

### `docs/guide.md` — [ÜRETİLDİ] (`Docs`)
- **Ne Değişti / Ne Üretildi?:** Salt dokümantasyon rehberi `docs/guide.md` oluşturuldu.
- **Neden Değişti / Neden Üretildi?:** Salt doküman PR'larında birleşik `pr-review-pass.json` akışını kanıtlamak için eklendi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Guide | Rehber |
EOF
  git -C "$repo" add docs/guide.md docs/walkthroughs/2026-11-26-guide.md
  git -C "$repo" commit -m "docs: add guide" --quiet
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus
  stamp_mutation_pass "$repo"

  local out_doc_pr
  out_doc_pr=$(printf '%s' "$p_pr" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_doc_pr" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Doc-only PR with pr-review-pass.json must allow"
}

test_quick_fix_track_exempts_pr_stamps_and_walkthrough_on_pr_and_local_merge() {
  export HARNESS_DISABLE_DAEMON=1
  local repo mock_dir mock_cfg mock_bin
  repo=$(make_temp_repo)
  mock_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-qf-gate.XXXXXX")
  echo "$mock_dir" >> "$_HARNESS_TEMP_TRACKER"
  mock_cfg="$mock_dir/mock-cfg"
  mock_bin="$mock_dir/mock-impeccable"
  mkdir -p "$mock_cfg"

  cat << 'EOF' > "$mock_bin"
#!/usr/bin/env bash
echo '[]'
exit 0
EOF
  chmod +x "$mock_bin"

  cat << 'EOF' > "$repo/README.md"
# Quick Fix Demo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| QuickFix | Küçük düzeltme rotası |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # 1. UI branch without walkthrough, pr-review-pass.json, or ui-pass.json -> denied before quick-fix
  git -C "$repo" checkout -b "fix/ui-label" --quiet
  mkdir -p "$repo/src/ui" "$repo/docs"
  echo "export const Btn = () => '<button>Save</button>';" > "$repo/src/ui/Button.tsx"
  echo "export const Label = 'Save';" > "$repo/src/ui/Label.tsx"
  echo "export const Hint = 'Save changes';" > "$repo/src/ui/Hint.tsx"
  git -C "$repo" add src/ui/Button.tsx src/ui/Label.tsx src/ui/Hint.tsx
  git -C "$repo" commit -m "fix: update button labels across 3 UI files" --quiet

  local p_pr p_merge
  p_pr=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "gh pr create --fill"}}')
  p_merge=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge fix/ui-label"}}')

  local out_before
  out_before=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_before" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unregistered branch must deny gh pr create without walkthrough/stamps"

  # 2. Register quick_fix track -> gh pr create & local git merge allow even on UI repo without ui-pass.json or walkthrough
  "$STAMP_GATE" quick-fix --confidence 0.94 --workspace "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  local out_qf_pr
  out_qf_pr=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_pr" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "quick_fix branch must exempt walkthrough, pr-review-pass.json, and ui-pass.json on gh pr create"

  # 3. Dirty working tree must STILL deny gh pr create under quick_fix
  echo "dirty" > "$repo/dirty.txt"
  local out_qf_dirty
  out_qf_dirty=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_dirty" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Dirty working tree must still deny gh pr create on quick_fix branch"
  rm -f "$repo/dirty.txt"

  # 4. Edited .md doc without Technical Glossary must STILL deny both gh pr create and local merge under quick_fix
  printf '# Quick Fix Note\n\nMissing glossary.\n' > "$repo/docs/qf-note.md"
  git -C "$repo" add docs/qf-note.md
  git -C "$repo" commit -m "docs: add note without glossary" --quiet

  local out_qf_bad_doc out_qf_merge_bad_doc
  out_qf_bad_doc=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_bad_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "quick_fix branch must still enforce Technical Glossary on edited .md docs (PR)"
  assert_contains "$(printf '%s' "$out_qf_bad_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  git -C "$repo" checkout main --quiet
  out_qf_merge_bad_doc=$(printf '%s' "$p_merge" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_merge_bad_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "quick_fix branch must still enforce Technical Glossary on edited .md docs (local merge)"
  assert_contains "$(printf '%s' "$out_qf_merge_bad_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  # 5. Opening PR directly from main must STILL deny even if main had track.json=quick_fix
  local out_qf_main_pr
  out_qf_main_pr=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_main_pr" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "gh pr create from main must still deny"

  # Fix doc glossary -> both gh pr create and local git merge allow
  git -C "$repo" checkout fix/ui-label --quiet
  cat << 'EOF' >> "$repo/docs/qf-note.md"

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Note | Düzeltme notu |
EOF
  git -C "$repo" add docs/qf-note.md
  git -C "$repo" commit -m "docs: add glossary" --quiet

  local out_qf_pr_ok out_qf_merge_ok
  out_qf_pr_ok=$(printf '%s' "$p_pr" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_pr_ok" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "quick_fix branch with valid doc glossary must allow gh pr create"

  git -C "$repo" checkout main --quiet
  out_qf_merge_ok=$(printf '%s' "$p_merge" | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_qf_merge_ok" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "quick_fix branch must allow remote-less local git merge without walkthrough or stamps"

  # 6. Linked worktree strict precedence & non-ancestor branch reuse safety on local git merge
  local wt_parent wt_qf wt_norm
  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-qf-wt.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_qf="$wt_parent/wt-qf"
  wt_norm="$wt_parent/wt-norm"

  git -C "$repo" worktree add "$wt_qf" -b "feat/wt-qf" --quiet
  mkdir -p "$wt_qf/src/ui"
  echo "export const wtQuick = 1;" > "$wt_qf/src/ui/WtQuick.tsx"
  git -C "$wt_qf" add src/ui/WtQuick.tsx
  git -C "$wt_qf" commit -m "fix: quick fix in linked worktree" --quiet
  # Put non-quick_fix track.json in main repo state dir, and quick_fix track.json in wt_qf state dir -> wt_qf MUST win!
  mkdir -p "$repo/.harness/state/feat-wt-qf"
  jq -nc --arg head "$(git -C "$wt_qf" rev-parse HEAD)" '{track:"small_change",confidence:0.9,branch:"feat/wt-qf",recordedHeadOid:$head,timestamp:"2026-12-08T00:00:00Z"}' \
    > "$repo/.harness/state/feat-wt-qf/track.json"
  "$STAMP_GATE" quick-fix --workspace "$wt_qf"

  local out_wt_qf_merge
  out_wt_qf_merge=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/wt-qf"}}' \
    | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_wt_qf_merge" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Active linked worktree track.json=quick_fix must take strict precedence over main repo state"

  # Reverse strict precedence: main repo has quick_fix, wt_norm has small_change without stamps -> MUST deny!
  git -C "$repo" worktree add "$wt_norm" -b "feat/wt-norm" --quiet
  mkdir -p "$wt_norm/src/ui"
  echo "export const wtNorm = 1;" > "$wt_norm/src/ui/WtNorm.tsx"
  git -C "$wt_norm" add src/ui/WtNorm.tsx
  git -C "$wt_norm" commit -m "feat: normal feature in linked worktree" --quiet
  mkdir -p "$repo/.harness/state/feat-wt-norm"
  jq -nc --arg head "$(git -C "$wt_norm" rev-parse HEAD)" '{track:"quick_fix",confidence:0.9,branch:"feat/wt-norm",recordedHeadOid:$head,timestamp:"2026-12-08T00:00:00Z"}' \
    > "$repo/.harness/state/feat-wt-norm/track.json"
  "$STAMP_GATE" track --class small_change --workspace "$wt_norm"

  local out_wt_norm_merge
  out_wt_norm_merge=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/wt-norm"}}' \
    | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_wt_norm_merge" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Active linked worktree non-quick_fix track.json must override stale main repo quick_fix"

  # Non-ancestor recordedHeadOid on reused branch slug must NOT grant quick_fix exemption
  git -C "$repo" checkout -b "feat/reused-slug" --quiet
  mkdir -p "$repo/src"
  echo "export const oldOne = 1;" > "$repo/src/OldOne.ts"
  git -C "$repo" add src/OldOne.ts
  git -C "$repo" commit -m "feat: old branch commit" --quiet
  "$STAMP_GATE" quick-fix --workspace "$repo"
  git -C "$repo" checkout main --quiet
  git -C "$repo" branch -D feat/reused-slug --quiet
  git -C "$repo" checkout -b "feat/reused-slug" --quiet
  mkdir -p "$repo/src"
  echo "export const newOne = 2;" > "$repo/src/NewOne.ts"
  git -C "$repo" add src/NewOne.ts
  git -C "$repo" commit -m "feat: brand new branch reusing slug" --quiet
  git -C "$repo" checkout main --quiet

  local out_reused_merge
  out_reused_merge=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/reused-slug"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_reused_merge" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Stale quick_fix track.json with non-ancestor recordedHeadOid must be ignored on local merge"
}

test_circuit_breaker_and_late_quick_fix_ask_guards() {
  export HARNESS_DISABLE_DAEMON=1
  local repo
  repo=$(make_temp_repo)
  cat << 'EOF' > "$repo/README.md"
# Guard Test

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Breaker | Devre kesici |
EOF
  mkdir -p "$repo/docs/superpowers/specs"
  cat << 'EOF' > "$repo/docs/superpowers/specs/base-only.md"
# Base Spec

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Spec | Tasarım |
EOF
  git -C "$repo" add README.md docs/superpowers/specs/base-only.md
  git -C "$repo" commit -m "chore: init with base spec" --quiet
  git -C "$repo" remote add origin "https://github.com/example/breaker-test.git"

  git -C "$repo" checkout -b "feat/breaker-guards" --quiet
  mkdir -p "$repo/src"
  echo "export const x = 1;" > "$repo/src/App.ts"
  git -C "$repo" add src/App.ts
  git -C "$repo" commit -m "feat: add App.ts" --quiet

  local cmd out_cmd
  # 1. Manual pr-review PASS / --reset-rounds / --circuit-breaker-override / pr-review-reset -> ask
  for cmd in \
    "./scripts/stamp-gate.sh pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus" \
    "./scripts/stamp-gate.sh pr-review --verdict=PASS --critical=0 --important=0 --provider=agy-cli --model=opus" \
    "./scripts/stamp-gate.sh pr-review --verdict PASS --critical 0 --important 0 --provider manual --model opus --circuit-breaker-override --reason approved" \
    "./scripts/stamp-gate.sh pr-review --reset-rounds" \
    "./scripts/stamp-gate.sh review --kind pre-pr --reset-rounds" \
    "bash scripts/stamp-gate.sh pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus" \
    "bash -c './scripts/stamp-gate.sh review --kind pre-pr --reset-rounds'" \
    "python3 scripts/lib/harness_core.py pr-review-reset" \
    "python3 -Bm scripts.lib.harness_core pr-review-reset" \
    "python3 -Bmscripts.lib.harness_core pr-review-reset" \
    "python3 -BWignore -Bm harness_core pr-review-reset" \
    "python3 -B -W ignore -m scripts.lib.harness_core pr-review-reset" \
    "python3 --check-hash-based-pycs default -Bm scripts.lib.harness_core pr-review-reset" \
    "python3 -B scripts/lib/harness_core.py pr-review-stamp --verdict PASS --critical 0 --important 0 --provider manual --model opus --circuit-breaker-override --reason ok" \
    "python3 scripts/lib/harness_core.py pr-review-stamp --verd PASS --critical 0 --important 0 --provider manual --model opus --circuit-breaker-override --reason ok" \
    "python3 scripts/lib/harness_core.py pr-review-stamp --verd=PASS --critical 0 --important 0 --provider agy-cli --model opus" \
    "python3 scripts/lib/harness_core.py pr-review-stamp --verdict FAIL --critical 1 --important 0 --provider manual --model opus --circ --reason ok" \
    "python3 -B scripts/lib/harness_core.py external-review --kind pre-pr --reset-rounds" \
    "python3 scripts/lib/harness_core.py external-review --kind pre-pr --reset-r" \
    "python3 -Bm scripts.lib.harness_core external-review --kind pre-pr --reset-r"
  do
    out_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "Tamper-proof guard must return ask for: $cmd"
  done

  # Non-tampering Python module/script commands must remain allowed
  for cmd in \
    "python3 -Bm scripts.lib.harness_core pr-review-stamp --verdict FAIL --critical 1 --important 0 --provider agy-cli --model opus --reason ok" \
    "python3 -Bm scripts.lib.harness_core external-review --kind pre-pr --plan docs/p.md" \
    "python3 -Bc 'print(\"ok\")'"
  do
    out_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Non-tampering Python command must remain allowed: $cmd"
  done

  # 2. Shell deletion/move/redirection/cp targeting .harness/state / wildcards / protected files -> ask, while .harness/logs/* & read-only cp -> allow
  for cmd in \
    "rm .harness/state/feat-breaker-guards/pre-pr-review.json" \
    "rm -rf .harness/state/feat-breaker-guards" \
    "rm -rf .harness/*" \
    "rm -rf .harness/stat*" \
    "rm -rf .harness/{logs,state}" \
    "rm -rf .har*" \
    "rm -rf .har*/*" \
    "rm -rf .har*/state" \
    "rm -rf .har*/stat*" \
    "rm -rf .*/state" \
    "mv .har*/state /tmp/bak" \
    "cp -t .har*/state /tmp/pr-review-pass.json" \
    "rm -f .harness/state/feat-breaker-guards/*.json" \
    "unlink .harness/state/feat-breaker-guards/pr-review-pass.json" \
    "mv .harness/state/feat-breaker-guards/track.json /tmp/track-bak.json" \
    "mv -rt.harness/state/feat-breaker-guards /tmp/pr-review-pass.json" \
    "cp -t .harness/state/feat-breaker-guards /tmp/pr-review-pass.json" \
    "cp -rt.harness/state/feat-breaker-guards /tmp/pr-review-pass.json" \
    "cp -b -S.txt /tmp/pr-review-pass.json .harness/state/feat-breaker-guards/pr-review-pass.json" \
    "cp -b -S .txt /tmp/pr-review-pass.json .harness/state/feat-breaker-guards/pr-review-pass.json" \
    "cp --target-directory=.harness/state/feat-breaker-guards /tmp/pr-review-pass.json" \
    "cp /tmp/pr-review-pass.json .harness/state/feat-breaker-guards/pr-review-pass.json" \
    "echo '{}' > .harness/state/feat-breaker-guards/pr-review-pass.json" \
    "echo tampered > .harness/state/feat-breaker-guards/pre-pr-review-round-1.md" \
    "rm .Harness/State/feat-breaker-guards/pre-pr-review.json" \
    "rm -rf .HAR*/STATE" \
    "rm -rf [.]Harness/State" \
    "echo '{}' > .Harness/State/feat-breaker-guards/Track.json" \
    "bash -c 'echo {} > .harness/state/feat-breaker-guards/track.json'"
  do
    out_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "Protected state file shell tamper must return ask for: $cmd"
  done

  for cmd in \
    "rm -f .harness/logs/last.log" \
    "rm -f .harness/logs/*" \
    "rm -f .harness/logs/*.log" \
    "rm -f .*/logs/last.log" \
    "cp .harness/state/feat-breaker-guards/pr-review-pass.json /tmp/backup.json" \
    "cp -t /tmp .harness/state/feat-breaker-guards/pr-review-pass.json" \
    "cp -b -S.txt .harness/state/feat-breaker-guards/pr-review-pass.json /tmp/backup.json" \
    "echo ok > .harness/logs/last.log"
  do
    out_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Harness logs / read-only cp must remain allowed: $cmd"
  done

  # 3. Clean quick_fix branch -> allow (even though base branch had base-only.md spec!)
  for cmd in \
    "./scripts/stamp-gate.sh quick-fix --confidence 0.95" \
    "./scripts/stamp-gate.sh track --class quick_fix" \
    "python3 scripts/lib/harness_core.py track-register --class quick_fix" \
    "./scripts/stamp-gate.sh track --class small_change"
  do
    out_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Clean track/quick-fix registration must allow: $cmd"
  done

  # Re-registering quick_fix when track.json is already quick_fix -> allow
  "$STAMP_GATE" quick-fix --workspace "$repo"
  out_cmd=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh quick-fix"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Re-running quick-fix on existing quick_fix track must allow"

  # 4. Existing non-quick_fix track.json -> late quick_fix returns ask
  "$STAMP_GATE" track --class small_change --workspace "$repo"
  for cmd in \
    "./scripts/stamp-gate.sh quick-fix" \
    "./scripts/stamp-gate.sh track --class quick_fix" \
    "python3 scripts/lib/harness_core.py track-register --class quick_fix" \
    "python3 scripts/lib/harness_core.py track-register --cl quick_fix" \
    "python3 scripts/lib/harness_core.py track-register --cl=quick_fix" \
    "python3 -Bm scripts.lib.harness_core track-register --cl quick_fix"
  do
    out_cmd=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
    assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "Late quick_fix after non-quick_fix track.json must return ask: $cmd"
  done

  # 5. Existing pre-pr-review.json -> late quick_fix returns ask
  local state_dir
  state_dir="$repo/.harness/state/feat-breaker-guards"
  rm -f "$state_dir/track.json"
  printf '{"status":"ok","kind":"pre-pr","completedRounds":1,"circuitBreakerTripped":false}\n' > "$state_dir/pre-pr-review.json"
  out_cmd=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh quick-fix"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "Late quick_fix when pre-pr-review.json exists must return ask"
  rm -f "$state_dir/pre-pr-review.json"

  # 6. Spec/Plan file in untracked git status OR committed branch diff -> late quick_fix returns ask
  mkdir -p "$repo/docs/superpowers/plans"
  printf '# New Plan\n\n## Teknik Terimler Sözlüğü\n\n| T | A |\n| :--- | :--- |\n| P | Plan |\n' > "$repo/docs/superpowers/plans/2026-12-08-new.md"
  out_cmd=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh quick-fix"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "quick-fix with untracked plan file in git status must return ask"

  git -C "$repo" add docs/superpowers/plans/2026-12-08-new.md
  git -C "$repo" commit -m "docs: add branch plan" --quiet
  out_cmd=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh quick-fix"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cmd" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "quick-fix with committed plan file in branch diff must return ask"

  # 7. Accumulation precedence: later deny segment must beat earlier ask segment!
  local out_prec1 out_prec2
  out_prec1=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh pr-review --reset-rounds && git push origin main"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_prec1" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Later deny segment (git push origin main) must win over earlier ask segment"

  out_prec2=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "rm -f .harness/state/feat-breaker-guards/pre-pr-review.json && gh pr create --fill"}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_prec2" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Later deny segment (gh pr create) must win over earlier state-rm ask segment"

  # 8. Direct harness_core.py CLI execution must reject abbreviated flags (allow_abbrev=False -> exit 2)
  local rc_abbr=0
  set +e
  python3 "$REPO_ROOT/scripts/lib/harness_core.py" pr-review-stamp --workspace "$repo" --verd PASS --critical 0 --important 0 --provider manual --model opus --circuit-breaker-override --reason ok >/dev/null 2>&1
  rc_abbr=$?
  set -e
  assert_eq "2" "$rc_abbr" "harness_core.py pr-review-stamp --verd PASS must exit 2 under allow_abbrev=False"
  [ ! -f "$state_dir/pr-review-pass.json" ] || { echo "Rejected --verd PASS must not write pr-review-pass.json" >&2; return 1; }

  rc_abbr=0
  set +e
  python3 "$REPO_ROOT/scripts/lib/harness_core.py" pr-review-stamp --workspace "$repo" --verdict FAIL --critical 1 --important 0 --provider manual --model opus --circ --reason ok >/dev/null 2>&1
  rc_abbr=$?
  set -e
  assert_eq "2" "$rc_abbr" "harness_core.py pr-review-stamp --circ must exit 2 under allow_abbrev=False"

  rc_abbr=0
  set +e
  python3 "$REPO_ROOT/scripts/lib/harness_core.py" external-review --workspace "$repo" --kind pre-pr --reset-r >/dev/null 2>&1
  rc_abbr=$?
  set -e
  assert_eq "2" "$rc_abbr" "harness_core.py external-review --reset-r must exit 2 under allow_abbrev=False"

  rc_abbr=0
  set +e
  python3 "$REPO_ROOT/scripts/lib/harness_core.py" track-register --workspace "$repo" --cl quick_fix >/dev/null 2>&1
  rc_abbr=$?
  set -e
  assert_eq "2" "$rc_abbr" "harness_core.py track-register --cl quick_fix must exit 2 under allow_abbrev=False"
  [ ! -f "$state_dir/track.json" ] || { echo "Rejected --cl quick_fix must not create track.json" >&2; return 1; }

  rc_abbr=0
  set +e
  PYTHONPATH="$REPO_ROOT" python3 -Bm scripts.lib.harness_core pr-review-stamp --workspace "$repo" --verd PASS --critical 0 --important 0 --provider manual --model opus --circuit-breaker-override --reason ok >/dev/null 2>&1
  rc_abbr=$?
  set -e
  assert_eq "2" "$rc_abbr" "harness_core -Bm pr-review-stamp --verd PASS must exit 2 under allow_abbrev=False"
  [ ! -f "$state_dir/pr-review-pass.json" ] || { echo "Rejected -Bm --verd PASS must not write pr-review-pass.json" >&2; return 1; }
}

test_harness_outputs_never_staged() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/outputs" --quiet

  local link="$repo.link"
  ln -s "$repo" "$link"
  echo "$link" >> "$_HARNESS_TEMP_TRACKER"

  _check_staging() {
    local cwd="$1" entry cmd expected out reason
    shift
    for entry in "$@"; do
      cmd="${entry%%:::*}"
      expected="${entry##*:::}"
      out=$(jq -nc --arg ws "$cwd" --arg cmd "$cmd" '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
      assert_eq "${expected%%-*}" "$(hook_decision "$out")" "Harness output staging guard (cwd $cwd): $cmd"
      reason=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
      case "$expected" in
        deny)
          assert_eq "Harness çıktıları (docs/superpowers, docs/walkthroughs, docs/canon, docs/parking-lot.md, .harness/) git'e eklenemez." "$reason" "Explicit/forced output staging deny reason: $cmd" ;;
        deny-ignore)
          assert_contains "$reason" "\"$REPO_ROOT/scripts/harness-doctor.sh\" --fix --only gitignore" "Not-ignored broad add must point at the gitignore fix: $cmd" ;;
        deny-tracked)
          assert_contains "$reason" "git rm --cached" "Tracked output staging must point at git rm --cached: $cmd"
          assert_contains "$reason" "docs/walkthroughs/w.md" "Tracked output staging must name the tracked path: $cmd" ;;
      esac
    done
  }

  # 1. Explicit output paths, forced paths, and broad adds while docs/ is not gitignored
  _check_staging "$repo" \
    "git add docs/walkthroughs/a.md:::deny" \
    "git add -f .harness/x:::deny" \
    "git add -f docs/walkthroughs/x.md:::deny" \
    "git commit docs/canon/glossary.md -m wip:::deny" \
    "git add .:::deny-ignore" \
    "git add ':!src':::deny-ignore" \
    "git add src/a.ts:::allow"

  # 2. Symlinked cwd or symlinked absolute path must still resolve to the outputs
  _check_staging "$link" "git add -f docs/walkthroughs/a.md:::deny"
  _check_staging "$repo" "git add -f $link/docs/walkthroughs/a.md:::deny"

  # 3. All six prefixes gitignored and no tracked outputs -> broad adds allowed
  printf '%s\n' docs/superpowers/specs/ docs/superpowers/plans/ docs/walkthroughs/ docs/canon/ docs/parking-lot.md .harness/ > "$repo/.gitignore"
  _check_staging "$repo" "git add .:::allow" "git commit -am wip:::allow"
  _check_staging "$repo" "git add --for .:::deny" "git add ':(glob)docs/walkthroughs/*.md':::deny" \
    "git add ':/docs/canon/glossary.md':::deny" "git add . ':!docs':::allow" \
    "git add -f ':!src':::deny" "git add -f ':(icase)DOCS/walkthroughs/a.md':::deny"

  # 3b. Tracked-but-unmodified ignored output keeps broad adds allowed; an already-staged output blocks commit
  mkdir -p "$repo/docs" && echo "lot" > "$repo/docs/parking-lot.md"
  git -C "$repo" add -f docs/parking-lot.md
  _check_staging "$repo" "git commit -m wip:::deny" "git commit src/a.ts -m wip:::allow" "git commit ':!src' -m wip:::deny"
  git -C "$repo" commit -m "chore: legacy parking lot" --quiet
  _check_staging "$repo" "git add .:::allow" "git commit -m wip:::allow"

  # 4. Already-tracked output (committed before it was ignored) modified -> commit -a / add -u / commit . denied
  mkdir -p "$repo/docs/walkthroughs"
  echo "old" > "$repo/docs/walkthroughs/w.md"
  git -C "$repo" add -f docs/walkthroughs/w.md
  git -C "$repo" commit -m "chore: legacy walkthrough" --quiet
  echo "new" > "$repo/docs/walkthroughs/w.md"
  _check_staging "$repo" \
    "git commit -am wip:::deny-tracked" \
    "git commit --all -m wip:::deny-tracked" \
    "git add -u:::deny-tracked" \
    "git commit . -m wip:::deny-tracked" \
    "git add ':!src':::deny-tracked" \
    "git commit ':!src' -m wip:::deny-tracked" \
    "git add src/a.ts:::allow"

  # 5. Whole-tree flags from a subdirectory still see the tracked-modified output
  mkdir -p "$repo/src"
  _check_staging "$repo/src" \
    "git commit -am wip:::deny-tracked" \
    "git add -u:::deny-tracked" \
    "git add -A:::deny-tracked"
  _check_staging "$repo" "git -C src commit -am wip:::deny-tracked"
}

_set_walkthrough_setting() {
  local repo="$1" value="$2" tmp
  tmp=$(mktemp)
  jq --arg v "$value" '.env.HARNESS_WALKTHROUGH = $v' "$repo/.claude/settings.json" > "$tmp" && mv "$tmp" "$repo/.claude/settings.json"
}

test_walkthrough_is_opt_in_via_settings_env() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  unset HARNESS_WALKTHROUGH

  local repo
  repo=$(make_temp_repo)
  [ -n "$repo" ] && [ -d "$repo/.git" ] || { echo "make_temp_repo failed" >&2; return 1; }
  mkdir -p "$repo/src"
  cat << 'DOC' > "$repo/README.md"
# Repo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Repo | Kod deposu |
DOC
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/opt-in-walkthrough" --quiet
  echo "export class OrderService { submit() { return true; } }" > "$repo/src/OrderService.ts"
  git -C "$repo" add src/OrderService.ts
  git -C "$repo" commit -m "feat(orders): add order service" --quiet

  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high \
    --allow-file "src/OrderService.ts" --workspace "$repo"
  stamp_mutation_pass "$repo"

  local p_pr_create
  p_pr_create=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')

  # Default (variable unset): no walkthrough needed.
  local out_default
  out_default=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_default" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Walkthrough must not be required by default"

  # Explicit off value in settings.json (merged, keeping enabledPlugins): still no walkthrough needed.
  _set_walkthrough_setting "$repo" "off"
  local out_off
  out_off=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_off" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "HARNESS_WALKTHROUGH=off must not require a walkthrough"

  # Opt in through the project's .claude/settings.json env block: walkthrough now required.
  _set_walkthrough_setting "$repo" "on"
  local out_on
  out_on=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_on" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "HARNESS_WALKTHROUGH=on in settings.json must require a walkthrough"
  assert_contains "$(printf '%s' "$out_on" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "walkthrough" "Reason must mention walkthrough"
}

run_tests "$@"
