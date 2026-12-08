#!/usr/bin/env bash
# Alps CC Harness - Mutation gate lifecycle tests (test-mutation-gate.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"
export HARNESS_DISABLE_DAEMON=1

STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"
PRE_EDIT_GUARD="$REPO_ROOT/scripts/hooks/pre-edit-guard.sh"
PRE_CMD_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
FIX="$REPO_ROOT/tests/fixtures/mutation"

# Repo: main + feat branch changing src/a.ts (source) and a test file.
make_gate_repo() {
  local r; r="$(make_temp_repo)"
  (
    cd "$r"
    mkdir -p src
    echo 'export const a = 1;' > src/a.ts
    git add -A && git commit -qm init
    git checkout -qb feat
    echo 'export const a = 2;' > src/a.ts
    echo 'test' > src/a.test.ts
    git add -A && git commit -qm change
  )
  echo "$r"
}

# Repo whose feat branch only changes docs (no source) -> run.py skips.
make_docs_only_repo() {
  local r; r="$(make_temp_repo)"
  (
    cd "$r"
    echo 'x' > README.md
    git add -A && git commit -qm init
    git checkout -qb feat
    echo 'y' > README.md
    git add -A && git commit -qm docs
  )
  echo "$r"
}

write_override() { # repo fixture
  local r="$1" fx="$2"
  mkdir -p "$r/.harness"
  jq -n --arg run "mkdir -p reports/mutation && cp $fx reports/mutation/mutation.json" \
    '{profile:"ts-stryker",check:"true",run:$run}' > "$r/.harness/mutation.json"
}

stamp_file() { echo "$1/.harness/state/feat/mutation.json"; }

gate() { # repo args... ; prints stdout, preserves rc
  local r="$1"; shift
  "$STAMP_GATE" mutation --workspace "$r" "$@"
}

test_auto_stamp_pass_binds_tree_sha() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  local rc=0
  gate "$r" --auto-stamp >/dev/null || rc=$?
  assert_eq 0 "$rc" "pass exits 0"
  local f; f="$(stamp_file "$r")"
  [ -f "$f" ] || { echo "stamp not written: $f" >&2; return 1; }
  assert_json_field "$f" .status pass
  assert_json_field "$f" .codeTreeSha "$("$STAMP_GATE" tree-sha --workspace "$r")"
  assert_json_field "$f" .score 75
  assert_json_field "$f" .mode tool
  assert_json_field "$f" .tool ts-stryker
  assert_json_field "$f" .branch feat
}

test_without_auto_stamp_never_writes_stamp() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  gate "$r" >/dev/null
  [ ! -f "$(stamp_file "$r")" ] || { echo "stamp must require --auto-stamp" >&2; return 1; }
}

test_skipped_stamp_keeps_reason() {
  local r; r="$(make_docs_only_repo)"
  gate "$r" --auto-stamp >/dev/null
  local f; f="$(stamp_file "$r")"
  assert_json_field "$f" .status skipped
  assert_contains "$(jq -r .reason "$f")" "no changed source files"
}

test_needs_llm_never_stamps_then_llm_report_stamps_mode_llm() {
  local r; r="$(make_gate_repo)"
  local out rc=0
  out="$(gate "$r" --auto-stamp)" || rc=$?
  assert_eq 0 "$rc" "needs_llm exits 0"
  assert_json_field "$out" .status needs_llm
  [ ! -f "$(stamp_file "$r")" ] || { echo "needs_llm must not stamp" >&2; return 1; }
  rc=0
  gate "$r" --auto-stamp --llm-report "$FIX/llm-report.json" >/dev/null || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$(stamp_file "$r")" .mode llm
  assert_json_field "$(stamp_file "$r")" .status pass
}

test_fail_never_stamps_and_exits_1() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  local rc=0
  gate "$r" --auto-stamp --threshold 80 >/dev/null || rc=$?
  assert_eq 1 "$rc" "first fail exits 1"
  [ ! -f "$(stamp_file "$r")" ] || { echo "fail must not stamp" >&2; return 1; }
}

test_second_fail_trips_circuit_breaker_43() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  local rc=0
  gate "$r" --auto-stamp --threshold 80 >/dev/null || rc=$?
  assert_eq 1 "$rc" "round 1 fail"
  rc=0
  gate "$r" --auto-stamp --threshold 80 >/dev/null || rc=$?
  assert_eq 43 "$rc" "round 2 fail trips breaker"
  # Breaker stays tripped even when the run would now pass.
  rc=0
  gate "$r" --auto-stamp --threshold 70 >/dev/null || rc=$?
  assert_eq 43 "$rc" "tripped breaker blocks further runs"
  [ ! -f "$(stamp_file "$r")" ] || { echo "tripped breaker must not stamp" >&2; return 1; }
  assert_json_field "$r/.harness/state/feat/mutation-rounds.json" .circuitBreakerTripped true
}

test_pass_after_one_fail_stamps_and_resets_rounds() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  local rc=0
  gate "$r" --auto-stamp --threshold 80 >/dev/null || rc=$?
  assert_eq 1 "$rc"
  # Round 2 passes by strengthening tests (100% score), NOT by lowering threshold
  local strong="$r/.harness/strong-stryker.json"
  jq '.files["src/a.ts"].mutants |= map(.status = "Killed")' "$FIX/stryker.json" > "$strong"
  write_override "$r" "$strong"
  rc=0
  gate "$r" --auto-stamp --threshold 80 >/dev/null || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$(stamp_file "$r")" .status pass
  assert_json_field "$r/.harness/state/feat/mutation-rounds.json" .completedRounds 0
}

test_three_consecutive_errors_trip_breaker() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/malformed.json"
  local rc=0 i
  for i in 1 2; do
    rc=0; gate "$r" --auto-stamp >/dev/null || rc=$?
    assert_eq 2 "$rc" "error $i exits 2"
  done
  rc=0; gate "$r" --auto-stamp >/dev/null || rc=$?
  assert_eq 43 "$rc" "third consecutive error trips breaker"
  [ ! -f "$(stamp_file "$r")" ] || { echo "error must not stamp" >&2; return 1; }
}

test_reset_rounds_clears_breaker() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  gate "$r" --threshold 80 >/dev/null || true
  gate "$r" --threshold 80 >/dev/null || true
  local rc=0
  gate "$r" --reset-rounds >/dev/null || rc=$?
  assert_eq 0 "$rc"
  rc=0; gate "$r" --auto-stamp --threshold 70 >/dev/null || rc=$?
  assert_eq 0 "$rc" "run allowed after reset"
}

test_quick_fix_track_is_exempt() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  "$STAMP_GATE" track --class quick_fix --workspace "$r" >/dev/null
  local out rc=0
  out="$(gate "$r" --auto-stamp --threshold 99 2>&1)" || rc=$?
  assert_eq 0 "$rc" "quick_fix never gated"
  assert_contains "$out" "quick_fix"
  [ ! -f "$(stamp_file "$r")" ] || { echo "quick_fix must not stamp" >&2; return 1; }
}

pr_review_pass() { # repo
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider claude-cli \
    --model opus --effort high --plan docs/plans/plan.md --allow-file src/a.ts --workspace "$1" >/dev/null
}

test_verify_pr_stamps_requires_mutation_stamp() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  pr_review_pass "$r"
  local out rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$r" 2>&1)" || rc=$?
  [ "$rc" -ne 0 ] || { echo "verify-pr-stamps must fail without mutation stamp" >&2; return 1; }
  assert_contains "$out" "Error: verify-pr-stamps failed"
  assert_contains "$out" "mutation.json"
  gate "$r" --auto-stamp >/dev/null
  "$STAMP_GATE" verify-pr-stamps --workspace "$r"
}

test_verify_pr_stamps_accepts_skipped_with_reason_rejects_without() {
  local r; r="$(make_docs_only_repo)"
  gate "$r" --auto-stamp >/dev/null
  pr_review_pass "$r"
  "$STAMP_GATE" verify-pr-stamps --workspace "$r"
  local f; f="$(stamp_file "$r")"
  jq 'del(.reason)' "$f" > "$f.new" && mv "$f.new" "$f"
  local rc=0
  "$STAMP_GATE" verify-pr-stamps --workspace "$r" >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "skipped without reason must be rejected" >&2; return 1; }
}

test_verify_pr_stamps_rejects_stale_or_tampered_mutation_stamp() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  gate "$r" --auto-stamp >/dev/null
  local f; f="$(stamp_file "$r")"
  # Tampered verdict
  jq '.status="fail"' "$f" > "$f.new" && mv "$f.new" "$f"
  pr_review_pass "$r"
  local out rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$r" 2>&1)" || rc=$?
  [ "$rc" -ne 0 ] || { echo "status=fail stamp must be rejected" >&2; return 1; }
  assert_contains "$out" "mutation.json"
  # Stale tree sha: new code commit after a valid stamp
  gate "$r" --auto-stamp >/dev/null
  echo 'export const a = 3;' > "$r/src/a.ts"
  git -C "$r" commit -qam "more"
  pr_review_pass "$r"
  rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$r" 2>&1)" || rc=$?
  [ "$rc" -ne 0 ] || { echo "stale mutation stamp must be rejected" >&2; return 1; }
  assert_contains "$out" "does not match current HEAD codeTreeSha"
}

test_pre_edit_guard_protects_mutation_state_files() {
  local r; r="$(make_gate_repo)"
  local fn out
  for fn in mutation.json mutation-rounds.json; do
    out=$(jq -nc --arg ws "$r" --arg path ".harness/state/feat/$fn" \
      '{cwd: $ws, tool_name: "Write", tool_input: {file_path: $path, content: "{}"}}' \
      | "$PRE_EDIT_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' deny "write to $fn must be denied"
  done
  out=$(jq -nc --arg ws "$r" \
    '{cwd: $ws, tool_name: "Write", tool_input: {file_path: ".harness/mutation.json", content: "{}"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' deny "write to .harness/mutation.json must be denied"
  out=$(jq -nc --arg ws "$r" \
    '{cwd: $ws, tool_name: "Edit", tool_input: {file_path: ".harness/mutation.json", old_string: "a", new_string: "b"}}' \
    | "$PRE_EDIT_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' deny "edit of .harness/mutation.json must be denied"
}

test_metrics_line_appended_and_ignored() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  gate "$r" --auto-stamp >/dev/null
  local m="$r/.harness/metrics.jsonl"
  [ -f "$m" ] || { echo "metrics.jsonl missing" >&2; return 1; }
  local line; line="$(tail -n 1 "$m")"
  assert_json_field "$line" .gate mutation
  assert_json_field "$line" .verdict pass
  assert_json_field "$line" .round 1
  assert_json_field "$line" .score 75
  assert_json_field "$line" .survivedCount 1
  assert_json_field "$line" .tool ts-stryker
  assert_json_field "$line" .mode tool
  assert_json_field "$line" .branch feat
  assert_json_field "$line" '.ts | length > 0' true
  git -C "$r" check-ignore -q .harness/metrics.jsonl || { echo "metrics.jsonl must be git-ignored" >&2; return 1; }
}

test_lessons_suggest_prints_only_never_writes() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  gate "$r" --threshold 80 >/dev/null || true
  printf '%s\n' '{"gate":"pre-pr","verdict":"FAIL","round":1,"branch":"feat","ts":"2026-01-01T00:00:00Z"}' >> "$r/.harness/metrics.jsonl"
  local out
  out="$("$STAMP_GATE" lessons-suggest --workspace "$r")"
  assert_contains "$out" "PROPOSED"
  assert_contains "$out" "src/a.ts"
  assert_contains "$out" "StringLiteral"
  assert_contains "$out" "[pre-pr]"
  [ ! -e "$r/docs/canon/lessons.md" ] || { echo "lessons-suggest must never write lessons.md" >&2; return 1; }
  [ -z "$(git -C "$r" status --porcelain --untracked-files=no)" ] || { echo "workspace must stay clean" >&2; return 1; }
}

test_lessons_suggest_without_metrics_is_graceful() {
  local r; r="$(make_gate_repo)"
  local out rc=0
  out="$("$STAMP_GATE" lessons-suggest --workspace "$r")" || rc=$?
  assert_eq 0 "$rc"
  assert_contains "$out" "No metrics"
}

test_git_diff_failure_returns_error_and_never_stamps() {
  local r; r="$(make_temp_repo)"
  (
    cd "$r"
    git checkout -qb develop
    mkdir -p src
    echo 'export const a = 1;' > src/a.ts
    git add -A && git commit -qm init
    git branch -D main 2>/dev/null || true
    git branch -D master 2>/dev/null || true
    git checkout -qb feat
    echo 'export const a = 2;' > src/a.ts
    git add -A && git commit -qm change
  )
  local out rc=0
  out="$(gate "$r" --auto-stamp)" || rc=$?
  assert_eq 2 "$rc" "missing base branch must exit 2"
  assert_json_field "$out" .status error
  [ ! -f "$(stamp_file "$r")" ] || { echo "git diff error must never stamp" >&2; return 1; }
}

test_invalid_threshold_and_tampered_stamp_rejected() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  local t rc
  for t in 0 -1; do
    rc=0; gate "$r" --auto-stamp --threshold "$t" >/dev/null || rc=$?
    assert_eq 2 "$rc" "threshold $t must exit 2"
    [ ! -f "$(stamp_file "$r")" ] || { echo "invalid threshold must never stamp" >&2; return 1; }
  done
  # Valid stamp then tamper threshold below 70 -> verify-pr-stamps rejects
  gate "$r" --auto-stamp >/dev/null
  pr_review_pass "$r"
  local f; f="$(stamp_file "$r")"
  jq '.threshold = 50' "$f" > "$f.new" && mv "$f.new" "$f"
  rc=0
  "$STAMP_GATE" verify-pr-stamps --workspace "$r" >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "threshold < 70 in stamp must be rejected" >&2; return 1; }
  # Tamper score < threshold -> verify-pr-stamps rejects
  jq '.threshold = 80 | .score = 75' "$f" > "$f.new" && mv "$f.new" "$f"
  rc=0
  "$STAMP_GATE" verify-pr-stamps --workspace "$r" >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "score < threshold in stamp must be rejected" >&2; return 1; }
}

test_pre_command_guard_asks_low_threshold_and_llm_report() {
  local r; r="$(make_gate_repo)"
  local out
  out=$(jq -nc --arg ws "$r" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh mutation --auto-stamp --threshold 50"}}' \
    | "$PRE_CMD_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' ask "low threshold must ask"
  out=$(jq -nc --arg ws "$r" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh mutation --auto-stamp --threshold abc"}}' \
    | "$PRE_CMD_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' ask "non-numeric threshold must ask"
  out=$(jq -nc --arg ws "$r" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh mutation --auto-stamp --llm-report report.json"}}' \
    | "$PRE_CMD_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' ask "--llm-report must ask"
  out=$(jq -nc --arg ws "$r" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: "./scripts/stamp-gate.sh mutation --auto-stamp --threshold 75"}}' \
    | "$PRE_CMD_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' allow "threshold >= 70 without --llm-report must allow"
}

test_corrupt_rounds_file_fails_closed_with_43() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  mkdir -p "$r/.harness/state/feat"
  printf 'not valid json\n' > "$r/.harness/state/feat/mutation-rounds.json"
  local rc=0
  gate "$r" --auto-stamp >/dev/null 2>&1 || rc=$?
  assert_eq 43 "$rc" "corrupt mutation-rounds.json must fail closed with 43"
  [ ! -f "$(stamp_file "$r")" ] || { echo "corrupt rounds file must never stamp" >&2; return 1; }
}

test_dirty_working_tree_fails_closed_and_never_stamps() {
  local r; r="$(make_gate_repo)"
  write_override "$r" "$FIX/stryker.json"
  # Uncommitted code change must fail closed with exit 2 and never write mutation.json
  echo 'export const a = 999;' > "$r/src/a.ts"
  local out rc=0
  out="$(gate "$r" --auto-stamp 2>/dev/null)" || rc=$?
  assert_eq 2 "$rc" "dirty working tree must exit 2"
  assert_json_field "$out" .status error
  assert_contains "$out" "uncommitted changes"
  [ ! -f "$(stamp_file "$r")" ] || { echo "dirty tree must never stamp" >&2; return 1; }
  # Clean working tree succeeds and tool report artifact is cleaned up (tree stays clean)
  git -C "$r" checkout -- src/a.ts
  rc=0
  gate "$r" --auto-stamp >/dev/null || rc=$?
  assert_eq 0 "$rc" "clean tree passes"
  [ -f "$(stamp_file "$r")" ] || { echo "clean tree must stamp" >&2; return 1; }
  [ ! -f "$r/reports/mutation/mutation.json" ] || { echo "tool report artifact must be cleaned up after parsing" >&2; return 1; }

  # Mid-run dirty working tree (tool modifies src/a.ts during run) must exit 2 and never stamp
  rm -f "$(stamp_file "$r")"
  printf '{"id":"mid-dirty","check":"true","run":"mkdir -p reports/mutation && cp %s reports/mutation/mutation.json && echo //mid >> src/a.ts","report":"reports/mutation/mutation.json","parser":"stryker"}\n' "$FIX/stryker.json" > "$r/.harness/mutation.json"
  rc=0
  out="$(gate "$r" --auto-stamp 2>/dev/null)" || rc=$?
  assert_eq 2 "$rc" "mid-run dirty working tree must exit 2"
  assert_json_field "$out" .status error
  [ ! -f "$(stamp_file "$r")" ] || { echo "mid-run dirty tree must never stamp" >&2; return 1; }
  git -C "$r" checkout -- src/a.ts

  # Mid-run HEAD movement (tool commits during run) must exit 2 and never stamp
  printf '{"id":"mid-commit","check":"true","run":"mkdir -p reports/mutation && cp %s reports/mutation/mutation.json && git commit --allow-empty -qm mid","report":"reports/mutation/mutation.json","parser":"stryker"}\n' "$FIX/stryker.json" > "$r/.harness/mutation.json"
  rc=0
  out="$(gate "$r" --auto-stamp 2>/dev/null)" || rc=$?
  assert_eq 2 "$rc" "mid-run HEAD movement must exit 2"
  assert_json_field "$out" .status error
  [ ! -f "$(stamp_file "$r")" ] || { echo "mid-run HEAD move must never stamp" >&2; return 1; }
}

test_dirty_agents_submodule_gitlink_does_not_block_mutation_gate() {
  local sub_up; sub_up="$(make_temp_repo)"
  echo '{}' > "$sub_up/plugin.json"
  git -C "$sub_up" add plugin.json && git -C "$sub_up" commit -qm "sub v1"

  local r; r="$(make_temp_repo)"
  mkdir -p "$r/src"
  echo 'export const a = 1;' > "$r/src/a.ts"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" -c protocol.file.allow=always submodule add -q "$sub_up" .agents/plugins/alps-cc-harness
  git -C "$r" commit -qm "add harness submodule"
  git -C "$r" checkout -qb feat
  echo 'export const a = 2;' > "$r/src/a.ts"
  echo 'test' > "$r/src/a.test.ts"
  git -C "$r" add -A && git -C "$r" commit -qm change

  # Advance submodule pointer without committing gitlink in host repo (M .agents/plugins/alps-cc-harness)
  echo '{"v":2}' > "$r/.agents/plugins/alps-cc-harness/plugin.json"
  git -C "$r/.agents/plugins/alps-cc-harness" add plugin.json
  git -C "$r/.agents/plugins/alps-cc-harness" -c user.name="Harness Test" -c user.email="harness@test.local" commit -qm "sub v2"
  assert_contains "$(git -C "$r" status --porcelain)" ".agents/plugins/alps-cc-harness"

  write_override "$r" "$FIX/stryker.json"
  local rc=0
  gate "$r" --auto-stamp >/dev/null || rc=$?
  assert_eq 0 "$rc" "dirty .agents/plugins/... submodule gitlink must not exit 2"
  assert_json_field "$(stamp_file "$r")" .status pass
  assert_json_field "$r/.harness/state/feat/mutation-rounds.json" .consecutiveErrors 0
}

test_local_git_merge_enforces_mutation_stamp() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/src" "$r/docs/walkthroughs"
  echo '.harness/' > "$r/.gitignore"
  echo 'export const a = 1;' > "$r/src/a.ts"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/merge-mut
  echo 'export const a = 2;' > "$r/src/a.ts"
  cat > "$r/docs/walkthroughs/feat-merge-mut.md" <<'MD'
# Walkthrough

## Mimari ve Akış
```mermaid
flowchart LR
  A --> B
```

```mermaid
sequenceDiagram
  U->>S: call
```

## Dosya Bazlı Değişiklik Analizi

### `src/a.ts`
- **Ne Değişti:** `a` sabiti `2` olarak güncellendi.
- **Neden Değişti:** Yerel merge mutasyon damgası testi için.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
|---|---|
| Mutation | Test kalitesi ölçümü |
MD
  git -C "$r" add -A && git -C "$r" commit -qm "feat change"

  # Stamp pr-review-pass.json for feat/merge-mut, but NO mutation.json yet
  local sha slug state_dir
  sha="$("$REPO_ROOT/scripts/stamp-gate.sh" tree-sha --workspace "$r")"
  slug="feat-merge-mut"
  state_dir="$r/.harness/state/$slug"
  mkdir -p "$state_dir"
  jq -n --arg sha "$sha" '{verdict:"PASS",codeTreeSha:$sha,criticalCount:0,importantCount:0,provider:"claude-cli",model:"sonnet",allowedFiles:[]}' > "$state_dir/pr-review-pass.json"

  git -C "$r" checkout -q main
  local guard="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
  local out
  # 1. Missing mutation.json -> deny
  out=$(jq -nc --arg ws "$r" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/merge-mut"}}' | HARNESS_DISABLE_DAEMON=1 "$guard")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' deny "local merge without mutation.json must be denied"
  assert_contains "$out" "mutation"

  # 2. Stale mutation.json -> deny
  jq -n '{status:"pass",codeTreeSha:"deadbeef",score:90,threshold:70,mode:"tool",tool:"ts-stryker"}' > "$state_dir/mutation.json"
  out=$(jq -nc --arg ws "$r" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/merge-mut"}}' | HARNESS_DISABLE_DAEMON=1 "$guard")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' deny "local merge with stale mutation.json must be denied"

  # 3. Valid mutation.json matching target tree SHA -> allow
  jq -n --arg sha "$sha" '{status:"pass",codeTreeSha:$sha,score:90,threshold:70,mode:"tool",tool:"ts-stryker"}' > "$state_dir/mutation.json"
  out=$(jq -nc --arg ws "$r" '{cwd: $ws, tool_name: "Bash", tool_input: {command: "git merge feat/merge-mut"}}' | HARNESS_DISABLE_DAEMON=1 "$guard")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' allow "local merge with valid mutation.json must be allowed"
}

run_tests
