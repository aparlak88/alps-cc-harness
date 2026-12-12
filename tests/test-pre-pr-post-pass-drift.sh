#!/usr/bin/env bash
# Alps CC Harness - Pre-PR engine after a PASS (v1.0.6): test-only drift keeps the approval,
# production drift re-reviews only the diff since the approved head (regression mode).
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"
export HARNESS_DISABLE_DAEMON=1

STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

# Fake agy: counts calls ($1/count), keeps every prompt ($1/calls.log), verdict from $1/verdict (PASS|FAIL).
_write_agy() { # dir
  local d="$1"; mkdir -p "$d"
  echo PASS > "$d/verdict"
  cat > "$d/agy" <<EOF
#!/usr/bin/env bash
if [ "\${1:-}" = "--help" ]; then
  printf 'Usage: agy [options]\n  --settings <json|path>  Settings for this run only\n  --print=<prompt>\n'
  exit 0
fi
echo x >> "$d/count"
{ printf '%s\0' "\$@"; printf '\n--CALL--\n'; } >> "$d/calls.log"
v="\$(cat "$d/verdict")"
echo "report"
if [ "\$v" = PASS ]; then
  echo 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"ok"}'
else
  echo 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":1,"importantCount":0,"summary":"bad"}'
fi
exit 0
EOF
  chmod +x "$d/agy"
}

_repo() {
  local repo; repo=$(make_temp_repo)
  echo "# Init" > "$repo/README.md"
  git -C "$repo" add README.md && git -C "$repo" commit -qm init
  git -C "$repo" checkout -qb feat
  mkdir -p "$repo/src" "$repo/tests"
  echo "export const double = (n: number) => n * 2;" > "$repo/src/Math.ts"
  echo "test('double', () => expect(double(2)).toBe(4));" > "$repo/tests/Math.test.ts"
  git -C "$repo" add -A && git -C "$repo" commit -qm "feat: math"
  echo "$repo"
}

_review() { # repo agy_dir
  HARNESS_AGY_BIN="$2/agy" "$STAMP_GATE" review --workspace "$1" --kind pre-pr --auto-stamp
}

_calls() { [ -f "$1/count" ] && wc -l < "$1/count" | tr -d ' ' || echo 0; }

test_test_only_commit_after_pass_is_answered_from_the_approval_without_a_review() {
  local r d; r="$(_repo)"; d="$(mktemp -d)"; _write_agy "$d"
  local out; out="$(_review "$r" "$d")"
  assert_json_field "$out" .verdict PASS
  assert_json_field "$out" .stamped true
  assert_eq 1 "$(_calls "$d")"
  local approved; approved="$(jq -r .codeTreeSha "$r/.harness/state/feat/pr-review-pass.json")"
  echo "test('triple', () => expect(1).toBe(1));" > "$r/tests/Other.test.ts"
  echo "// more" >> "$r/tests/Math.test.ts"
  git -C "$r" add -A && git -C "$r" commit -qm "tests"
  out="$(_review "$r" "$d")"
  assert_json_field "$out" .cached true
  assert_json_field "$out" .verdict PASS
  assert_json_field "$out" .driftClass test-only
  assert_json_field "$out" .approvedCodeTreeSha "$approved"
  assert_json_field "$out" .stamped true
  assert_eq 1 "$(_calls "$d")" "no external review for a test-only commit"
  assert_json_field "$r/.harness/state/feat/pr-review-pass.json" .codeTreeSha "$approved" "approval is not rewritten"
  assert_json_field "$r/.harness/state/feat/pre-pr-review.json" .latestVerdict PASS
}

test_production_commit_after_pass_reviews_only_the_new_diff_in_regression_mode() {
  local r d; r="$(_repo)"; d="$(mktemp -d)"; _write_agy "$d"
  _review "$r" "$d" >/dev/null
  local pass_head; pass_head="$(git -C "$r" rev-parse HEAD)"
  echo "export const triple = (n: number) => n * 3;" >> "$r/src/Math.ts"
  git -C "$r" commit -qam "prod change"
  local out; out="$(_review "$r" "$d")"
  assert_json_field "$out" .status ok
  assert_json_field "$out" .mode regression "post-PASS production change must not start a full review"
  assert_json_field "$out" .round 1
  assert_json_field "$out" .verdict PASS
  assert_json_field "$out" .stamped true
  assert_eq 2 "$(_calls "$d")"
  local prompt; prompt="$(tr '\0' '\n' < "$d/calls.log" | awk 'BEGIN{RS="--CALL--"} NF{last=$0} END{printf "%s", last}')"
  assert_contains "$prompt" "REGRESSION-ONLY MODE"
  assert_contains "$prompt" "re-approval after an earlier PASS"
  assert_not_contains "$prompt" "FULL AUDIT MODE (Round 1 of 2)" "second call must not be a full audit"
  assert_json_field "$r/.harness/state/feat/pre-pr-review.json" '.rounds[0].regressionFromHeadOid' "$pass_head"
  assert_json_field "$r/.harness/state/feat/pr-review-pass.json" .codeTreeSha "$("$STAMP_GATE" tree-sha --workspace "$r")"
}

test_regression_after_pass_keeps_the_two_round_circuit_breaker() {
  local r d; r="$(_repo)"; d="$(mktemp -d)"; _write_agy "$d"
  _review "$r" "$d" >/dev/null
  echo "export const t = 3;" >> "$r/src/Math.ts"; git -C "$r" commit -qam "p1"
  echo FAIL > "$d/verdict"
  local out rc=0
  out="$(_review "$r" "$d")" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_json_field "$out" .verdict FAIL
  assert_json_field "$out" .mode regression
  assert_json_field "$out" .stamped false
  echo "export const u = 4;" >> "$r/src/Math.ts"; git -C "$r" commit -qam "fix"
  rc=0; out="$(_review "$r" "$d")" || rc=$?
  assert_eq 43 "$rc" "second FAIL trips the breaker: $out"
  assert_json_field "$out" .circuitBreakerTripped true
}

test_deleted_test_after_pass_does_not_keep_the_approval() {
  local r d; r="$(_repo)"; d="$(mktemp -d)"; _write_agy "$d"
  _review "$r" "$d" >/dev/null
  git -C "$r" rm -q tests/Math.test.ts && git -C "$r" commit -qm "drop test"
  local out; out="$(_review "$r" "$d")"
  assert_eq 2 "$(_calls "$d")" "deleting a test requires a (regression) review"
  assert_json_field "$out" .cached null
  assert_json_field "$out" .mode regression
}

run_tests
