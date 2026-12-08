#!/usr/bin/env bash
# Alps CC Harness - SessionStart & PreToolUse (pre-edit-guard) Hook Tests
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

SESSION_START="$REPO_ROOT/scripts/hooks/session-start.sh"
PRE_EDIT_GUARD="$REPO_ROOT/scripts/hooks/pre-edit-guard.sh"
PRE_SUBAGENT_GUARD="$REPO_ROOT/scripts/hooks/pre-subagent-guard.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

test_session_start_injects_status_and_respects_harness_ignore() {
  [ -x "$SESSION_START" ] || { echo "session-start.sh missing or not executable: $SESSION_START" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  git -C "$repo" checkout -b "feature/auth-service" --quiet

  # 1. Normal session start with missing canon and missing graphify
  local payload
  payload=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}')
  local out
  out=$(printf '%s' "$payload" | "$SESSION_START")

  # Verify nested protojson schema: .injectSteps[0].systemMessage.systemMessage
  local msg
  msg=$(printf '%s' "$out" | jq -r '.injectSteps[0].systemMessage.systemMessage // empty')
  [ -n "$msg" ] || { echo "Expected nested .injectSteps[0].systemMessage.systemMessage to be non-empty, got: $out" >&2; return 1; }

  assert_contains "$msg" "feature/auth-service" "Must contain active branch name"
  assert_contains "$msg" "glossary.md: missing" "Must report glossary missing"
  assert_contains "$msg" "flows.md: missing" "Must report flows missing"
  assert_contains "$msg" "lessons.md: missing" "Must report lessons missing"
  assert_contains "$msg" "Graphify Status: missing" "Must report graphify status"
  assert_contains "$msg" "run-quiet.sh" "Must mention run-quiet protocol"
  assert_contains "$msg" "jev" "Must mention jev protocol"

  # 2. Present canon files and graphify
  mkdir -p "$repo/docs/canon" "$repo/graphify-out"
  echo "# Glossary" > "$repo/docs/canon/glossary.md"
  echo "# Flows" > "$repo/docs/canon/flows.md"
  echo "# Lessons" > "$repo/docs/canon/lessons.md"
  echo '{"nodes":[],"edges":[]}' > "$repo/graphify-out/graph.json"

  out=$(printf '%s' "$payload" | "$SESSION_START")
  msg=$(printf '%s' "$out" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg" "glossary.md: present" "Must report glossary present"
  assert_contains "$msg" "flows.md: present" "Must report flows present"
  assert_contains "$msg" "lessons.md: present" "Must report lessons present"
  assert_contains "$msg" "Graphify Status: present" "Must report graphify present"

  # 2b. Active modelName in HOOK_INPUT is surfaced with classified Gemini 4 / Orchestrator family
  local model_payload model_out model_msg
  model_payload=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], modelName: "gemini-4-carbon-high"}')
  model_out=$(printf '%s' "$model_payload" | "$SESSION_START")
  model_msg=$(printf '%s' "$model_out" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$model_msg" "Active Session Model: gemini-4-carbon-high (family: carbon)" "SessionStart must surface active modelName and family"

  # 3. Test missing CLI warning via HARNESS_CHECK_BINS
  local warned_out
  warned_out=$(printf '%s' "$payload" | HARNESS_CHECK_BINS="nonexistent_harness_binary_123" "$SESSION_START")
  local warned_msg
  warned_msg=$(printf '%s' "$warned_out" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$warned_msg" "nonexistent_harness_binary_123" "Must warn about missing required binary"
  assert_contains "$warned_msg" "harness-doctor.sh" "Must suggest harness-doctor.sh"

  # 4. Respect .harness-ignore -> returns {}
  touch "$repo/.harness-ignore"
  local ignored_out
  ignored_out=$(printf '%s' "$payload" | "$SESSION_START")
  assert_eq "{}" "$ignored_out" "Must return {} immediately when .harness-ignore is present"
}

test_main_branch_blocks_src_edit_but_allows_spec_and_canon_draft() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # Branch is main with commit HEAD
  # (a) src/Order.cs write_file -> deny
  local p_src
  p_src=$(jq -nc --arg ws "$repo" --arg path "$repo/src/Order.cs" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "public class Order {}"}}')
  local out_src
  out_src=$(printf '%s' "$p_src" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_src" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Direct src write on main must be denied"

  # (b) src/Order.cs edit_file -> deny
  local p_edit
  p_edit=$(jq -nc --arg ws "$repo" --arg path "src/Order.cs" \
    '{cwd: $ws, tool_name: "Edit", tool_input: {file_path: $path, new_string: "public class Order {}"}}')
  local out_edit
  out_edit=$(printf '%s' "$p_edit" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_edit" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Direct src edit on main must be denied"

  # (c) docs/superpowers/specs/2026-11-12-x.md with glossary -> allow
  local valid_spec_content
  valid_spec_content=$(cat << 'EOF'
# Feature Spec

Some spec content.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Clean Arch | Temiz Mimari |
EOF
)
  local p_spec
  p_spec=$(jq -nc --arg ws "$repo" --arg path "$repo/docs/superpowers/specs/2026-11-12-x.md" --arg content "$valid_spec_content" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_spec
  out_spec=$(printf '%s' "$p_spec" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_spec" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Spec drafting on main with glossary must be allowed"

  # (d) docs/canon/glossary.md draft on main -> allow
  local p_glossary
  p_glossary=$(jq -nc --arg ws "$repo" --arg path "docs/canon/glossary.md" --arg content "# Domain Glossary" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_glossary
  out_glossary=$(printf '%s' "$p_glossary" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_glossary" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Canon glossary draft on main must be allowed"

  # (e) docs/canon/flows.md with glossary -> allow
  local valid_flows_content
  valid_flows_content=$(cat << 'EOF'
# Business Flows

Flow details.

## Technical Glossary

| Term | Description |
| :--- | :--- |
| Saga | Distributed transaction |
EOF
)
  local p_flows
  p_flows=$(jq -nc --arg ws "$repo" --arg path "docs/canon/flows.md" --arg content "$valid_flows_content" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_flows
  out_flows=$(printf '%s' "$p_flows" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_flows" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Canon flows draft on main with glossary must be allowed"

  # (f) Unborn repo on main without any commits should not block initial files
  local unborn_repo
  unborn_repo=$(make_temp_repo)
  local p_unborn
  p_unborn=$(jq -nc --arg ws "$unborn_repo" --arg path "src/Program.cs" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "class Program {}"}}')
  local out_unborn
  out_unborn=$(printf '%s' "$p_unborn" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_unborn" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Unborn repo without commits must not be locked by Rule 1"
}

test_write_file_requires_non_empty_technical_glossary() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feature/doc-updates" --quiet

  # (a) Plan file without any glossary -> deny
  local no_glossary_content
  no_glossary_content=$(cat << 'EOF'
# Implementation Plan

Task details without glossary.
EOF
)
  local p1
  p1=$(jq -nc --arg ws "$repo" --arg path "docs/superpowers/plans/2026-11-12-plan.md" --arg content "$no_glossary_content" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out1
  out1=$(printf '%s' "$p1" | "$PRE_EDIT_GUARD")
  assert_json_field "$out1" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Plan without glossary must be denied"

  # (b) Plan file with ONLY empty heading ## Teknik Terimler Sözlüğü (no terms) -> deny (Review Focus #3)
  local empty_heading_content
  empty_heading_content=$(cat << 'EOF'
# Implementation Plan

Task details.

## Teknik Terimler Sözlüğü
EOF
)
  local p2
  p2=$(jq -nc --arg ws "$repo" --arg path "docs/superpowers/plans/2026-11-12-plan.md" --arg content "$empty_heading_content" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out2
  out2=$(printf '%s' "$p2" | "$PRE_EDIT_GUARD")
  assert_json_field "$out2" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Empty glossary heading must be denied"

  # (c) Plan file with valid glossary table -> allow
  local valid_plan_content
  valid_plan_content=$(cat << 'EOF'
# Implementation Plan

Task details.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Idempotency | Aynı işlemin tekrarlanabilirliği |
EOF
)
  local p3
  p3=$(jq -nc --arg ws "$repo" --arg path "docs/superpowers/plans/2026-11-12-plan.md" --arg content "$valid_plan_content" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out3
  out3=$(printf '%s' "$p3" | "$PRE_EDIT_GUARD")
  assert_json_field "$out3" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Plan with valid glossary table must be allowed"

  # (d) README.md without glossary -> deny, with glossary -> allow
  local readme_no_glossary="# Project Overview"
  local p_readme_bad
  p_readme_bad=$(jq -nc --arg ws "$repo" --arg path "README.md" --arg content "$readme_no_glossary" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_readme_bad
  out_readme_bad=$(printf '%s' "$p_readme_bad" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_readme_bad" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "README.md without glossary must be denied"

  local readme_good
  readme_good=$(cat << 'EOF'
# Project Overview

Introduction.

## Technical Glossary

| Term | Definition |
| :--- | :--- |
| AGY | Antigravity Platform |
EOF
)
  local p_readme_good
  p_readme_good=$(jq -nc --arg ws "$repo" --arg path "README.md" --arg content "$readme_good" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_readme_good
  out_readme_good=$(printf '%s' "$p_readme_good" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_readme_good" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "README.md with glossary must be allowed"

  # (e) Excluded files: docs/canon/glossary.md and docs/parking-lot.md -> allow even without glossary
  local p_canon_glossary
  p_canon_glossary=$(jq -nc --arg ws "$repo" --arg path "docs/canon/glossary.md" --arg content "# Root Glossary" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_canon_glossary
  out_canon_glossary=$(printf '%s' "$p_canon_glossary" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_canon_glossary" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "docs/canon/glossary.md is exempt from self-glossary"

  local p_parking
  p_parking=$(jq -nc --arg ws "$repo" --arg path "docs/parking-lot.md" --arg content "# Parking Lot Notes\n- Deferred item 1" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_parking
  out_parking=$(printf '%s' "$p_parking" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_parking" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "docs/parking-lot.md is exempt from glossary"

  # (g) edit_file on documentation bypasses Rule 2
  local p_edit_doc
  p_edit_doc=$(jq -nc --arg ws "$repo" --arg path "docs/superpowers/plans/2026-11-12-plan.md" --arg rep "Edited section" \
    '{cwd: $ws, tool_name: "Edit", tool_input: {file_path: $path, new_string: $rep}}')
  local out_edit_doc
  out_edit_doc=$(printf '%s' "$p_edit_doc" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_edit_doc" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "edit_file must bypass glossary check"
}

test_dangerous_patterns_blocked_in_production_files() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feature/auth-guard" --quiet

  # (a) Private key block in src/auth.ts -> deny
  local p_key
  p_key=$(jq -nc --arg ws "$repo" --arg path "src/auth.ts" \
    --arg content "-----BEGIN RSA PRIVATE KEY-----
MIIEowIBAAKCAQEA0
-----END RSA PRIVATE KEY-----" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_key
  out_key=$(printf '%s' "$p_key" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_key" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Private key in production file must be denied"

  # (b) eval( in src/auth.ts -> deny
  local p_eval
  p_eval=$(jq -nc --arg ws "$repo" --arg path "src/auth.ts" \
    --arg content "export const run = (code: string) => eval(code);" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_eval
  out_eval=$(printf '%s' "$p_eval" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "eval() in production file must be denied"

  # (c) dangerouslySetInnerHTML in src/Component.tsx -> deny
  local p_danger
  p_danger=$(jq -nc --arg ws "$repo" --arg path "src/Component.tsx" \
    --arg content "<div dangerouslySetInnerHTML={{ __html: rawHtml }} />" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_danger
  out_danger=$(printf '%s' "$p_danger" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_danger" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "dangerouslySetInnerHTML in production file must be denied"

  # (d) Raw SQL concatenation in src/repo.ts -> deny, while SQL arithmetic is allowed
  local p_sql
  p_sql=$(jq -nc --arg ws "$repo" --arg path "src/repo.ts" \
    --arg content 'const sql = "SELECT * FROM users WHERE id = " + userId;' \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_sql
  out_sql=$(printf '%s' "$p_sql" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_sql" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Raw SQL concatenation must be denied"

  local p_sql_arith
  p_sql_arith=$(jq -nc --arg ws "$repo" --arg path "src/repo.ts" \
    --arg content 'const sql = "SELECT count + 1 FROM orders";' \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_sql_arith
  out_sql_arith=$(printf '%s' "$p_sql_arith" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_sql_arith" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Parameterized/static SQL arithmetic must be allowed"

  # (e) edit_file with eval( in Replacement -> deny
  local p_edit_eval
  p_edit_eval=$(jq -nc --arg ws "$repo" --arg path "src/auth.ts" \
    --arg rep "const result = eval(payload);" \
    '{cwd: $ws, tool_name: "Edit", tool_input: {file_path: $path, new_string: $rep}}')
  local out_edit_eval
  out_edit_eval=$(printf '%s' "$p_edit_eval" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_edit_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "edit_file with eval() must be denied"

  # (f) bypassSecurityTrustHtml in src/viewer.ts -> ask
  local p_angular
  p_angular=$(jq -nc --arg ws "$repo" --arg path "src/viewer.ts" \
    --arg content "return this.sanitizer.bypassSecurityTrustHtml(cleanHtml);" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_angular
  out_angular=$(printf '%s' "$p_angular" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_angular" '.hookSpecificOutput.permissionDecision // "allow"' "ask" "bypassSecurityTrust pattern must trigger ask"

  # (g) Safe code in src/auth.ts -> allow
  local p_safe
  p_safe=$(jq -nc --arg ws "$repo" --arg path "src/auth.ts" \
    --arg content "export const login = (user: string) => ({ user, token: 'jwt' });" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_safe
  out_safe=$(printf '%s' "$p_safe" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_safe" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Safe code must be allowed"

  # (h) Dangerous pattern inside tests/ is exempt -> allow
  local p_test_file
  p_test_file=$(jq -nc --arg ws "$repo" --arg path "tests/auth.test.ts" \
    --arg content "const testEval = eval('1+1');" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_test_file
  out_test_file=$(printf '%s' "$p_test_file" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_test_file" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Dangerous patterns in tests/ must be allowed"
}

test_external_path_and_superpowers_and_harness_bypass() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # (a) External path outside workspace (e.g. Antigravity brain artifact) -> allow
  local brain_path="/Users/test/.gemini/antigravity/brain/session-123/task.md"
  local p_brain
  p_brain=$(jq -nc --arg ws "$repo" --arg path "$brain_path" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "brain note"}}')
  local out_brain
  out_brain=$(printf '%s' "$p_brain" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_brain" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Brain artifacts outside workspace must be allowed"

  # (b) .superpowers/ path inside workspace -> allow even without glossary or on main
  local p_sp
  p_sp=$(jq -nc --arg ws "$repo" --arg path "$repo/.superpowers/sdd/task-3-report.md" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "internal report"}}')
  local out_sp
  out_sp=$(printf '%s' "$p_sp" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_sp" '.hookSpecificOutput.permissionDecision // "allow"' "allow" ".superpowers internal files must be allowed"

  # (c) .harness/ path inside workspace -> allow
  local p_harness
  p_harness=$(jq -nc --arg ws "$repo" --arg path ".harness/state/main/subagent-dispatch.json" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "{}"}}')
  local out_harness
  out_harness=$(printf '%s' "$p_harness" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_harness" '.hookSpecificOutput.permissionDecision // "allow"' "allow" ".harness internal files must be allowed"

  # (d) plugin not enabled at project scope -> allow everything
  rm -rf "$repo/.claude"
  local p_ignored
  p_ignored=$(jq -nc --arg ws "$repo" --arg path "src/Order.cs" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "public class Order {}"}}')
  local out_ignored
  out_ignored=$(printf '%s' "$p_ignored" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_ignored" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "When the plugin is not enabled at project scope, all writes must be allowed"
}

test_large_utf8_multiline_payload_completes_under_2s_on_bin_bash() {
  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/utf8-perf" --quiet

  "$STAMP_GATE" dispatch --role "Big UTF-8 Worker" --type "self" --tier "bounded_execution" --workspace "$repo"

  python3 -B - "$repo" "$PRE_EDIT_GUARD" "$PRE_SUBAGENT_GUARD" <<'PY'
import json
import os
import subprocess
import sys
import time

repo, pre_edit, pre_subagent = sys.argv[1], sys.argv[2], sys.argv[3]
chunk = "Türkçe ğüşıöçĞÜŞİÖÇ 🚀 çok satırlı içerik   \t\n  const val = 42;\n"
big_text = chunk * 1800
assert len(big_text.encode("utf-8")) >= 120 * 1024

env = dict(os.environ)
env["HARNESS_DISABLE_DAEMON"] = "1"
env["HARNESS_AUTO_START_DAEMON"] = "0"

# 1. >= 120 KB UTF-8 Write payload through /bin/bash
edit_payload = json.dumps(
    {
        "cwd": repo,
        "tool_name": "Write",
        "tool_input": {"file_path": os.path.join(repo, "src/BigModule.ts"), "content": big_text},
    },
    ensure_ascii=False,
)
t0 = time.monotonic()
p1 = subprocess.run(["/bin/bash", pre_edit], input=edit_payload, text=True, capture_output=True, env=env, timeout=5)
dt1 = time.monotonic() - t0
assert p1.returncode == 0, f"pre-edit failed: {p1.stderr}"
assert dt1 < 2.0, f"pre-edit took too long on /bin/bash: {dt1:.3f}s"
assert json.loads(p1.stdout) == {}, p1.stdout

# 2. >= 120 KB UTF-8 Agent payload through /bin/bash
sub_payload = json.dumps(
    {
        "cwd": repo,
        "tool_name": "Agent",
        "tool_input": {"subagent_type": "self", "description": "Big UTF-8 Worker", "prompt": big_text},
    },
    ensure_ascii=False,
)
t1 = time.monotonic()
p2 = subprocess.run(["/bin/bash", pre_subagent], input=sub_payload, text=True, capture_output=True, env=env, timeout=5)
dt2 = time.monotonic() - t1
assert p2.returncode == 0, f"pre-subagent failed: {p2.stderr}"
assert dt2 < 2.0, f"pre-subagent took too long on /bin/bash: {dt2:.3f}s"
parsed = json.loads(p2.stdout)
hso = parsed.get("hookSpecificOutput") or {}
assert hso.get("permissionDecision") == "allow", parsed
ow = hso.get("updatedInput") or {}
assert ow.get("model") == "sonnet", ow
assert ow.get("prompt", "").startswith("[EFFORT_PROFILE: MEDIUM"), ow.get("prompt", "")[:80]
assert ow.get("prompt", "").endswith(chunk), "UTF-8 multiline suffix truncated"
PY
}

test_sibling_git_worktree_pre_edit_enforces_rules_while_unrelated_external_allows() {
  local main_repo wt_parent wt_feat other_repo
  main_repo=$(make_temp_repo)
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-edit.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_feat="$wt_parent/kedo-admin"
  git -C "$main_repo" worktree add "$wt_feat" -b "feat/admin" --quiet

  other_repo=$(make_temp_repo)
  echo "other" > "$other_repo/README.md"
  git -C "$other_repo" add README.md
  git -C "$other_repo" commit -m "chore: other init" --quiet
  git -C "$other_repo" checkout -b "feat/other" --quiet

  # 1. Sibling worktree doc without glossary -> deny (even though the project root is main_repo on main)
  local p_wt_doc out_wt_doc
  p_wt_doc=$(jq -nc --arg ws "$main_repo" --arg path "$wt_feat/docs/plan.md" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "# Admin Plan\n\nNo glossary."}}')
  out_wt_doc=$(printf '%s' "$p_wt_doc" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_wt_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Sibling worktree doc without glossary must be denied"
  assert_contains "$(printf '%s' "$out_wt_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  # 2. Sibling worktree dangerous eval() in non-existent src/ -> deny
  local p_wt_eval out_wt_eval
  p_wt_eval=$(jq -nc --arg ws "$main_repo" --arg path "$wt_feat/src/eval.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const bad = (s: string) => eval(s);"}}')
  out_wt_eval=$(printf '%s' "$p_wt_eval" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_wt_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Sibling worktree eval() must be denied"

  # 3. Sibling worktree clean code on feat/admin -> allow (not blocked by main_repo main lock)
  local p_wt_clean out_wt_clean
  p_wt_clean=$(jq -nc --arg ws "$main_repo" --arg path "$wt_feat/src/clean.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const ok = 1;"}}')
  out_wt_clean=$(printf '%s' "$p_wt_clean" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_wt_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Clean code in sibling feature worktree must be allowed"

  # 4. Write directly in main_repo on main -> deny
  local p_main_src out_main_src
  p_main_src=$(jq -nc --arg ws "$main_repo" --arg path "$main_repo/src/bad.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const x = 1;"}}')
  out_main_src=$(printf '%s' "$p_main_src" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_main_src" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Direct write to main_repo must stay locked"

  # 5. Unrelated external git repo -> allow (external path behavior preserved)
  local p_ext out_ext
  p_ext=$(jq -nc --arg ws "$main_repo" --arg path "$other_repo/src/eval.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const bad = eval(\"1\");"}}')
  out_ext=$(printf '%s' "$p_ext" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_ext" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Unrelated external git repo must preserve external allow behavior"
}

test_hook_input_cwd_relative_edit_in_sibling_worktree() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local main_repo wt_parent wt_feat other_repo
  main_repo=$(make_temp_repo)
  export CLAUDE_PROJECT_DIR="$main_repo"
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-cwd-edit.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_feat="$wt_parent/worker-edit"
  git -C "$main_repo" worktree add "$wt_feat" -b "feat/cwd-edit" --quiet

  other_repo=$(make_temp_repo)
  echo "other" > "$other_repo/README.md"
  git -C "$other_repo" add README.md
  git -C "$other_repo" commit -m "chore: other" --quiet
  git -C "$other_repo" checkout -b "feat/other" --quiet

  # 1. Relative write_file with HOOK_INPUT.cwd in sibling worktree -> allow (not blocked by main_repo main lock!)
  local out_rel_clean out_rel_no_cwd out_rel_doc out_rel_eval out_rel_ext
  out_rel_clean=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "src/Clean.ts", content: "export const ok = 1;"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Relative write_file in cwd sibling feature worktree must allow"

  # 2. Same relative write_file without cwd -> resolves to main_repo on main -> deny
  out_rel_no_cwd=$(jq -nc --arg ws "$main_repo" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: "src/Clean.ts", content: "export const ok = 1;"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_no_cwd" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Relative write_file without cwd resolves to main_repo on main -> deny"

  # 3. Relative doc without glossary in cwd sibling worktree -> deny
  out_rel_doc=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "docs/plan.md", content: "# Plan\n\nNo glossary."}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Relative doc missing glossary in cwd sibling worktree must deny"
  assert_contains "$(printf '%s' "$out_rel_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  # 4. Relative dangerous eval() in cwd sibling worktree -> deny
  out_rel_eval=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "src/Bad.ts", content: "export const bad = eval(\"1\");"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Relative eval() in cwd sibling worktree must deny"

  # 5. Relative edit in unrelated external repo via cwd preserves external allow
  out_rel_ext=$(jq -nc --arg ws "$main_repo" --arg cwd "$other_repo" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "src/Bad.ts", content: "export const bad = eval(\"1\");"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_ext" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Relative edit in unrelated external repo via cwd must preserve external allow"
}

test_nested_git_worktree_pre_edit_enforces_rules() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }
  local DAEMON_PY="$REPO_ROOT/sidecars/harness-daemon/daemon.py"
  [ -x "$DAEMON_PY" ] || { echo "daemon.py missing or not executable: $DAEMON_PY" >&2; return 1; }

  local main_repo wt_nested other_nested
  main_repo=$(make_temp_repo)
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet
  export CLAUDE_PROJECT_DIR="$main_repo"

  mkdir -p "$main_repo/.worktrees"
  wt_nested="$main_repo/.worktrees/worker-nested"
  git -C "$main_repo" worktree add "$wt_nested" -b "feat/nested" --quiet

  other_nested="$main_repo/vendor/other-repo"
  mkdir -p "$other_nested"
  (
    cd "$other_nested"
    git init --quiet -b main 2>/dev/null || (git init --quiet && git checkout -b main --quiet)
    git config user.name "Harness Test"
    git config user.email "harness@test.local"
    echo "other" > README.md
    git add README.md
    git commit -m "chore: other" --quiet
    git checkout -b "feat/other" --quiet
  )

  # 1. Cold fallback (HARNESS_DISABLE_DAEMON=1): absolute + relative writes inside nested .worktrees/worker-nested
  local p_abs_clean p_rel_clean p_abs_eval p_rel_eval p_abs_doc p_rel_doc p_doc_good p_main_direct
  local out_abs_clean out_rel_clean out_abs_eval out_rel_eval out_abs_doc out_rel_doc out_doc_good out_main_direct

  p_abs_clean=$(jq -nc --arg ws "$main_repo" --arg path "$wt_nested/src/CleanAbs.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const ok = 1;"}}')
  out_abs_clean=$(printf '%s' "$p_abs_clean" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_abs_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Absolute clean write in nested feature worktree must be allowed while main_repo is on main"

  p_rel_clean=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_nested" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "src/CleanRel.ts", content: "export const rel = 1;"}}')
  out_rel_clean=$(printf '%s' "$p_rel_clean" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Relative clean write via cwd in nested feature worktree must be allowed while main_repo is on main"

  p_abs_eval=$(jq -nc --arg ws "$main_repo" --arg path "$wt_nested/src/BadAbs.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const bad = eval(\"1\");"}}')
  out_abs_eval=$(printf '%s' "$p_abs_eval" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_abs_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Absolute eval() in nested worktree must be denied"
  assert_contains "$(printf '%s' "$out_abs_eval" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "eval()" "Nested worktree deny must be Rule 3 eval() error, not main branch lock"

  p_rel_eval=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_nested" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "src/BadRel.ts", content: "export const bad = eval(\"1\");"}}')
  out_rel_eval=$(printf '%s' "$p_rel_eval" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Relative eval() in nested worktree must be denied"
  assert_contains "$(printf '%s' "$out_rel_eval" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "eval()"

  p_abs_doc=$(jq -nc --arg ws "$main_repo" --arg path "$wt_nested/docs/plan.md" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "# Nested Plan\n\nNo glossary."}}')
  out_abs_doc=$(printf '%s' "$p_abs_doc" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_abs_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Absolute doc without glossary in nested worktree must be denied"
  assert_contains "$(printf '%s' "$out_abs_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary" "Nested worktree doc deny must enforce Rule 2 Glossary"

  p_rel_doc=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_nested" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: "docs/plan-rel.md", content: "# Nested Rel Plan\n\nNo glossary."}}')
  out_rel_doc=$(printf '%s' "$p_rel_doc" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Relative doc without glossary in nested worktree must be denied"
  assert_contains "$(printf '%s' "$out_rel_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  local valid_doc_content
  valid_doc_content=$(cat <<'EOF'
# Nested Plan

Details.

## Technical Glossary

| Term | Description |
| :--- | :--- |
| Worktree | Linked git checkout |
EOF
)
  p_doc_good=$(jq -nc --arg ws "$main_repo" --arg path "$wt_nested/docs/plan-good.md" --arg content "$valid_doc_content" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  out_doc_good=$(printf '%s' "$p_doc_good" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_doc_good" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Nested worktree doc with glossary must be allowed"

  p_main_direct=$(jq -nc --arg ws "$main_repo" --arg path "$main_repo/src/DirectMain.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const m = 1;"}}')
  out_main_direct=$(printf '%s' "$p_main_direct" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_main_direct" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Direct write in main_repo on main must remain denied"

  # 2. Direct Python on_worktree_resolved callback parity (and non-resolution of unrelated nested repo)
  python3 -B - "$REPO_ROOT/scripts/lib" "$main_repo" "$wt_nested" "$other_nested" <<'PY'
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import harness_core

main_repo = Path(sys.argv[2])
wt_nested = Path(sys.argv[3])
other_nested = Path(sys.argv[4])
expected_wt = Path(os.path.realpath(str(wt_nested)))

seen_abs = []
res_abs = harness_core.evaluate_pre_edit(
    main_repo,
    {"tool_name": "Write", "tool_input": {"file_path": str(wt_nested / "src" / "CbAbs.ts"), "content": "export const x = 1;"}},
    on_worktree_resolved=seen_abs.append,
)
assert res_abs.get("decision") == "allow", res_abs
assert seen_abs == [expected_wt], f"Expected on_worktree_resolved={[expected_wt]}, got {seen_abs}"

seen_rel = []
res_rel = harness_core.evaluate_pre_edit(
    main_repo,
    {"cwd": str(wt_nested), "tool_name": "Write", "tool_input": {"file_path": "src/CbRel.ts", "content": "export const y = 1;"}},
    on_worktree_resolved=seen_rel.append,
)
assert res_rel.get("decision") == "allow", res_rel
assert seen_rel == [expected_wt], f"Expected relative on_worktree_resolved={[expected_wt]}, got {seen_rel}"

seen_other = []
res_other = harness_core.evaluate_pre_edit(
    main_repo,
    {"tool_name": "Write", "tool_input": {"file_path": str(other_nested / "src" / "Other.ts"), "content": "export const z = 1;"}},
    on_worktree_resolved=seen_other.append,
)
assert res_other.get("decision") == "deny", res_other
assert seen_other == [], f"Unrelated nested git repo must not resolve as linked worktree: {seen_other}"
PY

  # 3. Warm daemon parity + auto-registration of nested worktree
  _NESTED_SOCK_DIR=$(mktemp -d "/tmp/hd-nested.XXXXXX")
  _NESTED_DATA_DIR=$(mktemp -d "${TMPDIR:-/tmp}/hd-nested-data.XXXXXX")
  _NESTED_DAEMON_PID=""
  local sock_path="$_NESTED_SOCK_DIR/d.sock"
  _nested_wt_cleanup() {
    if [ -n "${_NESTED_DAEMON_PID:-}" ]; then
      kill "$_NESTED_DAEMON_PID" 2>/dev/null || true
      wait "$_NESTED_DAEMON_PID" 2>/dev/null || true
      _NESTED_DAEMON_PID=""
    fi
    rm -rf "${_NESTED_SOCK_DIR:-}" "${_NESTED_DATA_DIR:-}" 2>/dev/null || true
  }
  trap _nested_wt_cleanup EXIT INT TERM

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$_NESTED_DATA_DIR" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  _NESTED_DAEMON_PID=$!

  local tries=0 ready=0
  while [ "$tries" -lt 40 ]; do
    if [ -S "$sock_path" ] && curl -fsS --max-time 0.2 --unix-socket "$sock_path" "http://localhost/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 0.1
    tries=$((tries + 1))
  done
  [ "$ready" -eq 1 ] || { echo "Ephemeral daemon did not start for nested worktree test" >&2; return 1; }

  local d_abs_clean d_rel_clean d_abs_eval d_abs_doc active_cnt
  d_abs_clean=$(printf '%s' "$p_abs_clean" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$d_abs_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Warm daemon must allow clean absolute write in nested worktree"

  d_rel_clean=$(printf '%s' "$p_rel_clean" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$d_rel_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Warm daemon must allow clean relative write in nested worktree"

  d_abs_eval=$(printf '%s' "$p_abs_eval" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$d_abs_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Warm daemon must deny eval() in nested worktree"
  assert_contains "$(printf '%s' "$d_abs_eval" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "eval()"

  d_abs_doc=$(printf '%s' "$p_abs_doc" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$d_abs_doc" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Warm daemon must deny doc without glossary in nested worktree"
  assert_contains "$(printf '%s' "$d_abs_doc" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "Glossary"

  active_cnt=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.activeWorkspaces')
  [ "$active_cnt" -ge 2 ] || { echo "Expected nested worktree auto-registered in daemon (activeWorkspaces=$active_cnt)" >&2; return 1; }
}

test_git_submodule_pre_edit_resolves_submodule_branch_independently() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }
  local DAEMON_PY="$REPO_ROOT/sidecars/harness-daemon/daemon.py"
  [ -x "$DAEMON_PY" ] || { echo "daemon.py missing or not executable: $DAEMON_PY" >&2; return 1; }

  local super_repo sub_origin sub_path
  super_repo=$(make_temp_repo)
  echo "super" > "$super_repo/README.md"
  git -C "$super_repo" add README.md
  git -C "$super_repo" commit -m "chore: init super" --quiet

  sub_origin=$(make_temp_repo)
  echo "sub" > "$sub_origin/README.md"
  git -C "$sub_origin" add README.md
  git -C "$sub_origin" commit -m "chore: init sub" --quiet

  git -C "$super_repo" -c protocol.file.allow=always submodule add --quiet "$sub_origin" libs/submod
  git -C "$super_repo" commit -m "chore: add submodule" --quiet
  sub_path="$super_repo/libs/submod"

  # Case A: superproject on main, submodule on fix/sub-task -> edits inside submodule ALLOWED, superproject main still DENIED
  git -C "$sub_path" checkout -b "fix/sub-task" --quiet

  local p_sub_clean p_sub_eval p_super_main out_sub_clean out_sub_eval out_super_main
  p_sub_clean=$(jq -nc --arg ws "$super_repo" --arg path "$sub_path/src/Sub.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const ok = 1;"}}')
  out_sub_clean=$(printf '%s' "$p_sub_clean" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_sub_clean" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Clean write in submodule on fix/* must be allowed while superproject is on main"

  p_sub_eval=$(jq -nc --arg ws "$super_repo" --arg path "$sub_path/src/BadSub.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const bad = eval(\"1\");"}}')
  out_sub_eval=$(printf '%s' "$p_sub_eval" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_sub_eval" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "eval() in submodule must still be denied by Rule 3"
  assert_contains "$(printf '%s' "$out_sub_eval" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "eval()"

  p_super_main=$(jq -nc --arg ws "$super_repo" --arg path "$super_repo/src/Super.ts" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "export const x = 1;"}}')
  out_super_main=$(printf '%s' "$p_super_main" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_super_main" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Direct write in superproject on main must remain denied"

  # Case B: superproject on feat/super-task, submodule on main -> edits inside submodule DENIED (submodule main lock!), superproject ALLOWED
  git -C "$super_repo" checkout -b "feat/super-task" --quiet
  git -C "$sub_path" checkout main --quiet

  local out_sub_locked out_super_feat
  out_sub_locked=$(printf '%s' "$p_sub_clean" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_sub_locked" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Write inside submodule on main must be denied even when superproject is on feat/*"
  assert_contains "$(printf '%s' "$out_sub_locked" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "branch 'main'"

  out_super_feat=$(printf '%s' "$p_super_main" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$out_super_feat" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Write in superproject on feat/* must be allowed"

  # Case C: Warm daemon parity
  _SUBMOD_SOCK_DIR=$(mktemp -d "/tmp/hd-submod.XXXXXX")
  _SUBMOD_DATA_DIR=$(mktemp -d "${TMPDIR:-/tmp}/hd-submod-data.XXXXXX")
  _SUBMOD_DAEMON_PID=""
  local sock_path="$_SUBMOD_SOCK_DIR/d.sock"
  _submod_cleanup() {
    if [ -n "${_SUBMOD_DAEMON_PID:-}" ]; then
      kill "$_SUBMOD_DAEMON_PID" 2>/dev/null || true
      wait "$_SUBMOD_DAEMON_PID" 2>/dev/null || true
      _SUBMOD_DAEMON_PID=""
    fi
    rm -rf "${_SUBMOD_SOCK_DIR:-}" "${_SUBMOD_DATA_DIR:-}" 2>/dev/null || true
  }
  trap _submod_cleanup EXIT INT TERM

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$_SUBMOD_DATA_DIR" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  _SUBMOD_DAEMON_PID=$!

  local tries=0 ready=0
  while [ "$tries" -lt 40 ]; do
    if [ -S "$sock_path" ] && curl -fsS --max-time 0.2 --unix-socket "$sock_path" "http://localhost/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 0.1
    tries=$((tries + 1))
  done
  [ "$ready" -eq 1 ] || { echo "Ephemeral daemon did not start for submodule test" >&2; return 1; }

  local d_sub_locked d_sub_allowed
  d_sub_locked=$(printf '%s' "$p_sub_clean" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$d_sub_locked" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Warm daemon must deny write in submodule on main"

  git -C "$super_repo" checkout main --quiet
  git -C "$sub_path" checkout "fix/sub-task" --quiet

  d_sub_allowed=$(printf '%s' "$p_sub_clean" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$d_sub_allowed" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Warm daemon must allow write in submodule on fix/* while superproject is on main"
}

test_session_start_branch_guard_and_detached_head() {
  [ -x "$SESSION_START" ] || { echo "session-start.sh missing or not executable: $SESSION_START" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo
  repo=$(make_temp_repo)

  # 1. Unborn main -> no Swarm Worker Mode, no [BRANCH GUARD], no [DETACHED HEAD]
  local msg_unborn
  msg_unborn=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_unborn" "Swarm Worker Mode" "SessionStart must not emit Swarm Worker Mode protocol"
  assert_not_contains "$msg_unborn" "[BRANCH GUARD]" "Unborn main must not emit [BRANCH GUARD]"
  assert_not_contains "$msg_unborn" "[DETACHED HEAD]" "Unborn main must not emit [DETACHED HEAD]"

  # 2. Committed main -> [BRANCH GUARD] present, no [DETACHED HEAD]
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  local msg_main
  msg_main=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_main" "Swarm Worker Mode"
  assert_contains "$msg_main" "[BRANCH GUARD]" "Committed main must emit [BRANCH GUARD]"
  assert_not_contains "$msg_main" "[DETACHED HEAD]"

  # 3. Detached HEAD -> [DETACHED HEAD] present, no [BRANCH GUARD]
  git -C "$repo" checkout --detach --quiet
  local msg_detached
  msg_detached=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_detached" "Swarm Worker Mode"
  assert_contains "$msg_detached" "[DETACHED HEAD]" "Detached HEAD must emit [DETACHED HEAD]"
  assert_not_contains "$msg_detached" "[BRANCH GUARD]"

  # 4. Feature branch -> neither [BRANCH GUARD] nor [DETACHED HEAD]
  git -C "$repo" checkout -b "feat/branch-session" --quiet
  local msg_feat
  msg_feat=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_feat" "Swarm Worker Mode"
  assert_not_contains "$msg_feat" "[BRANCH GUARD]" "Feature branch must not emit [BRANCH GUARD]"
  assert_not_contains "$msg_feat" "[DETACHED HEAD]" "Feature branch must not emit [DETACHED HEAD]"

  # 5. Non-git directory -> neither [BRANCH GUARD] nor [DETACHED HEAD]
  local nongit_dir msg_nongit
  nongit_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-nongit.XXXXXX")
  echo "$nongit_dir" >> "$_HARNESS_TEMP_TRACKER"
  msg_nongit=$(jq -nc --arg ws "$nongit_dir" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_nongit" "Swarm Worker Mode"
  assert_not_contains "$msg_nongit" "[BRANCH GUARD]" "Non-git directory must not emit [BRANCH GUARD]"
  assert_not_contains "$msg_nongit" "[DETACHED HEAD]" "Non-git directory must not emit [DETACHED HEAD]"
}

test_impeccable_workspace_paths_and_session_start_ui_status() {
  export HARNESS_DISABLE_DAEMON=1
  local repo mock_cfg mock_skill
  repo=$(make_temp_repo)
  mock_cfg="$repo/.mock-cfg"
  mock_skill="$repo/.mock-impeccable-skill"
  mkdir -p "$mock_cfg" "$mock_skill"
  echo "# Impeccable" > "$mock_skill/SKILL.md"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # 1. .impeccable/ writes allowed on main without glossary, but private key inside .impeccable/ is denied
  local p_imp_cache p_imp_md p_imp_key out_imp_cache out_imp_md out_imp_key
  p_imp_cache=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".impeccable/hook.cache.json", content: "{}"}}')
  out_imp_cache=$(printf '%s' "$p_imp_cache" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_imp_cache" '.hookSpecificOutput.permissionDecision // "allow"' "allow" ".impeccable/hook.cache.json must be allowed on main"

  p_imp_md=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".impeccable/review/report.md", content: "# Review\nNo glossary needed"}}')
  out_imp_md=$(printf '%s' "$p_imp_md" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_imp_md" '.hookSpecificOutput.permissionDecision // "allow"' "allow" ".impeccable/review/report.md must be allowed without glossary"

  p_imp_key=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".impeccable/secret.txt", content: "-----BEGIN RSA PRIVATE KEY-----\nABC\n-----END RSA PRIVATE KEY-----"}}')
  out_imp_key=$(printf '%s' "$p_imp_key" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_imp_key" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Private key inside .impeccable/ must still be denied"

  # 2. PRODUCT.md and DESIGN.md allowed on main without glossary, while src/App.tsx on main is still denied
  local p_prod p_design p_tsx out_prod out_design out_tsx
  p_prod=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Write", tool_input: {file_path: "PRODUCT.md", content: "# Product\n## Platform\nweb"}}')
  out_prod=$(printf '%s' "$p_prod" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_prod" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "PRODUCT.md draft on main must be allowed"

  p_design=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Write", tool_input: {file_path: "DESIGN.md", content: "# Design System"}}')
  out_design=$(printf '%s' "$p_design" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_design" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "DESIGN.md draft on main must be allowed"

  p_tsx=$(jq -nc --arg ws "$repo" '{cwd: $ws, tool_name: "Write", tool_input: {file_path: "src/App.tsx", content: "export const App = () => null;"}}')
  out_tsx=$(printf '%s' "$p_tsx" | "$PRE_EDIT_GUARD")
  assert_json_field "$out_tsx" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "src/App.tsx on main must still be denied"

  # 3. SessionStart UI Gate status: dormant -> advisory -> active
  local msg_dormant msg_advisory msg_active
  msg_dormant=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' \
    | HARNESS_CONFIG_DIR="$mock_cfg" env -u HARNESS_IMPECCABLE_SKILL_DIR -u HARNESS_IMPECCABLE_BIN "$SESSION_START" \
    | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_dormant" "Impeccable UI Gate: dormant"
  assert_not_contains "$msg_dormant" "[UI ADVISORY]"

  mkdir -p "$repo/src"
  echo "export const App = () => <main />;" > "$repo/src/App.tsx"

  msg_advisory=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' \
    | HARNESS_CONFIG_DIR="$mock_cfg" env -u HARNESS_IMPECCABLE_SKILL_DIR -u HARNESS_IMPECCABLE_BIN "$SESSION_START" \
    | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_advisory" "Impeccable UI Gate: advisory"
  assert_contains "$msg_advisory" "[UI ADVISORY]"

  msg_active=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' \
    | HARNESS_CONFIG_DIR="$mock_cfg" HARNESS_IMPECCABLE_SKILL_DIR="$mock_skill" "$SESSION_START" \
    | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_active" "Impeccable UI Gate: active"
  assert_not_contains "$msg_active" "[UI ADVISORY]"
}

test_session_start_model_deprecation_warnings() {
  local repo
  repo=$(make_temp_repo)

  local m
  for m in "gemini-4-argon-high" "Orchestrator (Argon)" "gemini-3.8-flash-low" "gpt-oss-120b-medium" "Claude 4.6 Sonnet"; do
    local out msg
    out=$(jq -nc --arg ws "$repo" --arg mn "$m" '{workspacePaths: [$ws], modelName: $mn}' | "$SESSION_START")
    msg=$(printf '%s\n' "$out" | jq -r '.injectSteps[0].systemMessage.systemMessage')
    assert_contains "$msg" "[MODEL DEPRECATION WARNING]" "SessionStart warns on deprecated model: $m"
    assert_contains "$msg" "2026-11-30" "SessionStart includes retirement date for: $m"
  done

  for m in "Gemini 4 Neon (Extra)" "gemini-4-carbon-high" "gemini-4-hydrogen-xhigh" "Orchestrator (Neon)" "Claude Opus 5.5 (Thinking)"; do
    local out_ok msg_ok
    out_ok=$(jq -nc --arg ws "$repo" --arg mn "$m" '{workspacePaths: [$ws], modelName: $mn}' | "$SESSION_START")
    msg_ok=$(printf '%s\n' "$out_ok" | jq -r '.injectSteps[0].systemMessage.systemMessage')
    assert_not_contains "$msg_ok" "[MODEL DEPRECATION WARNING]" "SessionStart does not warn on active model: $m"
  done
}

test_session_start_emits_swarm_unsupported_on_slash_swarm() {
  export HARNESS_DISABLE_DAEMON=1
  local repo
  repo=$(make_temp_repo)

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/no-swarm" --quiet

  # 1. Explicit /swarm slash command emits [SWARM UNSUPPORTED] and omits legacy Swarm lines
  local msg_slash
  msg_slash=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-slash",
    lastUserInput: "/swarm refactor auth module"
  }' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_slash" "[SWARM UNSUPPORTED] Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."
  assert_contains "$msg_slash" "Standart Faz 2 (jev_classify) iş akışı üzerinden ilerleyin."
  assert_not_contains "$msg_slash" "Swarm Worker Mode"
  assert_not_contains "$msg_slash" "SWARM COORDINATOR MODE"
  assert_not_contains "$msg_slash" "SWARM QUOTA WAIT"

  # 2. Case-insensitive standalone /SWARM also triggers [SWARM UNSUPPORTED]
  local msg_upper
  msg_upper=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    lastUserInput: "/SWARM"
  }' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_upper" "[SWARM UNSUPPORTED] Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."

  # 3. Prose mentioning "swarm" or "/swarming" must NOT emit [SWARM UNSUPPORTED]
  local msg_prose msg_swarming
  msg_prose=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    lastUserInput: "Explain how swarm architecture works in general."
  }' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_prose" "[SWARM UNSUPPORTED]"
  assert_not_contains "$msg_prose" "Swarm Worker Mode"

  msg_swarming=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    lastUserInput: "/swarming should never trigger notice"
  }' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_swarming" "[SWARM UNSUPPORTED]"

  # 4. Pre-edit guard no longer enforces Coordinator-Only on /swarm or legacy swarm state files
  mkdir -p "$repo/.harness/state/swarm"
  printf '{"coordinators":{"conv-slash":{"active":true}}}\n' > "$repo/.harness/state/swarm/swarm-coordinator.json"
  printf '{"status":"waiting","window":"5h","resumeAt":"2030-01-01T00:00:00Z"}\n' > "$repo/.harness/state/swarm/swarm-quota-wait.json"

  local msg_legacy
  msg_legacy=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-slash"
  }' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_legacy" "Swarm Worker Mode"
  assert_not_contains "$msg_legacy" "SWARM COORDINATOR MODE"
  assert_not_contains "$msg_legacy" "SWARM QUOTA WAIT"

  local out_edit
  out_edit=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-slash",
    lastUserInput: "/swarm refactor auth module",
    toolCall: {name: "write_file", args: {Path: "src/Normal.ts", Content: "export const ok = 1;"}}
  }' | "$PRE_EDIT_GUARD")
  assert_json_field "$out_edit" ".decision" "allow" "Feature branch write_file must not be blocked by removed Coordinator-Only guard"

  # 5. .harness-ignore returns {} even when lastUserInput has /swarm
  touch "$repo/.harness-ignore"
  local out_ignored
  out_ignored=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    lastUserInput: "/swarm refactor auth module"
  }' | "$SESSION_START" | jq -c .)
  assert_eq "{}" "$out_ignored" ".harness-ignore must suppress SessionStart output"
}

test_pre_edit_denies_protected_harness_state_files_across_worktrees() {
  [ -x "$PRE_EDIT_GUARD" ] || { echo "pre-edit-guard.sh missing or not executable: $PRE_EDIT_GUARD" >&2; return 1; }

  local repo wt_parent wt_feat
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/x" --quiet

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-tamper.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_feat="$wt_parent/wt-feat"
  git -C "$repo" worktree add "$wt_feat" -b "feat/wt-tamper" --quiet

  local fn out_w out_e
  for fn in "pr-review-pass.json" "pre-pr-review.json" "pre-pr-review.md" "pre-pr-review-round-1.md" "pre-pr-review-round-2.md" "pre-pr-diff.patch" "pre-pr-fix-diff.patch" "track.json" "ui-pass.json" "pr-audit-pending.json" "mutation.json" "mutation-rounds.json"; do
    out_w=$(jq -nc --arg ws "$repo" --arg path ".harness/state/feat-x/$fn" \
      '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "{\"verdict\":\"PASS\"}"}}' \
      | "$PRE_EDIT_GUARD")
    assert_json_field "$out_w" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "write_file to .harness/state/feat-x/$fn must be denied"

    out_e=$(jq -nc --arg ws "$repo" --arg path "$repo/.harness/state/feat-x/$fn" \
      '{cwd: $ws, tool_name: "Edit", tool_input: {file_path: $path, old_string: "FAIL", new_string: "PASS"}}' \
      | "$PRE_EDIT_GUARD")
    assert_json_field "$out_e" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "edit_file to .harness/state/feat-x/$fn must be denied"
  done

  # Case-variant paths on case-insensitive filesystems (macOS APFS/HFS+) must also be denied
  local case_p out_case
  for case_p in \
    ".harness/state/feat-x/Track.json" \
    ".harness/state/feat-x/PR-REVIEW-PASS.JSON" \
    ".Harness/State/feat-x/pre-pr-review.json" \
    ".HARNESS/STATE/feat-x/pre-pr-review-round-1.md" \
    "$wt_feat/.Harness/State/feat-wt-tamper/Track.json"
  do
    out_case=$(jq -nc --arg ws "$repo" --arg path "$case_p" \
      '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "{\"track\":\"quick_fix\"}"}}' \
      | "$PRE_EDIT_GUARD")
    assert_json_field "$out_case" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Case-variant protected state write_file must be denied: $case_p"
  done

  local upper_repo
  upper_repo="$(dirname "$repo")/$(basename "$repo" | tr '[:lower:]' '[:upper:]')"
  if [ "$upper_repo" != "$repo" ] && [ -d "$upper_repo" ]; then
    out_case=$(jq -nc --arg ws "$repo" --arg path "$upper_repo/.Harness/State/feat-x/Track.json" \
      '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "{\"track\":\"quick_fix\"}"}}' \
      | "$PRE_EDIT_GUARD")
    assert_json_field "$out_case" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Case-variant workspace root protected state write_file must be denied"
  fi

  # Linked worktree protected state files must also be denied (absolute and cwd-relative)
  local out_wt_abs out_wt_cwd
  out_wt_abs=$(jq -nc --arg ws "$repo" --arg path "$wt_feat/.harness/state/feat-wt-tamper/track.json" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "{\"track\":\"quick_fix\"}"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_wt_abs" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "write_file to linked worktree track.json must be denied"

  out_wt_cwd=$(jq -nc --arg ws "$repo" --arg cwd "$wt_feat" \
    '{cwd: $cwd, tool_name: "Write", tool_input: {file_path: ".harness/state/feat-wt-tamper/pr-review-pass.json", content: "{}"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_wt_cwd" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "cwd-relative write_file to linked worktree pr-review-pass.json must be denied"

  # Non-protected .harness paths (.harness/logs/last.log and subagent-dispatch.json) remain allowed
  local out_log out_disp
  out_log=$(jq -nc --arg ws "$repo" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".harness/logs/last.log", content: "ok"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_log" '.hookSpecificOutput.permissionDecision // "allow"' "allow" ".harness/logs/last.log must remain allowed"

  out_disp=$(jq -nc --arg ws "$repo" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".harness/state/feat-x/subagent-dispatch.json", content: "{}"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_disp" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "subagent-dispatch.json must remain allowed"

  # Plugin not enabled at project scope exempts protected state write check
  rm -rf "$repo/.claude"
  local out_ign
  out_ign=$(jq -nc --arg ws "$repo" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".harness/state/feat-x/pr-review-pass.json", content: "{}"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out_ign" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Unenabled plugin must allow .harness/state writes"
}

test_session_start_pr_review_stale_notice_quick_fix_suppression_and_circuit_breaker() {
  export HARNESS_DISABLE_DAEMON=1
  local repo
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/session-stamps" --quiet
  mkdir -p "$repo/src"
  echo "export const a = 1;" > "$repo/src/a.ts"
  git -C "$repo" add src/a.ts
  git -C "$repo" commit -m "feat: add a.ts" --quiet

  local head_oid cache_dir
  head_oid=$(git -C "$repo" rev-parse HEAD)
  cache_dir="$repo/.harness/cache"
  mkdir -p "$cache_dir"

  # 1. Stale pr-review-pass with non-quick_fix track -> emits [DAEMON STAMP NOTICE] naming pr-review-pass
  jq -nc --arg head "$head_oid" '{
    schemaVersion: 1,
    headOid: $head,
    branch: "feat/session-stamps",
    slug: "feat-session-stamps",
    codeTreeSha: "abc",
    securityTreeSha: "def",
    track: "small_change",
    prReviewStampStatus: "stale",
    prReviewStampValid: false,
    prReviewStampSha: "000",
    uiStampStatus: "missing",
    uiStampValid: false,
    uiStampSha: "",
    prePrCircuitBreakerTripped: false,
    prAuditPending: false,
    prAuditConversationId: ""
  }' > "$cache_dir/tree-state.json"

  local msg_stale
  msg_stale=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_stale" "[DAEMON STAMP NOTICE]" "Stale pr-review-pass must emit [DAEMON STAMP NOTICE]"
  assert_contains "$msg_stale" "pr-review-pass" "Stale notice must name pr-review-pass"
  assert_not_contains "$msg_stale" "canon-pass" "Removed canon-pass must not appear in SessionStart stale notice"
  assert_not_contains "$msg_stale" "security-pass" "Removed security-pass must not appear in SessionStart stale notice"
  assert_not_contains "$msg_stale" "tdd-pass" "Removed tdd-pass must not appear in SessionStart stale notice"
  assert_not_contains "$msg_stale" "[PRE-PR CIRCUIT BREAKER]" "Circuit breaker notice must not emit when false"

  # 2. quick_fix track suppresses stale stamp notice even when prReviewStampStatus is stale
  jq -nc --arg head "$head_oid" '{
    schemaVersion: 1,
    headOid: $head,
    branch: "feat/session-stamps",
    slug: "feat-session-stamps",
    codeTreeSha: "abc",
    securityTreeSha: "def",
    track: "quick_fix",
    prReviewStampStatus: "stale",
    prReviewStampValid: false,
    prReviewStampSha: "000",
    uiStampStatus: "stale",
    uiStampValid: false,
    uiStampSha: "000",
    prePrCircuitBreakerTripped: false,
    prAuditPending: false,
    prAuditConversationId: ""
  }' > "$cache_dir/tree-state.json"

  local msg_qf
  msg_qf=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$msg_qf" "[DAEMON STAMP NOTICE]" "quick_fix track must suppress stale stamp notice"

  # 3. prePrCircuitBreakerTripped == true emits [PRE-PR CIRCUIT BREAKER] notice
  jq -nc --arg head "$head_oid" '{
    schemaVersion: 1,
    headOid: $head,
    branch: "feat/session-stamps",
    slug: "feat-session-stamps",
    codeTreeSha: "abc",
    securityTreeSha: "def",
    track: "small_change",
    prReviewStampStatus: "missing",
    prReviewStampValid: false,
    prReviewStampSha: "",
    uiStampStatus: "missing",
    uiStampValid: false,
    uiStampSha: "",
    prePrCircuitBreakerTripped: true,
    prAuditPending: false,
    prAuditConversationId: ""
  }' > "$cache_dir/tree-state.json"

  local msg_cb
  msg_cb=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$msg_cb" "[PRE-PR CIRCUIT BREAKER]" "Tripped circuit breaker must emit [PRE-PR CIRCUIT BREAKER] notice"
}

run_tests "$@"
