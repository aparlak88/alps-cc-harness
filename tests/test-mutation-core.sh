#!/usr/bin/env bash
# Alps CC Harness - Mutation core tests (test-mutation-core.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"

MUT="$REPO_ROOT/scripts/lib/mutation"
FIX="$REPO_ROOT/tests/fixtures/mutation"

detect_id() { python3 "$MUT/detect.py" "$1" | jq -r '.id // "none"'; }

parse_fixture() { # parser fixture
  python3 - "$MUT" "$1" "$2" <<'P'
import sys, json
sys.path.insert(0, sys.argv[1])
import parsers
print(json.dumps(parsers.parse(sys.argv[2], open(sys.argv[3]).read())))
P
}

# Repo with main + feature commit changing src/a.ts (and a test file)
make_mut_repo() {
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

write_override() { # repo fixture [check]
  local r="$1" fx="$2" chk="${3:-true}"
  mkdir -p "$r/.harness"
  jq -n --arg run "mkdir -p reports/mutation && cp $fx reports/mutation/mutation.json" --arg chk "$chk" \
    '{profile:"ts-stryker",check:$chk,run:$run}' > "$r/.harness/mutation.json"
}

test_detect_markers() {
  local d; d="$(make_temp_repo)"
  assert_eq "none" "$(detect_id "$d")" "empty workspace -> none"
  touch "$d/package.json"; assert_eq "ts-stryker" "$(detect_id "$d")"
  rm "$d/package.json"; touch "$d/App.csproj"; assert_eq "dotnet-stryker" "$(detect_id "$d")"
  rm "$d/App.csproj"; touch "$d/build.gradle.kts"; assert_eq "kotlin-pit" "$(detect_id "$d")"
  rm "$d/build.gradle.kts"; touch "$d/Package.swift"; assert_eq "swift-muter" "$(detect_id "$d")"
  rm "$d/Package.swift"; touch "$d/pyproject.toml"; assert_eq "python-mutmut" "$(detect_id "$d")"
  rm "$d/pyproject.toml"; touch "$d/setup.py"; assert_eq "python-mutmut" "$(detect_id "$d")"
  rm "$d/setup.py"; touch "$d/requirements.txt"; assert_eq "python-mutmut" "$(detect_id "$d")"
  rm "$d/requirements.txt"; touch "$d/go.mod"; assert_eq "go-mutesting" "$(detect_id "$d")"
  rm "$d/go.mod"; touch "$d/Cargo.toml"; assert_eq "rust-cargo-mutants" "$(detect_id "$d")"
}

test_detect_deterministic_order_all_seven() {
  local d; d="$(make_temp_repo)"
  touch "$d/Cargo.toml" "$d/go.mod" "$d/pyproject.toml"
  assert_eq "python-mutmut" "$(detect_id "$d")" "python beats go and rust"
  rm "$d/pyproject.toml"
  assert_eq "go-mutesting" "$(detect_id "$d")" "go beats rust"
  rm "$d/go.mod"
  assert_eq "rust-cargo-mutants" "$(detect_id "$d")" "rust matched"
}

test_detect_one_level_deep() {
  local d; d="$(make_temp_repo)"
  mkdir -p "$d/app"; touch "$d/app/App.sln"
  assert_eq "dotnet-stryker" "$(detect_id "$d")"
}

test_detect_slnx() {
  local d; d="$(make_temp_repo)"
  touch "$d/App.slnx"
  assert_eq "dotnet-stryker" "$(detect_id "$d")" ".slnx solution is detected"
}

test_detect_override_precedence() {
  local d; d="$(make_temp_repo)"
  touch "$d/package.json"
  mkdir -p "$d/.harness"
  echo '{"profile":"swift-muter"}' > "$d/.harness/mutation.json"
  assert_eq "swift-muter" "$(detect_id "$d")" "override beats markers"
  echo '{"id":"mine","run":"x {changed_files}","report":"r.json","parser":"stryker"}' > "$d/.harness/mutation.json"
  assert_eq "mine" "$(detect_id "$d")" "custom full override"
}

test_parser_stryker() {
  local j; j="$(parse_fixture stryker "$FIX/stryker.json")"
  assert_json_field "$j" .score 75
  assert_json_field "$j" .killed 2
  assert_json_field "$j" .timeout 1
  assert_json_field "$j" '.survived[0].line' 9
  assert_json_field "$j" '.survived[0].file' src/a.ts
  assert_json_field "$j" '.survived[0].mutator' StringLiteral
  assert_json_field "$j" .mode tool
}

test_parser_pit() {
  local j; j="$(parse_fixture pit "$FIX/pit.xml")"
  assert_json_field "$j" .score 75
  assert_json_field "$j" '.survived[0].mutator' NegateConditionalsMutator
  assert_json_field "$j" '.survived[0].line' 8
  assert_json_field "$j" .tool pit
}

test_parser_muter() {
  local j; j="$(parse_fixture muter "$FIX/muter.json")"
  assert_json_field "$j" .score 50
  assert_json_field "$j" '.survived[0].mutator' RemoveSideEffects
  assert_json_field "$j" '.survived[0].line' 7
}

test_parser_mutmut() {
  local j; j="$(parse_fixture mutmut "$FIX/mutmut.json")"
  assert_json_field "$j" .score 75
  assert_json_field "$j" .killed 2
  assert_json_field "$j" .timeout 1
  assert_json_field "$j" '.survived[0].file' src/calc.py
  assert_json_field "$j" '.survived[0].line' 12
  assert_json_field "$j" '.survived[0].mutator' BooleanLiteral
  assert_json_field "$j" .tool mutmut
  assert_json_field "$j" .mode tool
}

test_parser_go_mutesting() {
  local j; j="$(parse_fixture go-mutesting "$FIX/go-mutesting.txt")"
  assert_json_field "$j" .score 75
  assert_json_field "$j" .killed 2
  assert_json_field "$j" .timeout 1
  assert_json_field "$j" '.survived[0].file' pkg/calc.go
  assert_json_field "$j" '.survived[0].line' 22
  assert_json_field "$j" '.survived[0].mutator' conditionals/negated
  assert_json_field "$j" .tool go-mutesting
  assert_json_field "$j" .mode tool
}

test_parser_cargo_mutants() {
  local j; j="$(parse_fixture cargo-mutants "$FIX/cargo-mutants.json")"
  assert_json_field "$j" .score 75
  assert_json_field "$j" .killed 2
  assert_json_field "$j" .timeout 1
  assert_json_field "$j" '.survived[0].file' src/lib.rs
  assert_json_field "$j" '.survived[0].line' 12
  assert_json_field "$j" '.survived[0].mutator' ConditionalBoundary
  assert_json_field "$j" .tool cargo-mutants
  assert_json_field "$j" .mode tool
}

test_parsers_malformed_never_crash() {
  local p j
  for p in stryker pit muter mutmut go-mutesting cargo-mutants; do
    j="$(parse_fixture "$p" "$FIX/malformed.json")"
    assert_contains "$j" '"error"' "$p must return error"
  done
  j="$(parse_fixture pit "$FIX/stryker.json")"
  assert_contains "$j" '"error"'
}

test_run_source_extensions_and_test_exclusions() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import run
for ok in ("src/calc.py", "pkg/calc.go", "src/lib.rs", "src/latest.ts", "src/contest.py", "src/inspec.ts", "app.rb", "src/mod.cjs"):
    assert run.is_source(ok), f"expected source: {ok}"
for bad in (
    "src/test_calc.py", "src/calc_test.py", "pkg/calc_test.go", "tests/integration.rs",
    "tests/helper.py", "src/foo.test.ts", "src/test_foo.py", "pkg/foo_test.go", "Tests/FooTests.swift", "FooTests.swift",
):
    assert not run.is_source(bad), f"expected test excluded: {bad}"
P
}

test_run_skips_without_profile() {
  local r; r="$(make_mut_repo)"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 0 "$rc" "skip exits 0"
  assert_json_field "$out" .status skipped
  assert_json_field "$out" .mode skipped
  assert_contains "$out" "no mutation profile"
}

test_run_skips_on_missing_tool() {
  local r; r="$(make_mut_repo)"
  write_override "$r" "$FIX/stryker.json" "exit 1"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status skipped
  assert_contains "$out" "not installing"
  [ ! -e "$r/reports" ] || { echo "run must not have executed"; return 1; }
}

test_run_threshold_pass_and_fail() {
  local r; r="$(make_mut_repo)"
  write_override "$r" "$FIX/stryker.json"
  local out rc=0 jf="$r/out/result.json"
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70 --json-out "$jf")" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status pass
  assert_json_field "$out" .score 75
  assert_json_field "$out" .threshold 70
  assert_json_field "$out" .mode tool
  assert_json_field "$out" '.survived | length' 1
  assert_json_field "$out" '.changedFiles | join(",")' src/a.ts "tests must be excluded"
  assert_json_field "$out" '.generatedAt | length > 0' true
  assert_json_field "$jf" .status pass "json-out written"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 80)" || rc=$?
  assert_eq 1 "$rc" "fail exits 1"
  assert_json_field "$out" .status fail
}

test_run_malformed_report() {
  local r; r="$(make_mut_repo)"
  write_override "$r" "$FIX/malformed.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 2 "$rc"
  assert_json_field "$out" .status error
}

test_run_llm_fallback_needs_llm() {
  local r; r="$(make_mut_repo)"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --llm-fallback)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status needs_llm
  assert_json_field "$out" .mode llm
  assert_json_field "$out" '.instructions.changedFiles[0]' src/a.ts
  assert_json_field "$out" '.instructions.mutantCount' 5-10
}

test_run_llm_report_ingestion() {
  local r; r="$(make_mut_repo)"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$FIX/llm-report.json" --threshold 70)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status pass
  assert_json_field "$out" .mode llm
  assert_json_field "$out" .score 75
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$FIX/llm-report.json" --threshold 75)" || rc=$?
  assert_eq 0 "$rc" "exact boundary score == threshold must pass"
  assert_json_field "$out" .status pass
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$FIX/llm-report.json" --threshold 90)" || rc=$?
  assert_eq 1 "$rc"
  assert_json_field "$out" .status fail
  printf '{"killed":0,"survived":[]}\n' > "$r/empty.json"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$r/empty.json")" || rc=$?
  assert_eq 2 "$rc" "empty mutant report (total == 0) must return error"
  assert_json_field "$out" .status error
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$FIX/malformed.json")" || rc=$?
  assert_eq 2 "$rc"
  # Negative killed count rejected
  printf '{"killed":-3,"survived":[{"file":"src/a.ts","line":1,"mutator":"x"},{"file":"src/a.ts","line":2,"mutator":"y"}]}\n' > "$r/neg.json"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$r/neg.json")" || rc=$?
  assert_eq 2 "$rc" "negative killed must return error"
  assert_json_field "$out" .status error
  # Fewer than 5 mutants rejected
  printf '{"killed":3,"survived":[{"file":"src/a.ts","line":1,"mutator":"x"}]}\n' > "$r/small.json"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$r/small.json")" || rc=$?
  assert_eq 2 "$rc" "< 5 mutants must return error"
  assert_json_field "$out" .status error
  assert_contains "$out" "at least 5"
  # Rejected when a real mutation tool is available
  write_override "$r" "$FIX/stryker.json" "true"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --llm-report "$FIX/llm-report.json")" || rc=$?
  assert_eq 2 "$rc" "--llm-report must be rejected when real tool is available"
  assert_json_field "$out" .status error
  assert_contains "$out" "real mutation tool is available"
}

test_run_quotes_changed_files_against_shell_injection() {
  local r; r="$(make_temp_repo)"
  (
    cd "$r"
    mkdir -p src
    echo 'export const x = 1;' > src/init.ts
    git add -A && git commit -qm init
    git checkout -qb feat
    # shellcheck disable=SC2016
    echo 'export const y = 2;' > 'src/a $(touch pwned).ts'
    git add -A && git commit -qm inject
  )
  mkdir -p "$r/.harness"
  jq -n --arg run "echo {changed_files} > seen.txt && mkdir -p reports/mutation && cp $FIX/stryker.json reports/mutation/mutation.json" \
    '{profile:"ts-stryker",check:"true",run:$run}' > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 0 "$rc" "quoted filename must run cleanly"
  [ ! -e "$r/pwned" ] || { echo "shell injection occurred: pwned created" >&2; return 1; }
  # shellcheck disable=SC2016
  assert_contains "$(cat "$r/seen.txt")" 'src/a $(touch pwned).ts'
  # Second-order {repeat:...} placeholder inside a filename must NOT be re-expanded
  local evil2='src/a{repeat:;touch pwned2;}.ts'
  echo 'export const z = 3;' > "$r/$evil2"
  git -C "$r" add "$evil2" && git -C "$r" commit -qm "add repeat injection file"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 0 "$rc"
  [ ! -e "$r/pwned2" ] || { echo "second-order {repeat:} shell injection occurred!" >&2; return 1; }
}

test_run_git_diff_failure_returns_error() {
  local r; r="$(make_mut_repo)"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base nonexistent-base-ref)" || rc=$?
  assert_eq 2 "$rc" "git diff failure must exit 2"
  assert_json_field "$out" .status error
}

test_run_rejects_invalid_threshold() {
  local r; r="$(make_mut_repo)"
  local t out rc
  for t in 0 -1 101; do
    rc=0
    out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold "$t")" || rc=$?
    assert_eq 2 "$rc" "threshold $t must exit 2"
    assert_json_field "$out" .status error
  done
}

test_run_malformed_override_fails_closed() {
  local r; r="$(make_mut_repo)"
  touch "$r/package.json"
  mkdir -p "$r/.harness"
  printf '{not valid json' > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 2 "$rc" "malformed override must fail closed"
  assert_json_field "$out" .status error
  printf '{"profile":123}\n' > "$r/.harness/mutation.json"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 2 "$rc" "non-string profile must fail closed"
  assert_json_field "$out" .status error
}

test_parser_mutmut_text_v2_v3_and_malformed() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import parsers

v2 = """
Killed
----
src/calc.py: 1, 2

Survived
----
src/calc.py: 3

Timeout
----
src/calc.py: 4
"""
r2 = parsers.parse_mutmut(v2)
assert r2["score"] == 75 and r2["killed"] == 2 and r2["timeout"] == 1 and len(r2["survived"]) == 1, r2
assert r2["survived"][0]["file"] == "src/calc.py", r2

v3 = """
calc.x_add__mutmut_1: killed
calc.x_add__mutmut_2: killed
calc.x_add__mutmut_3: survived
calc.x_add__mutmut_4: timeout
"""
r3 = parsers.parse_mutmut(v3)
assert r3["score"] == 75 and r3["killed"] == 2 and r3["timeout"] == 1 and len(r3["survived"]) == 1, r3

bad = parsers.parse_mutmut("not a mutmut report at all")
assert "error" in bad, bad
P
}

test_render_command_all_placeholders() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import run

files = ["src/a b.ts", "src/c.ts"]
assert run.render_command("tool --m {changed_files}", files) == "tool --m 'src/a b.ts,src/c.ts'"
assert run.render_command("tool {changed_files_space}", files) == "tool 'src/a b.ts' src/c.ts"
assert run.render_command("tool {repeat:--file}", files) == "tool --file 'src/a b.ts' --file src/c.ts"
P
}

test_clean_stale_reports_and_resolve_report_path() {
  local r; r="$(make_mut_repo)"
  mkdir -p "$r/reports/mutation"
  cp "$FIX/stryker.json" "$r/reports/mutation/mutation.json"
  mkdir -p "$r/.harness"
  # Run command does NOT produce a report; stale report must be cleaned before run -> error
  jq -n '{profile:"ts-stryker",check:"true",run:"true"}' > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 2 "$rc" "stale report must be deleted before run"
  assert_json_field "$out" .status error

  # resolve_report_path glob picks newest file
  python3 - "$MUT" "$r" <<'P'
import os, sys, time
sys.path.insert(0, sys.argv[1])
import run
root = sys.argv[2]
d = os.path.join(root, "globtest")
os.makedirs(d, exist_ok=True)
f1 = os.path.join(d, "old.json")
f2 = os.path.join(d, "new.json")
open(f1, "w").write("{}")
os.utime(f1, (1000, 1000))
open(f2, "w").write("{}")
os.utime(f2, (2000, 2000))
assert run.resolve_report_path(root, "globtest/*.json") == f2
P
}

test_run_tool_timeout_returns_error() {
  local r; r="$(make_mut_repo)"
  mkdir -p "$r/.harness"
  jq -n '{profile:"ts-stryker",check:"true",run:"sleep 5",timeout:1}' > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 2 "$rc" "timeout must exit 2"
  assert_json_field "$out" .status error
  assert_contains "$out" "timed out"
}

test_parser_go_mutesting_tmp_prefix_and_hunk_line() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import parsers

txt = '''
PASS "/tmp/go-mutesting-999/pkg/calc.go.0" (branch/if)
FAIL "/tmp/go-mutesting-999/pkg/calc.go.1" (arithmetic/base)
@@ -42,3 +42,3 @@
-  return a + b
+  return a - b
'''
r = parsers.parse_go_mutesting(txt)
assert r["killed"] == 1 and len(r["survived"]) == 1, r
assert r["survived"][0]["file"] == "pkg/calc.go", r
assert r["survived"][0]["line"] == 42, r
P
}

test_parsers_no_coverage_counted_as_survived() {
  python3 - "$MUT" <<'P'
import json, sys
sys.path.insert(0, sys.argv[1])
import parsers

stryker = json.dumps({"files": {"src/a.ts": {"mutants": [
    {"status": "Killed", "mutatorName": "M1", "location": {"start": {"line": 1}}},
    {"status": "NoCoverage", "mutatorName": "M2", "location": {"start": {"line": 5}}},
]}}})
rs = parsers.parse_stryker(stryker)
assert rs["killed"] == 1 and len(rs["survived"]) == 1 and rs["score"] == 50, rs

pit = """<mutations>
  <mutation status="KILLED"><sourceFile>A.kt</sourceFile><lineNumber>1</lineNumber><mutator>p.M1</mutator></mutation>
  <mutation status="NO_COVERAGE"><sourceFile>A.kt</sourceFile><lineNumber>9</lineNumber><mutator>p.M2</mutator></mutation>
</mutations>"""
rp = parsers.parse_pit(pit)
assert rp["killed"] == 1 and len(rp["survived"]) == 1 and rp["score"] == 50, rp
P
}

test_mutmut_all_true_flag_and_no_tests_as_survived() {
  local run_cmd
  run_cmd="$(jq -r '.run' "$MUT/profiles/python-mutmut.json")"
  assert_contains "$run_cmd" "--all true" "python-mutmut profile must pass --all true to mutmut results"
  python3 - "$MUT" <<'P'
import sys; sys.path.insert(0, sys.argv[1]); import parsers
v3 = "pkg.x_a__mutmut_1: killed\npkg.x_a__mutmut_2: no tests\n"
r3 = parsers.parse_mutmut(v3)
assert r3["killed"] == 1 and len(r3["survived"]) == 1 and r3["score"] == 50, r3
v2 = "Killed\n----\napp.py: 1\nNo tests\n----\napp.py: 2\n"
r2 = parsers.parse_mutmut(v2)
assert r2["killed"] == 1 and len(r2["survived"]) == 1 and r2["score"] == 50, r2
P
}

test_profile_extensions_filter_and_non_ascii_and_llm_diff_error() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/src" "$r/.harness"
  echo '{}' > "$r/package.json"
  echo 'echo init' > "$r/deploy.sh"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/ext-filter
  echo 'echo changed' >> "$r/deploy.sh"
  git -C "$r" add deploy.sh && git -C "$r" commit -qm "change sh only"

  # TS profile override with real tool available: deploy.sh does not match TS extensions -> needs_llm, and --llm-report is allowed
  printf '{"profile":"ts-stryker","check":"true","run":"echo SHOULD_NOT_RUN > %s/ran.txt"}\n' "$r" > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --llm-fallback)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status needs_llm
  [ ! -f "$r/ran.txt" ] || { echo "tool must not run on non-matching extension" >&2; return 1; }

  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --llm-report "$FIX/llm-report.json" --threshold 70)" || rc=$?
  assert_eq 0 "$rc" "llm-report must be allowed when changed files do not match installed tool extensions"
  assert_json_field "$out" .status pass

  # Mixed .ts + .sh: must fail closed (never silently ignore deploy.sh)
  echo 'export const x = 1;' > "$r/src/ödeme.ts"
  git -C "$r" add "src/ödeme.ts" && git -C "$r" commit -qm "add utf8 ts"
  printf '{"profile":"ts-stryker","check":"true","run":"printf %%s {changed_files} > %s/args.txt && cp %s %s/rep.json","report":"rep.json"}\n' "$r" "$FIX/stryker.json" "$r" > "$r/.harness/mutation.json"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70)" || rc=$?
  assert_eq 2 "$rc" "mixed-language branch without --llm-fallback must fail closed (exit 2)"
  assert_json_field "$out" .status error
  assert_json_field "$out" '.uncoveredFiles[0]' deploy.sh
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70 --llm-fallback)" || rc=$?
  assert_eq 0 "$rc" "mixed-language branch with --llm-fallback must return needs_llm"
  assert_json_field "$out" .status needs_llm
  assert_json_field "$out" '.uncoveredFiles[0]' deploy.sh
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --llm-report "$FIX/llm-report.json" --threshold 70)" || rc=$?
  assert_eq 0 "$rc" "--llm-report must be allowed when mixed-language branch has uncovered files"
  assert_json_field "$out" .status pass

  # Pure .ts change with non-ASCII filename: runs TS tool on src/ödeme.ts and passes
  git -C "$r" checkout main -- deploy.sh && git -C "$r" commit -qm "revert deploy.sh"
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status pass
  local args_txt; args_txt="$(cat "$r/args.txt")"
  assert_contains "$args_txt" "src/ödeme.ts" "non-ASCII path must survive core.quotePath=false"
  assert_not_contains "$args_txt" "deploy.sh" "non-matching .sh file must not be passed to TS tool"
  [ ! -f "$r/rep.json" ] || { echo "tool report artifact must be cleaned up after parsing" >&2; return 1; }

  # --llm-report fails closed on git diff error
  rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base nonexistent-base --llm-report "$FIX/llm-report.json")" || rc=$?
  assert_eq 2 "$rc" "llm-report must fail closed on git diff error"
  assert_json_field "$out" .status error
}

test_changed_files_scoping_for_pit_and_mutmut() {
  local py_run
  py_run="$(jq -r '.run' "$MUT/profiles/python-mutmut.json")"
  assert_contains "$py_run" "mutmut run && mutmut results" "python-mutmut must chain with &&"
  assert_json_field "$MUT/profiles/python-mutmut.json" .filterReportToChanged true
  assert_json_field "$MUT/profiles/kotlin-pit.json" .filterReportToChanged true
  python3 - "$MUT" <<'P'
import json, sys
sys.path.insert(0, sys.argv[1])
import parsers

pit_xml = """<mutations>
  <mutation status="KILLED"><sourceFile>Old.kt</sourceFile><lineNumber>1</lineNumber><mutator>p.M1</mutator></mutation>
  <mutation status="KILLED"><sourceFile>Old.kt</sourceFile><lineNumber>2</lineNumber><mutator>p.M1</mutator></mutation>
  <mutation status="KILLED"><sourceFile>New.kt</sourceFile><lineNumber>3</lineNumber><mutator>p.M1</mutator></mutation>
  <mutation status="SURVIVED"><sourceFile>New.kt</sourceFile><lineNumber>4</lineNumber><mutator>p.M2</mutator></mutation>
</mutations>"""
rp = parsers.parse("pit", pit_xml, changed_files=["src/main/kotlin/New.kt"])
assert rp["killed"] == 1 and len(rp["survived"]) == 1 and rp["score"] == 50, rp

v3 = (
    "pkg.old.x_a__mutmut_1: killed\n"
    "pkg.old.x_a__mutmut_2: killed\n"
    "pkg.calc.x_b__mutmut_1: killed\n"
    "pkg.calc.x_b__mutmut_2: survived\n"
)
rm3 = parsers.parse("mutmut", v3, changed_files=["pkg/calc.py"])
assert rm3["killed"] == 1 and len(rm3["survived"]) == 1 and rm3["score"] == 50, rm3

v2 = "Killed\n----\npkg/old.py: 1, 2\npkg/calc.py: 3\nSurvived\n----\npkg/calc.py: 4\n"
rm2 = parsers.parse("mutmut", v2, changed_files=["pkg/calc.py"])
assert rm2["killed"] == 1 and len(rm2["survived"]) == 1 and rm2["score"] == 50, rm2

mj = json.dumps({"mutants": [
    {"file": "pkg/old.py", "line": 1, "status": "killed", "mutator": "M1"},
    {"file": "pkg/calc.py", "line": 2, "status": "survived", "mutator": "M2"},
]})
rmj = parsers.parse("mutmut", mj, changed_files=["pkg/calc.py"])
assert rmj["killed"] == 0 and len(rmj["survived"]) == 1 and rmj["score"] == 0, rmj
P
}

test_mutmut_init_py_and_same_name_module_and_pit_package() {
  python3 - "$MUT" <<'P'
import sys; sys.path.insert(0, sys.argv[1]); import parsers
# __init__.py & src/ prefix normalization: pkg/__init__.py -> pkg.x_foo__mutmut_1
v3_init = "pkg.x_foo__mutmut_1: survived\nother.x_bar__mutmut_1: killed\n"
r1 = parsers.parse("mutmut", v3_init, changed_files=["pkg/__init__.py"])
assert r1["killed"] == 0 and len(r1["survived"]) == 1 and r1["score"] == 0, r1
r2 = parsers.parse("mutmut", v3_init, changed_files=["src/pkg/__init__.py"])
assert r2["killed"] == 0 and len(r2["survived"]) == 1 and r2["score"] == 0, r2

# Same-named module in another package must NOT match pkg/utils.py
v3_same = "pkg.utils.x_a__mutmut_1: survived\nother.utils.x_b__mutmut_1: killed\nother.utils.x_c__mutmut_2: killed\n"
r3 = parsers.parse("mutmut", v3_same, changed_files=["pkg/utils.py"])
assert r3["killed"] == 0 and len(r3["survived"]) == 1 and r3["score"] == 0, r3

# PIT mutatedClass package scoping: other/Foo.kt must NOT match pkg/Foo.kt
pit = """<mutations>
  <mutation status="KILLED"><sourceFile>Foo.kt</sourceFile><mutatedClass>com.other.Foo</mutatedClass><lineNumber>1</lineNumber><mutator>p.M1</mutator></mutation>
  <mutation status="SURVIVED"><sourceFile>Foo.kt</sourceFile><mutatedClass>com.pkg.Foo$Companion</mutatedClass><lineNumber>5</lineNumber><mutator>p.M2</mutator></mutation>
</mutations>"""
rp = parsers.parse("pit", pit, changed_files=["src/main/kotlin/com/pkg/Foo.kt"])
assert rp["killed"] == 0 and len(rp["survived"]) == 1 and rp["score"] == 0, rp
P
}

test_cleanup_artifact_dirs_keeps_tree_clean() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/src" "$r/.harness"
  echo '.harness/' > "$r/.gitignore"
  echo '[package]' > "$r/Cargo.toml"
  echo 'fn a() -> i32 { 1 }' > "$r/src/lib.rs"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/rust-cleanup
  echo 'fn a() -> i32 { 2 }' > "$r/src/lib.rs"
  git -C "$r" add src/lib.rs && git -C "$r" commit -qm change
  # Fake cargo-mutants leaving extra files (mutants.json, lock.json, diff/) inside mutants.out/
  printf '{"profile":"rust-cargo-mutants","check":"true","run":"mkdir -p mutants.out/diff && echo {} > mutants.out/mutants.json && echo {} > mutants.out/lock.json && cp %s mutants.out/outcomes.json"}\n' "$FIX/cargo-mutants.json" > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status pass
  [ ! -e "$r/mutants.out" ] || { echo "mutants.out/ artifact dir must be cleaned up after run" >&2; return 1; }
  assert_eq "" "$(git -C "$r" status --porcelain)" "working tree must remain clean after tool run"
}

test_crashed_tool_exit_code_fails_closed() {
  local r; r="$(make_mut_repo)"
  mkdir -p "$r/.harness"
  printf '{"id":"crash-tool","check":"true","run":"cp %s rep.json && exit 137","report":"rep.json","parser":"stryker"}\n' "$FIX/stryker.json" > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70)" || rc=$?
  assert_eq 2 "$rc" "crashed tool exit 137 must fail closed with exit 2"
  assert_json_field "$out" .status error
  assert_contains "$out" "unexpected exit code 137"
}

test_zero_mutants_valid_report_skips() {
  local r; r="$(make_mut_repo)"
  mkdir -p "$r/.harness"
  printf '{"files":{"src/a.ts":{"mutants":[]}}}\n' > "$r/.harness/zero.json"
  printf '{"id":"zero-tool","check":"true","run":"cp %s/.harness/zero.json rep.json","report":"rep.json","parser":"stryker"}\n' "$r" > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70)" || rc=$?
  assert_eq 0 "$rc" "valid 0-mutant tool report must skip cleanly"
  assert_json_field "$out" .status skipped
  assert_contains "$out" "0 mutants"
}

test_out_of_subproject_files_marked_uncovered() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/app-a" "$r/app-b"
  echo '{}' > "$r/app-a/package.json"
  echo 'export const a = 1;' > "$r/app-a/x.ts"
  echo 'export const b = 1;' > "$r/app-b/y.ts"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/two-apps
  echo 'export const a = 2;' > "$r/app-a/x.ts"
  echo 'export const b = 2;' > "$r/app-b/y.ts"
  git -C "$r" add -A && git -C "$r" commit -qm "touch both"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --llm-fallback)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .status needs_llm
  assert_json_field "$out" '.uncoveredFiles[0]' app-b/y.ts
}

test_zero_mutant_errors_vs_positive_empty_and_cargo_exit_3() {
  python3 - "$MUT" <<'P'
import json, sys; sys.path.insert(0, sys.argv[1]); import parsers
# Stryker all-RuntimeError must return error (NOT skipped)
r_rt = parsers.parse_stryker(json.dumps({"files": {"a.ts": {"mutants": [
    {"status": "RuntimeError", "mutatorName": "M1", "location": {"start": {"line": 1}}}
]}}}))
assert "error" in r_rt, r_rt

# PIT package/directory mismatch with same sourceFile basename must return error (NOT skipped)
pit_mm = """<mutations>
  <mutation status="SURVIVED"><sourceFile>Foo.kt</sourceFile><mutatedClass>com.acme.Foo</mutatedClass><lineNumber>4</lineNumber><mutator>p.M1</mutator></mutation>
</mutations>"""
r_pit = parsers.parse("pit", pit_mm, changed_files=["src/main/kotlin/Foo.kt"])
assert "error" in r_pit, r_pit

# cargo-mutants all-Failure must return error (NOT skipped)
r_cm = parsers.parse_cargo_mutants(json.dumps({"outcomes": [
    {"scenario": {"Mutant": {"file": "src/lib.rs", "span": {"start": {"line": 1}}}}, "summary": "Failure"}
]}))
assert "error" in r_cm, r_cm

# Positive 0-mutant evidence in Python & Go returns no_mutants=True; garbage still returns error
r_py0 = parsers.parse("mutmut", "To apply a mutant on disk:\nKilled\n----\n")
assert r_py0.get("no_mutants") is True, r_py0
r_go0 = parsers.parse("go-mutesting", "The mutation score is 0.000000 (0 passed, 0 failed, 0 duplicated, 0 skipped, total is 0)\n")
assert r_go0.get("no_mutants") is True, r_go0
assert "error" in parsers.parse("go-mutesting", "garbage output")
P
  # cargo-mutants exit code 3 (Timeout) is allowed and scored as pass
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/src" "$r/.harness"
  echo '.harness/' > "$r/.gitignore"
  echo '[package]' > "$r/Cargo.toml"
  echo 'fn a() -> i32 { 1 }' > "$r/src/lib.rs"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/rust-timeout
  echo 'fn a() -> i32 { 2 }' > "$r/src/lib.rs"
  git -C "$r" add src/lib.rs && git -C "$r" commit -qm change
  printf '{"outcomes":[{"scenario":{"Mutant":{"file":"src/lib.rs","span":{"start":{"line":1}}}},"summary":"Timeout"}]}\n' > "$r/.harness/cm-to.json"
  printf '{"profile":"rust-cargo-mutants","check":"true","run":"mkdir -p mutants.out && cp %s/.harness/cm-to.json mutants.out/outcomes.json && exit 3"}\n' "$r" > "$r/.harness/mutation.json"
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main --threshold 70)" || rc=$?
  assert_eq 0 "$rc" "cargo-mutants exit 3 with Timeout outcome must pass"
  assert_json_field "$out" .status pass
  assert_json_field "$out" .timeout 1
}

# --- dotnet-stryker profile: dynamic working directory, {solution}, paths, root, ambiguity ---

# Stub `dotnet`: `stryker --version` fails like Stryker 5.x, `--help` succeeds,
# a run records cwd + args and emits a Stryker JSON report into --output.
make_dotnet_stub() { # dir
  local bin="$1/bin"; mkdir -p "$bin"
  cat > "$bin/dotnet" <<STUB
#!/usr/bin/env bash
[ "\$1" = "stryker" ] || exit 9
shift
case "\${1:-}" in
  --version) echo "Missing value for option 'version'" >&2; exit 1 ;;
  --help) echo "$1/help-called" >/dev/null; : > "$1/help-called"; exit 0 ;;
esac
{ pwd; printf '%s\\n' "\$@"; } > "$1/run-args"
mkdir -p StrykerOutput/20260101/reports
cp "$FIX/stryker.json" StrykerOutput/20260101/reports/mutation-report.json
STUB
  chmod +x "$bin/dotnet"
}

make_dotnet_repo() { # slnx-dir-name [sln-name]
  local r; r="$(make_temp_repo)"
  local d="$1" sln="${2:-X.slnx}"
  mkdir -p "$r/$d/src" "$r/$d/tests/Kedo.Testing" "$r/tools"
  echo '<Solution/>' > "$r/$d/$sln"
  echo 'class A {}' > "$r/$d/src/A.cs"
  echo 'class T {}' > "$r/$d/tests/Kedo.Testing/T.cs"
  echo 'echo' > "$r/tools/readme.txt"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/net
  echo 'class A { int x; }' > "$r/$d/src/A.cs"
  git -C "$r" add -A && git -C "$r" commit -qm change
  echo "$r"
}

test_dotnet_subdir_solution_workdir_and_args() {
  local r; r="$(make_dotnet_repo backend)"
  local stub; stub="$(make_temp_repo)"; make_dotnet_stub "$stub"
  local j; j="$(python3 "$MUT/detect.py" "$r")"
  assert_json_field "$j" .id dotnet-stryker
  assert_json_field "$j" ._root "$r/backend"
  assert_json_field "$j" .timeout 5400
  local out rc=0
  out="$(PATH="$stub/bin:$PATH" python3 "$MUT/run.py" --workspace "$r" --base main --threshold 50)" || rc=$?
  assert_eq 0 "$rc" "run from detected sub-directory succeeds: $out"
  assert_json_field "$out" .status pass
  assert_eq "$(cd "$r/backend" && pwd -P)" "$(head -1 "$stub/run-args")" "stryker ran inside backend/"
  local args; args="$(tail -n +2 "$stub/run-args" | tr '\n' ' ')"
  assert_contains "$args" "--solution X.slnx"
  assert_contains "$args" "--mutate src/A.cs"
  assert_contains "$args" "--mutate !**/tests/**"
  assert_contains "$args" "--output StrykerOutput"
  [ ! -e "$r/backend/StrykerOutput" ] || { echo "StrykerOutput must be cleaned inside backend/"; return 1; }
  [ ! -e "$r/StrykerOutput" ] || { echo "nothing may land in repo root"; return 1; }
}

test_dotnet_directory_name_is_not_hardcoded() {
  local r; r="$(make_dotnet_repo server App.sln)"
  local j; j="$(python3 "$MUT/detect.py" "$r")"
  assert_json_field "$j" ._root "$r/server"
  python3 - "$MUT" "$r/server" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import run
assert run.find_solution(sys.argv[2], {}) == ("App.sln", None)
P
}

test_dotnet_csproj_only_drops_solution_flag() {
  python3 - "$MUT" <<'P'
import sys, json, os
sys.path.insert(0, sys.argv[1])
import run, detect
prof = detect.load_profiles()["dotnet-stryker"]
cmd = run.render_command(prof["run"], ["src/A.cs"], solution=None, exclude=prof["exclude"])
assert "--solution" not in cmd, cmd
assert "--mutate src/A.cs" in cmd and "--mutate '!**/tests/**'" in cmd, cmd
cmd = run.render_command(prof["run"], ["src/A.cs"], solution="X.slnx", exclude=prof["exclude"])
assert "--solution X.slnx" in cmd, cmd
assert run.render_command("t {solution}", [], solution="X.sln") == "t X.sln"
assert run.render_command("t {solution}", []) == "t "
assert run.render_command("t {exclude:--mutate}", [], exclude=[]) == "t "
P
}

test_dotnet_check_uses_help_not_version() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import detect
chk = detect.load_profiles()["dotnet-stryker"]["check"]
assert chk == "dotnet stryker --help", chk
P
  local r; r="$(make_dotnet_repo backend)"
  local stub; stub="$(make_temp_repo)"; make_dotnet_stub "$stub"
  PATH="$stub/bin:$PATH" python3 "$MUT/run.py" --workspace "$r" --base main --threshold 50 >/dev/null || true
  [ -f "$stub/help-called" ] || { echo "check must invoke --help (stub saw no --help)"; return 1; }
  # a stub whose --help fails still falls back to needs_llm
  local bad; bad="$(make_temp_repo)"; mkdir -p "$bad/bin"
  printf '#!/usr/bin/env bash\nexit 1\n' > "$bad/bin/dotnet"; chmod +x "$bad/bin/dotnet"
  local out; out="$(PATH="$bad/bin:$PATH" python3 "$MUT/run.py" --workspace "$r" --base main --llm-fallback)"
  assert_json_field "$out" .status needs_llm
}

test_workdir_relative_paths_drop_outside_files() {
  python3 - "$MUT" <<'P'
import sys, os
sys.path.insert(0, sys.argv[1])
import run
ws = "/repo"
assert run.workdir_relative(ws, "/repo/backend", ["backend/src/A.cs"]) == ["src/A.cs"]
assert run.workdir_relative(ws, "/repo/backend", ["backend/src/A.cs", "tools/B.cs", "backendish/C.cs"]) == ["src/A.cs"]
assert run.workdir_relative(ws, "/repo", ["a/b.cs"]) == ["a/b.cs"]
cmd = run.render_command("t {repeat:--mutate} {changed_files} {changed_files_space}",
                         run.workdir_relative(ws, "/repo/backend", ["backend/src/A.cs", "x/Y.cs"]))
assert cmd == "t --mutate src/A.cs src/A.cs src/A.cs", cmd
P
}

test_override_root_selects_deep_directory() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/src/backend" "$r/.harness"
  echo '<Solution/>' > "$r/src/backend/Deep.slnx"
  assert_eq "none" "$(detect_id "$r")" "two levels deep is not auto-detected"
  echo '{"profile":"dotnet-stryker","root":"src/backend"}' > "$r/.harness/mutation.json"
  local j; j="$(python3 "$MUT/detect.py" "$r")"
  assert_json_field "$j" .id dotnet-stryker
  assert_json_field "$j" ._root "$r/src/backend"
  assert_json_field "$j" .check "dotnet stryker --help"
  echo '{"profile":"dotnet-stryker","root":"../outside"}' > "$r/.harness/mutation.json"
  assert_contains "$(python3 "$MUT/detect.py" "$r")" "escapes"
  echo '{"profile":"dotnet-stryker","root":"nope"}' > "$r/.harness/mutation.json"
  assert_contains "$(python3 "$MUT/detect.py" "$r")" "not a directory"
  echo '{"profile":"dotnet-stryker","root":"/abs"}' > "$r/.harness/mutation.json"
  assert_contains "$(python3 "$MUT/detect.py" "$r")" "relative"
}

test_override_without_root_uses_marker_directory() {
  local r; r="$(make_dotnet_repo backend)"
  mkdir -p "$r/.harness"
  echo '{"profile":"dotnet-stryker","timeout":60}' > "$r/.harness/mutation.json"
  local j; j="$(python3 "$MUT/detect.py" "$r")"
  assert_json_field "$j" ._root "$r/backend" "override resolves the same directory as marker detection"
  assert_json_field "$j" .timeout 60
  assert_json_field "$j" '.exclude[0]' '!**/tests/**'
}

test_multiple_same_profile_matches_is_explicit_error() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/backend" "$r/tools"
  touch "$r/backend/A.slnx" "$r/tools/B.csproj"
  local j; j="$(python3 "$MUT/detect.py" "$r")"
  assert_contains "$j" "_error"
  assert_contains "$j" "matches multiple directories (backend, tools)"
  assert_contains "$j" '\"root\"'
  # run surfaces it as an error, never silently picking the first
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/x
  echo 'class A {}' > "$r/backend/A.cs"; git -C "$r" add -A && git -C "$r" commit -qm c
  local out rc=0
  out="$(python3 "$MUT/run.py" --workspace "$r" --base main)" || rc=$?
  assert_eq 2 "$rc"
  assert_json_field "$out" .status error
  assert_contains "$out" "multiple directories"
  # root in the override resolves the ambiguity
  mkdir -p "$r/.harness"
  echo '{"profile":"dotnet-stryker","root":"backend"}' > "$r/.harness/mutation.json"
  assert_json_field "$(python3 "$MUT/detect.py" "$r")" ._root "$r/backend"
  # ambiguity also applies to an override without root
  echo '{"profile":"dotnet-stryker"}' > "$r/.harness/mutation.json"
  assert_contains "$(python3 "$MUT/detect.py" "$r")" "matches multiple directories"
}

test_multi_language_subdirs_keep_first_alphabetical_behavior() {
  local r; r="$(make_temp_repo)"
  mkdir -p "$r/backend" "$r/admin"
  touch "$r/backend/A.slnx"; echo '{}' > "$r/admin/package.json"
  assert_eq "ts-stryker" "$(detect_id "$r")" "different profiles: first sub-directory (admin) wins, no error"
}


run_tests
