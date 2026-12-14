#!/usr/bin/env bash
# Alps CC Harness - PreToolUse & PostToolUse Command Hook Tests (test-command-hooks-worktrees.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

PRE_COMMAND_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
POST_COMMAND_HOOKS="$REPO_ROOT/scripts/hooks/post-command-hooks.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

test_cross_worktree_cd_and_git_C_resolution() {
  local main_repo wt_parent wt_admin
  main_repo=$(make_temp_repo)
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet
  git -C "$main_repo" remote add origin "https://github.com/example/kedo.git"

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-cmd.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_admin="$wt_parent/kedo-admin"
  git -C "$main_repo" worktree add "$wt_admin" -b "feat/admin" --quiet

  # 1. cd <wt_admin> && npm install uses wt_admin context7 state, not main_repo
  local p_pkg_wt p_pkg_main out_pkg_deny out_pkg_allow out_pkg_main
  p_pkg_wt=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$wt_admin\" && npm install left-pad" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  p_pkg_main=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$main_repo\" && npm install left-pad" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')

  out_pkg_deny=$(printf '%s' "$p_pkg_wt" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pkg_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unverified package install in sibling worktree must be denied"

  "$STAMP_GATE" context7 --workspace "$wt_admin" --package "left-pad" --version "1.3.0" --source "locked"
  out_pkg_allow=$(printf '%s' "$p_pkg_wt" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pkg_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Package verified in wt_admin must allow cd <wt_admin> && npm install"

  out_pkg_main=$(printf '%s' "$p_pkg_main" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pkg_main" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "main_repo without context7 stamp must still deny npm install"

  # 2. git -C <wt_admin> push & cd <wt_admin> && git push vs git -C <main_repo> push & subshell CWD isolation
  local out_push_wt out_cd_push_wt out_push_main out_subshell_push
  out_push_wt=$(jq -nc --arg ws "$main_repo" --arg cmd "git -C \"$wt_admin\" push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_wt" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "git -C <wt_admin> push on feat/admin must be allowed"

  out_cd_push_wt=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$wt_admin\" && git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_cd_push_wt" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "cd <wt_admin> && git push on feat/admin must be allowed"

  out_push_main=$(jq -nc --arg ws "$main_repo" --arg cmd "git -C \"$main_repo\" push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_main" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git -C <main_repo> push on main must be denied"

  out_subshell_push=$(jq -nc --arg ws "$main_repo" --arg cmd "(cd \"$wt_admin\" && echo ok) && git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_subshell_push" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Subshell cd must not leak CWD to subsequent git push on main"
}

test_gitignored_local_walkthrough_pr_and_local_merge_gates() {
  export HARNESS_WALKTHROUGH=on # walkthrough is opt-in (default OFF)
  local repo
  repo=$(make_temp_repo)
  cat << 'EOF' > "$repo/.gitignore"
docs/walkthroughs/*
EOF
  cat << 'EOF' > "$repo/README.md"
# Kedo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Walkthrough | PR mühendislik rehberi |
EOF
  git -C "$repo" add .gitignore README.md
  git -C "$repo" commit -m "chore: init with gitignored walkthroughs" --quiet

  git -C "$repo" checkout -b "feat/gitignore-wt" --quiet
  mkdir -p "$repo/src"
  echo "export const feature = true;" > "$repo/src/Feature.ts"
  git -C "$repo" add src/Feature.ts
  git -C "$repo" commit -m "feat: add Feature.ts" --quiet

  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Feature.ts"
  stamp_mutation_pass "$repo"

  local p_pr_create
  p_pr_create=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')

  # 1. No local walkthrough yet -> deny
  local out_missing
  out_missing=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_missing" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Missing gitignored local walkthrough must deny"
  assert_contains "$(printf '%s' "$out_missing" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "walkthrough"

  # 2. Older invalid walkthrough (only 1 mermaid) -> deny with mermaid error
  mkdir -p "$repo/docs/walkthroughs"
  cat << 'EOF' > "$repo/docs/walkthroughs/01-old.md"
# Old Walkthrough

```mermaid
flowchart LR
  A --> B
```
EOF
  local out_old_bad
  out_old_bad=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_old_bad" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Invalid local gitignored walkthrough must deny"
  assert_contains "$(printf '%s' "$out_old_bad" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Mermaid"

  # 3. Newer walkthrough (mtime strictly newer) with 2 mermaids + full Ne/Neden BUT missing glossary -> deny mentioning glossary
  cat << 'EOF' > "$repo/docs/walkthroughs/02-new.md"
# Yeni Walkthrough

```mermaid
flowchart LR
  Feature["src/Feature.ts"] --> Core
```

```mermaid
sequenceDiagram
  App->>Feature: read()
```

## Dosya Bazlı Değişiklik Analizi

### `src/Feature.ts` — [ÜRETİLDİ] (`Domain`)
- **Ne Değişti / Ne Üretildi?:** Özellik bayrağını sunan `Feature.ts` modülü ve `feature` sabiti üretildi.
- **Neden Değişti / Neden Üretildi?:** `.gitignore` kapsamındaki yerel walkthrough doğrulama testini çalıştırmak için üretildi.
EOF
  python3 -c '
import os, time, sys
old_p, new_p = sys.argv[1], sys.argv[2]
now = time.time()
os.utime(old_p, (now - 20, now - 20))
os.utime(new_p, (now, now))
' "$repo/docs/walkthroughs/01-old.md" "$repo/docs/walkthroughs/02-new.md"

  local out_no_glossary
  out_no_glossary=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_no_glossary" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Gitignored walkthrough without glossary must deny"
  assert_contains "$(printf '%s' "$out_no_glossary" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  # 4. Add glossary to newer walkthrough (keep 01-old.md invalid!) -> gh pr create AND local git merge must allow!
  cat << 'EOF' >> "$repo/docs/walkthroughs/02-new.md"

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Feature | Özellik bayrağı modülü |
EOF
  python3 -c 'import os, time, sys; now=time.time(); os.utime(sys.argv[1], (now-20, now-20)); os.utime(sys.argv[2], (now+2, now+2))' \
    "$repo/docs/walkthroughs/01-old.md" "$repo/docs/walkthroughs/02-new.md"

  local out_pr_ok
  out_pr_ok=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_ok" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Newest valid gitignored walkthrough must allow gh pr create"

  git -C "$repo" checkout main --quiet
  local out_merge_ok
  out_merge_ok=$(jq -nc --arg ws "$repo" --arg cmd "git merge feat/gitignore-wt" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_merge_ok" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Valid gitignored walkthrough must also allow local git merge"
}

test_detached_linked_worktree_context7_survives_commit() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable: $STAMP_GATE" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local main_repo wt_parent wt_detached
  main_repo=$(make_temp_repo)
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet

  wt_parent=$(mktemp -d "/tmp/harness-wt-detached-cmd.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_detached="$wt_parent/swarm-detached"
  git -C "$main_repo" worktree add --detach "$wt_detached" --quiet

  local p_pkg p_pkg_cross p_unstamped
  p_pkg=$(jq -nc --arg ws "$wt_detached" --arg cmd "npm install zod@^3.24.0" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  p_pkg_cross=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$wt_detached\" && npm install zod@^3.24.0" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')
  p_unstamped=$(jq -nc --arg ws "$wt_detached" --arg cmd "npm install express" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}')

  # 1. Before stamp -> deny
  local out_deny
  out_deny=$(printf '%s' "$p_pkg" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unverified npm install in detached linked worktree must deny"

  # 2. Stamp context7 -> allow before commit
  "$STAMP_GATE" context7 --workspace "$wt_detached" --package "zod" --version "3.24.0" --source "greenfield-latest"
  local out_allow_before
  out_allow_before=$(printf '%s' "$p_pkg" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_allow_before" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Stamped npm install must allow before commit"

  # 3. Make a commit on detached HEAD in the linked worktree -> context7 stamp must remain active
  echo "export const worker = true;" > "$wt_detached/worker.ts"
  git -C "$wt_detached" add worker.ts
  git -C "$wt_detached" commit -m "feat: worker commit on detached worktree" --quiet

  local out_allow_after out_allow_cross out_unstamped
  out_allow_after=$(printf '%s' "$p_pkg" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_allow_after" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Stamped npm install in detached linked worktree must stay allowed after commit"

  out_allow_cross=$(printf '%s' "$p_pkg_cross" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_allow_cross" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Cross-worktree cd into detached linked worktree must see preserved context7 stamp after commit"

  out_unstamped=$(printf '%s' "$p_unstamped" | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_unstamped" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unstamped package must still be denied after commit"
}

test_hook_input_cwd_resolves_sibling_worktree_without_cd() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  [ -x "$POST_COMMAND_HOOKS" ] || { echo "post-command-hooks.sh missing or not executable: $POST_COMMAND_HOOKS" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable: $STAMP_GATE" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local main_repo wt_parent wt_feat wt_detached
  main_repo=$(make_temp_repo)
  export CLAUDE_PROJECT_DIR="$main_repo"
  cat << 'EOF' > "$main_repo/README.md"
# Repo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Repo | Kod deposu |
EOF
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet
  git -C "$main_repo" remote add origin "https://github.com/example/swarm-cwd.git"

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-cwd-cmd.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_feat="$wt_parent/worker-feat"
  wt_detached="$wt_parent/worker-detached"
  git -C "$main_repo" worktree add "$wt_feat" -b "feat/cwd-worker" --quiet
  git -C "$main_repo" worktree add --detach "$wt_detached" --quiet

  # 1. git push without cd when HOOK_INPUT.cwd is wt_feat -> allow (while cwd=main_repo denies)
  local out_push_wt out_push_main out_push_explicit_c out_push_bad_cwd
  out_push_wt=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "git push"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_wt" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "git push with HOOK_INPUT.cwd in sibling worktree must allow"

  out_push_main=$(jq -nc --arg ws "$main_repo" --arg cwd "$main_repo" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "git push"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_main" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git push with HOOK_INPUT.cwd in main_repo must deny"

  out_push_explicit_c=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" --arg cmd "git -C \"$main_repo\" push" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_explicit_c" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Explicit git -C main_repo must override HOOK_INPUT.cwd"

  out_push_bad_cwd=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_parent/does-not-exist" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "git push"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_push_bad_cwd" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Invalid HOOK_INPUT.cwd must fall back safely to workspace"

  # 2. npm install without cd resolves context7 state in HOOK_INPUT.cwd worktree (including detached-wt-*)
  local out_npm_deny out_npm_allow out_npm_main out_det_deny out_det_allow
  out_npm_deny=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "npm install zod@^3.24.0"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_npm_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Unstamped npm install in cwd sibling worktree must deny"

  "$STAMP_GATE" context7 --workspace "$wt_feat" --package "zod" --version "3.24.0" --source "locked"
  out_npm_allow=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "npm install zod@^3.24.0"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_npm_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Stamped npm install in cwd sibling worktree must allow without cd"

  out_npm_main=$(jq -nc --arg ws "$main_repo" --arg cwd "$main_repo" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "npm install zod@^3.24.0"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_npm_main" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "main_repo remains unstamped when HOOK_INPUT.cwd is main_repo"

  out_det_deny=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_detached" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "npm install zod@^3.24.0"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_det_deny" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Detached sibling worktree via cwd must deny before stamp"
  "$STAMP_GATE" context7 --workspace "$wt_detached" --package "zod" --version "3.24.0" --source "locked"
  out_det_allow=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_detached" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "npm install zod@^3.24.0"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_det_allow" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Detached sibling worktree via cwd must allow after stamp"

  # 3. gh pr create without cd resolves wt_feat PR checks + post-command writes pr-audit-pending.json into wt_feat
  mkdir -p "$wt_feat/src" "$wt_feat/docs/walkthroughs"
  echo "export const c = 1;" > "$wt_feat/src/Feature.ts"
  cat << 'EOF' > "$wt_feat/docs/walkthroughs/2026-11-26-cwd.md"
# Pull Request Mühendislik Rehberi: CWD Testi

```mermaid
flowchart LR
  Cwd["HOOK_INPUT.cwd"] --> Feature["src/Feature.ts"]
```

```mermaid
sequenceDiagram
  Hook->>Worker: resolve cwd
```

## Dosya Bazlı Değişiklik Analizi

### `src/Feature.ts` — [ÜRETİLDİ] (`Domain`)
- **Ne Değişti / Ne Üretildi?:** `HOOK_INPUT.cwd` testi için `Feature.ts` modülü ve `c` sabiti oluşturuldu.
- **Neden Değişti / Neden Üretildi?:** Kardeş worktree içinde `cd` olmadan `gh pr create` kapısını doğrulamak için üretildi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| HOOK_INPUT.cwd | Kanca çalışma dizini alanı |
EOF
  git -C "$wt_feat" add src/Feature.ts docs/walkthroughs/2026-11-26-cwd.md
  git -C "$wt_feat" commit -m "feat: add feature and walkthrough" --quiet
  "$STAMP_GATE" pr-review --workspace "$wt_feat" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Feature.ts"
  stamp_mutation_pass "$wt_feat"

  local out_pr_wt out_post_pr pending_wt
  out_pr_wt=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Bash", tool_input: {command: "gh pr create --fill"}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_wt" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "gh pr create with HOOK_INPUT.cwd in wt_feat must allow without cd"

  out_post_pr=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, session_id: "conv-cwd", tool_name: "Bash", tool_input: {command: "gh pr create --fill"}, tool_response: {stdout: "https://github.com/example/swarm-cwd/pull/7"}}' \
    | "$POST_COMMAND_HOOKS")
  assert_eq "{}" "$out_post_pr" "post-command-hooks.sh must output {}"
  pending_wt="$wt_feat/.harness/state/feat-cwd-worker/pr-audit-pending.json"
  [ -f "$pending_wt" ] || { echo "Expected pr-audit-pending.json in $pending_wt" >&2; return 1; }
  [ ! -f "$main_repo/.harness/state/main/pr-audit-pending.json" ] || { echo "main_repo must not receive wt_feat pr-audit-pending.json" >&2; return 1; }
  assert_json_field "$pending_wt" ".sessionId" "conv-cwd"
}

test_virtual_branch_and_pushd_state_tracking() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local parent_dir bare_remote repo other_repo
  parent_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-vbranch.XXXXXX")
  echo "$parent_dir" >> "$_HARNESS_TEMP_TRACKER"
  enable_harness_plugin "$parent_dir"
  export CLAUDE_PROJECT_DIR="$parent_dir"

  bare_remote="$parent_dir/remote.git"
  git init --bare --quiet -b main "$bare_remote"

  repo="$parent_dir/repo"
  mkdir -p "$repo"
  git -C "$repo" init --quiet -b main 2>/dev/null || (git -C "$repo" init --quiet && git -C "$repo" checkout -b main --quiet)
  git -C "$repo" config user.name "Harness Test"
  git -C "$repo" config user.email "harness@test.local"
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" remote add origin "$bare_remote"
  git -C "$repo" push -u origin main --quiet 2>/dev/null || git -C "$repo" push origin HEAD:main --quiet
  git -C "$repo" checkout -b "feat/x" --quiet
  echo "feature" > "$repo/feat.txt"
  git -C "$repo" add feat.txt
  git -C "$repo" commit -m "feat: x" --quiet

  other_repo="$parent_dir/other-repo"
  git clone --quiet "$bare_remote" "$other_repo"
  git -C "$other_repo" config user.name "Harness Test"
  git -C "$other_repo" config user.email "harness@test.local"
  git -C "$other_repo" checkout -B main origin/main --quiet
  git -C "$other_repo" branch feat/safe HEAD --quiet

  local out
  # 1. Virtual branch switch to main/master followed by merge/push/PR -> deny (with .reason check)
  local entry deny_cmd expected_reason actual_reason
  for entry in \
    "git checkout main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -t origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -qt origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout --track origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout --track=direct origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -t refs/remotes/origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -fB main origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git switch -t origin/main && git push:::Direct push to main/master" \
    "git switch -- main && git push:::Direct push to main/master" \
    "git switch -qC main HEAD && git push:::Direct push to main/master" \
    "git switch main && git push:::Direct push to main/master" \
    "git checkout -b main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -B main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -bmain && git merge feat/x:::Direct git merge into main/master" \
    "git checkout --orphan main && git merge feat/x:::Direct git merge into main/master" \
    "git switch -C main && git push:::Direct push to main/master" \
    "git switch -cmain && git push:::Direct push to main/master" \
    "git switch --create=main && git push:::Direct push to main/master" \
    "git switch main && gh pr create --fill:::pull requests cannot be opened from main/master branch" \
    "git checkout main -- && git merge feat/x:::Direct git merge into main/master" \
    "git symbolic-ref HEAD refs/heads/main && git push:::Direct push to main/master" \
    "git checkout - && git merge feat/x:::Direct git merge into main/master" \
    "git switch - && git push:::Direct push to main/master" \
    "git checkout main || echo fallback; git merge feat/x:::Direct git merge into main/master" \
    "git checkout main | cat; git merge feat/x:::Direct git merge into main/master" \
    "git checkout main & git merge feat/x:::Direct git merge into main/master" \
    "(git checkout main); git merge feat/x:::Direct git merge into main/master" \
    "git -C ../other-repo merge feat/x:::Direct git merge into main/master" \
    "pushd ../other-repo && git push:::Direct push to main/master" \
    "pushd -n ../other-repo && popd && git push:::Direct push to main/master" \
    "pushd ../other-repo && popd -n && git push:::Direct push to main/master" \
    "builtin pushd ../other-repo && git push:::Direct push to main/master" \
    "command pushd ../other-repo && git push:::Direct push to main/master" \
    "git </dev/null checkout main && git merge feat/x:::Direct git merge into main/master" \
    "git checkout -t remotes/origin/main && git merge feat/x:::Direct git merge into main/master" \
    "git symbolic-ref -qm msg HEAD refs/heads/main && git push:::Direct push to main/master" \
    "env -C ../other-repo git merge feat/x:::Direct git merge into main/master" \
    "env --chdir=../other-repo git push:::Direct push to main/master" \
    "sudo -D ../other-repo git push:::Direct push to main/master" \
    "git push origin +main:::Direct push to main/master" \
    "git push origin +refs/heads/main:::Direct push to main/master" \
    "pushd ../other-repo && pushd /tmp && pushd /var && pushd +2 && git push:::Direct push to main/master" \
    "CDPATH=.. cd other-repo && git push:::Direct push to main/master" \
    "export CDPATH=..; cd other-repo && git push:::Direct push to main/master" \
    "CDPATH+=..; cd other-repo && git push:::Direct push to main/master" \
    "git --git-dir=../other-repo/.git push:::Direct push to main/master" \
    "GIT_DIR=../other-repo/.git git push:::Direct push to main/master" \
    $'cd ../other-repo && cat <<EOF\n$(git push)\nEOF:::Direct push to main/master' \
    $'pushd ../other-repo && cat <<EOF\n$(git merge feat/x)\nEOF:::Direct git merge into main/master' \
    $'cat <<EOF && git merge feat/x\n$(git checkout main)\nEOF:::Direct git merge into main/master' \
    "git checkout main && git push origin HEAD:::Direct push to main/master" \
    "git checkout main && git push origin @:::Direct push to main/master" \
    "git checkout main && git push -o ci.skip origin:::Direct push to main/master" \
    $'git checkout $\'m\\x61in\' && git merge feat/x:::Direct git merge into main/master' \
    "git {checkout,main} && git merge feat/x:::Direct git merge into main/master" \
    "bash -c 'git checkout main && git merge feat/x':::Direct git merge into main/master"
  do
    deny_cmd="${entry%:::*}"
    expected_reason="${entry##*:::}"
    out=$(jq -nc --arg ws "$repo" --arg cmd "$deny_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Virtual branch / pushd guard must deny: $deny_cmd"
    actual_reason=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')
    assert_contains "$actual_reason" "$expected_reason" "Virtual branch deny reason mismatch for: $deny_cmd"
  done

  # 1b. Conditional / failing branch switches starting on main (other_repo) must NOT clear main
  local main_deny_cmd main_reason
  for main_deny_cmd in \
    "git checkout nonexistent; git push" \
    "git checkout nonexistent; git merge feat/x" \
    "false && git checkout feat/x; git push" \
    "if false; then git checkout feat/x; fi; git push" \
    "git checkout nonexistent && true; git push" \
    "git checkout nonexistent && true || git push" \
    "false && git checkout feat/x && true || git merge feat/x" \
    "false && pushd ../repo && true || git push" \
    "git checkout . && git push" \
    "git checkout HEAD && git push" \
    "git checkout @ && git push" \
    "git checkout README.md && git merge feat/x" \
    "git checkout @{-1} && git push" \
    "git switch @{-1} && git merge feat/x" \
    "bash -c 'git checkout nonexistent' || git push"
  do
    out=$(jq -nc --arg ws "$other_repo" --arg cmd "$main_deny_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Conditional/failing checkout on main must stay denied: $main_deny_cmd"
    main_reason=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')
    if [[ "$main_reason" != *"Direct push to main/master"* && "$main_reason" != *"Direct git merge into main/master"* ]]; then
      echo "Expected main/master guard reason for '$main_deny_cmd', got: $main_reason" >&2
      return 1
    fi
  done

  # 2. File checkouts, feature switch, override semantics, and pushd+popd variants -> bare git push exercises is_protected_branch
  local allow_cmd
  for allow_cmd in \
    "git switch -c feat/ok && git push" \
    "git checkout main && git checkout feat/x && git push" \
    "git checkout --detach main && git push" \
    "git switch -d main && git push" \
    "git checkout main README.md && git push" \
    "git checkout -- README.md && git push" \
    "git checkout HEAD -- README.md && git push" \
    "git -C ../other-repo checkout feat/safe && git -C ../other-repo push" \
    "pushd ../other-repo && popd && git push" \
    "pushd ../other-repo && pushd && git push" \
    "pushd ../other-repo && pushd - && git push" \
    "pushd -n ../other-repo && git push" \
    "popd && git push" \
    "pushd ../nonexistent-dir; git push" \
    "( pushd ../other-repo ) && git push"
  do
    out=$(jq -nc --arg ws "$repo" --arg cmd "$allow_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "File checkout / feature branch / popd must be allowed: $allow_cmd"
  done

  # 3. Override semantics starting directly on main (other_repo starts on main) -> bare git push exercises is_protected_branch
  local main_allow_cmd
  for main_allow_cmd in \
    "git switch -c feat/ok && git push" \
    "git checkout -B feat/ok2 && git push"
  do
    out=$(jq -nc --arg ws "$other_repo" --arg cmd "$main_allow_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Switching off main to feature branch must override main in virtual_branches: $main_allow_cmd"
  done
}

run_tests "$@"
