#!/usr/bin/env bash
# Alps CC Harness - Mutation after Pre-PR + incremental re-approval tests (v1.0.6)
set -euo pipefail

# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"
export HARNESS_DISABLE_DAEMON=1

STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"
PRE_CMD_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
FIX="$REPO_ROOT/tests/fixtures/mutation"

# Fake `dotnet stryker` with PER-FILE results.
#   $STUB_DIR/results/<File.cs>  -> "<killed> <survived>" (default "1 0")
# Every run is logged to $STUB_DIR/calls.log as `run <project-stem> mutate=<non-exclude --mutate globs>`.
make_inc_stub() { # dir
  local d="$1"; mkdir -p "$d/bin" "$d/results"
  cat > "$d/bin/dotnet" <<'STUB'
#!/usr/bin/env bash
[ "$1" = "stryker" ] || exit 9
shift
[ "${1:-}" = "--help" ] && exit 0
proj="" out="" mut=()
while [ $# -gt 0 ]; do
  case "$1" in
    --project) proj="$2"; shift 2 ;;
    --output) out="$2"; shift 2 ;;
    --mutate) case "$2" in '!'*) ;; *) mut+=("$2") ;; esac; shift 2 ;;
    *) shift ;;
  esac
done
stem="$(basename "$proj" .csproj)"
echo "run $stem mutate=${mut[*]}" >> "$STUB_DIR/calls.log"
mkdir -p "$out/reports"
python3 - "$STUB_DIR/results" "$out/reports/mutation-report.json" "${mut[@]}" <<'P'
import json, os, sys
res, dest, globs = sys.argv[1], sys.argv[2], sys.argv[3:]
files = {}
for g in globs:
    name = g.replace("**/", "")
    k, s = 1, 0
    p = os.path.join(res, os.path.basename(name))
    if os.path.isfile(p):
        k, s = [int(x) for x in open(p).read().split()]
    m = [{"status": "Killed", "mutatorName": "Arith", "location": {"start": {"line": i + 1}}} for i in range(k)]
    m += [{"status": "Survived", "mutatorName": "Cond", "location": {"start": {"line": 100 + i}}} for i in range(s)]
    files[name] = {"mutants": m}
json.dump({"files": files}, open(dest, "w"))
P
exit 0
STUB
  chmod +x "$d/bin/dotnet"
  # killed survived  -> 56 killed / 14 survived = 80 over five files
  printf '8 2\n' > "$d/results/A.cs"; printf '10 0\n' > "$d/results/B.cs"; printf '5 5\n' > "$d/results/C.cs"
  printf '19 1\n' > "$d/results/P.cs"; printf '14 6\n' > "$d/results/Q.cs"
}

INC_CFG='{"profile":"dotnet-stryker","root":"backend","groups":[
 {"name":"core","projects":["src/Core/Core.csproj","src/Cache/Cache.csproj"],"testProjects":["tests/Unit/Unit.csproj"]},
 {"name":"pers","projects":["src/Pers/*.csproj"],"testProjects":["tests/Integ/Integ.csproj","tests/Unit/Unit.csproj"]}]}'

# main + feat branch that touches five production files in two groups.
make_inc_repo() {
  local r; r="$(make_temp_repo)"
  local b="$r/backend"
  mkdir -p "$b/src/Core" "$b/src/Cache" "$b/src/Pers" "$b/tests/Unit" "$b/tests/Integ" "$r/.harness"
  echo '<Solution/>' > "$b/X.slnx"
  local p
  for p in Core Cache Pers; do echo '<Project/>' > "$b/src/$p/$p.csproj"; done
  for p in Unit Integ; do echo '<Project/>' > "$b/tests/$p/$p.csproj"; done
  echo 'class A { int F(int x) { return x + 1; } }' > "$b/src/Core/A.cs"
  echo 'class B { int F(int x) { return x + 2; } }' > "$b/src/Core/B.cs"
  echo 'class C { int F(int x) { return x + 3; } }' > "$b/src/Cache/C.cs"
  echo 'class P { int F(int x) { return x + 4; } }' > "$b/src/Pers/P.cs"
  echo 'class Q { int F(int x) { return x + 5; } }' > "$b/src/Pers/Q.cs"
  echo 'class ATests { }' > "$b/tests/Unit/ATests.cs"
  echo 'class IntegTests { }' > "$b/tests/Integ/IntegTests.cs"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat
  local f
  for f in src/Core/A.cs src/Core/B.cs src/Cache/C.cs src/Pers/P.cs src/Pers/Q.cs; do echo "// c1" >> "$b/$f"; done
  git -C "$r" add -A && git -C "$r" commit -qm change
  printf '%s\n' "$INC_CFG" > "$r/.harness/mutation.json"
  echo "$r"
}

commit_append() { # repo file... (paths relative to backend/)
  local r="$1"; shift
  local f
  for f in "$@"; do echo "// edit" >> "$r/backend/$f"; done
  git -C "$r" add -A && git -C "$r" commit -qm edit
}

stamp() { echo "$1/.harness/state/feat/mutation.json"; }

# mutation gate with the stub on PATH. Args: repo stub [gate args...]
mgate() {
  local r="$1" stub="$2"; shift 2
  PATH="$stub/bin:$PATH" STUB_DIR="$stub" "$STAMP_GATE" mutation --workspace "$r" "$@"
}

pr_pass() { # repo
  "$STAMP_GATE" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli \
    --model opus --effort high --workspace "$1" >/dev/null
}

setup_full() { # sets R and STUB globals after a stamped full run
  R="$(make_inc_repo)"; STUB="$(make_temp_repo)"; make_inc_stub "$STUB"
  pr_pass "$R"
  mgate "$R" "$STUB" --auto-stamp >/dev/null
}

calls() { cat "$STUB/calls.log" 2>/dev/null || true; }

# ------------------------------------------------------------------ order / dependency
test_mutation_without_pre_pr_warns_but_does_not_block() {
  local r stub; r="$(make_inc_repo)"; stub="$(make_temp_repo)"; make_inc_stub "$stub"
  local out err rc=0
  out="$(mgate "$r" "$stub" --auto-stamp 2>"$stub/err.txt")" || rc=$?
  err="$(cat "$stub/err.txt")"
  assert_eq 0 "$rc" "early mutation must not be blocked: $err"
  assert_contains "$err" "without a valid Pre-PR approval"
  assert_json_field "$out" '.warnings | length' 1
  assert_json_field "$out" .stamped true
  # with a valid Pre-PR approval there is no warning
  git -C "$r" checkout -q -b feat2
  rm -f "$r/.harness/state/feat/mutation.json"
  pr_pass "$r"
  rc=0; out="$(mgate "$r" "$stub" --auto-stamp 2>"$stub/err2.txt")" || rc=$?
  assert_eq 0 "$rc"
  assert_not_contains "$(cat "$stub/err2.txt")" "Pre-PR approval"
  assert_json_field "$out" '.warnings // [] | length' 0
}

# ------------------------------------------------------------------ full run records the base
test_full_run_records_base_and_per_file_results() {
  setup_full
  local f; f="$(stamp "$R")"
  assert_json_field "$f" .status pass
  assert_json_field "$f" .schemaVersion 2
  assert_json_field "$f" .runKind full
  assert_json_field "$f" .basedOn null
  assert_json_field "$f" .headOid "$(git -C "$R" rev-parse HEAD)"
  assert_json_field "$f" .codeTreeSha "$("$STAMP_GATE" tree-sha --workspace "$R")"
  assert_json_field "$f" .fullReason "no previous mutation approval (baseline)"
  assert_json_field "$f" '.fileResults | length' 5
  assert_json_field "$f" '.mutatedFiles | length' 5
  assert_json_field "$f" '.score' 80
  assert_json_field "$f" '[.fileResults[] | select(.files[0] | endswith("src/Core/A.cs"))][0] | [.killed,.survived,.noCoverage,.group] | join(",")' "8,2,0,core"
  assert_json_field "$f" '.configHash | length > 0' true
  assert_json_field "$f" '.prePrCodeTreeSha | length > 0' true
}

# ------------------------------------------------------------------ incremental
test_incremental_reruns_only_changed_production_file_and_carries_rest() {
  setup_full
  local old_sha; old_sha="$(jq -r .codeTreeSha "$(stamp "$R")")"
  : > "$STUB/calls.log"
  commit_append "$R" src/Core/A.cs
  printf '2 8\n' > "$STUB/results/A.cs"
  local out rc=0
  out="$(mgate "$R" "$STUB" --auto-stamp)" || rc=$?
  assert_eq 0 "$rc" "$out"
  # the stub saw exactly one run, for exactly one file
  assert_eq "run Core mutate=**/A.cs" "$(calls)" "only the changed file is mutated"
  local f; f="$(stamp "$R")"
  assert_json_field "$f" .runKind incremental
  assert_json_field "$f" .basedOn.codeTreeSha "$old_sha"
  assert_json_field "$f" '.chain | length' 1
  assert_json_field "$f" '.mutatedFiles | join(",")' "backend/src/Core/A.cs"
  assert_json_field "$f" '.mutatedFiles | length' 1
  assert_json_field "$f" '.carriedFiles | length' 4
  assert_json_field "$f" '.incremental.rerunGroups | join(",")' core
  assert_json_field "$f" '.incremental.carriedGroups | join(",")' pers
  # weighted score: killed 56-8+2 = 50, survived 14-2+8 = 20 -> 50/70
  assert_json_field "$f" .score 71.43
  assert_json_field "$f" '[.fileResults[] | select(.files[0] | endswith("A.cs"))][0].survived' 8
  assert_json_field "$f" '[.fileResults[] | select(.files[0] | endswith("B.cs"))][0].killed' 10
  assert_json_field "$f" .codeTreeSha "$("$STAMP_GATE" tree-sha --workspace "$R")"
  assert_json_field "$out" '.groups | map(select(.name=="pers"))[0].status' carried
  assert_json_field "$out" '.groups | map(select(.name=="core"))[0].status' ok
  assert_contains "$(jq -r .reason "$f")" "incremental: 1 file(s) re-run, 4 carried"
  # second hop keeps the chain traceable
  local mid_sha; mid_sha="$(jq -r .codeTreeSha "$f")"
  : > "$STUB/calls.log"
  commit_append "$R" src/Pers/P.cs
  mgate "$R" "$STUB" --auto-stamp >/dev/null
  assert_eq "run Pers mutate=**/P.cs" "$(calls)"
  assert_json_field "$f" .basedOn.codeTreeSha "$mid_sha"
  assert_json_field "$f" '.chain | length' 2
  assert_json_field "$f" '.chain[0].codeTreeSha' "$old_sha"
  assert_json_field "$f" '.fileResults | length' 5
  pr_pass "$R"
  "$STAMP_GATE" verify-pr-stamps --workspace "$R"
}

test_incremental_score_below_threshold_fails_with_unchanged_breaker() {
  setup_full
  local before; before="$(jq -r .codeTreeSha "$(stamp "$R")")"
  commit_append "$R" src/Core/A.cs
  printf '0 40\n' > "$STUB/results/A.cs"        # 46 killed / 52 survived = 46.9 < 70
  local out rc=0
  out="$(mgate "$R" "$STUB" --auto-stamp)" || rc=$?
  assert_eq 1 "$rc" "$out"
  assert_json_field "$out" .status fail
  assert_json_field "$out" .runKind incremental
  assert_json_field "$out" .stamped false
  assert_json_field "$(stamp "$R")" .codeTreeSha "$before" "a failing run must not replace the stamp"
  rc=0; out="$(mgate "$R" "$STUB" --auto-stamp)" || rc=$?
  assert_eq 43 "$rc" "2nd FAIL trips the circuit breaker: $out"
  rc=0; mgate "$R" "$STUB" --auto-stamp >/dev/null 2>&1 || rc=$?
  assert_eq 43 "$rc" "breaker stays tripped"
}

test_threshold_and_ask_locks_unchanged_for_new_flags() {
  local r; r="$(make_inc_repo)"
  local out cmd
  for cmd in "mutation --auto-stamp --incremental --threshold 50" "mutation --auto-stamp --full --threshold 69" \
             "mutation --incremental --llm-report r.json"; do
    out=$(jq -nc --arg ws "$r" --arg c "./scripts/stamp-gate.sh $cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $c}}' | "$PRE_CMD_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' ask "must still ask: $cmd"
  done
  for cmd in "mutation --auto-stamp --incremental" "mutation --auto-stamp --full --threshold 80"; do
    out=$(jq -nc --arg ws "$r" --arg c "./scripts/stamp-gate.sh $cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $c}}' | "$PRE_CMD_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' allow "must not ask: $cmd"
  done
}

# ------------------------------------------------------------------ test-only changes
test_test_only_add_or_modify_keeps_both_approvals_and_never_calls_the_tool() {
  setup_full
  local old_sha; old_sha="$(jq -r .codeTreeSha "$(stamp "$R")")"
  echo 'class BTests { }' > "$R/backend/tests/Unit/BTests.cs"
  echo '// more' >> "$R/backend/tests/Unit/ATests.cs"
  git -C "$R" add -A && git -C "$R" commit -qm "tests"
  : > "$STUB/calls.log"
  local out rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$R" 2>&1)" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_contains "$out" "mutation.json: test-only change (added: 1, modified: 1)"
  assert_contains "$out" "mutation stamp still valid"
  assert_contains "$out" "pr-review-pass.json: test-only change"
  # a (cheap) re-stamp must not start the tool either
  rc=0; out="$(mgate "$R" "$STUB" --auto-stamp)" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_eq "" "$(calls)" "stub must not be called for test-only changes"
  local f; f="$(stamp "$R")"
  assert_json_field "$f" .runKind carried
  assert_json_field "$f" .score 80
  assert_json_field "$f" .basedOn.codeTreeSha "$old_sha"
  assert_json_field "$f" .codeTreeSha "$("$STAMP_GATE" tree-sha --workspace "$R")"
  assert_json_field "$f" '.incremental.classification.state' test-only
  assert_json_field "$f" '.mutatedFiles | length' 0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$R" 2>&1)"
  assert_not_contains "$out" "mutation.json: test-only"
}

test_deleted_test_reruns_only_the_affected_group_and_stales_the_stamps() {
  setup_full
  git -C "$R" rm -q backend/tests/Integ/IntegTests.cs && git -C "$R" commit -qm "drop test"
  local out rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$R" 2>&1)" || rc=$?
  assert_eq 1 "$rc" "$out"
  assert_contains "$out" "does not match current HEAD codeTreeSha"
  assert_contains "$out" "test files deleted: backend/tests/Integ/IntegTests.cs"
  : > "$STUB/calls.log"
  rc=0; out="$(mgate "$R" "$STUB" --auto-stamp)" || rc=$?
  assert_eq 0 "$rc" "$out"
  # Integ.csproj only serves group "pers": its 2 files re-run (one unit), "core" is carried
  assert_eq "run Pers mutate=**/P.cs **/Q.cs" "$(calls)"
  local f; f="$(stamp "$R")"
  assert_json_field "$f" .runKind incremental
  assert_json_field "$f" '.incremental.rerunGroups | join(",")' pers
  assert_json_field "$f" '.carriedFiles | length' 3
  assert_json_field "$f" '.incremental.classification.testDeleted | length' 1
}

test_deleted_or_renamed_production_file_reruns_its_group() {
  setup_full
  git -C "$R" rm -q backend/src/Pers/P.cs && git -C "$R" commit -qm "drop P"
  : > "$STUB/calls.log"
  mgate "$R" "$STUB" --auto-stamp >/dev/null
  assert_eq "run Pers mutate=**/Q.cs" "$(calls)" "whole group re-runs; deleted file is dropped"
  local f; f="$(stamp "$R")"
  assert_json_field "$f" '.fileResults | length' 4
  assert_json_field "$f" '.incremental.droppedFiles | join(",")' "backend/src/Pers/P.cs"
  # rename = delete + add
  git -C "$R" mv backend/src/Pers/Q.cs backend/src/Pers/Q2.cs && git -C "$R" commit -qm "rename"
  : > "$STUB/calls.log"
  mgate "$R" "$STUB" --auto-stamp >/dev/null
  assert_eq "run Pers mutate=**/Q2.cs" "$(calls)"
  assert_json_field "$f" '.fileResults | length' 4
}

# ------------------------------------------------------------------ safe fallbacks
test_config_change_corrupt_legacy_and_broken_baselines_fall_back_to_full() {
  setup_full
  local f; f="$(stamp "$R")"
  commit_append "$R" src/Core/A.cs
  # 1. profile / group configuration changed
  printf '%s\n' "$INC_CFG" | jq '.timeout=4000' > "$R/.harness/mutation.json"
  local out; out="$(mgate "$R" "$STUB" --dry-run)"
  assert_json_field "$out" .runKind full
  assert_contains "$(jq -r .fullReason <<<"$out")" "configuration changed"
  printf '%s\n' "$INC_CFG" > "$R/.harness/mutation.json"
  # 2. dry-run of the same state is incremental and runs nothing
  : > "$STUB/calls.log"
  out="$(mgate "$R" "$STUB" --dry-run)"
  assert_json_field "$out" .runKind incremental
  assert_json_field "$out" '.incremental.rerunFiles | length' 1
  assert_eq "" "$(calls)"
  # 3. legacy 1.0.5 stamp (no schemaVersion/fileResults)
  cp "$f" "$f.bak"
  jq 'del(.schemaVersion)' "$f.bak" > "$f"
  out="$(mgate "$R" "$STUB" --dry-run)"
  assert_json_field "$out" .runKind full
  assert_contains "$(jq -r .fullReason <<<"$out")" "legacy"
  # 4. corrupt JSON
  echo '{not json' > "$f"
  out="$(mgate "$R" "$STUB" --dry-run)"
  assert_json_field "$out" .runKind full
  assert_contains "$(jq -r .fullReason <<<"$out")" "corrupt"
  # 5. chain broken (headOid does not belong to the stamped tree sha)
  jq --arg h "$(git -C "$R" rev-parse HEAD)" '.headOid=$h' "$f.bak" > "$f"
  out="$(mgate "$R" "$STUB" --dry-run)"
  assert_json_field "$out" .runKind full
  assert_contains "$(jq -r .fullReason <<<"$out")" "chain broken"
  # 6. real run with a broken baseline re-runs everything
  : > "$STUB/calls.log"
  mgate "$R" "$STUB" --auto-stamp >/dev/null
  assert_eq 3 "$(calls | wc -l | tr -d ' ')" "full run = Core, Cache and Pers units"
  assert_json_field "$f" .runKind full
  assert_json_field "$f" '.mutatedFiles | length' 5
}

test_build_config_change_falls_back_to_full() {
  setup_full
  echo '<!-- pkg bump -->' >> "$R/backend/src/Core/Core.csproj"
  git -C "$R" commit -qam "csproj"
  local out; out="$(mgate "$R" "$STUB" --dry-run)"
  assert_json_field "$out" .runKind full
  assert_contains "$(jq -r .fullReason <<<"$out")" "build/config files changed"
}

test_full_flag_forces_full_and_incremental_flag_is_strict() {
  setup_full
  commit_append "$R" src/Core/A.cs
  : > "$STUB/calls.log"
  local out; out="$(mgate "$R" "$STUB" --auto-stamp --full)"
  assert_json_field "$out" .runKind full
  assert_json_field "$out" .fullReason "forced by --full"
  assert_eq 3 "$(calls | wc -l | tr -d ' ')"
  assert_json_field "$(stamp "$R")" .runKind full
  # --incremental refuses to silently fall back to a multi-hour full run (config error, no counter consumed)
  rm -f "$(stamp "$R")"
  local rc=0
  out="$(mgate "$R" "$STUB" --auto-stamp --incremental 2>/dev/null)" || rc=$?
  assert_eq 2 "$rc" "$out"
  assert_contains "$(jq -r .reason <<<"$out")" "full run would be needed"
  assert_json_field "$R/.harness/state/feat/mutation-rounds.json" .consecutiveErrors 0
  rc=0; mgate "$R" "$STUB" --full --incremental >/dev/null 2>&1 || rc=$?
  assert_eq 1 "$rc" "--full and --incremental are exclusive"
}

# ------------------------------------------------------------------ verify-pr-stamps classification
test_verify_reports_actionable_message_for_production_changes() {
  setup_full
  commit_append "$R" src/Core/A.cs
  local out rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$R" 2>&1)" || rc=$?
  assert_eq 1 "$rc" "$out"
  # Pre-PR approval is checked first: regression-mode hint
  assert_contains "$out" "pr-review-pass.json codeTreeSha"
  assert_contains "$out" "production files changed: backend/src/Core/A.cs"
  assert_contains "$out" "review --kind pre-pr --auto-stamp"
  assert_contains "$out" "regression mode"
  # after a (re)approval of Pre-PR the mutation stamp is the stale one
  pr_pass "$R"
  rc=0; out="$("$STAMP_GATE" verify-pr-stamps --workspace "$R" 2>&1)" || rc=$?
  assert_eq 1 "$rc" "$out"
  assert_contains "$out" "mutation.json codeTreeSha"
  assert_contains "$out" "production files changed: backend/src/Core/A.cs"
  assert_contains "$out" "mutation --auto-stamp (incremental: only changed files re-run)"
  mgate "$R" "$STUB" --auto-stamp >/dev/null
  "$STAMP_GATE" verify-pr-stamps --workspace "$R"
}

test_pre_pr_approval_goes_stale_on_deleted_tests_and_docs() {
  setup_full
  mkdir -p "$R/docs"; echo "# d" > "$R/docs/note.md"
  git -C "$R" add -A && git -C "$R" commit -qm docs
  local out rc=0
  out="$("$STAMP_GATE" verify-pr-stamps --workspace "$R" 2>&1)" || rc=$?
  assert_eq 1 "$rc" "docs change after Pre-PR must go stale: $out"
  assert_contains "$out" "documentation changed"
  # docs are harmless for the mutation stamp itself
  pr_pass "$R"
  rc=0; "$STAMP_GATE" verify-pr-stamps --workspace "$R" >/dev/null 2>&1 || rc=$?
  assert_eq 0 "$rc" "docs-only drift keeps the mutation stamp valid"
}

test_walkthrough_and_parking_lot_do_not_count_as_drift() {
  setup_full
  mkdir -p "$R/docs/walkthroughs"; echo "w" > "$R/docs/walkthroughs/x.md"; echo "p" > "$R/docs/parking-lot.md"
  "$STAMP_GATE" verify-pr-stamps --workspace "$R"
}

# ------------------------------------------------------------------ docs follow the new order
_first_line() { grep -n -m1 -F -- "$2" "$1" | cut -d: -f1; }

test_docs_follow_the_new_gate_order() {
  local agents="$REPO_ROOT/rules/AGENTS.md" skill="$REPO_ROOT/skills/pre-pr-readiness/SKILL.md"
  local a_ui a_pre a_mut a_retro a_post a_ver
  a_ui="$(_first_line "$agents" "stamp-gate.sh ui")"
  a_pre="$(_first_line "$agents" "review --kind pre-pr --auto-stamp")"
  a_mut="$(_first_line "$agents" "stamp-gate.sh mutation --auto-stamp")"
  a_retro="$(_first_line "$agents" "stamp-gate.sh retro")"
  a_post="$(_first_line "$agents" "docs/walkthroughs/YYYY-MM-DD")"
  a_ver="$(_first_line "$agents" "stamp-gate.sh verify-pr-stamps")"
  [ "$a_ui" -le "$a_pre" ] && [ "$a_pre" -lt "$a_mut" ] && [ "$a_mut" -lt "$a_retro" ] \
    && [ "$a_retro" -lt "$a_post" ] && [ "$a_post" -lt "$a_ver" ] || {
    echo "AGENTS.md section 10 order must be ui/pre-pr -> mutation -> retro -> post-freeze -> verify ($a_ui $a_pre $a_mut $a_retro $a_post $a_ver)" >&2
    return 1
  }
  assert_not_contains "$(cat "$agents")" "1b." "old 1b numbering must be gone"
  assert_not_contains "$(cat "$agents")" "1c." "old 1c numbering must be gone"
  local pre mut retro post ver
  pre="$(_first_line "$skill" "### Adım 3: Birleşik 2 Turlu Pre-PR")"
  mut="$(_first_line "$skill" "### Adım 4: Mutasyon Kapısı")"
  retro="$(_first_line "$skill" "### Adım 5: Retro")"
  post="$(_first_line "$skill" "### Adım 6: Kod Donması Sonrası")"
  ver="$(_first_line "$skill" "### Adım 7: Son Kapı Doğrulaması")"
  [ -n "$pre" ] && [ -n "$mut" ] && [ -n "$retro" ] && [ -n "$post" ] && [ -n "$ver" ] \
    && [ "$pre" -lt "$mut" ] && [ "$mut" -lt "$retro" ] && [ "$retro" -lt "$post" ] && [ "$post" -lt "$ver" ] || {
    echo "pre-pr-readiness steps must run Pre-PR(3) -> mutation(4) -> retro(5) -> post-freeze(6) -> verify(7)" >&2
    return 1
  }
  assert_not_contains "$(cat "$skill")" "Adım 1.5" "old 'Adım 1.5' mutation step must be gone"
  assert_contains "$(cat "$skill")" "--incremental" "skill documents the incremental flag"
  assert_contains "$(cat "$skill")" "--full" "skill documents the full flag"
  assert_contains "$(cat "$REPO_ROOT/README.md")" "Build/Test -> UI -> 2-Tur pre-pr -> Mutation (artımlı)" "README flow diagram"
  assert_contains "$(cat "$REPO_ROOT/skills/harness-retro/SKILL.md")" "TDD -> Pre-PR -> mutasyon kapısı -> PR" "retro skill order"
  assert_not_contains "$(cat "$REPO_ROOT/skills/harness-orchestrator/SKILL.md")" "ve ardından **mutation kapısı**" "orchestrator must not run mutation right after tests"
}

run_tests
