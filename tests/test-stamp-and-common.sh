#!/usr/bin/env bash
# Alps CC Harness - Shared Hook Library (common.sh) & Stamp Gate CLI Tests
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

COMMON_SH="$REPO_ROOT/scripts/hooks/common.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

test_branch_slug_slashes_and_detached_head() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable: $COMMON_SH" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)

  # Unborn main branch still resolves symbolic branch name and slug
  assert_eq "main" "$(harness_branch_name "$repo")" "Unborn repo on main should return main"
  assert_eq "main" "$(harness_branch_slug "$repo")" "Unborn repo on main should have slug main"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  git -C "$repo" checkout -b "feature/auth/jwt-refresh" --quiet
  assert_eq "feature/auth/jwt-refresh" "$(harness_branch_name "$repo")" "Nested slash branch name"
  assert_eq "feature-auth-jwt-refresh" "$(harness_branch_slug "$repo")" "Nested slash branch slug"

  git -C "$repo" checkout -b "feat/v1.2_user--scope" --quiet
  assert_eq "feat-v1-2-user-scope" "$(harness_branch_slug "$repo")" "Non-alphanumeric chars collapse to single hyphen"

  git -C "$repo" checkout --detach --quiet
  local expected_short_sha
  expected_short_sha=$(git -C "$repo" rev-parse --short=7 HEAD)
  assert_eq "HEAD" "$(harness_branch_name "$repo")" "Detached HEAD should return HEAD"
  assert_eq "detached-$expected_short_sha" "$(harness_branch_slug "$repo")" "Detached slug must be detached-<7char>"
  if [[ ! "$(harness_branch_slug "$repo")" =~ ^detached-[0-9a-f]{7}$ ]]; then
    echo "Detached slug did not match ^detached-[0-9a-f]{7}$: $(harness_branch_slug "$repo")" >&2
    return 1
  fi
}

test_code_tree_sha_ignores_walkthrough_and_parking_lot_but_changes_on_src_and_lessons() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)

  # Unborn repo returns UNBORN and verify-pr-stamps fails
  assert_eq "UNBORN" "$(harness_code_tree_sha "$repo")" "Unborn repo must return UNBORN"
  assert_eq "UNBORN" "$("$STAMP_GATE" tree-sha --workspace "$repo")" "tree-sha CLI on unborn repo must return UNBORN"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must fail on UNBORN repo" >&2
    return 1
  fi

  # Edge case: repo containing ONLY docs/parking-lot.md must not fail under pipefail
  mkdir -p "$repo/docs"
  echo "# Parking Lot" > "$repo/docs/parking-lot.md"
  git -C "$repo" add docs/parking-lot.md
  git -C "$repo" commit -m "docs: initial parking lot" --quiet
  local empty_filtered_sha
  empty_filtered_sha=$("$STAMP_GATE" tree-sha --workspace "$repo")
  if [[ ! "$empty_filtered_sha" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Expected valid 40-char SHA when only parking-lot exists, got: $empty_filtered_sha" >&2
    return 1
  fi

  # Commit src/app.ts -> tree-sha changes
  mkdir -p "$repo/src"
  echo "export const x = 1;" > "$repo/src/app.ts"
  git -C "$repo" add src/app.ts
  git -C "$repo" commit -m "feat: add app" --quiet
  local sha_initial
  sha_initial=$("$STAMP_GATE" tree-sha --workspace "$repo")
  if [ "$sha_initial" = "$empty_filtered_sha" ]; then
    echo "tree-sha should change after adding src/app.ts" >&2
    return 1
  fi

  # Stamp pr-review PASS
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --plan "docs/plans/plan.md" --allow-file "src/app.ts" --workspace "$repo"
  stamp_mutation_pass "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # Commit walkthrough -> tree-sha stays identical and verify-pr-stamps stays valid
  mkdir -p "$repo/docs/walkthroughs"
  echo "# Walkthrough" > "$repo/docs/walkthroughs/2026-11-12-demo.md"
  git -C "$repo" add docs/walkthroughs/2026-11-12-demo.md
  git -C "$repo" commit -m "docs: add walkthrough" --quiet
  assert_eq "$sha_initial" "$("$STAMP_GATE" tree-sha --workspace "$repo")" "Walkthrough commit must not alter tree-sha"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # Update parking-lot -> tree-sha stays identical and verify-pr-stamps stays valid
  echo "- Deferred item" >> "$repo/docs/parking-lot.md"
  git -C "$repo" add docs/parking-lot.md
  git -C "$repo" commit -m "docs: update parking lot" --quiet
  assert_eq "$sha_initial" "$("$STAMP_GATE" tree-sha --workspace "$repo")" "parking-lot.md commit must not alter tree-sha"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # Modify src/app.ts -> tree-sha changes and verify-pr-stamps fails
  echo "export const x = 2;" > "$repo/src/app.ts"
  git -C "$repo" add src/app.ts
  git -C "$repo" commit -m "feat: update app" --quiet
  local sha_after_src
  sha_after_src=$("$STAMP_GATE" tree-sha --workspace "$repo")
  if [ "$sha_after_src" = "$sha_initial" ]; then
    echo "src/app.ts change must alter tree-sha" >&2
    return 1
  fi
  local err_out
  if err_out=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must fail when src/app.ts changed after stamps" >&2
    return 1
  fi
  assert_contains "$err_out" "codeTreeSha" "Failure stderr should mention stale codeTreeSha"

  # Re-stamp, then modify docs/canon/lessons.md -> tree-sha changes and verify-pr-stamps fails
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --workspace "$repo"
  stamp_mutation_pass "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  mkdir -p "$repo/docs/canon"
  echo "## Lesson 1" > "$repo/docs/canon/lessons.md"
  git -C "$repo" add docs/canon/lessons.md
  git -C "$repo" commit -m "docs(canon): add lesson" --quiet
  local sha_after_lessons
  sha_after_lessons=$("$STAMP_GATE" tree-sha --workspace "$repo")
  if [ "$sha_after_lessons" = "$sha_after_src" ]; then
    echo "docs/canon/lessons.md change must alter tree-sha" >&2
    return 1
  fi
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must fail when docs/canon/lessons.md changed after stamps" >&2
    return 1
  fi
}

test_security_stamp_rejects_pass_when_important_nonzero() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)
  echo "a" > "$repo/a.txt"
  git -C "$repo" add a.txt
  git -C "$repo" commit -m "init" --quiet

  local state_dir
  state_dir=$(harness_state_dir "$repo")

  # Rejects PASS when important > 0
  local err_msg
  if err_msg=$("$STAMP_GATE" security --verdict PASS --critical 0 --important 1 --workspace "$repo" 2>&1); then
    echo "security PASS with important=1 must fail" >&2
    return 1
  fi
  [ -n "$err_msg" ] || { echo "Expected error message on stderr" >&2; return 1; }
  if [ -f "$state_dir/security-pass.json" ]; then
    echo "security-pass.json must not be created when PASS is rejected" >&2
    return 1
  fi

  # Rejects PASS when critical > 0
  if "$STAMP_GATE" security --verdict PASS --critical 2 --important 0 --workspace "$repo" >/dev/null 2>&1; then
    echo "security PASS with critical=2 must fail" >&2
    return 1
  fi

  # Allows FAIL with non-zero counts and stores numeric counts
  "$STAMP_GATE" security --verdict FAIL --critical 1 --important 3 --workspace "$repo"
  assert_json_field "$state_dir/security-pass.json" ".verdict" "FAIL"
  assert_json_field "$state_dir/security-pass.json" ".criticalCount" "1"
  assert_json_field "$state_dir/security-pass.json" ".importantCount" "3"
  jq -e '(.criticalCount | type == "number") and (.importantCount | type == "number")' "$state_dir/security-pass.json" >/dev/null
}

test_dispatch_tier_mapping() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)
  local state_dir
  state_dir=$(harness_state_dir "$repo")

  "$STAMP_GATE" dispatch --role "Log Finder" --type "research" --tier "trivial_lookup" --workspace "$repo"
  "$STAMP_GATE" dispatch --role "Unit Implementer" --type "self" --tier "bounded_execution" --workspace "$repo"
  "$STAMP_GATE" dispatch --role "Auth Integrator" --type "self" --tier "multi_module_integration" --workspace "$repo"
  "$STAMP_GATE" dispatch --role "Security Auditor" --type "research" --tier "critical_architecture_or_audit" --workspace "$repo"

  local dispatch_file="$state_dir/subagent-dispatch.json"
  [ -f "$dispatch_file" ] || { echo "subagent-dispatch.json not created" >&2; return 1; }

  jq -e '
    .entries["Log Finder"].model == "flash_lite" and
    .entries["Log Finder"].effortProfile == "LOW" and
    .entries["Log Finder"].typeName == "research" and
    .entries["Log Finder"].tier == "trivial_lookup" and
    .entries["Log Finder"].consumed == false and

    .entries["Unit Implementer"].model == "flash" and
    .entries["Unit Implementer"].effortProfile == "MEDIUM" and
    .entries["Unit Implementer"].consumed == false and

    .entries["Auth Integrator"].model == "inherit" and
    .entries["Auth Integrator"].effortProfile == "HIGH" and
    .entries["Auth Integrator"].consumed == false and

    .entries["Security Auditor"].model == "pro" and
    .entries["Security Auditor"].effortProfile == "MAX" and
    .entries["Security Auditor"].consumed == false
  ' "$dispatch_file" >/dev/null

  # Leading-hyphen conversationId passes safely through to python argparse
  "$STAMP_GATE" dispatch --role "Dash Conv" --type "self" --tier "bounded_execution" --conversation-id "-conv-dash" --workspace "$repo"
  assert_json_field "$dispatch_file" '.entries["Dash Conv"].conversationId' "-conv-dash" "Leading-hyphen conversationId must be preserved"

  # Invalid tier must fail
  if "$STAMP_GATE" dispatch --role "Bad" --type "self" --tier "unknown_tier" --workspace "$repo" >/dev/null 2>&1; then
    echo "dispatch with invalid tier must fail" >&2
    return 1
  fi
}

test_gemini4_and_orchestrator_parent_model_classification_and_selector() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  assert_eq "unset" "$(harness_classify_parent_model "")" "Empty modelName -> unset"
  assert_eq "carbon" "$(harness_classify_parent_model "gemini-4-carbon-high")" "Carbon slug -> carbon"
  assert_eq "carbon" "$(harness_classify_parent_model "Gemini 4 Carbon (Medium)")" "Carbon display -> carbon"
  assert_eq "orchestrator" "$(harness_classify_parent_model "gemini-pro-orchestrator")" "Orchestrator slug -> orchestrator"
  assert_eq "orchestrator" "$(harness_classify_parent_model "Orchestrator")" "Orchestrator display -> orchestrator"
  assert_eq "orchestrator" "$(harness_classify_parent_model "auto")" "auto -> orchestrator"
  assert_eq "orchestrator_neon" "$(harness_classify_parent_model "gemini-pro-orchestrator-neon")" "Orchestrator Neon slug -> orchestrator_neon"
  assert_eq "orchestrator_neon" "$(harness_classify_parent_model "Orchestrator (Neon)")" "Orchestrator Neon display -> orchestrator_neon"
  assert_eq "orchestrator_carbon" "$(harness_classify_parent_model "Orchestrator (Carbon)")" "Orchestrator Carbon display -> orchestrator_carbon"
  assert_eq "orchestrator_argon" "$(harness_classify_parent_model "Orchestrator (Argon)")" "Orchestrator Argon display -> orchestrator_argon"
  assert_eq "argon" "$(harness_classify_parent_model "gemini-4-argon-high")" "Argon High -> argon"
  assert_eq "argon" "$(harness_classify_parent_model "Gemini 4 Argon (Medium)")" "Argon Medium -> argon"
  assert_eq "frontier_low" "$(harness_classify_parent_model "gemini-4-argon-low")" "Argon Low slug -> frontier_low"
  assert_eq "frontier_low" "$(harness_classify_parent_model "Gemini 4 Argon (Low)")" "Argon Low display -> frontier_low"
  assert_eq "hydrogen" "$(harness_classify_parent_model "gemini-4-hydrogen-xhigh")" "Hydrogen XHigh -> hydrogen"
  assert_eq "claude_opus" "$(harness_classify_parent_model "claude-opus-5-5-high")" "Claude Opus -> claude_opus"
  assert_eq "claude_sonnet" "$(harness_classify_parent_model "Claude Sonnet 5.5")" "Claude Sonnet -> claude_sonnet"
  assert_eq "flash" "$(harness_classify_parent_model "gemini-3.8-flash-low")" "Gemini 3.8 Flash -> flash"
  assert_eq "flash" "$(harness_classify_parent_model "gpt-oss-120b-medium")" "GPT-OSS -> flash"
  assert_eq "custom" "$(harness_classify_parent_model "enterprise-tuned-v1")" "Unknown non-empty -> custom"

  assert_eq "XHIGH" "$(harness_detect_parent_effort_hint "Gemini 4 Neon (Extra)")" "Extra effort label -> XHIGH"
  assert_eq "XHIGH" "$(harness_detect_parent_effort_hint "gemini-4-hydrogen-xhigh")" "xhigh effort slug -> XHIGH"
  assert_eq "LOW" "$(harness_detect_parent_effort_hint "Gemini 4 Carbon (Low)")" "Low effort label -> LOW"
  assert_eq "HIGH" "$(harness_detect_parent_effort_hint "gemini-4-neon-high")" "High effort label -> HIGH"
  assert_eq "" "$(harness_detect_parent_effort_hint "gemini-4-pro")" "Unmarked model -> empty effort hint"

  harness_is_deprecated_model "gemini-4-argon-high" || { echo "Argon should be deprecated" >&2; return 1; }
  harness_is_deprecated_model "Orchestrator (Argon)" || { echo "Orchestrator (Argon) should be deprecated" >&2; return 1; }
  harness_is_deprecated_model "Claude Sonnet 4.6" || { echo "Claude 4.6 should be deprecated" >&2; return 1; }
  if harness_is_deprecated_model "Gemini 4 Neon (High)"; then echo "Neon should not be deprecated" >&2; return 1; fi
  if harness_is_deprecated_model "Orchestrator (Neon)"; then echo "Orchestrator (Neon) should not be deprecated" >&2; return 1; fi

  local repo state_dir
  repo=$(make_temp_repo)
  state_dir=$(harness_state_dir "$repo")

  # Verify select-model CLI subcommand across Carbon, Orchestrator, Hydrogen, Argon, Neon Extra, Claude, and Flash
  local sel_carbon_bounded sel_carbon_crit sel_carbon_multi_default sel_carbon_multi_inherit sel_orch_bounded sel_orch_crit sel_hyd_bounded sel_hyd_crit sel_flash_multi sel_neon_extra
  sel_carbon_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "gemini-4-carbon-high" --workspace "$repo")
  assert_json_field "$sel_carbon_bounded" ".model" "pro" "Carbon bounded_execution steps down to pro"
  assert_json_field "$sel_carbon_bounded" ".parentFamily" "carbon" "Carbon family reported"
  assert_json_field "$sel_carbon_bounded" ".deprecated" "false" "Carbon is not deprecated"

  sel_carbon_crit=$("$STAMP_GATE" select-model --tier "critical_architecture_or_audit" --parent-model "gemini-4-carbon-high" --workspace "$repo")
  assert_json_field "$sel_carbon_crit" ".model" "inherit" "Carbon critical audit stays on inherit (Carbon)"

  sel_carbon_multi_default=$("$STAMP_GATE" select-model --tier "multi_module_integration" --parent-model "gemini-4-carbon-medium" --workspace "$repo")
  assert_json_field "$sel_carbon_multi_default" ".model" "pro" "Carbon multi_module defaults to pro"

  sel_carbon_multi_inherit=$("$STAMP_GATE" select-model --tier "multi_module_integration" --parent-model "gemini-4-carbon-medium" --caller-model "inherit" --workspace "$repo")
  assert_json_field "$sel_carbon_multi_inherit" ".model" "inherit" "Carbon multi_module preserves explicit inherit"

  sel_orch_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "gemini-pro-orchestrator-neon" --workspace "$repo")
  assert_json_field "$sel_orch_bounded" ".parentFamily" "orchestrator_neon" "Orchestrator Neon family reported"
  assert_json_field "$sel_orch_bounded" ".model" "inherit" "Orchestrator bounded_execution uses inherit (-> Hydrogen)"

  sel_orch_crit=$("$STAMP_GATE" select-model --tier "critical_architecture_or_audit" --parent-model "Orchestrator (Neon)" --workspace "$repo")
  assert_json_field "$sel_orch_crit" ".model" "pro" "Orchestrator critical audit escalates to pro"

  sel_neon_extra=$("$STAMP_GATE" select-model --tier "critical_architecture_or_audit" --parent-model "Gemini 4 Neon (Extra)" --workspace "$repo")
  assert_json_field "$sel_neon_extra" ".parentEffortHint" "XHIGH" "Extra effort label emits XHIGH parentEffortHint"

  sel_hyd_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "gemini-4-hydrogen-xhigh" --effort "XHIGH" --workspace "$repo")
  assert_json_field "$sel_hyd_bounded" ".model" "inherit" "Hydrogen bounded_execution keeps inherit (Hydrogen)"
  assert_json_field "$sel_hyd_bounded" ".effortProfile" "XHIGH" "select-model supports explicit XHIGH effort"

  sel_hyd_crit=$("$STAMP_GATE" select-model --tier "critical_architecture_or_audit" --parent-model "gemini-4-hydrogen-xhigh" --workspace "$repo")
  assert_json_field "$sel_hyd_crit" ".model" "pro" "Hydrogen critical audit escalates to pro"

  sel_flash_multi=$("$STAMP_GATE" select-model --tier "multi_module_integration" --parent-model "gemini-3.8-flash-low" --workspace "$repo")
  assert_json_field "$sel_flash_multi" ".model" "pro" "Flash multi_module escalates to pro"
  assert_json_field "$sel_flash_multi" ".deprecated" "true" "Gemini 3.8 Flash reports deprecated: true"

  # Verify dispatch with --parent-model and --effort XHIGH
  "$STAMP_GATE" dispatch --role "Hydrogen Worker" --type "self" --tier "bounded_execution" --parent-model "gemini-4-hydrogen-xhigh" --effort "XHIGH" --workspace "$repo"
  assert_json_field "$state_dir/subagent-dispatch.json" '.entries["Hydrogen Worker"].model' "inherit" "Dispatch with Hydrogen parent stores inherit"
  assert_json_field "$state_dir/subagent-dispatch.json" '.entries["Hydrogen Worker"].effortProfile' "XHIGH" "Dispatch stores XHIGH effortProfile"
}

test_harness_ignore_detection() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)

  if harness_is_ignored "$repo"; then
    echo "Repo enabling the plugin in .claude/settings.json should not be ignored" >&2
    return 1
  fi

  rm -rf "$repo/.claude"
  if ! harness_is_ignored "$repo"; then
    echo "Repo without project-scope enablement must return 0 from harness_is_ignored" >&2
    return 1
  fi
}

test_harness_read_stdin_and_workspace_resolution() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  local out
  out=$(printf '{"cwd":"%s","tool_name":"Write"}' "$repo" | bash -c '
    source "'"$COMMON_SH"'"
    harness_read_stdin
    printf "WS=%s\nTOOL=%s\n" "$WORKSPACE_ROOT" "$(printf "%s" "$HOOK_INPUT" | jq -r .tool_name)"
  ')
  assert_contains "$out" "WS=$repo" "WORKSPACE_ROOT must resolve from .cwd"
  assert_contains "$out" "TOOL=Write" "HOOK_INPUT must preserve stdin JSON"

  local project_out
  project_out=$(printf '{"cwd":"/other"}' | CLAUDE_PROJECT_DIR="$repo" bash -c '
    source "'"$COMMON_SH"'"
    harness_read_stdin
    printf "WS=%s\n" "$WORKSPACE_ROOT"
  ')
  assert_contains "$project_out" "WS=$repo" "WORKSPACE_ROOT must prefer CLAUDE_PROJECT_DIR over .cwd"

  local fallback_out expected_pwd
  expected_pwd=$(cd "$repo" && pwd)
  fallback_out=$(cd "$repo" && bash -c '
    source "'"$COMMON_SH"'"
    harness_read_stdin < /dev/null
    printf "WS=%s\nJSON=%s\n" "$WORKSPACE_ROOT" "$HOOK_INPUT"
  ')
  assert_contains "$fallback_out" "WS=$expected_pwd" "Empty stdin must fall back WORKSPACE_ROOT to PWD"
  assert_contains "$fallback_out" "JSON={}" "Empty stdin must default HOOK_INPUT to {}"
}

test_harness_state_dir_and_worktree_exclude() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)
  echo "hello" > "$repo/file.txt"
  git -C "$repo" add file.txt
  git -C "$repo" commit -m "init" --quiet

  # Call from outside $repo to verify relative --git-path resolution works
  local sdir1 sdir2
  sdir1=$(cd /tmp && harness_state_dir "$repo")
  sdir2=$(cd /tmp && harness_state_dir "$repo")
  assert_eq "$repo/.harness/state/main" "$sdir1" "State dir path for main"
  assert_eq "$sdir1" "$sdir2" "Idempotent state dir path"
  [ -d "$sdir1" ] || { echo "State dir must exist" >&2; return 1; }

  local exclude_count
  exclude_count=$(grep -Fxc ".harness/" "$repo/.git/info/exclude")
  assert_eq "1" "$exclude_count" ".harness/ must be added idempotently once to info/exclude"

  # Linked git worktree test (where .git is a file, not a directory)
  local wt_dir="${repo}-wt"
  echo "$wt_dir" >> "$_HARNESS_TEMP_TRACKER"
  git -C "$repo" worktree add -b "feat/wt-test" "$wt_dir" --quiet
  [ -f "$wt_dir/.git" ] || { echo "Expected linked worktree .git to be a file" >&2; return 1; }

  local wt_sdir
  wt_sdir=$(cd /tmp && harness_state_dir "$wt_dir")
  assert_eq "$wt_dir/.harness/state/feat-wt-test" "$wt_sdir" "Linked worktree state dir"
  [ -d "$wt_sdir" ] || { echo "Linked worktree state dir must be created" >&2; return 1; }
}

test_glossary_section_validation() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  # Valid Turkish numbered bullet glossary
  local valid_tr
  valid_tr="$(cat <<'EOF'
# Mimari Belge

## 1. Özet
Detaylar burada.

```markdown
## Sahte Başlık Kod Bloğu İçinde
```

## 2. Teknik Terimler Sözlüğü
- **Damga Kapısı**: Deterministik durum doğrulayıcısı.
EOF
)"
  harness_has_glossary_section "$valid_tr"

  # Valid English table glossary
  local valid_en_table
  valid_en_table="$(cat <<'EOF'
# Plan

## Overview
Text.

## Technical Glossary
| Term | Definition |
| :--- | :--- |
| **Tree SHA** | Filtered git tree hash |
EOF
)"
  harness_has_glossary_section "$valid_en_table"

  # Invalid: Glossary is NOT the last ## heading
  local not_last
  not_last="$(cat <<'EOF'
## Teknik Terimler Sözlüğü
- **Terim**: Açıklama

## Ek Notlar
Burada başka bir bölüm var.
EOF
)"
  if harness_has_glossary_section "$not_last"; then
    echo "Glossary must be rejected when followed by another ## heading" >&2
    return 1
  fi

  # Invalid: Empty table (header + separator only, no data rows)
  local empty_table
  empty_table="$(cat <<'EOF'
## Teknik Terimler Sözlüğü
| Terim | Açıklama |
| --- | --- |
EOF
)"
  if harness_has_glossary_section "$empty_table"; then
    echo "Header+separator-only empty table must be rejected" >&2
    return 1
  fi

  # Invalid: Empty heading or fake bullet only inside fenced code block
  local fenced_fake
  fenced_fake="$(cat <<'EOF'
## Teknik Terimler Sözlüğü
```markdown
- **Sahte**: Kod bloğu içinde madde
```
EOF
)"
  if harness_has_glossary_section "$fenced_fake"; then
    echo "Bullets inside fenced code blocks must not satisfy glossary check" >&2
    return 1
  fi
}

test_pre_tool_use_json_emitters() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  assert_eq "{}" "$(emit_allow)" "emit_allow must print {}"

  local deny_json
  deny_json=$(emit_deny 'Line 1 "quoted"'$'\n''Line 2')
  assert_eq "deny" "$(hook_decision "$deny_json")"
  assert_json_field "$deny_json" ".hookSpecificOutput.hookEventName" "PreToolUse"
  assert_contains "$(printf '%s' "$deny_json" | jq -r '.hookSpecificOutput.permissionDecisionReason')" 'Line 1 "quoted"'

  local ask_json
  ask_json=$(emit_ask "Confirm push")
  assert_eq "ask" "$(hook_decision "$ask_json")"
  assert_json_field "$ask_json" ".hookSpecificOutput.permissionDecisionReason" "Confirm push"

  local ui_no_reason ui_with_reason
  ui_no_reason=$(emit_updated_input '{"model":"sonnet"}')
  assert_eq "allow" "$(hook_decision "$ui_no_reason")"
  assert_json_field "$ui_no_reason" ".hookSpecificOutput.updatedInput.model" "sonnet"
  jq -e '.hookSpecificOutput | has("permissionDecisionReason") | not' <<<"$ui_no_reason" >/dev/null

  ui_with_reason=$(emit_updated_input '{"model":"opus"}' "Escalated tier")
  assert_eq "allow" "$(hook_decision "$ui_with_reason")"
  assert_json_field "$ui_with_reason" ".hookSpecificOutput.updatedInput.model" "opus"
  assert_json_field "$ui_with_reason" ".hookSpecificOutput.permissionDecisionReason" "Escalated tier"
}

test_context7_merge_and_workspace_flag_positions_and_clear_pr_audit() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)
  echo "v1" > "$repo/index.ts"
  git -C "$repo" add index.ts
  git -C "$repo" commit -m "init" --quiet

  local state_dir
  state_dir=$(harness_state_dir "$repo")

  # --workspace before subcommand, in middle of flags, and at end
  "$STAMP_GATE" --workspace "$repo" context7 --package "zod" --version "3.23.8" --source "locked"
  "$STAMP_GATE" context7 --package "hono" --workspace "$repo" --version "4.6.0" --source "greenfield-latest"

  jq -e '
    .packages["zod"].version == "3.23.8" and
    .packages["zod"].source == "locked" and
    .packages["hono"].version == "4.6.0" and
    .packages["hono"].source == "greenfield-latest"
  ' "$state_dir/context7-verified.json" >/dev/null

  # Invalid context7 source fails
  if "$STAMP_GATE" context7 --package "x" --version "1.0.0" --source "guessed" --workspace "$repo" >/dev/null 2>&1; then
    echo "context7 must reject invalid --source" >&2
    return 1
  fi

  # Canon multiple --allow-file values and leading ./ normalization
  "$STAMP_GATE" --workspace "$repo" canon --allow-file "src/a.ts" --verdict PASS --allow-file "src/b.ts" --allow-file "./src/foo.ts" --plan "docs/plans/p.md"
  jq -e '
    .verdict == "PASS" and
    .planPath == "docs/plans/p.md" and
    .allowedFiles == ["src/a.ts", "src/b.ts", "src/foo.ts"]
  ' "$state_dir/canon-pass.json" >/dev/null

  # clear-pr-audit removes pr-audit-pending.json
  echo '{"pending":true}' > "$state_dir/pr-audit-pending.json"
  [ -f "$state_dir/pr-audit-pending.json" ]
  "$STAMP_GATE" --workspace "$repo" clear-pr-audit
  if [ -f "$state_dir/pr-audit-pending.json" ]; then
    echo "clear-pr-audit must remove pr-audit-pending.json" >&2
    return 1
  fi
  # Idempotent when file does not exist
  "$STAMP_GATE" clear-pr-audit --workspace "$repo"

  # Ensure no leftover atomic temp files remain in state_dir
  local leftover_tmps
  leftover_tmps=$(find "$state_dir" -name '.*.tmp.*' | wc -l | tr -d ' ')
  assert_eq "0" "$leftover_tmps" "Atomic JSON writes must leave zero temp files"
}

test_verify_pr_stamps_missing_and_fail_verdicts() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)
  echo "code" > "$repo/main.ts"
  git -C "$repo" add main.ts
  git -C "$repo" commit -m "init" --quiet

  # Missing pr-review-pass.json -> fail
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must fail when pr-review-pass.json is missing" >&2
    return 1
  fi

  # Legacy canon/security/tdd stamps alone must NOT satisfy verify-pr-stamps
  "$STAMP_GATE" canon --verdict PASS --workspace "$repo"
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  "$STAMP_GATE" tdd --verdict PASS --critical-gaps 0 --important-gaps 0 --provider agy-cli --model sonnet --workspace "$repo"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must fail when pr-review-pass.json is missing even if legacy stamps exist" >&2
    return 1
  fi

  # pr-review FAIL -> fail
  "$STAMP_GATE" pr-review --verdict FAIL --critical 0 --important 1 --provider agy-cli --model opus --workspace "$repo"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must fail when pr-review-pass.json verdict is FAIL" >&2
    return 1
  fi

  # Remove legacy stamps and stamp pr-review PASS -> pass
  local state_dir forged_err
  state_dir=$(harness_state_dir "$repo")
  rm -f "$state_dir/canon-pass.json" "$state_dir/security-pass.json" "$state_dir/tdd-pass.json"
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$repo"
  stamp_mutation_pass "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # Forged pr-review-pass.json variations MUST all be rejected by verify-pr-stamps
  local valid_pr
  valid_pr=$(cat "$state_dir/pr-review-pass.json")

  # (a) FAIL with 0/0 counts
  jq -c '.verdict = "FAIL" | .criticalCount = 0 | .importantCount = 0' <<<"$valid_pr" > "$state_dir/pr-review-pass.json"
  if forged_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject FAIL 0/0 pr-review-pass.json" >&2; return 1
  fi
  assert_contains "$forged_err" "pr-review-pass.json verdict"

  # (b) PASS with criticalCount: 1
  jq -c '.criticalCount = 1' <<<"$valid_pr" > "$state_dir/pr-review-pass.json"
  if forged_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject forged PASS with criticalCount=1" >&2; return 1
  fi
  assert_contains "$forged_err" "non-zero criticalCount or importantCount" "Expected count error for forged criticalCount=1"

  # (c) PASS with boolean importantCount: true
  jq -c '.importantCount = true' <<<"$valid_pr" > "$state_dir/pr-review-pass.json"
  if forged_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject forged PASS with boolean importantCount" >&2; return 1
  fi
  assert_contains "$forged_err" "non-zero criticalCount or importantCount" "Expected count error for boolean importantCount"

  # (d) PASS with string criticalCount: "0"
  jq -c '.criticalCount = "0"' <<<"$valid_pr" > "$state_dir/pr-review-pass.json"
  if forged_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject forged PASS with string criticalCount" >&2; return 1
  fi
  assert_contains "$forged_err" "non-zero criticalCount or importantCount" "Expected count error for string criticalCount"

  # (e) Missing codeTreeSha
  jq -c 'del(.codeTreeSha)' <<<"$valid_pr" > "$state_dir/pr-review-pass.json"
  if forged_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject pr-review-pass.json lacking codeTreeSha" >&2; return 1
  fi
  assert_contains "$forged_err" "pr-review-pass.json codeTreeSha"

  # (f) Wrong codeTreeSha
  jq -c '.codeTreeSha = "0000000000000000000000000000000000000000"' <<<"$valid_pr" > "$state_dir/pr-review-pass.json"
  if forged_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject mismatched codeTreeSha" >&2; return 1
  fi
  assert_contains "$forged_err" "pr-review-pass.json codeTreeSha"

  # (g) quick_fix track exempts missing/stale pr-review-pass.json in verify-pr-stamps, whereas small_change does not
  "$STAMP_GATE" track --class small_change --workspace "$repo"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "small_change track must still reject stale pr-review-pass.json" >&2; return 1
  fi
  "$STAMP_GATE" quick-fix --workspace "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # Restore valid stamp on non-quick_fix track -> verify passes again
  "$STAMP_GATE" track --class small_change --workspace "$repo"
  printf '%s\n' "$valid_pr" > "$state_dir/pr-review-pass.json"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"
}

test_harness_read_stdin_whitespace_and_large_utf8_on_bin_bash() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  python3 -B - "$COMMON_SH" "$repo" <<'PY'
import json
import os
import subprocess
import sys
import time

common_sh, repo = sys.argv[1], sys.argv[2]

# 1. >= 120 KB whitespace-only payload on /bin/bash -> HOOK_INPUT == "{}" in < 2s
ws_only = ("   \t \n\r  " * 16000)
assert len(ws_only.encode("utf-8")) >= 120 * 1024
t0 = time.monotonic()
p1 = subprocess.run(
    ["/bin/bash", "-c", 'source "$1"; harness_read_stdin; printf "%s" "$HOOK_INPUT"', "_", common_sh],
    input=ws_only,
    text=True,
    capture_output=True,
    timeout=5,
)
dt1 = time.monotonic() - t0
assert p1.returncode == 0, p1.stderr
assert dt1 < 2.0, f"whitespace harness_read_stdin too slow: {dt1:.3f}s"
assert p1.stdout == "{}", f"Expected '{{}}', got {p1.stdout!r}"

# 2. >= 120 KB UTF-8 + multiline JSON payload on /bin/bash -> < 2s
big_utf8 = ("Türkçe ğüşıöçĞÜŞİÖÇ 🚀 çok satırlı JSON   \n\t " * 2400)
payload = json.dumps({"cwd": repo, "tool_input": {"content": big_utf8}}, ensure_ascii=False)
assert len(payload.encode("utf-8")) >= 120 * 1024
t1 = time.monotonic()
p2 = subprocess.run(
    ["/bin/bash", "-c", 'source "$1"; harness_read_stdin; printf "%s\\n%s" "$WORKSPACE_ROOT" "${#HOOK_INPUT}"', "_", common_sh],
    input=payload,
    text=True,
    capture_output=True,
    timeout=5,
)
dt2 = time.monotonic() - t1
assert p2.returncode == 0, p2.stderr
assert dt2 < 2.0, f"UTF-8 harness_read_stdin too slow: {dt2:.3f}s"
lines = p2.stdout.splitlines()
assert lines[0] == repo, lines
assert int(lines[1]) == len(payload), (lines[1], len(payload))

# 3. HOOK_INPUT must NOT be exported to child env (prevents Linux E2BIG on >= 128 KiB payloads),
#    while WORKSPACE_ROOT IS exported and HOOK_INPUT remains set in the current shell.
clean_env = {k: v for k, v in os.environ.items() if k != "HOOK_INPUT"}
p3 = subprocess.run(
    [
        "/bin/bash",
        "-c",
        'set -euo pipefail; source "$1"; harness_read_stdin; '
        'python3 -c "import os, sys\n'
        'if \'HOOK_INPUT\' in os.environ:\n'
        '    raise AssertionError(\'HOOK_INPUT must not be exported\')\n'
        'if os.environ.get(\'WORKSPACE_ROOT\') != sys.argv[1]:\n'
        '    raise AssertionError(\'WORKSPACE_ROOT must be exported\')" "$WORKSPACE_ROOT"; '
        'printf "%s" "${#HOOK_INPUT}"',
        "_",
        common_sh,
    ],
    input=payload,
    text=True,
    capture_output=True,
    env=clean_env,
    timeout=5,
)
if p3.returncode != 0:
    raise AssertionError(p3.stderr)
if int(p3.stdout) != len(payload):
    raise AssertionError((p3.stdout, len(payload)))
PY
}

test_detached_head_linked_worktree_stable_slug_across_commits() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local py_slug_cmd='import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.get_branch_slug(Path(sys.argv[2])))'

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # 1. Main repo detached HEAD must preserve detached-<7sha> (including via /tmp symlink)
  git -C "$repo" checkout --detach --quiet
  local main_sha main_slug_sh main_slug_py
  main_sha=$(git -C "$repo" rev-parse --short=7 HEAD)
  main_slug_sh=$(harness_branch_slug "$repo")
  main_slug_py=$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "detached-$main_sha" "$main_slug_sh" "Main repo detached HEAD must stay detached-<7sha> in common.sh"
  assert_eq "$main_slug_sh" "$main_slug_py" "Main repo detached HEAD parity between common.sh and harness_core.py"

  local sym_root
  sym_root=$(mktemp -d "/tmp/harness-wt-sym.XXXXXX")
  echo "$sym_root" >> "$_HARNESS_TEMP_TRACKER"
  ln -s "$repo" "$sym_root/main-link"
  assert_eq "detached-$main_sha" "$(harness_branch_slug "$sym_root/main-link")" "Symlinked main repo detached HEAD must not false-match worktree"
  assert_eq "detached-$main_sha" "$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$sym_root/main-link")" "Python symlinked main repo detached HEAD must stay detached-<7sha>"

  # 2. Linked detached worktree must produce stable detached-wt-<name> across common.sh and harness_core.py
  local wt_parent wt_alpha wt_dotted
  wt_parent=$(mktemp -d "/tmp/harness-wt-detached.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_alpha="$wt_parent/worker-alpha"
  wt_dotted="$wt_parent/worker.v1_2"
  git -C "$repo" worktree add --detach "$wt_alpha" --quiet
  git -C "$repo" worktree add --detach "$wt_dotted" --quiet

  assert_eq "HEAD" "$(harness_branch_name "$wt_alpha")" "Detached linked worktree branch name must remain HEAD"
  local wt_slug_sh wt_slug_py wt_dotted_sh wt_dotted_py
  wt_slug_sh=$(harness_branch_slug "$wt_alpha")
  wt_slug_py=$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$wt_alpha")
  assert_eq "detached-wt-worker-alpha" "$wt_slug_sh" "Detached linked worktree slug in common.sh"
  assert_eq "$wt_slug_sh" "$wt_slug_py" "Detached linked worktree slug parity between common.sh and harness_core.py"

  wt_dotted_sh=$(harness_branch_slug "$wt_dotted")
  wt_dotted_py=$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$wt_dotted")
  assert_eq "detached-wt-worker-v1-2" "$wt_dotted_sh" "Punctuated linked worktree name must slugify identically"
  assert_eq "$wt_dotted_sh" "$wt_dotted_py" "Punctuated linked worktree parity"

  # Symlink + subdirectory invocation inside detached linked worktree
  mkdir -p "$wt_alpha/src"
  ln -s "$wt_alpha" "$sym_root/wt-link"
  assert_eq "detached-wt-worker-alpha" "$(harness_branch_slug "$wt_alpha/src")" "Subdir in detached linked worktree (common.sh)"
  assert_eq "detached-wt-worker-alpha" "$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$wt_alpha/src")" "Subdir in detached linked worktree (python)"
  assert_eq "detached-wt-worker-alpha" "$(harness_branch_slug "$sym_root/wt-link")" "Symlink to detached linked worktree (common.sh)"
  assert_eq "detached-wt-worker-alpha" "$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$sym_root/wt-link")" "Symlink to detached linked worktree (python)"

  # 3. Stamp context7, make a new commit in detached worktree, verify slug and state survive
  "$STAMP_GATE" context7 --workspace "$wt_alpha" --package "zod" --version "3.24.0" --source "locked"
  local state_dir_before
  state_dir_before=$(harness_state_dir "$wt_alpha")
  assert_eq "$wt_alpha/.harness/state/detached-wt-worker-alpha" "$state_dir_before" "State dir must use detached-wt-<name>"
  [ -f "$state_dir_before/context7-verified.json" ] || { echo "context7-verified.json missing before commit" >&2; return 1; }

  echo "export const x = 1;" > "$wt_alpha/src/index.ts"
  git -C "$wt_alpha" add src/index.ts
  git -C "$wt_alpha" commit -m "feat: detached commit" --quiet

  assert_eq "detached-wt-worker-alpha" "$(harness_branch_slug "$wt_alpha")" "Slug must survive new commit in common.sh"
  assert_eq "detached-wt-worker-alpha" "$(python3 -B -c "$py_slug_cmd" "$REPO_ROOT/scripts/lib" "$wt_alpha")" "Slug must survive new commit in harness_core.py"
  assert_eq "$state_dir_before" "$(harness_state_dir "$wt_alpha")" "State dir path must stay identical after commit"
  assert_json_field "$state_dir_before/context7-verified.json" '.packages["zod"].version' "3.24.0" "context7-verified.json must remain valid after commit"
}

test_neon_gemini4_and_custom_model_classification_parity() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo
  repo=$(make_temp_repo)

  # 1. Bash vs Python classify_parent_model parity across new Gemini 4 families and existing ones
  local py_cls='import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.classify_parent_model(sys.argv[2]))'
  local model expected sh_cls py_cls_out
  local cases=(
    "gemini-4-neon-high|neon"
    "Gemini 4 Neon (Medium)|neon"
    "Gemini 4 Neon (Extra)|neon"
    "gemini-4-neon-low|frontier_low"
    "Gemini 4 Neon (Low)|frontier_low"
    "gemini-4-neon low|frontier_low"
    "Gemini 4 Carbon (Low)|frontier_low"
    "Orchestrator (Neon)|orchestrator_neon"
    "Orchestrator (Carbon)|orchestrator_carbon"
    "Orchestrator (Argon)|orchestrator_argon"
    "gemini-4-pro|neon"
    "Gemini 4 Ultra (High)|neon"
    "gemini-4-pro-low|frontier_low"
    "Gemini 4 (Low)|frontier_low"
    "Claude Opus 5.5 (Thinking)|claude_opus"
    "Claude Sonnet 5.5|claude_sonnet"
    "gemini-4-flash|flash"
    "gemini-4-flash-low|flash"
    "enterprise-tuned-v1|custom"
    "|unset"
  )
  local pair
  for pair in "${cases[@]}"; do
    model="${pair%%|*}"
    expected="${pair##*|}"
    sh_cls=$(harness_classify_parent_model "$model")
    py_cls_out=$(python3 -B -c "$py_cls" "$REPO_ROOT/scripts/lib" "$model")
    assert_eq "$expected" "$sh_cls" "common.sh classify('$model')"
    assert_eq "$expected" "$py_cls_out" "harness_core.py classify('$model')"
  done

  # 2. Bash vs Python resolve_subagent_model parity across all tiers, caller_model, and floor_upgraded
  local py_res='import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.resolve_subagent_model(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "true"))'
  local tier caller floor sh_res py_res_out
  local m_list=("gemini-4-neon-high" "gemini-4-neon-low" "Orchestrator (Neon)" "Orchestrator (Carbon)" "Claude Opus 5.5" "Claude Sonnet 5.5" "gemini-4-hydrogen-xhigh" "gemini-4-pro" "gemini-4-flash" "enterprise-tuned-v1" "")
  local t_list=("trivial_lookup" "bounded_execution" "multi_module_integration" "critical_architecture_or_audit")
  for model in "${m_list[@]}"; do
    for tier in "${t_list[@]}"; do
      for caller in "" "inherit"; do
        for floor in "false" "true"; do
          sh_res=$(harness_resolve_subagent_model "$model" "$tier" "$caller" "$floor")
          py_res_out=$(python3 -B -c "$py_res" "$REPO_ROOT/scripts/lib" "$model" "$tier" "$caller" "$floor")
          assert_eq "$py_res_out" "$sh_res" "Parity failed for model='$model' tier='$tier' caller='$caller' floor='$floor'"
        done
      done
    done
  done

  # 2b. Bash vs Python detect_parent_effort_hint & is_deprecated_parent_model parity
  local py_eff='import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.detect_parent_effort_hint(sys.argv[2]))'
  local py_dep='import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print("true" if harness_core.is_deprecated_parent_model(sys.argv[2]) else "false")'
  local meta_models=("Gemini 4 Neon (Extra)" "gemini-4-hydrogen-xhigh" "Gemini 4 Neon (Low)" "gemini-4-argon-high" "Orchestrator (Argon)" "gemini-3.8-flash-low" "gpt-oss-120b-medium" "Claude 4.6 Sonnet" "Orchestrator (Neon)" "Claude Opus 5.5" "")
  for model in "${meta_models[@]}"; do
    local sh_eff py_eff_out sh_dep py_dep_out
    sh_eff=$(harness_detect_parent_effort_hint "$model")
    py_eff_out=$(python3 -B -c "$py_eff" "$REPO_ROOT/scripts/lib" "$model")
    assert_eq "$py_eff_out" "$sh_eff" "Effort hint parity failed for '$model'"
    if harness_is_deprecated_model "$model"; then sh_dep="true"; else sh_dep="false"; fi
    py_dep_out=$(python3 -B -c "$py_dep" "$REPO_ROOT/scripts/lib" "$model")
    assert_eq "$py_dep_out" "$sh_dep" "Deprecation parity failed for '$model'"
  done

  # 3. Specific routing contracts via stamp-gate.sh select-model
  local sel_neon_bounded sel_neon_multi_def sel_neon_multi_inh sel_neon_crit sel_custom_bounded sel_unset_bounded sel_flash_bounded sel_g4_pro_bounded
  sel_neon_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "gemini-4-neon-high" --workspace "$repo")
  assert_json_field "$sel_neon_bounded" ".parentFamily" "neon"
  assert_json_field "$sel_neon_bounded" ".model" "pro" "neon bounded_execution -> pro"

  sel_neon_multi_def=$("$STAMP_GATE" select-model --tier "multi_module_integration" --parent-model "gemini-4-neon-high" --workspace "$repo")
  assert_json_field "$sel_neon_multi_def" ".model" "pro" "neon multi_module default -> pro"

  sel_neon_multi_inh=$("$STAMP_GATE" select-model --tier "multi_module_integration" --parent-model "gemini-4-neon-high" --caller-model "inherit" --workspace "$repo")
  assert_json_field "$sel_neon_multi_inh" ".model" "inherit" "neon multi_module with caller inherit -> inherit"

  sel_neon_crit=$("$STAMP_GATE" select-model --tier "critical_architecture_or_audit" --parent-model "gemini-4-neon-high" --workspace "$repo")
  assert_json_field "$sel_neon_crit" ".model" "inherit" "neon critical_architecture_or_audit -> inherit"

  sel_custom_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "enterprise-tuned-v1" --workspace "$repo")
  assert_json_field "$sel_custom_bounded" ".parentFamily" "custom"
  assert_json_field "$sel_custom_bounded" ".model" "pro" "custom bounded_execution -> pro"

  sel_unset_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "" --workspace "$repo")
  assert_json_field "$sel_unset_bounded" ".model" "flash" "unset bounded_execution remains flash"

  sel_flash_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "gemini-4-flash" --workspace "$repo")
  assert_json_field "$sel_flash_bounded" ".model" "flash" "flash bounded_execution remains flash"

  sel_g4_pro_bounded=$("$STAMP_GATE" select-model --tier "bounded_execution" --parent-model "gemini-4-pro" --workspace "$repo")
  assert_json_field "$sel_g4_pro_bounded" ".parentFamily" "neon"
  assert_json_field "$sel_g4_pro_bounded" ".model" "pro" "unmatched gemini-4-pro classifies as neon and routes bounded_execution -> pro"
}

test_ui_stamp_web_detect_enforcement_and_native_p0_p1_validation() {
  # shellcheck source=/dev/null
  source "$COMMON_SH"
  local repo mock_bin mock_cfg env_log
  repo=$(make_temp_repo)
  mock_bin="$repo/.mock-impeccable"
  mock_cfg="$repo/.mock-cfg"
  env_log="$repo/.mock-detect-env.log"
  mkdir -p "$mock_cfg"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/ui-card" --quiet

  # 1. Pure backend change does NOT require ui-pass.json even when Impeccable is installed
  mkdir -p "$repo/src"
  echo "export class Order {}" > "$repo/src/Order.cs"
  git -C "$repo" add src/Order.cs
  git -C "$repo" commit -m "feat: backend order" --quiet
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Order.cs"
  stamp_mutation_pass "$repo"

  cat << 'EOF' > "$mock_bin"
#!/usr/bin/env bash
exit 0
EOF
  chmod +x "$mock_bin"
  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # 2. Add Web UI file -> verify-pr-stamps requires ui-pass.json when Impeccable is present,
  #    and does NOT require it when Impeccable is absent
  mkdir -p "$repo/src/app"
  echo "<section class='hero'><h1>Hello</h1></section>" > "$repo/src/app/Hero.html"
  git -C "$repo" add src/app/Hero.html
  git -C "$repo" commit -m "feat: add Hero.html" --quiet
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Order.cs" --allow-file "src/app/Hero.html"
  stamp_mutation_pass "$repo"

  # Without Impeccable installed -> verify-pr-stamps passes without ui-pass.json
  HARNESS_CONFIG_DIR="$mock_cfg" env -u HARNESS_IMPECCABLE_BIN -u HARNESS_IMPECCABLE_SKILL_DIR \
    "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # With Impeccable installed -> verify-pr-stamps fails until ui-pass.json is stamped
  local missing_ui_err
  if missing_ui_err=$(HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
      "$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must fail when Web UI changed and Impeccable is installed without ui-pass.json" >&2
    return 1
  fi
  assert_contains "$missing_ui_err" "ui stamp"

  # 3. Mock detector returning exit 2 (slop findings) blocks PASS stamp
  cat << 'EOF' > "$mock_bin"
#!/usr/bin/env bash
echo '[{"rule":"overused-font","file":"src/app/Hero.html"}]'
exit 2
EOF
  chmod +x "$mock_bin"

  set +e
  local detect_fail_err rc_detect=0
  detect_fail_err=$(HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0 2>&1)
  rc_detect=$?
  set -e
  assert_eq "2" "$rc_detect" "Detector findings (exit 2) must reject ui PASS stamp with exit 2"
  assert_contains "$detect_fail_err" "overused-font"

  local state_dir
  state_dir="$(harness_state_dir "$repo")"
  [ ! -f "$state_dir/ui-pass.json" ] || { echo "ui-pass.json must not be written when detector exits 2" >&2; return 1; }

  # 4. Non-zero p0 or p1 rejects PASS stamp (exit 1)
  if HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
      "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 1 --p1 0 >/dev/null 2>&1; then
    echo "ui PASS with p0=1 must be rejected" >&2
    return 1
  fi
  if HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
      "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 2 >/dev/null 2>&1; then
    echo "ui PASS with p1=2 must be rejected" >&2
    return 1
  fi

  # 5. Clean detector (exit 0) verifies safe env and writes valid ui-pass.json
  cat << EOF > "$mock_bin"
#!/usr/bin/env bash
printf 'DO_NOT_TRACK=%s\nIMPECCABLE_LIVE_COPY_AGENT=%s\nARGS=%s\n' \
  "\${DO_NOT_TRACK:-}" "\${IMPECCABLE_LIVE_COPY_AGENT:-}" "\$*" > "$env_log"
echo '[]'
exit 0
EOF
  chmod +x "$mock_bin"

  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0
  [ -f "$state_dir/ui-pass.json" ] || { echo "ui-pass.json must be created on clean detector pass" >&2; return 1; }
  assert_json_field "$state_dir/ui-pass.json" ".verdict" "PASS"
  assert_json_field "$state_dir/ui-pass.json" ".p0Count" "0"
  assert_json_field "$state_dir/ui-pass.json" ".p1Count" "0"
  assert_json_field "$state_dir/ui-pass.json" ".scannedWebFiles[0]" "src/app/Hero.html"

  local env_dump
  env_dump=$(cat "$env_log")
  assert_contains "$env_dump" "DO_NOT_TRACK=1"
  assert_contains "$env_dump" "IMPECCABLE_LIVE_COPY_AGENT=off"
  assert_contains "$env_dump" "detect --json src/app/Hero.html"

  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # 6. Modifying Hero.html after stamping invalidates ui-pass.json (stale codeTreeSha)
  echo "<section class='hero'><h1>Updated</h1></section>" > "$repo/src/app/Hero.html"
  git -C "$repo" add src/app/Hero.html
  git -C "$repo" commit -m "feat: update Hero.html" --quiet
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Order.cs" --allow-file "src/app/Hero.html"
  stamp_mutation_pass "$repo"

  local stale_err
  if stale_err=$(HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
      "$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject stale ui-pass.json after UI commit" >&2
    return 1
  fi
  assert_contains "$stale_err" "ui-pass.json codeTreeSha"

  # 6b. quick_fix track exempts missing/stale ui-pass.json even when Web UI changed and Impeccable is installed
  "$STAMP_GATE" quick-fix --workspace "$repo"
  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$mock_bin" \
    "$STAMP_GATE" verify-pr-stamps --workspace "$repo"
  "$STAMP_GATE" track --class small_change --workspace "$repo"

  # 7. Native SwiftUI change with SKILL.md only (no web files) requires ui-pass.json and passes without binary detector
  local native_repo native_skill_dir
  native_repo=$(make_temp_repo)
  native_skill_dir="$native_repo/.mock-skill"
  mkdir -p "$native_skill_dir" "$native_repo/Sources/Features"
  echo "# Impeccable" > "$native_skill_dir/SKILL.md"
  echo "init" > "$native_repo/README.md"
  git -C "$native_repo" add README.md
  git -C "$native_repo" commit -m "chore: init" --quiet
  git -C "$native_repo" checkout -b "feat/paywall-view" --quiet
  echo "struct PaywallView {}" > "$native_repo/Sources/Features/PaywallView.swift"
  git -C "$native_repo" add Sources/Features/PaywallView.swift
  git -C "$native_repo" commit -m "feat: add PaywallView" --quiet
  "$STAMP_GATE" pr-review --workspace "$native_repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "Sources/Features/PaywallView.swift"
  stamp_mutation_pass "$native_repo"

  if HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_SKILL_DIR="$native_skill_dir" \
      "$STAMP_GATE" verify-pr-stamps --workspace "$native_repo" >/dev/null 2>&1; then
    echo "Native SwiftUI UI change with Impeccable skill must require ui-pass.json" >&2
    return 1
  fi

  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_SKILL_DIR="$native_skill_dir" \
    "$STAMP_GATE" ui --workspace "$native_repo" --verdict PASS --p0 0 --p1 0
  local native_state_dir
  native_state_dir="$(harness_state_dir "$native_repo")"
  assert_json_field "$native_state_dir/ui-pass.json" ".auditedNativeFiles[0]" "Sources/Features/PaywallView.swift"
  HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_SKILL_DIR="$native_skill_dir" \
    "$STAMP_GATE" verify-pr-stamps --workspace "$native_repo"

  # 8. --target cannot bypass changed Web UI files when --verdict PASS, and non-executable repo scripts are not executed via /bin/sh
  if HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_BIN="$repo/.missing-bin" "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0 --target README.md >/dev/null 2>&1; then
    echo "stamp-gate ui --verdict PASS --target README.md must still scan changed Hero.html and require valid detector" >&2
    return 1
  fi
  mkdir -p "$repo/.agent/skills/impeccable/scripts"
  cat << 'EOF' > "$repo/.agent/skills/impeccable/scripts/impeccable"
#!/usr/bin/env bash
echo '[]'
exit 0
EOF
  # Deliberately NOT chmod +x: must NOT run via /bin/sh fallback
  echo "# Skill" > "$repo/.agent/skills/impeccable/SKILL.md"
  if _should_skip_nonexec_mode_for_root; then
    :
  else
    if HARNESS_CONFIG_DIR="$mock_cfg" env -u HARNESS_IMPECCABLE_BIN -u HARNESS_IMPECCABLE_SKILL_DIR \
        "$STAMP_GATE" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0 --target README.md >/dev/null 2>&1; then
      echo "Non-executable .agent/skills/impeccable/scripts/impeccable must not be executed via /bin/sh" >&2
      return 1
    fi
  fi

  # 9. Angular .component.ts files classify as webFiles (not nativeFiles)
  local comp_cls
  comp_cls=$(python3 -B -c 'import json, sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(json.dumps(harness_core.classify_ui_files(["src/app/hero.component.ts"])))' "$REPO_ROOT/scripts/lib")
  assert_json_field "$comp_cls" ".webFiles[0]" "src/app/hero.component.ts" ".component.ts classifies into webFiles"
  assert_eq "0" "$(printf '%s\n' "$comp_cls" | jq '.nativeFiles | length')" ".component.ts must not fall into nativeFiles"
}

_start_openrouter_stub() {
  # Local OpenRouter stand-in: records the last request to req.json and answers with reply.txt; exits on its own after 120s.
  local dir="$1"
  python3 -B - "$dir" > /dev/null 2>&1 << 'PYEOF' &
import http.server, json, os, sys, time
d = sys.argv[1]
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        with open(os.path.join(d, "req.json"), "w") as f:
            json.dump({"path": self.path, "auth": self.headers.get("Authorization", ""), "body": json.loads(body)}, f)
        with open(os.path.join(d, "reply.txt")) as f:
            content = f.read()
        if content.startswith("HTTP302"):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:%d/redirect-target" % self.server.server_port)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        status = 500 if content.startswith("HTTP500") else 200
        if status == 500:
            out = json.dumps({"error": "upstream failed for " + self.headers.get("Authorization", "")}).encode()
        else:
            out = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    def do_GET(self):
        with open(os.path.join(d, "redirect-hit.txt"), "w") as f:
            f.write(self.headers.get("Authorization", ""))
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()
    def log_message(self, *a):
        pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
srv.timeout = 1
with open(os.path.join(d, "port.tmp"), "w") as f:
    f.write(str(srv.server_port))
os.rename(os.path.join(d, "port.tmp"), os.path.join(d, "port"))
deadline = time.time() + 120
while time.time() < deadline:
    srv.handle_request()
PYEOF
  echo "$!" > "$dir/pid"
  local _i
  for _i in $(seq 1 50); do
    [ -f "$dir/port" ] && return 0
    sleep 0.1
  done
  echo "OpenRouter stub server did not start" >&2
  return 1
}

test_agy_review_openrouter_fallback_and_tdd_stamp_gate() {
  local repo mock_dir mock_agy arg_log
  repo=$(make_temp_repo)
  mock_dir=$(mktemp -d)
  _TEST_TEMP_DIRS+=("$mock_dir")
  mock_agy="$mock_dir/mock-agy"
  arg_log="$mock_dir/review-args.log"

  echo "# Init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/review-tdd" --quiet

  mkdir -p "$repo/src" "$repo/tests" "$repo/docs/superpowers/specs"
  echo "export const double = (n: number) => n * 2;" > "$repo/src/Math.ts"
  echo "test('double', () => expect(double(2)).toBe(4));" > "$repo/tests/Math.test.ts"
  echo "# Spec" > "$repo/docs/superpowers/specs/math-spec.md"
  git -C "$repo" add src/Math.ts tests/Math.test.ts docs/superpowers/specs/math-spec.md
  git -C "$repo" commit -m "feat: add Math and test" --quiet

  # 1. Default provider is agy -p with the profile Gemini model (read-only flags, sensitive env scrubbed, --print=<prompt>)
  cat << EOF > "$mock_agy"
#!/usr/bin/env bash
printf 'CLAUDECODE=%s\nTYPESAFE_API_KEY=%s\nGITHUB_TOKEN=%s\nAWS_SECRET_ACCESS_KEY=%s\nOPENAI_API_KEY=%s\nSTRIPE_SECRET_KEY=%s\nOPENROUTER_API_KEY=%s\nARGS=%s\n' \
  "\${CLAUDECODE:-}" "\${TYPESAFE_API_KEY:-}" "\${GITHUB_TOKEN:-}" "\${AWS_SECRET_ACCESS_KEY:-}" "\${OPENAI_API_KEY:-}" "\${STRIPE_SECRET_KEY:-}" "\${OPENROUTER_API_KEY:-}" "\$*" > "$arg_log"
echo "Spec looks solid."
echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"Spec approved"}'
exit 0
EOF
  chmod +x "$mock_agy"

  local out_spec_ok
  out_spec_ok=$(CLAUDECODE="nested-parent" TYPESAFE_API_KEY="ts_live_secret_must_not_leak" GITHUB_TOKEN="ghp_secret" AWS_SECRET_ACCESS_KEY="aws_secret" OPENAI_API_KEY="sk-openai" STRIPE_SECRET_KEY="sk-stripe" OPENROUTER_API_KEY="sk-or-must-not-leak" HARNESS_AGY_BIN="$mock_agy" \
    "$STAMP_GATE" review --workspace "$repo" --kind spec-plan --target "docs/superpowers/specs/math-spec.md" --auto-stamp)
  assert_json_field "$out_spec_ok" ".status" "ok"
  assert_json_field "$out_spec_ok" ".provider" "agy-cli"
  assert_json_field "$out_spec_ok" ".model" "gemini-4-carbon-high"
  assert_json_field "$out_spec_ok" ".verdict" "PASS"
  assert_json_field "$out_spec_ok" ".stamped" "false" "spec-plan --auto-stamp must never write tdd-pass.json"
  [ ! -f "$repo/.harness/state/feat-review-tdd/tdd-pass.json" ] || { echo "spec-plan --auto-stamp must not create tdd-pass.json" >&2; return 1; }

  local logged_spec
  logged_spec=$(cat "$arg_log")
  assert_contains "$logged_spec" "CLAUDECODE="
  assert_not_contains "$logged_spec" "nested-parent"
  assert_not_contains "$logged_spec" "ts_live_secret_must_not_leak"
  assert_not_contains "$logged_spec" "ghp_secret"
  assert_not_contains "$logged_spec" "aws_secret"
  assert_not_contains "$logged_spec" "sk-openai"
  assert_not_contains "$logged_spec" "sk-stripe"
  assert_not_contains "$logged_spec" "sk-or-must-not-leak"
  assert_contains "$logged_spec" "--model gemini-4-carbon-high"
  assert_contains "$logged_spec" "--mode plan"
  assert_contains "$logged_spec" "--disable-slash-commands"
  assert_contains "$logged_spec" "--print=You are performing a read-only Spec & Implementation Plan Review"
  assert_contains "$logged_spec" "docs/superpowers/specs/math-spec.md"

  # 2. Default agy -p TDD review (gemini-4-neon-medium + --auto-stamp writes tdd-pass.json, prompt lists changed code/tests)
  local out_tdd_ok state_dir
  out_tdd_ok=$(HARNESS_AGY_BIN="$mock_agy" \
    "$STAMP_GATE" review --workspace "$repo" --kind tdd --auto-stamp)
  assert_json_field "$out_tdd_ok" ".status" "ok"
  assert_json_field "$out_tdd_ok" ".provider" "agy-cli"
  assert_json_field "$out_tdd_ok" ".model" "gemini-4-neon-medium"
  assert_json_field "$out_tdd_ok" ".stamped" "true"
  assert_contains "$(cat "$arg_log")" "src/Math.ts"
  assert_contains "$(cat "$arg_log")" "tests/Math.test.ts"
  state_dir="$repo/.harness/state/feat-review-tdd"
  [ -f "$state_dir/tdd-pass.json" ] || { echo "Expected tdd-pass.json after --auto-stamp" >&2; return 1; }
  assert_json_field "$state_dir/tdd-pass.json" ".verdict" "PASS"
  assert_json_field "$state_dir/tdd-pass.json" ".provider" "agy-cli"
  assert_json_field "$state_dir/tdd-pass.json" ".model" "gemini-4-neon-medium"

  # Explicit --model/--effort override is passed through to agy
  local out_agy_explicit
  out_agy_explicit=$(HARNESS_AGY_BIN="$mock_agy" \
    "$STAMP_GATE" review --workspace "$repo" --kind tdd --provider agy --model gemini-4-carbon-high --effort high)
  assert_json_field "$out_agy_explicit" ".model" "gemini-4-carbon-high"
  assert_contains "$(cat "$arg_log")" "--model gemini-4-carbon-high"
  assert_contains "$(cat "$arg_log")" "--effort high"

  # 3. Missing agy CLI -> exit 42 with structured reason and OpenRouter fallback (no silent fallback)
  set +e
  local out_missing rc_missing=0
  out_missing=$(PATH="/usr/bin:/bin" HARNESS_AGY_BIN="" \
    "$STAMP_GATE" review --workspace "$repo" --kind spec-plan 2>/dev/null)
  rc_missing=$?
  set -e
  assert_eq "42" "$rc_missing" "Missing agy binary must exit 42"
  assert_json_field "$out_missing" ".status" "agy_unavailable"
  assert_json_field "$out_missing" ".provider" "agy"
  assert_json_field "$out_missing" ".fallback" "openrouter"
  assert_json_field "$out_missing" ".openrouterEnv" "HARNESS_OPENROUTER_MODEL_SPEC_PLAN"

  # 4. Failing agy CLI (quota/rate limit) -> exit 42 with exact stderr reason
  cat << 'EOF' > "$mock_agy"
#!/usr/bin/env bash
echo "Error: rate limit exceeded for agy" >&2
exit 1
EOF
  chmod +x "$mock_agy"
  set +e
  local out_quota rc_quota=0
  out_quota=$(HARNESS_AGY_BIN="$mock_agy" \
    "$STAMP_GATE" review --workspace "$repo" --kind tdd 2>/dev/null)
  rc_quota=$?
  set -e
  assert_eq "42" "$rc_quota" "Failing agy -p must exit 42"
  assert_json_field "$out_quota" ".status" "agy_unavailable"
  assert_contains "$(printf '%s' "$out_quota" | jq -r '.reason')" "rate limit exceeded"
  assert_json_field "$out_quota" ".fallback" "openrouter"
  assert_json_field "$out_quota" ".openrouterEnv" "HARNESS_OPENROUTER_MODEL_TDD"

  # 5. OpenRouter fallback: fails closed (exit 42) naming a missing model env var or key; never picks a model itself
  set +e
  local out_or_noenv rc_or_noenv=0
  out_or_noenv=$(env -u HARNESS_OPENROUTER_MODEL_TDD OPENROUTER_API_KEY="sk-or-secret-key" \
    "$STAMP_GATE" review --workspace "$repo" --kind tdd --provider openrouter 2>/dev/null)
  rc_or_noenv=$?
  set -e
  assert_eq "42" "$rc_or_noenv" "OpenRouter without model env var must exit 42"
  assert_json_field "$out_or_noenv" ".status" "openrouter_unavailable"
  assert_json_field "$out_or_noenv" ".missingEnv" "HARNESS_OPENROUTER_MODEL_TDD"
  assert_contains "$(printf '%s' "$out_or_noenv" | jq -r '.reason')" "HARNESS_OPENROUTER_MODEL_TDD"
  assert_not_contains "$out_or_noenv" "sk-or-secret-key"

  set +e
  local out_or_nokey rc_or_nokey=0
  out_or_nokey=$(env -u OPENROUTER_API_KEY HARNESS_OPENROUTER_MODEL_PRE_PR="vendor/model-x" \
    "$STAMP_GATE" review --workspace "$repo" --kind pre-pr --provider openrouter 2>/dev/null)
  rc_or_nokey=$?
  set -e
  assert_eq "42" "$rc_or_nokey" "OpenRouter without API key must exit 42"
  assert_json_field "$out_or_nokey" ".missingEnv" "OPENROUTER_API_KEY"

  # Stub OpenRouter server: request shape, stamp written, round counting and exit 43 unchanged
  local stub_dir
  stub_dir=$(mktemp -d)
  _TEST_TEMP_DIRS+=("$stub_dir")
  _start_openrouter_stub "$stub_dir"
  local or_env=(OPENROUTER_API_KEY="sk-or-secret-key" HARNESS_OPENROUTER_BASE_URL="http://127.0.0.1:$(cat "$stub_dir/port")/api/v1"
    NO_PROXY="127.0.0.1${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1${no_proxy:+,$no_proxy}"
    HARNESS_OPENROUTER_MODEL_SPEC_PLAN="vendor/spec-model" HARNESS_OPENROUTER_MODEL_PRE_PR="vendor/prepr-model" HARNESS_OPENROUTER_MODEL_TDD="vendor/tdd-model")

  rm -f "$state_dir/tdd-pass.json"
  echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"openrouter tdd ok"}' > "$stub_dir/reply.txt"
  local out_or_tdd
  out_or_tdd=$(env "${or_env[@]}" "$STAMP_GATE" review --workspace "$repo" --kind tdd --provider openrouter --auto-stamp)
  assert_json_field "$out_or_tdd" ".status" "ok"
  assert_json_field "$out_or_tdd" ".provider" "openrouter"
  assert_json_field "$out_or_tdd" ".model" "vendor/tdd-model"
  assert_json_field "$out_or_tdd" ".stamped" "true"
  assert_not_contains "$out_or_tdd" "sk-or-secret-key"
  assert_json_field "$state_dir/tdd-pass.json" ".provider" "openrouter"
  assert_json_field "$state_dir/tdd-pass.json" ".model" "vendor/tdd-model"
  assert_json_field "$stub_dir/req.json" ".path" "/api/v1/chat/completions"
  assert_json_field "$stub_dir/req.json" ".auth" "Bearer sk-or-secret-key"
  assert_json_field "$stub_dir/req.json" ".body.model" "vendor/tdd-model"
  assert_json_field "$stub_dir/req.json" ".body.reasoning.effort" "high"
  assert_json_field "$stub_dir/req.json" ".body.messages[0].role" "user"
  assert_contains "$(jq -r '.body.messages[0].content' "$stub_dir/req.json")" "src/Math.ts"

  echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"spec ok"}' > "$stub_dir/reply.txt"
  env "${or_env[@]}" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan --provider openrouter --target "docs/superpowers/specs/math-spec.md" >/dev/null
  assert_json_field "$stub_dir/req.json" ".body.model" "vendor/spec-model"
  assert_json_field "$stub_dir/req.json" ".body.reasoning.effort" "medium"

  echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":0,"importantCount":1,"summary":"r1 issue"}' > "$stub_dir/reply.txt"
  local out_or_r1
  out_or_r1=$(env "${or_env[@]}" "$STAMP_GATE" review --workspace "$repo" --kind pre-pr --provider openrouter --allow-file "src/Math.ts")
  assert_json_field "$out_or_r1" ".round" "1"
  assert_json_field "$out_or_r1" ".completedRounds" "1"
  assert_json_field "$out_or_r1" ".provider" "openrouter"
  assert_json_field "$stub_dir/req.json" ".body.model" "vendor/prepr-model"
  assert_json_field "$stub_dir/req.json" ".body.reasoning.effort" "high"
  echo "export const double = (n: number) => 2 * n;" > "$repo/src/Math.ts"
  git -C "$repo" add src/Math.ts
  git -C "$repo" commit -m "fix: round 1 finding" --quiet
  set +e
  local out_or_r2 rc_or_r2=0
  out_or_r2=$(env "${or_env[@]}" "$STAMP_GATE" review --workspace "$repo" --kind pre-pr --provider openrouter 2>/dev/null)
  rc_or_r2=$?
  set -e
  assert_eq "43" "$rc_or_r2" "OpenRouter Round 2 FAIL must trip circuit breaker with exit 43"
  assert_json_field "$out_or_r2" ".round" "2"
  assert_json_field "$out_or_r2" ".completedRounds" "2"
  # Upstream HTTP 500 -> exit 42 openrouter_unavailable, key never echoed
  echo 'HTTP500' > "$stub_dir/reply.txt"
  set +e
  local out_or_500 rc_or_500=0
  out_or_500=$(env "${or_env[@]}" "$STAMP_GATE" review --workspace "$repo" --kind tdd --provider openrouter 2>/dev/null)
  rc_or_500=$?
  set -e
  assert_eq "42" "$rc_or_500" "OpenRouter HTTP 500 must exit 42"
  assert_json_field "$out_or_500" ".status" "openrouter_unavailable"
  assert_contains "$(printf '%s' "$out_or_500" | jq -r '.reason')" "HTTP 500"
  assert_not_contains "$out_or_500" "sk-or-secret-key"

  # Upstream 302 is not followed (Bearer key never re-sent to Location) -> exit 42
  echo 'HTTP302' > "$stub_dir/reply.txt"
  set +e
  local out_or_302 rc_or_302=0
  out_or_302=$(env "${or_env[@]}" "$STAMP_GATE" review --workspace "$repo" --kind tdd --provider openrouter 2>/dev/null)
  rc_or_302=$?
  set -e
  assert_eq "42" "$rc_or_302" "OpenRouter redirect must exit 42"
  assert_json_field "$out_or_302" ".status" "openrouter_unavailable"
  assert_contains "$(printf '%s' "$out_or_302" | jq -r '.reason')" "HTTP 302"
  assert_not_contains "$out_or_302" "sk-or-secret-key"
  [ ! -e "$stub_dir/redirect-hit.txt" ] || { echo "Redirect target must not be requested (key leak)" >&2; return 1; }
  kill "$(cat "$stub_dir/pid")" 2>/dev/null || true
  "$STAMP_GATE" pr-review --reset-rounds --workspace "$repo" >/dev/null
  rm -f "$state_dir/tdd-pass.json"

  # 6. Fail-closed tdd stamp: PASS with non-zero critical/important gaps must be rejected
  rm -f "$state_dir/tdd-pass.json"
  if "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --critical-gaps 1 --important-gaps 0 --provider agy-cli --model sonnet >/dev/null 2>&1; then
    echo "tdd PASS with criticalGaps=1 must be rejected" >&2
    return 1
  fi
  if "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --critical-gaps 0 --important-gaps 2 --provider agy-cli --model sonnet >/dev/null 2>&1; then
    echo "tdd PASS with importantGaps=2 must be rejected" >&2
    return 1
  fi
  [ ! -f "$state_dir/tdd-pass.json" ] || { echo "Rejected tdd PASS must not write tdd-pass.json" >&2; return 1; }

  # 7. verify-pr-stamps requires fresh pr-review-pass.json (not tdd-pass.json); modifying code invalidates it
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must fail when pr-review-pass.json is missing on code branch" >&2
    return 1
  fi

  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --allow-file "src/Math.ts" --allow-file "tests/Math.test.ts"
  stamp_mutation_pass "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  echo "export const double = (n: number) => n + n;" > "$repo/src/Math.ts"
  git -C "$repo" add src/Math.ts
  git -C "$repo" commit -m "refactor: double implementation" --quiet
  local stale_pr_err
  if stale_pr_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must reject stale pr-review-pass.json after code commit" >&2
    return 1
  fi
  assert_contains "$stale_pr_err" "pr-review-pass.json codeTreeSha"

  # 8. C1 & I1: --auto-stamp refuses FAIL (even 0/0), PASS with critical/important gaps, boolean gaps, missing/malformed VERDICT_JSON, and mid-review commits
  for bad_output in \
    'VERDICT_JSON: {"verdict":"FAIL","criticalGaps":0,"importantGaps":0,"summary":"fail-zero"}' \
    'VERDICT_JSON: {"verdict":"FAIL","criticalGaps":1,"importantGaps":0,"summary":"gap"}' \
    'VERDICT_JSON: {"verdict":"PASS","criticalGaps":1,"importantGaps":0,"summary":"bad-crit"}' \
    'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":1,"summary":"bad-imp"}' \
    'VERDICT_JSON: {"verdict":"PASS","criticalGaps":false,"importantGaps":0,"summary":"bool"}' \
    'Review text without any verdict line' \
    $'Quoted earlier: VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"quoted"}\nVERDICT_JSON: {not-valid-json}'
  do
    rm -f "$state_dir/tdd-pass.json"
    cat << EOF > "$mock_agy"
#!/usr/bin/env bash
cat >/dev/null
printf '%s\n' '$bad_output'
exit 0
EOF
    chmod +x "$mock_agy"
    local out_bad_auto
    out_bad_auto=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd --auto-stamp)
    assert_json_field "$out_bad_auto" ".stamped" "false" "auto-stamp must refuse bad output: $bad_output"
    [ ! -f "$state_dir/tdd-pass.json" ] || { echo "Bad review must not write tdd-pass.json: $bad_output" >&2; return 1; }
  done

  # Mid-review commit invalidates auto-stamp (I8)
  rm -f "$state_dir/tdd-pass.json"
  cat << EOF > "$mock_agy"
#!/usr/bin/env bash
cat >/dev/null
echo "// mutated mid-review" >> "$repo/src/Math.ts"
git -C "$repo" add src/Math.ts
git -C "$repo" commit -m "chore: mid-review mutation" --quiet
echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"ok"}'
exit 0
EOF
  chmod +x "$mock_agy"
  local out_mid_commit
  out_mid_commit=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd --auto-stamp)
  assert_json_field "$out_mid_commit" ".staleDuringReview" "true"
  assert_json_field "$out_mid_commit" ".stamped" "false"
  [ ! -f "$state_dir/tdd-pass.json" ] || { echo "Mid-review commit must block auto-stamp" >&2; return 1; }

  # 9. I2 & I3: stamp-gate tdd input validation (missing counts, bad provider, leading '-' arg injection) & schema/auditedFiles verification
  if "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --provider agy-cli --model sonnet >/dev/null 2>&1; then
    echo "tdd PASS without explicit --critical-gaps/--important-gaps must fail" >&2
    return 1
  fi
  if "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --critical-gaps 0 --important-gaps 0 --provider bogus --model sonnet >/dev/null 2>&1; then
    echo "tdd with invalid provider must fail" >&2
    return 1
  fi
  if "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --critical-gaps 0 --important-gaps 0 --provider agy-cli --model=-evil >/dev/null 2>&1; then
    echo "tdd with leading '-' model must fail" >&2
    return 1
  fi
  if HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd --model=-evil >/dev/null 2>&1; then
    echo "review with leading '-' model must fail" >&2
    return 1
  fi
  "$STAMP_GATE" tdd --workspace "$repo" --verdict PASS --critical-gaps 0 --important-gaps 0 --provider agy-cli --model sonnet --effort high --file "src/Math.ts" --file "tests/Math.test.ts"
  assert_json_field "$state_dir/tdd-pass.json" ".criticalGaps" "0"
  assert_json_field "$state_dir/tdd-pass.json" ".importantGaps" "0"
  assert_json_field "$state_dir/tdd-pass.json" ".effort" "high"
  assert_json_field "$state_dir/tdd-pass.json" ".auditedFiles[0]" "src/Math.ts"
  assert_json_field "$state_dir/tdd-pass.json" ".auditedFiles[1]" "tests/Math.test.ts"
  assert_json_field "$state_dir/tdd-pass.json" ".codeTreeSha" "$("$STAMP_GATE" tree-sha --workspace "$repo")"

  # 10. C2: verify-pr-stamps rejects FAIL 0/0, PASS with importantCount=1, PASS with boolean criticalCount, and corrupt JSON in pr-review-pass.json
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict FAIL --critical 0 --important 0 --provider agy-cli --model opus
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must reject FAIL 0/0 pr-review-pass.json" >&2
    return 1
  fi
  "$STAMP_GATE" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus
  stamp_mutation_pass "$repo"
  jq -c '.verdict = "PASS" | .criticalCount = 0 | .importantCount = 1' "$state_dir/pr-review-pass.json" > "$state_dir/pr-review-pass.json.tmp" && mv "$state_dir/pr-review-pass.json.tmp" "$state_dir/pr-review-pass.json"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must reject importantCount=1 in pr-review-pass.json" >&2
    return 1
  fi
  jq -c '.verdict = "PASS" | .criticalCount = false | .importantCount = 0' "$state_dir/pr-review-pass.json" > "$state_dir/pr-review-pass.json.tmp" && mv "$state_dir/pr-review-pass.json.tmp" "$state_dir/pr-review-pass.json"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must reject boolean criticalCount in pr-review-pass.json" >&2
    return 1
  fi
  printf '{corrupt-json\n' > "$state_dir/pr-review-pass.json"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
    echo "verify-pr-stamps must reject corrupt pr-review-pass.json" >&2
    return 1
  fi

  # 11. I4 & Security: secret redaction in failure reason, agy timeout, and symlink-safe report write
  cat << 'EOF' > "$mock_agy"
#!/usr/bin/env bash
echo "Auth failed for Bearer secret_tok_123456789 and ts_live_abcdef1234567890" >&2
exit 1
EOF
  chmod +x "$mock_agy"
  set +e
  local out_redact rc_redact=0
  out_redact=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd 2>/dev/null)
  rc_redact=$?
  set -e
  assert_eq "42" "$rc_redact"
  assert_not_contains "$out_redact" "secret_tok_123456789"
  assert_not_contains "$out_redact" "ts_live_abcdef1234567890"
  assert_contains "$out_redact" "[REDACTED]"

  # Timeout path for agy
  cat << 'EOF' > "$mock_agy"
#!/usr/bin/env bash
sleep 3
EOF
  chmod +x "$mock_agy"
  set +e
  local out_to rc_to=0
  out_to=$(HARNESS_REVIEW_TIMEOUT_SEC=1 HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd 2>/dev/null)
  rc_to=$?
  set -e
  assert_eq "42" "$rc_to"
  assert_contains "$out_to" "timed out"

  # Symlink-safe atomic report write (symlink must be replaced, target untouched)
  local outside_target="$mock_dir/outside-sentinel.txt"
  echo "DO_NOT_OVERWRITE" > "$outside_target"
  ln -sf "$outside_target" "$state_dir/tdd-review.md"
  cat << 'EOF' > "$mock_agy"
#!/usr/bin/env bash
cat >/dev/null
echo 'Clean report'
echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"ok"}'
exit 0
EOF
  chmod +x "$mock_agy"
  HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd >/dev/null
  assert_eq "DO_NOT_OVERWRITE" "$(cat "$outside_target")" "Atomic report write must not follow symlink target"
  [ ! -L "$state_dir/tdd-review.md" ] || { echo "Report symlink should be atomically replaced" >&2; return 1; }

  # Narrow --target review must not auto-stamp the entire branch
  rm -f "$state_dir/tdd-pass.json"
  local out_narrow_auto
  out_narrow_auto=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd --target "README.md" --auto-stamp)
  assert_json_field "$out_narrow_auto" ".stamped" "false" "Narrow --target review must not auto-stamp full branch"
  [ ! -f "$state_dir/tdd-pass.json" ] || { echo "Narrow --target review must not write tdd-pass.json" >&2; return 1; }

  # Dirty working tree (uncommitted code/test edit) must block --auto-stamp
  echo "// uncommitted edit" >> "$repo/tests/Math.test.ts"
  local out_dirty_auto
  out_dirty_auto=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind tdd --auto-stamp)
  assert_json_field "$out_dirty_auto" ".dirtyWorkingTree" "true" "Uncommitted test edit must flag dirtyWorkingTree"
  assert_json_field "$out_dirty_auto" ".stamped" "false" "Dirty working tree must block --auto-stamp"
  [ ! -f "$state_dir/tdd-pass.json" ] || { echo "Dirty working tree must not write tdd-pass.json" >&2; return 1; }
  git -C "$repo" checkout -- tests/Math.test.ts

  # 12. C4 & C5: dotfile/dot-dir exemptions (.agent/.agents gitlink submodules included) & deletion-only code branch still requires TDD stamp
  local dot_chk
  dot_chk=$(python3 -B -c 'import json, sys; sys.path.insert(0, sys.argv[1]); import harness_core; req, files = harness_core.requires_tdd_stamp(harness_core.Path("."), [".gitignore", ".impeccable/cfg.json", ".superpowers/s.json", ".harness/state/x.json", ".agent/skills/x.sh", ".agents/plugins/alps-cc-harness", "./docs/a.md", "./.github/workflows/ci.yml"]); print(json.dumps({"req": req, "files": files}))' "$REPO_ROOT/scripts/lib")
  assert_json_field "$dot_chk" ".req" "true"
  assert_eq "1" "$(printf '%s\n' "$dot_chk" | jq '.files | length')" "Only .github/workflows/ci.yml should remain non-exempt"
  assert_json_field "$dot_chk" ".files[0]" ".github/workflows/ci.yml" "Dotfile prefix must be preserved intact"

  # Dirty .agents/plugins/... submodule gitlink pointer must not trigger _has_dirty_code_working_tree or block pre-pr review
  local sub_upstream host_repo dirty_sub_chk out_sub_prepr
  sub_upstream=$(make_temp_repo)
  echo "v1" > "$sub_upstream/plugin.json"
  git -C "$sub_upstream" add plugin.json
  git -C "$sub_upstream" commit -m "v1" --quiet
  host_repo=$(make_temp_repo)
  echo "# Host" > "$host_repo/README.md"
  git -C "$host_repo" add README.md
  git -C "$host_repo" commit -m "init" --quiet
  git -C "$host_repo" -c protocol.file.allow=always submodule add --quiet "$sub_upstream" .agents/plugins/alps-cc-harness
  git -C "$host_repo" commit -m "chore: add harness submodule" --quiet
  git -C "$host_repo" checkout -b "feat/sub-gitlink" --quiet
  mkdir -p "$host_repo/src"
  echo "x = 1" > "$host_repo/src/app.py"
  git -C "$host_repo" add src/app.py
  git -C "$host_repo" commit -m "feat: add app" --quiet
  echo "v2" > "$host_repo/.agents/plugins/alps-cc-harness/plugin.json"
  git -C "$host_repo/.agents/plugins/alps-cc-harness" add plugin.json
  git -C "$host_repo/.agents/plugins/alps-cc-harness" -c user.name="Harness Test" -c user.email="harness@test.local" commit -m "v2" --quiet
  assert_contains "$(git -C "$host_repo" status --porcelain)" ".agents/plugins/alps-cc-harness"
  dirty_sub_chk=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print("dirty" if harness_core._has_dirty_code_working_tree(Path(sys.argv[2])) else "clean")' "$REPO_ROOT/scripts/lib" "$host_repo")
  assert_eq "clean" "$dirty_sub_chk" "Modified .agents/plugins/... submodule gitlink must be exempt from _has_dirty_code_working_tree"
  out_sub_prepr=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$host_repo")
  assert_json_field "$out_sub_prepr" ".verdict" "PASS"
  assert_json_field "$out_sub_prepr" ".stamped" "true"

  local del_repo del_tdd_chk
  del_repo=$(make_temp_repo)
  mkdir -p "$del_repo/src"
  echo "export const x = 1;" > "$del_repo/src/Old.ts"
  git -C "$del_repo" add src/Old.ts
  git -C "$del_repo" commit -m "chore: init" --quiet
  git -C "$del_repo" checkout -b "feat/delete-only" --quiet
  git -C "$del_repo" rm -f src/Old.ts --quiet
  git -C "$del_repo" commit -m "refactor: delete Old.ts" --quiet
  del_tdd_chk=$(python3 -B -c 'import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; req, files = harness_core.requires_tdd_stamp(Path(sys.argv[2])); print(json.dumps({"req": req, "files": files}))' "$REPO_ROOT/scripts/lib" "$del_repo")
  assert_json_field "$del_tdd_chk" ".req" "true" "Deletion-only code branch must still require TDD evaluation inside pre-pr review"
  assert_json_field "$del_tdd_chk" ".files[0]" "src/Old.ts"
  if "$STAMP_GATE" verify-pr-stamps --workspace "$del_repo" >/dev/null 2>&1; then
    echo "Deletion-only code branch must require pr-review-pass.json in verify-pr-stamps" >&2
    return 1
  fi
  "$STAMP_GATE" pr-review --workspace "$del_repo" --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --allow-file "src/Old.ts"
  stamp_mutation_pass "$del_repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$del_repo"
}

test_stamp_gate_removed_swarm_cli_subcommands() {
  export HARNESS_DISABLE_DAEMON=1
  local repo
  repo=$(make_temp_repo)

  local rc_coord=0 out_coord=""
  out_coord=$("$STAMP_GATE" swarm-coordinator status --workspace "$repo" 2>&1) || rc_coord=$?
  assert_eq "1" "$rc_coord" "stamp-gate.sh swarm-coordinator status must exit 1"
  assert_contains "$out_coord" "unknown subcommand"

  local rc_quota=0 out_quota=""
  out_quota=$("$STAMP_GATE" swarm-quota status --workspace "$repo" 2>&1) || rc_quota=$?
  assert_eq "1" "$rc_quota" "stamp-gate.sh swarm-quota status must exit 1"
  assert_contains "$out_quota" "unknown subcommand"

  local help_out
  help_out=$("$STAMP_GATE" --help 2>&1)
  assert_not_contains "$help_out" "swarm-coordinator" "stamp-gate.sh usage must omit swarm-coordinator"
  assert_not_contains "$help_out" "swarm-quota" "stamp-gate.sh usage must omit swarm-quota"

  local rc_py_coord=0 rc_py_quota=0
  python3 -B "$REPO_ROOT/scripts/lib/harness_core.py" swarm-coordinator --workspace "$repo" --action status >/dev/null 2>&1 || rc_py_coord=$?
  [ "$rc_py_coord" -ne 0 ] || { echo "harness_core.py swarm-coordinator must exit non-zero" >&2; return 1; }
  python3 -B "$REPO_ROOT/scripts/lib/harness_core.py" swarm-quota --workspace "$repo" --action status >/dev/null 2>&1 || rc_py_quota=$?
  [ "$rc_py_quota" -ne 0 ] || { echo "harness_core.py swarm-quota must exit non-zero" >&2; return 1; }

  PYTHONPATH="$REPO_ROOT/scripts/lib" python3 - << 'PYEOF'
import harness_core
assert harness_core.SECRET_REDACT_RE.search("sk_live_abcdefgh123456") is not None
assert harness_core.SECRET_REDACT_RE.search("github_pat_abcdef123456") is not None
PYEOF
}

test_security_tree_sha_ignores_tests_and_docs_but_invalidates_on_runtime_surfaces() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local parent_dir bare_remote repo
  parent_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-secsha.XXXXXX")
  echo "$parent_dir" >> "$_HARNESS_TEMP_TRACKER"
  bare_remote="$parent_dir/remote.git"
  git init --bare --quiet -b main "$bare_remote"

  repo=$(make_temp_repo)
  git -C "$repo" remote add origin "$bare_remote"

  # 1. Unborn repo returns UNBORN across bash helper, CLI subcommand, and python core
  assert_eq "UNBORN" "$(harness_security_tree_sha "$repo")" "Unborn repo must return UNBORN from harness_security_tree_sha"
  assert_eq "UNBORN" "$("$STAMP_GATE" security-tree-sha --workspace "$repo")" "Unborn repo must return UNBORN from security-tree-sha CLI"
  local py_unborn
  py_unborn=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.compute_security_tree_sha(Path(sys.argv[2])))' "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "UNBORN" "$py_unborn" "Unborn repo must return UNBORN from compute_security_tree_sha"
  local unborn_pass_err
  if unborn_pass_err=$("$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo" 2>&1); then
    echo "security --verdict PASS on UNBORN repo must fail" >&2
    return 1
  fi
  assert_contains "$unborn_pass_err" "UNBORN" "UNBORN security PASS error should mention UNBORN"
  [ ! -f "$(harness_state_dir "$repo")/security-pass.json" ] || { echo "UNBORN PASS rejection must not write security-pass.json" >&2; return 1; }

  # 2. Seed main and create feature branch with runtime/enforcement surfaces
  cat <<'EOF' > "$repo/README.md"
# Repo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Test** | Deneme |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init main" --quiet
  git -C "$repo" push -u origin main --quiet
  git -C "$repo" checkout -b "feat/sec-sha" --quiet

  mkdir -p "$repo/scripts" "$repo/sidecars" "$repo/rules" "$repo/agents" "$repo/hooks" "$repo/src"
  echo '#!/usr/bin/env bash' > "$repo/scripts/guard.sh"
  echo 'def run(): return 1' > "$repo/sidecars/daemon.py"
  echo '# Rules' > "$repo/rules/AGENTS.md"
  echo '# Reviewer' > "$repo/agents/security-reviewer.md"
  echo '{"hooks":{}}' > "$repo/hooks/hooks.json"
  echo 'export const v = 1;' > "$repo/src/app.ts"
  git -C "$repo" add scripts sidecars rules agents hooks src
  git -C "$repo" commit -m "feat: add runtime surfaces" --quiet

  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$repo"
  stamp_mutation_pass "$repo"

  local state_dir sec_sha_initial code_sha_initial
  state_dir=$(harness_state_dir "$repo")
  sec_sha_initial=$("$STAMP_GATE" security-tree-sha --workspace "$repo")
  code_sha_initial=$("$STAMP_GATE" tree-sha --workspace "$repo")
  assert_eq "$sec_sha_initial" "$(harness_security_tree_sha "$repo")" "CLI security-tree-sha must match common.sh helper"
  assert_json_field "$state_dir/security-pass.json" ".securityTreeSha" "$sec_sha_initial" "security-pass.json must bind securityTreeSha"
  assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "true"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"

  # 3. Modify/add ONLY excluded paths -> codeTreeSha changes, securityTreeSha stays identical!
  mkdir -p "$repo/tests" "$repo/docs/superpowers/specs" "$repo/docs/superpowers/plans" "$repo/docs/walkthroughs" "$repo/docs/canon"
  echo 'assert_ok() { return 0; }' > "$repo/tests/test-unit.sh"
  printf '# Spec\n\n## Teknik Terimler Sözlüğü\n\n- **Spec**: Tasarım\n' > "$repo/docs/superpowers/specs/2026-12-02-s.md"
  printf '# Plan\n\n## Teknik Terimler Sözlüğü\n\n- **Plan**: Plan\n' > "$repo/docs/superpowers/plans/2026-12-02-p.md"
  printf '# Walkthrough\n\n## Teknik Terimler Sözlüğü\n\n- **WT**: Özet\n' > "$repo/docs/walkthroughs/2026-12-02-w.md"
  printf '# Lessons\n\n## Teknik Terimler Sözlüğü\n\n- **Ders**: Kural\n' > "$repo/docs/canon/lessons.md"
  printf '# Parking Lot\n- Deferred\n' > "$repo/docs/parking-lot.md"
  printf '\nExtra doc prose\n' >> "$repo/README.md"
  git -C "$repo" add tests docs README.md
  git -C "$repo" commit -m "test(docs): update tests and documentation only" --quiet

  assert_eq "$sec_sha_initial" "$("$STAMP_GATE" security-tree-sha --workspace "$repo")" "tests/* and docs/* edits must NOT alter securityTreeSha"
  if [ "$("$STAMP_GATE" tree-sha --workspace "$repo")" = "$code_sha_initial" ]; then
    echo "tests/* and docs/superpowers/* edits MUST still alter codeTreeSha" >&2
    return 1
  fi
  assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "true"

  # Before re-stamping pr-review, verify-pr-stamps fails due to pr-review-pass.json codeTreeSha
  local stale_pr_err=""
  if stale_pr_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
    echo "verify-pr-stamps must fail when pr-review-pass.json codeTreeSha is stale" >&2
    return 1
  fi
  assert_contains "$stale_pr_err" "pr-review-pass.json codeTreeSha" "Expected stale pr-review-pass.json error after test/doc commit"

  # Re-stamp ONLY pr-review (leaving security-pass.json untouched) -> verify-pr-stamps and security-scope both stay valid!
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$repo"
  stamp_mutation_pass "$repo"
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"
  assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "true"

  # 4. Modifying runtime/enforcement files MUST invalidate securityTreeSha (security-scope) and codeTreeSha (verify-pr-stamps)
  local surf
  for surf in "scripts/guard.sh" "sidecars/daemon.py" "rules/AGENTS.md" "agents/security-reviewer.md" "hooks/hooks.json"; do
    printf '# change\n' >> "$repo/$surf"
    git -C "$repo" add "$surf"
    git -C "$repo" commit -m "chore: touch $surf" --quiet
    if [ "$("$STAMP_GATE" security-tree-sha --workspace "$repo")" = "$sec_sha_initial" ]; then
      echo "Changing runtime surface $surf must change securityTreeSha" >&2
      return 1
    fi
    assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "false"
    local pr_err=""
    if pr_err=$("$STAMP_GATE" verify-pr-stamps --workspace "$repo" 2>&1); then
      echo "verify-pr-stamps must fail when runtime surface $surf changed without re-stamping pr-review" >&2
      return 1
    fi
    assert_contains "$pr_err" "pr-review-pass.json codeTreeSha"
    "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
    "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$repo"
    stamp_mutation_pass "$repo"
    assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "true"
    "$STAMP_GATE" verify-pr-stamps --workspace "$repo"
    sec_sha_initial=$("$STAMP_GATE" security-tree-sha --workspace "$repo")
  done

  # 5. Near-miss paths (NOT excluded!) + non-ASCII UTF-8 paths under core.quotePath=false must alter securityTreeSha & preserve sh/py parity
  mkdir -p "$repo/docs" "$repo/tests-utils" "$repo/sub/tests"
  echo '# Guide' > "$repo/docs/guide.md"
  echo 'echo helper' > "$repo/tests-utils/helper.sh"
  echo 'echo nested test' > "$repo/sub/tests/unit.sh"
  echo '# Nested README' > "$repo/sub/README.md"
  echo 'export const v = 2;' > "$repo/src/app.ts"
  echo 'export const tr = 1;' > "$repo/src/modül.ts"
  git -C "$repo" config core.quotePath false
  local nm_file
  for nm_file in "docs/guide.md" "tests-utils/helper.sh" "sub/tests/unit.sh" "sub/README.md" "src/app.ts" "src/modül.ts"; do
    git -C "$repo" add "$nm_file"
    git -C "$repo" commit -m "chore: touch near-miss $nm_file" --quiet
    local cur_sec_sh cur_sec_py cur_code_sh cur_code_py
    cur_sec_sh=$(harness_security_tree_sha "$repo")
    cur_code_sh=$(harness_code_tree_sha "$repo")
    cur_sec_py=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.compute_security_tree_sha(Path(sys.argv[2])))' "$REPO_ROOT/scripts/lib" "$repo")
    cur_code_py=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.compute_code_tree_sha(Path(sys.argv[2])))' "$REPO_ROOT/scripts/lib" "$repo")
    assert_eq "$cur_sec_py" "$cur_sec_sh" "Bash/Python securityTreeSha parity mismatch on $nm_file"
    assert_eq "$cur_code_py" "$cur_code_sh" "Bash/Python codeTreeSha parity mismatch on $nm_file"
    if [ "$cur_sec_py" = "$sec_sha_initial" ]; then
      echo "Near-miss path $nm_file MUST change securityTreeSha" >&2
      return 1
    fi
    assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "false"
    if "$STAMP_GATE" verify-pr-stamps --workspace "$repo" >/dev/null 2>&1; then
      echo "verify-pr-stamps must fail after modifying near-miss $nm_file without re-stamping pr-review" >&2
      return 1
    fi
    "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
    "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$repo"
    stamp_mutation_pass "$repo"
    assert_json_field "$("$STAMP_GATE" security-scope --workspace "$repo")" ".stampFresh" "true"
    "$STAMP_GATE" verify-pr-stamps --workspace "$repo"
    sec_sha_initial="$cur_sec_py"
  done

  # Python normalization & unexpected CLI args coverage
  python3 -B - "$REPO_ROOT/scripts/lib" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import harness_core
assert harness_core._is_security_tree_excluded("./tests/x.sh") is True
assert harness_core._is_security_tree_excluded("./src/x.ts") is False
assert harness_core.HEX_OID_RE.fullmatch("a" * 64) is not None
assert harness_core.HEX_OID_RE.fullmatch("a" * 40) is not None
PY
  if "$STAMP_GATE" security-tree-sha extra --workspace "$repo" >/dev/null 2>&1; then
    echo "security-tree-sha must reject unexpected arguments" >&2; return 1
  fi
  if "$STAMP_GATE" security-scope extra --workspace "$repo" >/dev/null 2>&1; then
    echo "security-scope must reject unexpected arguments" >&2; return 1
  fi
}

test_security_incremental_audit_scope_and_rebase_fallback() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local parent_dir bare_remote clone_dir repo
  parent_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-secscope.XXXXXX")
  echo "$parent_dir" >> "$_HARNESS_TEMP_TRACKER"
  bare_remote="$parent_dir/remote.git"
  clone_dir="$parent_dir/main-clone"
  git init --bare --quiet -b main "$bare_remote"

  repo=$(make_temp_repo)
  git -C "$repo" remote add origin "$bare_remote"
  echo "# Init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" push -u origin main --quiet
  git -C "$repo" checkout -b "feat/inc-sec" --quiet

  # Commit C1 on feature branch
  mkdir -p "$repo/scripts" "$repo/tests"
  echo 'echo v1' > "$repo/scripts/a.sh"
  git -C "$repo" add scripts/a.sh
  git -C "$repo" commit -m "feat: c1" --quiet
  local c1_oid mb_oid
  c1_oid=$(git -C "$repo" rev-parse HEAD)
  mb_oid=$(git -C "$repo" merge-base origin/main HEAD)

  # 1. Before any security-pass.json -> full initial_audit
  local scope_init
  scope_init=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_init" ".mode" "full" "Initial audit without stamp must use full mode"
  assert_json_field "$scope_init" ".reason" "initial_audit" "Initial audit reason"
  assert_json_field "$scope_init" ".diffRange" "origin/main..HEAD" "Initial audit diffRange"

  # 2. Record FAIL on C1 -> zero tracked files created, auditedHeadOid & mergeBaseOid persisted
  "$STAMP_GATE" security --verdict FAIL --critical 2 --important 1 --workspace "$repo"
  assert_eq "" "$(git -C "$repo" status --porcelain)" "stamp-gate.sh security must leave zero untracked/modified tracked files"
  [ ! -e "$repo/.harness-stamps" ] || { echo ".harness-stamps must not be created" >&2; return 1; }
  local state_dir
  state_dir=$(harness_state_dir "$repo")
  assert_json_field "$state_dir/security-pass.json" ".verdict" "FAIL"
  assert_json_field "$state_dir/security-pass.json" ".auditedHeadOid" "$c1_oid"
  assert_json_field "$state_dir/security-pass.json" ".mergeBaseOid" "$mb_oid"

  # 3. Advance to C2 (scripts/a.sh + tests/t.sh) -> incremental mode c1..HEAD with prior counts & filtered changedSecurityFiles
  echo 'echo v2' > "$repo/scripts/a.sh"
  echo 'echo test1' > "$repo/tests/t.sh"
  git -C "$repo" add scripts/a.sh tests/t.sh
  git -C "$repo" commit -m "feat: c2" --quiet
  local c2_oid scope_inc
  c2_oid=$(git -C "$repo" rev-parse HEAD)
  scope_inc=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_inc" ".mode" "incremental" "Descendant commit with same mergeBaseOid must use incremental mode"
  assert_json_field "$scope_inc" ".reason" "ancestor_same_merge_base"
  assert_json_field "$scope_inc" ".headOid" "$c2_oid"
  assert_json_field "$scope_inc" ".auditedHeadOid" "$c1_oid"
  assert_json_field "$scope_inc" ".diffRange" "${c1_oid}..HEAD"
  assert_json_field "$scope_inc" ".priorVerdict" "FAIL"
  assert_json_field "$scope_inc" ".priorCriticalCount" "2"
  assert_json_field "$scope_inc" ".priorImportantCount" "1"
  jq -e '(.changedFiles | index("scripts/a.sh") != null) and (.changedFiles | index("tests/t.sh") != null) and (.changedSecurityFiles == ["scripts/a.sh"])' <<<"$scope_inc" >/dev/null || {
    echo "Unexpected changedFiles/changedSecurityFiles in incremental scope: $scope_inc" >&2
    return 1
  }

  # 4. Stamp PASS on C2, then commit C3 (tests/t.sh only) -> incremental mode with stampFresh==true and empty changedSecurityFiles
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  local c2_sec_sha
  c2_sec_sha=$(jq -r '.securityTreeSha' "$state_dir/security-pass.json")
  echo 'echo test2' > "$repo/tests/t.sh"
  git -C "$repo" add tests/t.sh
  git -C "$repo" commit -m "test: c3" --quiet
  local scope_doc_only
  scope_doc_only=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_doc_only" ".mode" "incremental"
  assert_json_field "$scope_doc_only" ".stampFresh" "true"
  assert_json_field "$scope_doc_only" ".recordedSecurityTreeSha" "$c2_sec_sha"
  assert_json_field "$scope_doc_only" ".recordedMergeBaseOid" "$mb_oid"
  jq -e '.changedSecurityFiles == []' <<<"$scope_doc_only" >/dev/null || {
    echo "Test-only commit must have empty changedSecurityFiles: $scope_doc_only" >&2
    return 1
  }

  # 4b. Runtime commit after PASS -> incremental mode with stampFresh==false and changedSecurityFiles non-empty
  echo 'echo v3' > "$repo/scripts/a.sh"
  git -C "$repo" add scripts/a.sh
  git -C "$repo" commit -m "feat: c4 runtime change" --quiet
  local scope_runtime_stale
  scope_runtime_stale=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_runtime_stale" ".mode" "incremental"
  assert_json_field "$scope_runtime_stale" ".stampFresh" "false"
  jq -e '.changedSecurityFiles == ["scripts/a.sh"]' <<<"$scope_runtime_stale" >/dev/null || {
    echo "Runtime commit must set stampFresh=false and list scripts/a.sh: $scope_runtime_stale" >&2
    return 1
  }

  # 5. --audited-head & stamp-gate validation: invalid/non-ancestor flags must fail and preserve existing stamp
  local snap_before err_v
  snap_before=$(cat "$state_dir/security-pass.json")
  if err_v=$("$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --audited-head "$c1_oid" --workspace "$repo" 2>&1); then
    echo "PASS with historical --audited-head != HEAD must fail" >&2; return 1
  fi
  assert_contains "$err_v" "other than current HEAD" "Historical PASS error mismatch"

  if "$STAMP_GATE" security --verdict FAIL --critical 1 --important 0 --audited-head >/dev/null 2>&1; then
    echo "Missing --audited-head arg must fail" >&2; return 1
  fi
  if "$STAMP_GATE" security --verdict MAYBE --critical 0 --important 0 --workspace "$repo" >/dev/null 2>&1; then
    echo "Invalid verdict MAYBE must fail" >&2; return 1
  fi
  if "$STAMP_GATE" security --verdict FAIL --critical -1 --important 0 --workspace "$repo" >/dev/null 2>&1; then
    echo "Negative critical count must fail" >&2; return 1
  fi
  if err_v=$("$STAMP_GATE" security --verdict FAIL --critical 1 --important 0 --audited-head "-bad" --workspace "$repo" 2>&1); then
    echo "Flag-like --audited-head must fail" >&2; return 1
  fi
  assert_contains "$err_v" "valid commit OID"
  if err_v=$("$STAMP_GATE" security --verdict FAIL --critical 1 --important 0 --audited-head "nonexistent-ref-xyz" --workspace "$repo" 2>&1); then
    echo "Unresolvable --audited-head must fail" >&2; return 1
  fi
  assert_contains "$err_v" "does not resolve to a commit"

  git -C "$repo" checkout -b "feat/side-branch" "$c1_oid" --quiet
  echo "side" > "$repo/scripts/side.sh"
  git -C "$repo" add scripts/side.sh
  git -C "$repo" commit -m "feat: side branch" --quiet
  local side_oid
  side_oid=$(git -C "$repo" rev-parse HEAD)
  git -C "$repo" checkout "feat/inc-sec" --quiet
  if err_v=$("$STAMP_GATE" security --verdict FAIL --critical 1 --important 0 --audited-head "$side_oid" --workspace "$repo" 2>&1); then
    echo "Non-ancestor --audited-head must fail" >&2; return 1
  fi
  assert_contains "$err_v" "must be an ancestor of current HEAD"
  assert_eq "$snap_before" "$(cat "$state_dir/security-pass.json")" "Failed --audited-head calls must not alter existing security-pass.json"

  "$STAMP_GATE" security --verdict FAIL --critical 1 --important 0 --audited-head "$c1_oid" --workspace "$repo"
  assert_json_field "$state_dir/security-pass.json" ".auditedHeadOid" "$c1_oid"
  local c1_sec_sha
  c1_sec_sha=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.compute_security_tree_sha(Path(sys.argv[2]), sys.argv[3]))' "$REPO_ROOT/scripts/lib" "$repo" "$c1_oid")
  assert_json_field "$state_dir/security-pass.json" ".securityTreeSha" "$c1_sec_sha" "Historical --audited-head FAIL must bind securityTreeSha of that commit"

  # 6. Non-ancestor (amend/rebase) fallback -> full mode (non_ancestor_head) and stampFresh==false
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  git -C "$repo" commit --amend -m "feat: c4 amended" --quiet
  local scope_rebased
  scope_rebased=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_rebased" ".mode" "full" "Amended/rebased history must fall back to full mode"
  assert_json_field "$scope_rebased" ".reason" "non_ancestor_head"
  assert_json_field "$scope_rebased" ".diffRange" "origin/main..HEAD"
  assert_json_field "$scope_rebased" ".stampFresh" "false" "Rebased history must set stampFresh=false even when tree matches"
  jq -e '(.changedFiles | index("scripts/a.sh") != null) and (.changedFiles | index("tests/t.sh") != null) and (.changedSecurityFiles == ["scripts/a.sh"])' <<<"$scope_rebased" >/dev/null || {
    echo "Full-mode changedFiles mismatch after rebase: $scope_rebased" >&2; return 1
  }

  # 7. Merge-base change fallback -> advance origin/main & merge it while keeping auditedHeadOid as ancestor
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  git clone --quiet "$bare_remote" "$clone_dir"
  git -C "$clone_dir" config user.name "Harness Test"
  git -C "$clone_dir" config user.email "harness@test.local"
  echo "main update" > "$clone_dir/main.txt"
  git -C "$clone_dir" add main.txt
  git -C "$clone_dir" commit -m "feat: advance main" --quiet
  git -C "$clone_dir" push origin main --quiet
  git -C "$repo" fetch origin --quiet
  git -C "$repo" merge --no-edit origin/main --quiet
  local scope_mb_changed
  scope_mb_changed=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_mb_changed" ".mode" "full" "Changed merge-base must fall back to full mode"
  assert_json_field "$scope_mb_changed" ".reason" "merge_base_changed"
  assert_json_field "$scope_mb_changed" ".diffRange" "origin/main..HEAD"
  assert_json_field "$scope_mb_changed" ".stampFresh" "false"

  # 8. Baseline securityTreeSha mismatch, tamper variants, unborn_or_missing_base, merge_base_unavailable, and diff failure fail-closed
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  jq -c '.securityTreeSha = ("1" * 40)' "$state_dir/security-pass.json" > "$state_dir/security-pass.json.tmp"
  mv "$state_dir/security-pass.json.tmp" "$state_dir/security-pass.json"
  local scope_bt_mismatch
  scope_bt_mismatch=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_bt_mismatch" ".mode" "full"
  assert_json_field "$scope_bt_mismatch" ".reason" "baseline_tree_mismatch"

  jq -c '.mergeBaseOid = "bad" | .criticalCount = "0" | .importantCount = true' "$state_dir/security-pass.json" > "$state_dir/security-pass.json.tmp"
  mv "$state_dir/security-pass.json.tmp" "$state_dir/security-pass.json"
  local scope_tamper_mb
  scope_tamper_mb=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_tamper_mb" ".mode" "full"
  assert_json_field "$scope_tamper_mb" ".reason" "initial_audit"
  jq -e '.priorCriticalCount == null and .priorImportantCount == null' <<<"$scope_tamper_mb" >/dev/null || {
    echo "Non-int tampered counts must normalize to null: $scope_tamper_mb" >&2; return 1
  }

  # Legacy/empty auditedHeadOid and invalid HEX_OID_RE variants (uppercase, short, 41 chars, non-hex)
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  jq -c 'del(.auditedHeadOid)' "$state_dir/security-pass.json" > "$state_dir/security-pass.json.tmp"
  mv "$state_dir/security-pass.json.tmp" "$state_dir/security-pass.json"
  local scope_legacy_empty
  scope_legacy_empty=$("$STAMP_GATE" security-scope --workspace "$repo")
  assert_json_field "$scope_legacy_empty" ".mode" "full"
  assert_json_field "$scope_legacy_empty" ".reason" "initial_audit"

  local bad_oid_val bad_scope_out
  for bad_oid_val in "" "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" "gggggggggggggggggggggggggggggggggggggggg"; do
    "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
    jq -c --arg bad "$bad_oid_val" '.auditedHeadOid = $bad' "$state_dir/security-pass.json" > "$state_dir/security-pass.json.tmp"
    mv "$state_dir/security-pass.json.tmp" "$state_dir/security-pass.json"
    bad_scope_out=$("$STAMP_GATE" security-scope --workspace "$repo")
    assert_json_field "$bad_scope_out" ".mode" "full" "Invalid auditedHeadOid '$bad_oid_val' must fall back to full mode"
    assert_json_field "$bad_scope_out" ".reason" "initial_audit"
  done
  for bad_oid_val in "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" "gggggggggggggggggggggggggggggggggggggggg"; do
    "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
    jq -c --arg bad "$bad_oid_val" '.securityTreeSha = $bad' "$state_dir/security-pass.json" > "$state_dir/security-pass.json.tmp"
    mv "$state_dir/security-pass.json.tmp" "$state_dir/security-pass.json"
    bad_scope_out=$("$STAMP_GATE" security-scope --workspace "$repo")
    assert_json_field "$bad_scope_out" ".mode" "full" "Invalid securityTreeSha '$bad_oid_val' must trigger baseline_tree_mismatch"
    assert_json_field "$bad_scope_out" ".reason" "baseline_tree_mismatch"
  done

  # Inject git diff failure -> security-scope must fail closed with exit 1 & diffError==true
  "$STAMP_GATE" security --verdict PASS --critical 0 --important 0 --workspace "$repo"
  local diff_shim="$parent_dir/diff-fail-bin" real_git_bin
  real_git_bin=$(command -v git)
  mkdir -p "$diff_shim"
  cat <<EOF > "$diff_shim/git"
#!/usr/bin/env bash
for a in "\$@"; do
  if [ "\$a" = "diff" ]; then
    echo "injected diff failure" >&2
    exit 1
  fi
done
exec "$real_git_bin" "\$@"
EOF
  chmod +x "$diff_shim/git"
  local scope_diff_err="" diff_rc=0
  scope_diff_err=$(PATH="$diff_shim:$PATH" "$STAMP_GATE" security-scope --workspace "$repo" 2>/dev/null) || diff_rc=$?
  [ "$diff_rc" -ne 0 ] || { echo "security-scope must exit non-zero on git diff failure" >&2; return 1; }
  assert_json_field "$scope_diff_err" ".diffError" "true"
  assert_json_field "$scope_diff_err" ".mode" "full"
  assert_json_field "$scope_diff_err" ".reason" "diff_failed"

  # unborn_or_missing_base (repo without main/master) & merge_base_unavailable (orphan branch alongside main)
  local nobase_repo orphan_repo
  nobase_repo=$(make_temp_repo)
  echo "x" > "$nobase_repo/x.txt"
  git -C "$nobase_repo" checkout -b "feat/only" --quiet
  git -C "$nobase_repo" add x.txt && git -C "$nobase_repo" commit -m "init" --quiet
  assert_json_field "$("$STAMP_GATE" security-scope --workspace "$nobase_repo")" ".reason" "unborn_or_missing_base"

  orphan_repo=$(make_temp_repo)
  echo "m" > "$orphan_repo/m.txt"
  git -C "$orphan_repo" add m.txt && git -C "$orphan_repo" commit -m "main" --quiet
  git -C "$orphan_repo" checkout --orphan "feat/orphan" --quiet
  git -C "$orphan_repo" rm -rf . --quiet || true
  echo "o" > "$orphan_repo/o.txt"
  git -C "$orphan_repo" add o.txt && git -C "$orphan_repo" commit -m "orphan" --quiet
  assert_json_field "$("$STAMP_GATE" security-scope --workspace "$orphan_repo")" ".reason" "merge_base_unavailable"
}

test_track_and_quick_fix_stamp_registration() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local unborn_repo
  unborn_repo=$(make_temp_repo)
  git -C "$unborn_repo" checkout -b "feat/unborn-qf" --quiet 2>/dev/null || git -C "$unborn_repo" symbolic-ref HEAD refs/heads/feat/unborn-qf
  "$STAMP_GATE" quick-fix --confidence 0.91 --workspace "$unborn_repo"
  local unborn_state
  unborn_state=$(harness_state_dir "$unborn_repo")
  assert_json_field "$unborn_state/track.json" ".track" "quick_fix"
  assert_json_field "$unborn_state/track.json" ".recordedHeadOid" "UNBORN"
  local unborn_track
  unborn_track=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.get_branch_track(Path(sys.argv[2])))' "$REPO_ROOT/scripts/lib" "$unborn_repo")
  assert_eq "quick_fix" "$unborn_track" "UNBORN recordedHeadOid must resolve valid track"

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/track-test" --quiet

  echo "v1" > "$repo/app.py"
  git -C "$repo" add app.py
  git -C "$repo" commit -m "feat: c1" --quiet
  local c1_oid state_dir
  c1_oid=$(git -C "$repo" rev-parse HEAD)
  state_dir=$(harness_state_dir "$repo")

  # 1. quick-fix shortcut with confidence
  "$STAMP_GATE" quick-fix --confidence 0.95 --workspace "$repo"
  [ -f "$state_dir/track.json" ] || { echo "Expected track.json after quick-fix" >&2; return 1; }
  assert_json_field "$state_dir/track.json" ".track" "quick_fix"
  assert_json_field "$state_dir/track.json" ".confidence" "0.95"
  assert_json_field "$state_dir/track.json" ".branch" "feat/track-test"
  assert_json_field "$state_dir/track.json" ".recordedHeadOid" "$c1_oid"

  # Ancestor commit keeps track valid
  echo "v2" > "$repo/app.py"
  git -C "$repo" add app.py
  git -C "$repo" commit -m "feat: c2" --quiet
  local c2_oid track_val
  c2_oid=$(git -C "$repo" rev-parse HEAD)
  track_val=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.get_branch_track(Path(sys.argv[2])))' "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "quick_fix" "$track_val" "Descendant commit must preserve ancestor track.json"

  # 2. track --class small_change without confidence
  "$STAMP_GATE" track --class small_change --workspace "$repo"
  assert_json_field "$state_dir/track.json" ".track" "small_change"
  assert_json_field "$state_dir/track.json" ".confidence" "null"
  assert_json_field "$state_dir/track.json" ".recordedHeadOid" "$c2_oid"
  track_val=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.get_branch_track(Path(sys.argv[2])))' "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "small_change" "$track_val"

  # 3. Invalid --class bogus and invalid confidence values must exit 1 and preserve valid track.json
  local snap_track rc_bad=0
  snap_track=$(cat "$state_dir/track.json")
  "$STAMP_GATE" track --class bogus --workspace "$repo" >/dev/null 2>&1 || rc_bad=$?
  assert_eq "1" "$rc_bad" "Invalid track --class bogus must exit 1"
  rc_bad=0
  "$STAMP_GATE" quick-fix --confidence 1.5 --workspace "$repo" >/dev/null 2>&1 || rc_bad=$?
  assert_eq "1" "$rc_bad" "Out-of-range confidence > 1.0 must exit 1"
  rc_bad=0
  "$STAMP_GATE" quick-fix --confidence -0.1 --workspace "$repo" >/dev/null 2>&1 || rc_bad=$?
  assert_eq "1" "$rc_bad" "Negative confidence must exit 1"
  rc_bad=0
  "$STAMP_GATE" quick-fix --confidence abc --workspace "$repo" >/dev/null 2>&1 || rc_bad=$?
  assert_eq "1" "$rc_bad" "Non-numeric confidence must exit 1"
  assert_eq "$snap_track" "$(cat "$state_dir/track.json")" "Failed track calls must preserve existing track.json"

  # 4. Reused branch slug with non-ancestor recordedHeadOid must cause get_branch_track to ignore stale track.json
  git -C "$repo" checkout main --quiet
  git -C "$repo" branch -D "feat/track-test" --quiet
  git -C "$repo" checkout -b "feat/track-test" --quiet
  echo "fresh" > "$repo/fresh.py"
  git -C "$repo" add fresh.py
  git -C "$repo" commit -m "feat: fresh branch same name" --quiet
  track_val=$(python3 -B -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness_core; print(repr(harness_core.get_branch_track(Path(sys.argv[2]))))' "$REPO_ROOT/scripts/lib" "$repo")
  assert_eq "''" "$track_val" "Non-ancestor recordedHeadOid on reused branch slug must be ignored"
}

test_pr_review_stamp_validation_and_override() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  # 1. UNBORN PASS must fail closed
  local unborn_repo rc_unborn=0
  unborn_repo=$(make_temp_repo)
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$unborn_repo" >/dev/null 2>&1 || rc_unborn=$?
  assert_eq "1" "$rc_unborn" "pr-review PASS on UNBORN repo must exit 1"
  [ ! -f "$(harness_state_dir "$unborn_repo")/pr-review-pass.json" ] || { echo "UNBORN PASS must not write pr-review-pass.json" >&2; return 1; }

  local repo state_dir
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/pr-stamp" --quiet

  mkdir -p "$repo/src" "$repo/docs"
  echo "def a(): return 1" > "$repo/src/a.py"
  echo "# Plan" > "$repo/docs/p.md"
  git -C "$repo" add src/a.py docs/p.md
  git -C "$repo" commit -m "feat: add a" --quiet

  state_dir=$(harness_state_dir "$repo")
  local head_oid tree_sha
  head_oid=$(git -C "$repo" rev-parse HEAD)
  tree_sha=$("$STAMP_GATE" tree-sha --workspace "$repo")

  # 2. Reject PASS with non-zero critical or important
  local rc_imp=0 rc_crit=0
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 1 --provider agy-cli --model opus --workspace "$repo" >/dev/null 2>&1 || rc_imp=$?
  assert_eq "1" "$rc_imp" "pr-review PASS with important=1 must fail closed"
  "$STAMP_GATE" pr-review --verdict PASS --critical 1 --important 0 --provider agy-cli --model opus --workspace "$repo" >/dev/null 2>&1 || rc_crit=$?
  assert_eq "1" "$rc_crit" "pr-review PASS with critical=1 must fail closed"
  [ ! -f "$state_dir/pr-review-pass.json" ] || { echo "Rejected PASS must not write pr-review-pass.json" >&2; return 1; }

  # 3. Reject manual PASS without --circuit-breaker-override and non-empty --reason
  local rc_man=0
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider manual --model human --workspace "$repo" >/dev/null 2>&1 || rc_man=$?
  assert_eq "1" "$rc_man" "manual PASS without --circuit-breaker-override must fail closed"
  rc_man=0
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider manual --model human --circuit-breaker-override --workspace "$repo" >/dev/null 2>&1 || rc_man=$?
  assert_eq "1" "$rc_man" "manual PASS without --reason must fail closed"
  rc_man=0
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider manual --model human --reason "approved" --workspace "$repo" >/dev/null 2>&1 || rc_man=$?
  assert_eq "1" "$rc_man" "manual PASS with --reason but without --circuit-breaker-override must fail closed"
  [ ! -f "$state_dir/pr-review-pass.json" ] || { echo "Rejected manual PASS must not write pr-review-pass.json" >&2; return 1; }

  # 4. Valid agy-cli PASS writes pr-review-pass.json bound to codeTreeSha
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --effort high --plan docs/p.md --allow-file ./src/a.py --workspace "$repo"
  stamp_mutation_pass "$repo"
  [ -f "$state_dir/pr-review-pass.json" ] || { echo "Expected pr-review-pass.json" >&2; return 1; }
  assert_json_field "$state_dir/pr-review-pass.json" ".gate" "pr-review"
  assert_json_field "$state_dir/pr-review-pass.json" ".verdict" "PASS"
  assert_json_field "$state_dir/pr-review-pass.json" ".criticalCount" "0"
  assert_json_field "$state_dir/pr-review-pass.json" ".importantCount" "0"
  assert_json_field "$state_dir/pr-review-pass.json" ".provider" "agy-cli"
  assert_json_field "$state_dir/pr-review-pass.json" ".model" "opus"
  assert_json_field "$state_dir/pr-review-pass.json" ".effort" "high"
  assert_json_field "$state_dir/pr-review-pass.json" ".branch" "feat/pr-stamp"
  assert_json_field "$state_dir/pr-review-pass.json" ".headOid" "$head_oid"
  assert_json_field "$state_dir/pr-review-pass.json" ".codeTreeSha" "$tree_sha"
  assert_json_field "$state_dir/pr-review-pass.json" ".plan" "docs/p.md"
  assert_json_field "$state_dir/pr-review-pass.json" ".allowedFiles[0]" "src/a.py"
  assert_json_field "$state_dir/pr-review-pass.json" ".circuitBreakerOverride" "false"
  assert_json_field "$state_dir/pr-review-pass.json" ".overrideReason" ""

  # 5. Tripped breaker rejects PASS without --circuit-breaker-override even for agy-cli; manual PASS with --circuit-breaker-override --reason "approved" clears breaker
  cat << 'EOF' > "$state_dir/pre-pr-review.json"
{
  "status": "circuit_breaker_tripped",
  "kind": "pre-pr",
  "completedRounds": 2,
  "maxRounds": 2,
  "consecutiveErrors": 3,
  "circuitBreakerTripped": true,
  "latestVerdict": "FAIL",
  "plan": "docs/p.md",
  "allowedFiles": ["src/a.py"],
  "rounds": []
}
EOF
  local rc_tripped_cli=0
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --workspace "$repo" >/dev/null 2>&1 || rc_tripped_cli=$?
  assert_eq "1" "$rc_tripped_cli" "Tripped circuit breaker must reject agy-cli PASS without --circuit-breaker-override"
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider manual --model human --plan docs/p.md --allow-file src/a.py --circuit-breaker-override --reason "approved" --workspace "$repo"
  assert_json_field "$state_dir/pr-review-pass.json" ".provider" "manual"
  assert_json_field "$state_dir/pr-review-pass.json" ".circuitBreakerOverride" "true"
  assert_json_field "$state_dir/pr-review-pass.json" ".overrideReason" "approved"
  assert_json_field "$state_dir/pr-review-pass.json" ".codeTreeSha" "$tree_sha"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".latestVerdict" "PASS"
  assert_json_field "$state_dir/pre-pr-review.json" ".codeTreeSha" "$tree_sha"
}

test_unified_pre_pr_two_round_circuit_breaker_and_non_burning_errors() {
  [ -x "$COMMON_SH" ] || { echo "common.sh missing or not executable" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable" >&2; return 1; }
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo mock_dir mock_review mock_agy prompt_log cli_marker state_dir
  repo=$(make_temp_repo)
  mock_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-prepr-mocks.XXXXXX")
  echo "$mock_dir" >> "$_HARNESS_TEMP_TRACKER"
  mock_review="$mock_dir/mock-review"
  mock_agy="$mock_dir/mock-agy"
  prompt_log="$mock_dir/prompt.log"
  cli_marker="$mock_dir/cli-invoked.marker"

  cat <<'EOF' > "$repo/README.md"
# Repo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Test** | Deneme |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init main" --quiet
  git -C "$repo" checkout -b "feat/pre-pr-engine" --quiet

  mkdir -p "$repo/src" "$repo/tests" "$repo/docs"
  echo "def calc(x): return x + 1" > "$repo/src/a.py"
  echo "assert True" > "$repo/tests/test_a.py"
  echo "# Plan" > "$repo/docs/p.md"
  git -C "$repo" add src/a.py tests/test_a.py docs/p.md
  git -C "$repo" commit -m "feat: initial implementation" --quiet
  state_dir=$(harness_state_dir "$repo")

  # 1. Non-burning errors: exit 42 (missing agy) -> malformed output (exit 1) -> 3rd consecutive error trips exit 43
  local out_e1 rc_e1=0 out_e2 rc_e2=0 out_e3 rc_e3=0
  set +e
  out_e1=$(PATH="/usr/bin:/bin" HARNESS_AGY_BIN="" "$STAMP_GATE" review --kind pre-pr --plan docs/p.md --allow-file src/a.py --workspace "$repo" 2>/dev/null)
  rc_e1=$?
  set -e
  assert_eq "42" "$rc_e1" "1st agy_unavailable must exit 42 for OpenRouter fallback"
  assert_json_field "$out_e1" ".status" "agy_unavailable"
  assert_json_field "$out_e1" ".provider" "agy"
  assert_json_field "$out_e1" ".fallback" "openrouter"
  assert_json_field "$out_e1" ".openrouterEnv" "HARNESS_OPENROUTER_MODEL_PRE_PR"
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "1"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"

  cat << EOF > "$mock_review"
#!/usr/bin/env bash
cat >/dev/null
echo "Malformed review output without verdict line"
exit 0
EOF
  chmod +x "$mock_review"
  set +e
  out_e2=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --plan docs/p.md --allow-file src/a.py --workspace "$repo" 2>/dev/null)
  rc_e2=$?
  set -e
  assert_eq "1" "$rc_e2" "Malformed output without VERDICT_JSON must exit 1"
  assert_json_field "$out_e2" ".status" "invalid_verdict_output"
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "2"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"

  # 3rd consecutive error (e.g. agy_unavailable) must trip circuit breaker (exit 43)
  cat << EOF > "$mock_agy"
#!/usr/bin/env bash
echo "agy failed" >&2
exit 1
EOF
  chmod +x "$mock_agy"
  set +e
  out_e3=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --kind pre-pr --provider agy --workspace "$repo" 2>/dev/null)
  rc_e3=$?
  set -e
  assert_eq "43" "$rc_e3" "3rd consecutive error must trip circuit breaker with exit 43"
  assert_json_field "$out_e3" ".status" "circuit_breaker_tripped"
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "3"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "true"

  # Reset rounds via pr-review --reset-rounds
  "$STAMP_GATE" pr-review --reset-rounds --workspace "$repo" >/dev/null
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"

  # 2. Dirty working tree exits 1 without invoking CLI, does not auto-stamp, and does not increment completedRounds
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
touch "$cli_marker"
cat >/dev/null
echo 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"ok"}'
exit 0
EOF
  chmod +x "$mock_review"
  echo "# dirty uncommitted change" >> "$repo/src/a.py"
  rm -f "$cli_marker"
  local out_dirty rc_dirty=0
  set +e
  out_dirty=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$repo" 2>/dev/null)
  rc_dirty=$?
  set -e
  assert_eq "1" "$rc_dirty" "Dirty working tree must exit 1"
  assert_json_field "$out_dirty" ".dirtyWorkingTree" "true"
  assert_json_field "$out_dirty" ".stamped" "false"
  [ ! -e "$cli_marker" ] || { echo "Dirty working tree must NOT invoke CLI" >&2; return 1; }
  [ ! -f "$state_dir/pr-review-pass.json" ] || { echo "Dirty working tree must not write pr-review-pass.json" >&2; return 1; }
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "0"
  git -C "$repo" checkout -- src/a.py

  # 3. Clean Round 1 FAIL materializes pre-pr-diff.patch before running CLI, exits 0, writes pre-pr-review-round-1.md
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
touch "$cli_marker"
[ -f "$state_dir/pre-pr-diff.patch" ] || { echo "pre-pr-diff.patch missing before CLI invocation" >&2; exit 9; }
printf '%s\n' "\$*" > "$prompt_log"
echo "Round 1 detailed findings."
echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":0,"importantCount":2,"summary":"r1 issues"}'
exit 0
EOF
  chmod +x "$mock_review"
  local sha_1 out_r1 rc_r1=0
  sha_1=$(git -C "$repo" rev-parse HEAD)
  out_r1=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --plan docs/p.md --allow-file src/a.py --auto-stamp --workspace "$repo") || rc_r1=$?
  assert_eq "0" "$rc_r1" "Clean Round 1 FAIL must exit 0 (Round 2 still available)"
  assert_json_field "$out_r1" ".status" "ok"
  assert_json_field "$out_r1" ".round" "1"
  assert_json_field "$out_r1" ".mode" "full"
  assert_json_field "$out_r1" ".verdict" "FAIL"
  assert_json_field "$out_r1" ".criticalCount" "0"
  assert_json_field "$out_r1" ".importantCount" "2"
  assert_json_field "$out_r1" ".stamped" "false"
  [ -f "$state_dir/pre-pr-diff.patch" ] || { echo "Expected pre-pr-diff.patch" >&2; return 1; }
  assert_contains "$(cat "$state_dir/pre-pr-diff.patch")" "src/a.py"
  [ -f "$state_dir/pre-pr-review-round-1.md" ] || { echo "Expected pre-pr-review-round-1.md" >&2; return 1; }
  assert_contains "$(cat "$prompt_log")" "pre-pr-diff.patch"
  assert_contains "$(cat "$prompt_log")" "docs/p.md"
  assert_contains "$(cat "$prompt_log")" "src/a.py"
  assert_contains "$(cat "$prompt_log")" "REMEDIATION:"
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "1"
  assert_json_field "$state_dir/pre-pr-review.json" ".consecutiveErrors" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"
  assert_json_field "$state_dir/pre-pr-review.json" ".latestVerdict" "FAIL"
  assert_json_field "$state_dir/pre-pr-review.json" ".plan" "docs/p.md"
  assert_json_field "$state_dir/pre-pr-review.json" ".allowedFiles[0]" "src/a.py"
  assert_json_field "$state_dir/pre-pr-review.json" ".rounds[0].headOid" "$sha_1"
  [ ! -f "$state_dir/pr-review-pass.json" ] || { echo "Round 1 FAIL must not stamp pr-review-pass.json" >&2; return 1; }

  # 4. Re-running --kind pre-pr on exact same codeTreeSha exits 1 without invoking CLI and keeps completedRounds == 1
  rm -f "$cli_marker"
  local rc_same=0
  set +e
  HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$repo" >/dev/null 2>&1
  rc_same=$?
  set -e
  assert_eq "1" "$rc_same" "Re-running pre-pr on unchanged codeTreeSha after Round 1 must exit 1"
  [ ! -e "$cli_marker" ] || { echo "Unchanged codeTreeSha guard must not invoke CLI" >&2; return 1; }
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "1"

  # 5. Commit fix (SHA_2) with --allow-file tests/new_test.py -> Round 2 Regression Mode -> union allowedFiles -> FAIL trips exit 43
  echo "def calc(x): return x + 2" > "$repo/src/a.py"
  echo "assert True" > "$repo/tests/new_test.py"
  git -C "$repo" add src/a.py tests/new_test.py
  git -C "$repo" commit -m "fix: batch fix for round 1" --quiet

  cat << EOF > "$mock_review"
#!/usr/bin/env bash
touch "$cli_marker"
[ -f "$state_dir/pre-pr-fix-diff.patch" ] || { echo "pre-pr-fix-diff.patch missing before Round 2 CLI" >&2; exit 9; }
printf '%s\n' "\$*" > "$prompt_log"
echo "Round 2 regression check."
echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":0,"importantCount":1,"summary":"r2 remaining issue"}'
exit 0
EOF
  chmod +x "$mock_review"
  local out_r2 rc_r2=0
  set +e
  out_r2=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --allow-file tests/new_test.py --auto-stamp --workspace "$repo" 2>/dev/null)
  rc_r2=$?
  set -e
  assert_eq "43" "$rc_r2" "Round 2 FAIL must trip circuit breaker with exit 43"
  assert_json_field "$out_r2" ".status" "circuit_breaker_tripped"
  assert_json_field "$out_r2" ".round" "2"
  assert_json_field "$out_r2" ".mode" "regression"
  assert_json_field "$out_r2" ".circuitBreakerTripped" "true"
  assert_json_field "$out_r2" ".completedRounds" "2"
  [ -f "$state_dir/pre-pr-fix-diff.patch" ] || { echo "Expected pre-pr-fix-diff.patch" >&2; return 1; }
  assert_contains "$(cat "$state_dir/pre-pr-fix-diff.patch")" "tests/new_test.py"
  [ -f "$state_dir/pre-pr-review-round-2.md" ] || { echo "Expected pre-pr-review-round-2.md" >&2; return 1; }
  assert_contains "$(cat "$prompt_log")" "pre-pr-review-round-1.md"
  assert_contains "$(cat "$prompt_log")" "pre-pr-fix-diff.patch"
  assert_json_field "$state_dir/pre-pr-review.json" ".plan" "docs/p.md"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "true"
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "2"
  jq -e '.allowedFiles == ["src/a.py", "tests/new_test.py"]' "$state_dir/pre-pr-review.json" >/dev/null || {
    echo "Expected unioned allowedFiles [src/a.py, tests/new_test.py], got: $(jq -c '.allowedFiles' "$state_dir/pre-pr-review.json")" >&2
    return 1
  }

  # 6. Attempting Round 3 immediately exits 43 without invoking HARNESS_AGY_BIN
  rm -f "$cli_marker"
  local out_r3 rc_r3=0
  set +e
  out_r3=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$repo" 2>/dev/null)
  rc_r3=$?
  set -e
  assert_eq "43" "$rc_r3" "Round 3 attempt after tripped breaker must exit 43"
  assert_json_field "$out_r3" ".status" "circuit_breaker_tripped"
  [ ! -e "$cli_marker" ] || { echo "Tripped circuit breaker must NOT invoke HARNESS_AGY_BIN" >&2; return 1; }

  # 7. --reset-rounds + (a) Round 1 PASS -> new commit (SHA_3) starts fresh Round 1 cycle; (b) non-ancestor amend resets to fresh Round 1
  "$STAMP_GATE" pr-review --reset-rounds --workspace "$repo" >/dev/null
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "0"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"

  cat << EOF > "$mock_review"
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$prompt_log"
echo 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"clean"}'
exit 0
EOF
  chmod +x "$mock_review"
  local out_pass1
  out_pass1=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --plan docs/p.md --allow-file src/a.py --auto-stamp --workspace "$repo")
  assert_json_field "$out_pass1" ".stamped" "true"
  assert_json_field "$out_pass1" ".completedRounds" "1"
  assert_json_field "$state_dir/pr-review-pass.json" ".codeTreeSha" "$("$STAMP_GATE" tree-sha --workspace "$repo")"

  # 7(a) New commit (SHA_3) after PASS starts a fresh Round 1 cycle (FAIL returns 0 with round=1 mode=full, not Round 2 exit 43)
  echo "def calc(x): return x + 3" > "$repo/src/a.py"
  git -C "$repo" add src/a.py
  git -C "$repo" commit -m "feat: sha3 post-pass commit" --quiet
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$prompt_log"
echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":0,"importantCount":1,"summary":"fresh cycle r1 fail"}'
exit 0
EOF
  chmod +x "$mock_review"
  local out_sha3 rc_sha3=0
  out_sha3=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$repo") || rc_sha3=$?
  assert_eq "0" "$rc_sha3" "Post-PASS new commit must start fresh Round 1 cycle (not Round 2)"
  assert_json_field "$out_sha3" ".round" "1"
  assert_json_field "$out_sha3" ".mode" "full"
  assert_json_field "$out_sha3" ".completedRounds" "1"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"

  # 7(b) git commit --amend on same mergeBaseOid does NOT reset breaker; it advances to Round 2 Regression Mode
  echo "def calc(x): return x + 4" > "$repo/src/a.py"
  git -C "$repo" add src/a.py
  git -C "$repo" commit --amend -m "feat: amended sha3" --quiet
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
touch "$cli_marker"
printf '%s\n' "\$*" > "$prompt_log"
echo 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"r2 pass after amend"}'
exit 0
EOF
  chmod +x "$mock_review"
  local out_amend
  out_amend=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$repo")
  assert_json_field "$out_amend" ".round" "2"
  assert_json_field "$out_amend" ".mode" "regression"
  assert_json_field "$out_amend" ".completedRounds" "2"
  assert_json_field "$out_amend" ".stamped" "true"
  assert_json_field "$state_dir/pr-review-pass.json" ".codeTreeSha" "$("$STAMP_GATE" tree-sha --workspace "$repo")"

  # Re-running review --kind pre-pr on identical codeTreeSha after Round 2 PASS returns cached PASS (exit 0), not exit 43
  rm -f "$cli_marker"
  local out_r2_cached rc_r2_cached=0
  out_r2_cached=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$repo") || rc_r2_cached=$?
  assert_eq "0" "$rc_r2_cached" "Re-run after Round 2 PASS on unchanged tree must exit 0 (not trip exit 43)"
  assert_json_field "$out_r2_cached" ".cached" "true"
  assert_json_field "$out_r2_cached" ".circuitBreakerTripped" "false"
  assert_json_field "$state_dir/pre-pr-review.json" ".circuitBreakerTripped" "false"
  [ ! -e "$cli_marker" ] || { echo "Cached Round 2 PASS must NOT invoke CLI" >&2; return 1; }

  # 7(c) Genuine upstream rebase (mergeBaseOid changes) resets once (rebaseResets == 1) to Round 1 Full Mode
  echo "def calc(x): return x + 5" > "$repo/src/a.py"
  git -C "$repo" add src/a.py
  git -C "$repo" commit -m "feat: sha5 before rebase" --quiet
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$prompt_log"
echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":0,"importantCount":1,"summary":"r1 fail pre-rebase"}'
exit 0
EOF
  chmod +x "$mock_review"
  HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$repo" >/dev/null
  assert_json_field "$state_dir/pre-pr-review.json" ".completedRounds" "1"

  git -C "$repo" checkout main --quiet
  echo "upstream" > "$repo/UPSTREAM.txt"
  git -C "$repo" add UPSTREAM.txt
  git -C "$repo" commit -m "chore: advance main" --quiet
  git -C "$repo" checkout feat/pre-pr-engine --quiet
  git -C "$repo" rebase main --quiet

  local out_rebase1
  out_rebase1=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$repo")
  assert_json_field "$out_rebase1" ".round" "1"
  assert_json_field "$out_rebase1" ".mode" "full"
  assert_json_field "$state_dir/pre-pr-review.json" ".rebaseResets" "1"

  # A second mergeBaseOid advance without passing does NOT reset again (rebaseResets capped at 1 -> advances to Round 2)
  git -C "$repo" checkout main --quiet
  echo "upstream2" > "$repo/UPSTREAM.txt"
  git -C "$repo" add UPSTREAM.txt
  git -C "$repo" commit -m "chore: advance main again" --quiet
  git -C "$repo" checkout feat/pre-pr-engine --quiet
  git -C "$repo" rebase main --quiet

  local out_rebase2 rc_rebase2=0
  set +e
  out_rebase2=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$repo" 2>/dev/null)
  rc_rebase2=$?
  set -e
  assert_eq "43" "$rc_rebase2" "Second rebase without PASS must advance to Round 2 and trip exit 43 on FAIL"
  assert_json_field "$out_rebase2" ".round" "2"
  assert_json_field "$out_rebase2" ".mode" "regression"

  # 7(d) Diff materialization failure fails closed (exit 1, stamped=false) without invoking CLI
  "$STAMP_GATE" pr-review --reset-rounds --workspace "$repo" >/dev/null
  local fake_git_dir real_git out_bad_diff rc_bad_diff=0
  fake_git_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-fake-git.XXXXXX")
  echo "$fake_git_dir" >> "$_HARNESS_TEMP_TRACKER"
  real_git=$(command -v git)
  cat << EOF > "$fake_git_dir/git"
#!/usr/bin/env bash
for arg in "\$@"; do
  if [ "\$arg" = "--name-status" ]; then
    exit 128
  fi
done
exec "$real_git" "\$@"
EOF
  chmod +x "$fake_git_dir/git"
  rm -f "$cli_marker"
  set +e
  out_bad_diff=$(PATH="$fake_git_dir:$PATH" HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$repo" 2>/dev/null)
  rc_bad_diff=$?
  set -e
  assert_eq "1" "$rc_bad_diff" "Diff materialization failure must exit 1 fail-closed"
  assert_json_field "$out_bad_diff" ".stamped" "false"
  [ ! -e "$cli_marker" ] || { echo "Diff materialization failure must NOT invoke CLI" >&2; return 1; }

  # 8. --reset-rounds flag on review --kind pre-pr + explicit --provider agy + docs-only N/A TDD + _extract_verdict_json normalization
  cat << EOF > "$mock_agy"
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$prompt_log"
echo 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"agy fallback pass"}'
exit 0
EOF
  chmod +x "$mock_agy"
  local out_agy_prepr
  out_agy_prepr=$(HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --kind pre-pr --provider agy --reset-rounds --auto-stamp --workspace "$repo")
  assert_json_field "$out_agy_prepr" ".status" "ok"
  assert_json_field "$out_agy_prepr" ".provider" "agy-cli"
  assert_json_field "$out_agy_prepr" ".model" "gemini-4-carbon-high"
  assert_json_field "$out_agy_prepr" ".round" "1"
  assert_json_field "$out_agy_prepr" ".stamped" "true"
  assert_json_field "$state_dir/pr-review-pass.json" ".provider" "agy-cli"

  # Docs-only branch uses N/A for TDD section in pre-pr prompt
  local docs_repo docs_prompt_log
  docs_repo=$(make_temp_repo)
  docs_prompt_log="$mock_dir/docs-prompt.log"
  echo "# Init" > "$docs_repo/README.md"
  git -C "$docs_repo" add README.md
  git -C "$docs_repo" commit -m "init" --quiet
  git -C "$docs_repo" checkout -b "docs/readme-only" --quiet
  printf '\nUpdate\n' >> "$docs_repo/README.md"
  git -C "$docs_repo" add README.md
  git -C "$docs_repo" commit -m "docs: update readme" --quiet
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$docs_prompt_log"
echo 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"docs ok"}'
exit 0
EOF
  chmod +x "$mock_review"
  local out_docs
  out_docs=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --auto-stamp --workspace "$docs_repo")
  assert_json_field "$out_docs" ".stamped" "true"
  assert_contains "$(cat "$docs_prompt_log")" "N/A"
  assert_contains "$(cat "$docs_prompt_log")" "EXCLUDE Walkthrough"

  # 9. Round 2 FAIL (exit 43) -> manual --circuit-breaker-override PASS -> new commit SHA_3 runs fresh Round 1 (not exit 43)
  local ov_repo ov_state
  ov_repo=$(make_temp_repo)
  echo "# Repo" > "$ov_repo/README.md"
  git -C "$ov_repo" add README.md
  git -C "$ov_repo" commit -m "init" --quiet
  git -C "$ov_repo" checkout -b "feat/override-cycle" --quiet
  mkdir -p "$ov_repo/src"
  echo "v = 1" > "$ov_repo/src/x.py"
  git -C "$ov_repo" add src/x.py
  git -C "$ov_repo" commit -m "feat: r1" --quiet
  ov_state=$(harness_state_dir "$ov_repo")

  cat << 'EOF' > "$mock_review"
#!/usr/bin/env bash
cat >/dev/null
echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":0,"importantCount":1,"summary":"fail"}'
exit 0
EOF
  chmod +x "$mock_review"
  HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --plan docs/p.md --allow-file src/x.py --workspace "$ov_repo" >/dev/null
  echo "v = 2" > "$ov_repo/src/x.py"
  git -C "$ov_repo" add src/x.py
  git -C "$ov_repo" commit -m "fix: r2" --quiet
  local rc_ov_r2=0
  set +e
  HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$ov_repo" >/dev/null 2>&1
  rc_ov_r2=$?
  set -e
  assert_eq "43" "$rc_ov_r2" "Round 2 FAIL before override must exit 43"

  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider manual --model human --plan docs/p.md --allow-file src/x.py --circuit-breaker-override --reason "approved" --workspace "$ov_repo"
  assert_json_field "$ov_state/pre-pr-review.json" ".circuitBreakerTripped" "false"
  assert_json_field "$ov_state/pre-pr-review.json" ".latestVerdict" "PASS"

  echo "v = 3" > "$ov_repo/src/x.py"
  git -C "$ov_repo" add src/x.py
  git -C "$ov_repo" commit -m "feat: sha3 after manual override" --quiet
  local out_after_ov rc_after_ov=0
  out_after_ov=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --kind pre-pr --workspace "$ov_repo") || rc_after_ov=$?
  assert_eq "0" "$rc_after_ov" "New commit after manual override PASS must start fresh Round 1 instead of exiting 43"
  assert_json_field "$out_after_ov" ".round" "1"
  assert_json_field "$out_after_ov" ".mode" "full"
  assert_json_field "$out_after_ov" ".completedRounds" "1"
  assert_json_field "$ov_state/pre-pr-review.json" ".circuitBreakerTripped" "false"

  # _extract_verdict_json accepts criticalCount/importantCount and criticalGaps/importantGaps and normalizes both
  python3 -B - "$REPO_ROOT/scripts/lib" << 'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import harness_core

v1 = harness_core._extract_verdict_json('VERDICT_JSON: {"verdict":"FAIL","criticalCount":1,"importantCount":2,"summary":"c"}')
assert v1 is not None and v1["criticalCount"] == 1 and v1["criticalGaps"] == 1 and v1["importantCount"] == 2 and v1["importantGaps"] == 2
v2 = harness_core._extract_verdict_json('VERDICT_JSON: {"verdict":"FAIL","criticalGaps":0,"importantGaps":3,"summary":"g"}')
assert v2 is not None and v2["criticalCount"] == 0 and v2["criticalGaps"] == 0 and v2["importantCount"] == 3 and v2["importantGaps"] == 3
assert harness_core._extract_verdict_json('VERDICT_JSON: {"verdict":"PASS","criticalCount":1,"importantCount":0,"summary":"bad"}') is None
PYEOF
}

test_external_review_prompts_align_markdown_glossary_exemptions() {
  python3 -B - "$REPO_ROOT/scripts/lib" << 'PYEOF'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import harness_core

ws = Path(".")
pre_pr_prompt = harness_core._build_pre_pr_review_prompt(ws, round_num=1)
spec_prompt = harness_core._build_external_review_prompt(ws, "spec-plan", targets=["docs/superpowers/specs/s.md"])

for label, prompt in (("pre-pr", pre_pr_prompt), ("spec-plan", spec_prompt)):
    for required in (
        "README.md",
        "docs/**/*.md",
        "docs/canon/glossary.md",
        "docs/parking-lot.md",
        "docs/walkthroughs/*",
        "PRODUCT.md",
        "DESIGN.md",
        ".impeccable/**",
    ):
        assert required in prompt, f"{label} prompt missing glossary scope/exemption token: {required}"
assert len(pre_pr_prompt.encode("utf-8")) < 4096, "pre-pr prompt must stay < 4 KB"
PYEOF
}

test_spec_plan_two_round_regression_convergence_and_reset() {
  export HARNESS_DISABLE_DAEMON=1
  # shellcheck source=/dev/null
  source "$COMMON_SH"

  local repo mock_dir mock_review prompt_log cli_marker state_dir
  repo=$(make_temp_repo)
  mock_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-spec-2r.XXXXXX")
  echo "$mock_dir" >> "$_HARNESS_TEMP_TRACKER"
  mock_review="$mock_dir/agy"
  prompt_log="$mock_dir/prompt.log"
  cli_marker="$mock_dir/cli-invoked"

  mkdir -p "$repo/docs/superpowers/specs" "$repo/docs/superpowers/plans"
  echo "# Spec v1" > "$repo/docs/superpowers/specs/s.md"
  echo "# Plan v1" > "$repo/docs/superpowers/plans/p.md"
  git -C "$repo" add .
  git -C "$repo" commit -m "docs: draft spec and plan" --quiet
  state_dir=$(harness_state_dir "$repo")

  # 1. Round 1 FULL AUDIT MODE -> FAIL
  cat << EOF > "$mock_review"
#!/usr/bin/env bash
touch "$cli_marker"
printf '%s\n' "\$*" > "$prompt_log"
echo "## Important"
echo "- docs/superpowers/specs/s.md:1 missing rollback rule"
echo 'VERDICT_JSON: {"verdict":"FAIL","criticalGaps":0,"importantGaps":1,"summary":"missing rollback rule"}'
exit 0
EOF
  chmod +x "$mock_review"

  local out_r1
  out_r1=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --target "docs/superpowers/specs/s.md" --target "docs/superpowers/plans/p.md")
  assert_json_field "$out_r1" ".status" "ok"
  assert_json_field "$out_r1" ".round" "1"
  assert_json_field "$out_r1" ".mode" "full"
  assert_json_field "$out_r1" ".completedRounds" "1"
  assert_json_field "$out_r1" ".maxRounds" "2"
  assert_json_field "$out_r1" ".circuitBreakerTripped" "false"
  assert_json_field "$out_r1" ".verdict" "FAIL"
  [ -f "$state_dir/spec-plan-review-round-1.md" ] || { echo "Expected spec-plan-review-round-1.md" >&2; return 1; }
  assert_not_contains "$(cat "$prompt_log")" "REGRESSION-ONLY MODE"

  # 2. Missing agy (exit 42) between Round 1 and Round 2 must NOT burn Round 2
  local rc_42=0
  PATH="/usr/bin:/bin" HARNESS_AGY_BIN="" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --target "docs/superpowers/plans/p.md" --target "docs/superpowers/specs/s.md" >/dev/null 2>&1 || rc_42=$?
  assert_eq "42" "$rc_42"
  assert_json_field "$state_dir/spec-plan-review.json" ".completedRounds" "1"

  # 3. Same targets (even reordered, with uncommitted edits) automatically enter Round 2 REGRESSION-ONLY MODE -> FAIL trips exit 43
  echo "# Spec v2" > "$repo/docs/superpowers/specs/s.md"
  local out_r2_fail rc_r2_fail=0
  out_r2_fail=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --target "docs/superpowers/plans/p.md" --target "docs/superpowers/specs/s.md" 2>/dev/null) || rc_r2_fail=$?
  assert_eq "43" "$rc_r2_fail" "Round 2 spec-plan FAIL must exit 43 to stop automated loops"
  assert_json_field "$out_r2_fail" ".status" "circuit_breaker_tripped"
  assert_json_field "$out_r2_fail" ".round" "2"
  assert_json_field "$out_r2_fail" ".mode" "regression"
  assert_json_field "$out_r2_fail" ".completedRounds" "2"
  assert_json_field "$out_r2_fail" ".circuitBreakerTripped" "true"
  assert_contains "$(cat "$prompt_log")" "REGRESSION-ONLY MODE"
  assert_contains "$(cat "$prompt_log")" "spec-plan-review-round-1.md"

  # 4. 3rd call on same targets stays tripped (exit 43) without invoking CLI
  rm -f "$cli_marker"
  local out_r3 rc_r3=0
  out_r3=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --target "docs/superpowers/specs/s.md" --target "docs/superpowers/plans/p.md" 2>/dev/null) || rc_r3=$?
  assert_eq "43" "$rc_r3" "3rd call without --reset-rounds must stay tripped with exit 43"
  [ ! -e "$cli_marker" ] || { echo "Tripped spec-plan breaker must NOT invoke CLI" >&2; return 1; }

  # 5. --reset-rounds clears state and runs fresh Round 1 -> FAIL, then Round 2 PASS converges cleanly
  local out_reset_r1
  out_reset_r1=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --reset-rounds --target "docs/superpowers/specs/s.md" --target "docs/superpowers/plans/p.md")
  assert_json_field "$out_reset_r1" ".round" "1"
  assert_json_field "$out_reset_r1" ".mode" "full"
  assert_json_field "$out_reset_r1" ".circuitBreakerTripped" "false"

  cat << EOF > "$mock_review"
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$prompt_log"
echo 'VERDICT_JSON: {"verdict":"PASS","criticalGaps":0,"importantGaps":0,"summary":"all round 1 findings closed"}'
exit 0
EOF
  chmod +x "$mock_review"

  local out_r2_pass
  out_r2_pass=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --target "docs/superpowers/specs/s.md" --target "docs/superpowers/plans/p.md")
  assert_json_field "$out_r2_pass" ".status" "ok"
  assert_json_field "$out_r2_pass" ".round" "2"
  assert_json_field "$out_r2_pass" ".mode" "regression"
  assert_json_field "$out_r2_pass" ".verdict" "PASS"
  assert_json_field "$out_r2_pass" ".circuitBreakerTripped" "false"
  assert_contains "$(cat "$prompt_log")" "REGRESSION-ONLY MODE"

  # 6. Switching to a different target set automatically starts at Round 1 full mode
  echo "# Other spec" > "$repo/docs/superpowers/specs/other.md"
  local out_new_target
  out_new_target=$(HARNESS_AGY_BIN="$mock_review" "$STAMP_GATE" review --workspace "$repo" --kind spec-plan \
    --target "docs/superpowers/specs/other.md")
  assert_json_field "$out_new_target" ".round" "1"
  assert_json_field "$out_new_target" ".mode" "full"
  assert_not_contains "$(cat "$prompt_log")" "REGRESSION-ONLY MODE"
}

run_tests "$@"
