#!/usr/bin/env bash
# Alps CC Harness - Self-improving loop tests: mutation stamp staleness, mutant memory, retro, Pre-PR metrics
set -euo pipefail

# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"

STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"
SESSION_START="$REPO_ROOT/scripts/hooks/session-start.sh"
LIB_DIR="$REPO_ROOT/scripts/lib"

# Repo with a feat branch commit; echoes path.
make_repo() {
  local r; r="$(make_temp_repo)"
  (
    cd "$r"
    echo 'export const a = 1;' > a.ts
    git add -A && git commit -qm init
    git checkout -qb feat
    echo 'export const a = 2;' > a.ts
    git add -A && git commit -qm change
  )
  echo "$r"
}

# Append raw metric lines (one JSON per arg) to .harness/metrics.jsonl
inject_metrics() {
  local r="$1"; shift
  mkdir -p "$r/.harness"
  local l
  for l in "$@"; do printf '%s\n' "$l" >> "$r/.harness/metrics.jsonl"; done
}

# python helper: evaluate snippet with harness_core imported as hc, workspace in $WS
hc_py() {
  local ws="$1"; shift
  WS="$ws" python3 -B - "$@" <<PY
import os, sys
sys.path.insert(0, "$LIB_DIR")
import harness_core as hc
from pathlib import Path
ws = Path(os.environ["WS"])
$(cat)
PY
}

SURV_A='{"gate":"mutation","verdict":"fail","survived":[{"file":"src/pay/calc.ts","line":10,"mutator":"ConditionalBoundary"},{"file":"src/pay/tax.ts","line":4,"mutator":"ConditionalBoundary"}],"branch":"feat"}'
SURV_B='{"gate":"mutation","verdict":"fail","survived":[{"file":"src/pay/calc.ts","line":12,"mutator":"ConditionalBoundary"},{"file":"src/ui/btn.ts","line":1,"mutator":"NegateConditionals"}],"branch":"feat"}'

# ---------------------------------------------------------------- 1. staleness

test_tree_state_reports_mutation_stamp_status() {
  local r; r="$(make_repo)"
  local out
  out="$(hc_py "$r" <<'EOF'
print(hc.compute_tree_and_stamp_state(ws)["mutationStampStatus"])
EOF
)"
  assert_eq "missing" "$out" "no mutation.json -> missing"

  stamp_mutation_pass "$r"
  out="$(hc_py "$r" <<'EOF'
print(hc.compute_tree_and_stamp_state(ws)["mutationStampStatus"])
EOF
)"
  assert_eq "fresh" "$out" "stamp bound to current tree -> fresh"

  echo 'export const a = 3;' > "$r/a.ts"
  git -C "$r" commit -qam "more"
  out="$(hc_py "$r" <<'EOF'
print(hc.compute_tree_and_stamp_state(ws)["mutationStampStatus"])
EOF
)"
  assert_eq "stale" "$out" "tree changed after stamp -> stale"

  # tampered score < threshold must report fail, not fresh
  stamp_mutation_pass "$r"
  jq '.status = "pass" | .threshold = 80 | .score = 75' "$r/.harness/state/feat/mutation.json" > "$r/.harness/state/feat/mutation.json.new"
  mv "$r/.harness/state/feat/mutation.json.new" "$r/.harness/state/feat/mutation.json"
  out="$(hc_py "$r" <<'EOF'
print(hc.compute_tree_and_stamp_state(ws)["mutationStampStatus"])
EOF
)"
  assert_eq "fail" "$out" "score < threshold -> fail"

  # skipped stamp without reason must report fail, not fresh
  stamp_mutation_pass "$r"
  jq 'del(.reason)' "$r/.harness/state/feat/mutation.json" > "$r/.harness/state/feat/mutation.json.new"
  mv "$r/.harness/state/feat/mutation.json.new" "$r/.harness/state/feat/mutation.json"
  out="$(hc_py "$r" <<'EOF'
print(hc.compute_tree_and_stamp_state(ws)["mutationStampStatus"])
EOF
)"
  assert_eq "fail" "$out" "skipped stamp without reason -> fail"
}

test_session_start_notice_names_stale_mutation_stamp() {
  local r; r="$(make_repo)"
  local head_oid; head_oid=$(git -C "$r" rev-parse HEAD)
  mkdir -p "$r/.harness/cache"
  jq -nc --arg head "$head_oid" '{
    schemaVersion: 1, headOid: $head, branch: "feat", slug: "feat",
    codeTreeSha: "abc", securityTreeSha: "def", track: "small_change",
    prReviewStampStatus: "fresh", prReviewStampValid: true, prReviewStampSha: "abc",
    uiStampStatus: "missing", uiStampValid: false, uiStampSha: "",
    mutationStampStatus: "stale", mutationStampValid: false, mutationStampSha: "000",
    prePrCircuitBreakerTripped: false, prAuditPending: false, prAuditSessionId: ""
  }' > "$r/.harness/cache/tree-state.json"
  local msg
  msg=$(jq -nc --arg ws "$r" '{cwd: $ws}' | "$SESSION_START" | jq -r '.hookSpecificOutput.additionalContext')
  assert_contains "$msg" "[DAEMON STAMP NOTICE]" "stale mutation stamp must emit stamp notice"
  assert_contains "$msg" "mutation" "notice must name mutation"
}

# ---------------------------------------------------------------- 2. mutant memory

test_lessons_suggest_aggregates_by_mutator_and_module() {
  local r; r="$(make_repo)"
  inject_metrics "$r" "$SURV_A" "$SURV_B"
  local out; out="$("$STAMP_GATE" lessons-suggest --workspace "$r")"
  assert_contains "$out" "PROPOSED TDD hint" "must emit PROPOSED TDD hints"
  assert_contains "$out" "ConditionalBoundary" "must name the repeating mutator"
  assert_contains "$out" "src/pay" "must name the module where mutants repeatedly survive"
  assert_contains "$out" "x3" "ConditionalBoundary survived 3 times in total"
  assert_not_contains "$out" "TDD hint [src/ui]" "single survivor in src/ui is not a repeat"
  [ ! -e "$r/docs/canon/lessons.md" ] || { echo "lessons-suggest must never write lessons.md" >&2; return 1; }
}

test_lessons_suggest_rejects_write_flags() {
  local r; r="$(make_repo)"
  local rc=0
  "$STAMP_GATE" lessons-suggest --workspace "$r" --write-approved "$r/x.md" >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "--write-approved must be rejected" >&2; return 1; }
  [ ! -e "$r/x.md" ] || { echo "no file may be written" >&2; return 1; }
}

# ---------------------------------------------------------------- 3. retro

test_retro_report_sections_and_numbers() {
  local r; r="$(make_repo)"
  inject_metrics "$r" "$SURV_A" "$SURV_B" \
    '{"gate":"mutation","verdict":"pass","mode":"tool"}' \
    '{"gate":"mutation","verdict":"skipped","mode":"skipped"}' \
    '{"gate":"mutation","verdict":"needs_llm","mode":"llm"}' \
    '{"gate":"mutation","verdict":"fail","circuitBreakerTripped":true}' \
    '{"gate":"pre-pr","verdict":"error","tool":"gemini","mode":"cli"}' \
    '{"gate":"pre-pr","verdict":"error","tool":"gemini","mode":"cli"}' \
    '{"gate":"pre-pr","verdict":"PASS","tool":"gemini","mode":"cli"}' \
    'not json at all'
  local out; out="$("$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/custom-retro.md")"
  assert_contains "$out" "# Harness Retro" "title"
  assert_contains "$out" "Gate FAIL oranları" "fail rates section"
  assert_contains "$out" "mutation" "mutation gate listed"
  assert_contains "$out" "En çok başarısız olan kapılar" "most failing gates"
  assert_contains "$out" "Devre kesici (exit 43): 1" "circuit breaker count"
  assert_contains "$out" "skipped/llm" "skipped/llm share"
  assert_contains "$out" "ConditionalBoundary" "top surviving mutators"
  assert_contains "$out" "Tekrarlayan hata sınıfları" "repeated error classes"
  assert_contains "$out" "pre-pr/error (gemini, cli)" "error class label"
  assert_contains "$out" "PROPOSED harness changes" "proposal section"
  assert_contains "$out" "uygulanmaz" "proposals are text only"
  [ -f "$r/.harness/state/custom-retro.md" ] || { echo "--out file not written" >&2; return 1; }
  assert_contains "$(cat "$r/.harness/state/custom-retro.md")" "# Harness Retro" "file content"
}

test_retro_separates_full_incremental_and_carried_mutation_runs() {
  local r; r="$(make_repo)"
  inject_metrics "$r" \
    '{"gate":"mutation","verdict":"pass","mode":"tool","durationSec":6000}' \
    '{"gate":"mutation","verdict":"pass","mode":"tool","runKind":"full","durationSec":7200}' \
    '{"gate":"mutation","verdict":"pass","mode":"tool","runKind":"incremental","durationSec":600,"rerunFileCount":3,"carriedFileCount":89}' \
    '{"gate":"mutation","verdict":"pass","mode":"tool","runKind":"carried","durationSec":1,"rerunFileCount":0,"carriedFileCount":92}'
  local out; out="$("$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/r.md")"
  assert_contains "$out" "Mutasyon koşu türleri (tam / artımlı / taşınan)"
  assert_contains "$out" "| full | 2 | 6600 | 13200 | 0 | 0 |" "legacy records without runKind count as full"
  assert_contains "$out" "| incremental | 1 | 600 | 600 | 3 | 89 |"
  assert_contains "$out" "| carried | 1 | 1 | 1 | 0 | 92 |"
  assert_contains "$out" "Artımlı koşu ortalaması tam koşunun"
}

test_retro_last_n_limits_records() {
  local r; r="$(make_repo)"
  inject_metrics "$r" \
    '{"gate":"mutation","verdict":"fail"}' \
    '{"gate":"mutation","verdict":"pass"}' \
    '{"gate":"mutation","verdict":"pass"}'
  local out; out="$("$STAMP_GATE" retro --workspace "$r" --last 2 --out "$r/.harness/state/r.md")"
  assert_contains "$out" "Kayıt sayısı: 2" "only last 2 records counted"
  out="$("$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/r.md")"
  assert_contains "$out" "Kayıt sayısı: 3" "all records counted by default"
}

test_retro_default_out_is_git_ignored_and_empty_metrics_ok() {
  local r; r="$(make_repo)"
  local out; out="$("$STAMP_GATE" retro --workspace "$r")"
  assert_contains "$out" "Kayıt sayısı: 0" "empty metrics handled"
  [ -f "$r/.harness/state/retro-report.md" ] || { echo "default report must be under .harness/state/" >&2; return 1; }
  assert_eq "" "$(git -C "$r" status --porcelain | grep -F retro || true)" "default report must be git-ignored"
}

test_retro_rejects_bad_args() {
  local r; r="$(make_repo)"
  local rc=0
  "$STAMP_GATE" retro --workspace "$r" --last abc >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "--last abc must fail" >&2; return 1; }
  rc=0
  "$STAMP_GATE" retro --workspace "$r" --bogus >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "unknown flag must fail" >&2; return 1; }
}

test_retro_rejects_protected_out_paths() {
  local r; r="$(make_repo)"
  mkdir -p "$r/.harness/state/feat"
  printf '{"circuitBreakerTripped":true}\n' > "$r/.harness/state/feat/mutation-rounds.json"
  local rc=0
  "$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/feat/mutation-rounds.json" >/dev/null 2>&1 || rc=$?
  [ "$rc" -ne 0 ] || { echo "retro --out into branch state dir must fail" >&2; return 1; }
  assert_json_field "$r/.harness/state/feat/mutation-rounds.json" .circuitBreakerTripped true

  local bad
  for bad in \
    "$r/.git/HEAD" \
    "$r/.harness/mutation.json" \
    "$r/hooks.json" \
    "$r/scripts/stamp-gate.sh" \
    "$r/rules/AGENTS.md" \
    "/tmp/escape.md" \
    "$r/.harness/state/not-md.json"; do
    rc=0
    "$STAMP_GATE" retro --workspace "$r" --out "$bad" >/dev/null 2>&1 || rc=$?
    [ "$rc" -ne 0 ] || { echo "retro --out '$bad' must be rejected" >&2; return 1; }
  done
  [ ! -e "$r/.harness/mutation.json" ] || { echo ".harness/mutation.json must not be created" >&2; return 1; }
  [ ! -e "$r/hooks.json" ] || { echo "hooks.json must not be created" >&2; return 1; }
  [ ! -e "/tmp/escape.md" ] || { echo "/tmp/escape.md must not be created" >&2; return 1; }

  # Sanitize newlines and backticks in metric strings
  # shellcheck disable=SC2016
  inject_metrics "$r" \
    '{"gate":"mutation\n`inject`","verdict":"error","tool":"bad`tool`\nline","mode":"cli","reason":"bad\r\n`reason`"}' \
    '{"gate":"mutation\n`inject`","verdict":"error","tool":"bad`tool`\nline","mode":"cli","reason":"bad\r\n`reason`"}' \
    '{"gate":"mutation","verdict":"fail","survived":[{"file":"src/a`b\nc.ts","line":1,"mutator":"M`1\nX"},{"file":"src/a`b\nc.ts","line":2,"mutator":"M`1\nX"}]}'
  local out; out="$("$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/sanitized.md")"
  # shellcheck disable=SC2016
  assert_not_contains "$out" 'bad`tool`' "backticks must be stripped from tool"
  assert_not_contains "$out" 'M`1' "backticks must be stripped from mutator"
  assert_contains "$out" "M1X" "sanitized mutator still rendered"
}

test_retro_never_touches_protection_layers() {
  local r; r="$(make_repo)"
  inject_metrics "$r" "$SURV_A" "$SURV_B"
  "$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/custom-retro.md" >/dev/null
  "$STAMP_GATE" lessons-suggest --workspace "$r" >/dev/null
  assert_eq "" "$(git -C "$r" status --porcelain --untracked-files=no)" "retro/lessons must not modify tracked files"
}

test_retro_skill_and_docs_reflect_feature() {
  local skill="$REPO_ROOT/skills/harness-retro/SKILL.md"
  [ -f "$skill" ] || { echo "skills/harness-retro/SKILL.md missing" >&2; return 1; }
  local c; c="$(cat "$skill")"
  assert_contains "$c" "name: harness-retro" "frontmatter name"
  assert_contains "$c" "stamp-gate.sh retro" "skill uses retro command"
  assert_contains "$c" "AskUserQuestion" "skill asks user before rule/skill change"
  assert_contains "$c" "PR" "skill routes proposals through PR"
  assert_contains "$c" "hooks.json" "skill forbids auto-edit of hooks.json"
  assert_contains "$c" "Eşik kalibrasyonu" "skill documents threshold calibration review"
  assert_contains "$c" "Taslak mutasyon profili" "skill documents draft mutation profile review"
  assert_contains "$(cat "$REPO_ROOT/README.md")" "stamp-gate.sh retro" "README bullet"
  assert_contains "$(cat "$REPO_ROOT/README.md")" "mutmut" "README lists python-mutmut"
  assert_contains "$(cat "$REPO_ROOT/README.md")" "go-mutesting" "README lists go-mutesting"
  assert_contains "$(cat "$REPO_ROOT/README.md")" "cargo-mutants" "README lists rust-cargo-mutants"
  assert_contains "$(cat "$REPO_ROOT/README.md")" "| **Harness Retro" "README glossary row"
  assert_contains "$(cat "$REPO_ROOT/rules/AGENTS.md")" "harness-retro" "AGENTS.md line"
  assert_eq "## Teknik Terimler Sözlüğü" "$(grep '^## ' "$REPO_ROOT/README.md" | tail -n 1)" "README must still end with glossary"
}

# ---------------------------------------------------------------- 3b. threshold calibration & draft profile

test_threshold_calibration_tighten_review_calibrated_and_insufficient() {
  local r; r="$(make_repo)"
  hc_py "$r" <<'EOF'
# < 3 scored runs -> insufficient
c0 = hc.compute_threshold_calibration([
    {"gate": "mutation", "score": 85, "threshold": 70},
    {"gate": "mutation", "score": 90, "threshold": 70},
])
assert c0["status"] == "insufficient_data", c0

# mean >= threshold + 10 and min >= threshold -> tighten (rounded to nearest 5, <= 95)
c1 = hc.compute_threshold_calibration([
    {"gate": "mutation", "verdict": "pass", "score": 86, "threshold": 70},
    {"gate": "mutation", "verdict": "pass", "score": 90, "threshold": 70},
    {"gate": "mutation", "verdict": "pass", "score": 94, "threshold": 70},
])
assert c1["status"] == "tighten", c1
assert c1["suggestedThreshold"] == 80, c1
assert c1["mean"] == 90.0 and c1["median"] == 90.0 and c1["min"] == 86.0, c1

# mean < threshold and repeated FAILs/breakers -> review
c2 = hc.compute_threshold_calibration([
    {"gate": "mutation", "verdict": "fail", "score": 50, "threshold": 70},
    {"gate": "mutation", "verdict": "fail", "score": 55, "threshold": 70, "circuitBreakerTripped": True},
    {"gate": "mutation", "verdict": "fail", "score": 60, "threshold": 70},
])
assert c2["status"] == "review", c2
assert c2["suggestedThreshold"] is None, c2

# well-calibrated
c3 = hc.compute_threshold_calibration([
    {"gate": "mutation", "verdict": "pass", "score": 72, "threshold": 70},
    {"gate": "mutation", "verdict": "pass", "score": 75, "threshold": 70},
    {"gate": "mutation", "verdict": "pass", "score": 78, "threshold": 70},
])
assert c3["status"] == "calibrated", c3
EOF
}

test_retro_includes_threshold_calibration_and_never_edits_config() {
  local r; r="$(make_repo)"
  inject_metrics "$r" \
    '{"gate":"mutation","verdict":"pass","mode":"tool","score":86,"threshold":70}' \
    '{"gate":"mutation","verdict":"pass","mode":"tool","score":90,"threshold":70}' \
    '{"gate":"mutation","verdict":"pass","mode":"tool","score":94,"threshold":70}'
  local out; out="$("$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/custom-retro.md")"
  assert_contains "$out" "## Eşik kalibrasyonu önerisi" "calibration section present"
  assert_contains "$out" "80" "suggested threshold shown"
  [ ! -e "$r/.harness/mutation.json" ] || { echo "retro must never create .harness/mutation.json" >&2; return 1; }
}

test_retro_includes_draft_profile_suggestion_for_llm_runs() {
  local r; r="$(make_repo)"
  inject_metrics "$r" \
    '{"gate":"mutation","verdict":"pass","mode":"llm","tool":"llm","score":80,"threshold":70,"changedFiles":["lib/billing.rb"],"survived":[{"file":"lib/billing.rb","line":12,"mutator":"flip-if"}]}'
  local out; out="$("$STAMP_GATE" retro --workspace "$r" --out "$r/.harness/state/custom-retro.md")"
  assert_contains "$out" "## Taslak mutasyon profili önerisi" "draft profile section present"
  assert_contains "$out" ".harness/mutation.json" "mentions target config path"
  assert_contains "$out" "custom-rb" "suggests custom profile id for unknown extension"
  assert_contains "$out" "{changed_files}" "draft snippet includes run placeholder"
  [ ! -e "$r/.harness/mutation.json" ] || { echo "retro must never write .harness/mutation.json" >&2; return 1; }
}

# ---------------------------------------------------------------- 4. Pre-PR metrics emission

test_pre_pr_round_result_appends_metric() {
  local r; r="$(make_repo)"
  hc_py "$r" <<'EOF'
state_dir = hc.get_state_dir(ws)
profile = hc.REVIEW_PROFILES["pre-pr"]
kind, payload, _ = hc._run_pre_pr_external_review_phase5(
    False, {}, 0, state_dir / "d.patch", [], "", None, "h", 1, "m", "cli", 1,
    "sha", profile, "gemini", [], state_dir / "r1.md", [], state_dir, "s", [],
    "effort", "model", "FAIL", ws)
assert kind == "R"
EOF
  local line; line="$(tail -n 1 "$r/.harness/metrics.jsonl")"
  assert_json_field "$line" .gate pre-pr
  assert_json_field "$line" .verdict FAIL
  assert_json_field "$line" .importantCount 1
  assert_json_field "$line" .tool gemini
  assert_json_field "$line" .branch feat
}

test_pre_pr_consecutive_error_appends_metric_and_trips() {
  local r; r="$(make_repo)"
  hc_py "$r" <<'EOF'
state_dir = hc.get_state_dir(ws)
profile = hc.REVIEW_PROFILES["pre-pr"]
for _ in range(3):
    hc._record_pre_pr_consecutive_error(state_dir, profile, {}, {"status": "error", "provider": "gemini", "mode": "cli"}, 2)
EOF
  assert_eq "3" "$(grep -c '"verdict": *"error"' "$r/.harness/metrics.jsonl")" "three error metrics"
  local last; last="$(tail -n 1 "$r/.harness/metrics.jsonl")"
  assert_json_field "$last" .circuitBreakerTripped true
  assert_json_field "$last" .tool gemini
}

run_tests
