#!/usr/bin/env bash
# Alps CC Harness - Mutation groups tests (dotnet-stryker groups, v1.0.4)
set -euo pipefail

# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/test-helpers.sh"

MUT="$REPO_ROOT/scripts/lib/mutation"

# Fake `dotnet stryker`: logs start/end, detects overlapping processes, writes a canned report.
#   $STUB_DIR/reports/<project-stem>.json  -> copied to <output>/reports/mutation-report.json
#   $STUB_DIR/fail/<project-stem>          -> exit 0 without a report
#   $STUB_DIR/sleep/<project-stem>         -> seconds to sleep
make_group_stub() { # dir
  local d="$1"; mkdir -p "$d/bin" "$d/reports" "$d/fail" "$d/sleep"
  cat > "$d/bin/dotnet" <<'STUB'
#!/usr/bin/env bash
[ "$1" = "stryker" ] || exit 9
shift
[ "${1:-}" = "--help" ] && exit 0
proj="" out="" tests=()
while [ $# -gt 0 ]; do
  case "$1" in
    --project) proj="$2"; shift 2 ;;
    --test-project) tests+=("$2"); shift 2 ;;
    --output) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
stem="$(basename "$proj" .csproj)"
if ! mkdir "$STUB_DIR/lock" 2>/dev/null; then echo "OVERLAP $stem" >> "$STUB_DIR/calls.log"; fi
echo "start $stem $(python3 -c 'import time;print(time.time())') tests=${tests[*]}" >> "$STUB_DIR/calls.log"
[ -f "$STUB_DIR/sleep/$stem" ] && sleep "$(cat "$STUB_DIR/sleep/$stem")" || sleep 0.3
echo "end $stem $(python3 -c 'import time;print(time.time())') out=$out" >> "$STUB_DIR/calls.log"
if [ ! -f "$STUB_DIR/fail/$stem" ]; then
  mkdir -p "$out/reports"; cp "$STUB_DIR/reports/$stem.json" "$out/reports/mutation-report.json"
fi
rmdir "$STUB_DIR/lock" 2>/dev/null || true
exit 0
STUB
  chmod +x "$d/bin/dotnet"
}

mk_report() { # file killed survived
  python3 - "$1" "$2" "$3" <<'P'
import json, sys
k, s = int(sys.argv[2]), int(sys.argv[3])
m = [{"status": "Killed", "mutatorName": "Arith", "location": {"start": {"line": i + 1}}} for i in range(k)]
m += [{"status": "Survived", "mutatorName": "Cond", "location": {"start": {"line": 100 + i}}} for i in range(s)]
json.dump({"files": {"src/F.cs": {"mutants": m}}}, open(sys.argv[1], "w"))
P
}

make_group_repo() {
  local r; r="$(make_temp_repo)"
  local b="$r/backend"
  mkdir -p "$b/src/Core" "$b/src/Cache" "$b/src/Pers" "$b/src/Shell" "$b/src/Empty.Contracts" \
           "$b/tests/Unit" "$b/tests/Integ" "$r/.harness"
  echo '<Solution/>' > "$b/X.slnx"
  for p in Core Cache Pers Shell Empty.Contracts; do echo '<Project/>' > "$b/src/$p/$p.csproj"; done
  for p in Unit Integ; do echo '<Project/>' > "$b/tests/$p/$p.csproj"; done
  echo 'public class A { public int F(int x) { return x + 1; } }' > "$b/src/Core/A.cs"
  echo 'public class C { public int G(int x) { return x * 2; } }' > "$b/src/Cache/C.cs"
  echo 'public class P { public int H(int x) { return x - 1; } }' > "$b/src/Pers/P.cs"
  cat > "$b/src/Shell/XModule.cs" <<'CS'
namespace Kedo.X;
public sealed class XModule : IModule
{
    public string Name => "X";
    public string Version { get; } = "1";
}
CS
  echo 'namespace Kedo.Contracts.Y;' > "$b/src/Empty.Contracts/Marker.cs"
  git -C "$r" add -A && git -C "$r" commit -qm init
  git -C "$r" checkout -qb feat/g
  echo "$r"
}

change() { # repo file...
  local r="$1"; shift
  local f
  for f in "$@"; do echo "// change" >> "$r/backend/$f"; done
  git -C "$r" add -A && git -C "$r" commit -qm change
}

write_groups_override() { # repo json
  printf '%s\n' "$2" > "$1/.harness/mutation.json"
}

TWO_GROUPS='{"profile":"dotnet-stryker","root":"backend","groups":[
 {"name":"core","projects":["src/Core/Core.csproj","src/Cache/Cache.csproj"],"testProjects":["tests/Unit/Unit.csproj"]},
 {"name":"persistence","projects":["src/Pers/*.csproj"],"testProjects":["tests/Integ/Integ.csproj","tests/Unit/Unit.csproj"]}]}'

run_gate() { # repo stubdir [extra args]
  local r="$1" stub="$2"; shift 2
  PATH="$stub/bin:$PATH" STUB_DIR="$stub" python3 "$MUT/run.py" --workspace "$r" --base main "$@"
}

test_groups_run_sequentially_with_weighted_score() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Pers/P.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 10 0     # group A: 10/10
  mk_report "$stub/reports/Pers.json" 0 90     # group B: 0/90
  write_groups_override "$r" "$TWO_GROUPS"
  local out rc=0
  out="$(run_gate "$r" "$stub" --threshold 70)" || rc=$?
  assert_eq 1 "$rc" "score 10 < 70 fails: $out"
  assert_json_field "$out" .status fail
  assert_json_field "$out" .score 10 "weighted (10/100), not mean of 100 and 0"
  assert_json_field "$out" .killed 10
  assert_json_field "$out" '.survived | length' 90
  assert_json_field "$out" '[.survived[] | select(.group=="persistence")] | length' 90
  assert_json_field "$out" '.groups | length' 2
  assert_json_field "$out" '.groups[0].name' core
  assert_json_field "$out" '.groups[0].score' 100
  assert_json_field "$out" '.groups[0].killed' 10
  assert_json_field "$out" '.groups[1].survived' 90
  assert_json_field "$out" '.groups[1].score' 0
  assert_json_field "$out" '.groups[1].durationSec | . > 0' true
  # exactly one process at a time
  assert_not_contains "$(cat "$stub/calls.log")" "OVERLAP"
  python3 - "$stub/calls.log" <<'P'
import sys
ev = [l.split() for l in open(sys.argv[1]) if l.split()[0] in ("start", "end")]
assert [e[0] for e in ev] == ["start", "end", "start", "end"], ev
assert float(ev[1][2]) <= float(ev[2][2]), "second group started before first ended"
P
  # multiple test projects -> repeated --test-project; each group has its own output dir
  assert_contains "$(grep '^start Pers' "$stub/calls.log")" "tests=tests/Integ/Integ.csproj tests/Unit/Unit.csproj"
  assert_contains "$(grep '^end Core' "$stub/calls.log")" "out=StrykerOutput/core/"
  assert_contains "$(grep '^end Pers' "$stub/calls.log")" "out=StrykerOutput/persistence/"
  [ ! -e "$r/backend/StrykerOutput" ] || { echo "StrykerOutput must be cleaned"; return 1; }
}

test_groups_equal_weights_pass_and_average_differs() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Pers/P.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 90 0
  mk_report "$stub/reports/Pers.json" 0 10
  write_groups_override "$r" "$TWO_GROUPS"
  local out rc=0
  out="$(run_gate "$r" "$stub" --threshold 70)" || rc=$?
  assert_eq 0 "$rc"
  assert_json_field "$out" .score 90 "90/100 (mean of groups would be 45)"
  assert_json_field "$out" .status pass
}

test_group_without_changed_files_is_skipped_and_reported() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 5 0
  write_groups_override "$r" "$TWO_GROUPS"
  local out rc=0
  out="$(run_gate "$r" "$stub" --threshold 70)" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_json_field "$out" '.groups[] | select(.name=="persistence") | .status' skipped
  assert_contains "$(echo "$out" | jq -r '.groups[] | select(.name=="persistence") | .reason')" "no changed files"
  assert_json_field "$out" '.groups[] | select(.name=="core") | .status' ok
  [ "$(grep -c '^start' "$stub/calls.log")" = 1 ] || { echo "skipped group must not run stryker"; return 1; }
  assert_not_contains "$(cat "$stub/calls.log")" "start Pers"
}

test_all_groups_skipped_is_skipped_status() {
  local r; r="$(make_group_repo)"; change "$r" src/Shell/XModule.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  write_groups_override "$r" "$TWO_GROUPS"
  local out rc=0
  out="$(run_gate "$r" "$stub")" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_json_field "$out" .status skipped
  assert_json_field "$out" '.unmappedFiles[0].file' "src/Shell/XModule.cs"
  [ ! -e "$stub/calls.log" ] || { echo "stryker must not run"; return 1; }
}

test_skip_trivial_projects_listed_and_real_code_kept() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Shell/XModule.cs src/Empty.Contracts/Marker.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 8 2
  mk_report "$stub/reports/Shell.json" 0 5   # must never be consumed when skipped
  mk_report "$stub/reports/Empty.Contracts.json" 0 5
  write_groups_override "$r" '{"profile":"dotnet-stryker","root":"backend","skipTrivialProjects":true,
    "groups":[{"name":"all","projects":["src/**/*.csproj"],"testProjects":["tests/Unit/Unit.csproj"]}]}'
  local out rc=0
  out="$(run_gate "$r" "$stub" --threshold 70)" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_json_field "$out" .score 80
  local skipped; skipped="$(echo "$out" | jq -r '.skippedProjects[] | "\(.project)|\(.reason)"')"
  assert_contains "$skipped" "src/Shell/Shell.csproj|trivial"
  assert_contains "$skipped" "src/Empty.Contracts/Empty.Contracts.csproj|trivial: only declarations"
  assert_not_contains "$skipped" "src/Core/Core.csproj"
  assert_not_contains "$(cat "$stub/calls.log")" "start Shell"
  assert_contains "$(cat "$stub/calls.log")" "start Core"
  # same repo with the heuristic off (default): the shell project is mutated
  write_groups_override "$r" '{"profile":"dotnet-stryker","root":"backend",
    "groups":[{"name":"all","projects":["src/**/*.csproj"],"testProjects":["tests/Unit/Unit.csproj"]}]}'
  rm -rf "$stub/calls.log"
  out="$(run_gate "$r" "$stub" --threshold 10)" || rc=$?
  assert_contains "$(cat "$stub/calls.log")" "start Shell"
  assert_json_field "$out" '.skippedProjects | length' 0
}

test_trivial_heuristic_is_conservative() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import groups as g
T = lambda s: g.file_triviality(s)[0]
assert T('namespace A; public class M { public string Name => "m"; public int N { get; init; } public const string K = "a//b"; }')
assert T('public interface I { void F(int x); Task<int> G(); }')
assert T('public record Dto(int A, string B);')
assert T('public enum E { A = 1, B = A << 2 }')
assert T('using System;\n#region r\npublic class A { public A() { } }\n#endregion')
# anything with logic -> NOT trivial (project is kept)
assert not T('public class A { public void R(S s) { s.Add(); } }')
assert not T('public class A { public int X => Compute(); }')
assert not T('public class A { private readonly List<int> _l = new(); }')
assert not T('public class A { public bool P { get { return a > b; } } }')
assert not T('Console.WriteLine("hi");')
assert not T('public class A { public int X { get; } = Make(); }')
assert not T('public class A {')                       # unbalanced -> include
assert not T('var s = """raw""";')                      # unsupported syntax -> include
P
}

test_project_triviality_no_cs_and_razor() {
  local d; d="$(make_temp_repo)"
  mkdir -p "$d/p/obj" "$d/q"
  echo '<Project/>' > "$d/p/p.csproj"; echo 'class Gen { int X() { return 1; } }' > "$d/p/obj/Gen.cs"
  echo '<Project/>' > "$d/q/q.csproj"; echo '<h1/>' > "$d/q/Page.razor"
  python3 - "$MUT" "$d" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import groups as g
t, why = g.project_triviality(sys.argv[2], "p/p.csproj")
assert t and why == "no .cs files", (t, why)     # obj/ is ignored
t, why = g.project_triviality(sys.argv[2], "q/q.csproj")
assert not t and ".razor" in why
P
}

test_group_failure_is_error_and_keeps_other_summaries() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Pers/P.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 7 3
  : > "$stub/fail/Pers"                          # persistence produces no report
  write_groups_override "$r" "$TWO_GROUPS"
  local out rc=0
  out="$(run_gate "$r" "$stub" --threshold 70)" || rc=$?
  assert_eq 2 "$rc" "$out"
  assert_json_field "$out" .status error
  assert_json_field "$out" .score null
  assert_contains "$(echo "$out" | jq -r .reason)" "persistence"
  assert_contains "$(echo "$out" | jq -r .reason)" "report not produced"
  assert_json_field "$out" '.groups[] | select(.name=="core") | .status' ok
  assert_json_field "$out" '.groups[] | select(.name=="core") | .killed' 7
  assert_json_field "$out" '.groups[] | select(.name=="persistence") | .status' error
  assert_json_field "$out" '.survived | length' 3
}

test_group_failure_does_not_stop_later_groups() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Pers/P.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  : > "$stub/fail/Core"
  mk_report "$stub/reports/Pers.json" 4 0
  write_groups_override "$r" "$TWO_GROUPS"
  local out rc=0
  out="$(run_gate "$r" "$stub")" || rc=$?
  assert_eq 2 "$rc"
  assert_json_field "$out" .status error
  assert_json_field "$out" '.groups[] | select(.name=="persistence") | .killed' 4
}

test_group_timeout_and_total_timeout() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Pers/P.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 5 0
  mk_report "$stub/reports/Pers.json" 5 0
  echo 30 > "$stub/sleep/Core"
  local g='"groups":[{"name":"core","projects":["src/Core/Core.csproj"],"testProjects":["tests/Unit/Unit.csproj"]},
    {"name":"persistence","projects":["src/Pers/Pers.csproj"],"testProjects":["tests/Integ/Integ.csproj"]}]'
  write_groups_override "$r" "{\"profile\":\"dotnet-stryker\",\"root\":\"backend\",\"timeout\":600,\"groupTimeout\":1,$g}"
  local out rc=0 t0=$SECONDS
  out="$(run_gate "$r" "$stub")" || rc=$?
  assert_eq 2 "$rc"
  assert_contains "$(echo "$out" | jq -r '.groups[] | select(.name=="core") | .reason')" "group timeout (1s)"
  assert_json_field "$out" '.groups[] | select(.name=="persistence") | .status' ok "next group still runs"
  [ $((SECONDS - t0)) -lt 20 ] || { echo "group timeout must kill the stryker process"; return 1; }
  # total timeout
  write_groups_override "$r" "{\"profile\":\"dotnet-stryker\",\"root\":\"backend\",\"timeout\":1,$g}"
  rc=0; out="$(run_gate "$r" "$stub")" || rc=$?
  assert_eq 2 "$rc"
  assert_contains "$(echo "$out" | jq -r '.groups[] | select(.name=="core") | .reason')" "total timeout (1s)"
  assert_contains "$(echo "$out" | jq -r '.groups[] | select(.name=="persistence") | .reason')" "total timeout"
}

test_projects_and_exclude_globs_without_groups() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs src/Cache/C.cs src/Pers/P.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  mk_report "$stub/reports/Core.json" 3 0; mk_report "$stub/reports/Cache.json" 3 0
  write_groups_override "$r" '{"profile":"dotnet-stryker","root":"backend","projects":["src/*/*.csproj"],
    "excludeProjects":["src/Pers/*.csproj","src/Shell/*","src/Empty*/*"],"testProjects":["tests/Unit/Unit.csproj"]}'
  local out rc=0
  out="$(run_gate "$r" "$stub")" || rc=$?
  assert_eq 0 "$rc" "$out"
  assert_json_field "$out" '.groups | length' 1
  assert_json_field "$out" '.groups[0].name' default
  assert_json_field "$out" .killed 6
  assert_contains "$(echo "$out" | jq -r '.skippedProjects[].project')" "src/Pers/Pers.csproj"
  assert_json_field "$out" '.unmappedFiles[0].file' "src/Pers/P.cs"
  # missing testProjects is a config error, not a silent pass
  write_groups_override "$r" '{"profile":"dotnet-stryker","root":"backend","excludeProjects":["src/Pers/*.csproj"]}'
  rc=0; out="$(run_gate "$r" "$stub")" || rc=$?
  assert_eq 2 "$rc"
  assert_contains "$(echo "$out" | jq -r .reason)" "testProjects"
}

test_groups_config_errors_fail_closed() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs
  local stub; stub="$(make_temp_repo)"; make_group_stub "$stub"
  local cfg out rc
  for cfg in \
    '{"profile":"dotnet-stryker","root":"backend","groups":[{"name":"a b","projects":["src/Core/*.csproj"],"testProjects":["tests/Unit/*.csproj"]}]}' \
    '{"profile":"dotnet-stryker","root":"backend","groups":[{"name":"a","projects":["src/Nope/*.csproj"],"testProjects":["tests/Unit/*.csproj"]}]}' \
    '{"profile":"dotnet-stryker","root":"backend","groups":[{"name":"a","projects":["src/Core/*.csproj"],"testProjects":["tests/Nope/*.csproj"]}]}' \
    '{"profile":"dotnet-stryker","root":"backend","groups":[{"name":"a","projects":["../x/*.csproj"],"testProjects":["tests/Unit/*.csproj"]}]}' \
    '{"profile":"dotnet-stryker","root":"backend","groups":[{"name":"a","projects":["src/Core/*.csproj"],"testProjects":["tests/Unit/*.csproj"]},{"name":"a","projects":["src/Cache/*.csproj"],"testProjects":["tests/Unit/*.csproj"]}]}' \
    '{"profile":"dotnet-stryker","root":"backend","timeout":0,"groups":[{"name":"a","projects":["src/Core/*.csproj"],"testProjects":["tests/Unit/*.csproj"]}]}'; do
    write_groups_override "$r" "$cfg"
    rc=0; out="$(run_gate "$r" "$stub")" || rc=$?
    assert_eq 2 "$rc" "must fail closed: $cfg -> $out"
    assert_json_field "$out" .status error
  done
  [ ! -e "$stub/calls.log" ] || { echo "no stryker run on config errors"; return 1; }
}

test_without_groups_behaviour_is_unchanged() {
  local r; r="$(make_group_repo)"; change "$r" src/Core/A.cs
  local stub; stub="$(make_temp_repo)"
  mkdir -p "$stub/bin"
  cat > "$stub/bin/dotnet" <<STUB
#!/usr/bin/env bash
shift; [ "\${1:-}" = "--help" ] && exit 0
{ pwd; printf '%s\n' "\$@"; } > "$stub/args"
mkdir -p StrykerOutput/x/reports
cp "$REPO_ROOT/tests/fixtures/mutation/stryker.json" StrykerOutput/x/reports/mutation-report.json
STUB
  chmod +x "$stub/bin/dotnet"
  local out rc=0
  out="$(PATH="$stub/bin:$PATH" python3 "$MUT/run.py" --workspace "$r" --base main --threshold 50)" || rc=$?
  assert_eq 0 "$rc" "$out"
  local args; args="$(tr '\n' ' ' < "$stub/args")"
  assert_contains "$args" "--solution X.slnx"
  assert_contains "$args" "--mutate src/Core/A.cs"
  assert_not_contains "$args" "--project"
  assert_not_contains "$args" "--test-project"
  assert_json_field "$out" '.groups // "none"' none
  # skipTrivialProjects:false alone does not enable group mode either
  write_groups_override "$r" '{"profile":"dotnet-stryker","root":"backend","skipTrivialProjects":false}'
  rc=0; out="$(PATH="$stub/bin:$PATH" python3 "$MUT/run.py" --workspace "$r" --base main --threshold 50)" || rc=$?
  assert_json_field "$out" '.groups // "none"' none
}

test_render_command_group_placeholders() {
  python3 - "$MUT" <<'P'
import sys
sys.path.insert(0, sys.argv[1])
import run
t = "s {project:--project} {test_project:--test-project} {repeat:--mutate} {exclude:--mutate} --output {output}"
cmd = run.render_command(t, ["**/A.cs"], exclude=["!**/tests/**"], project="src/A/A.csproj",
                         test_projects=["t/U.csproj", "t/I.csproj"], output="StrykerOutput/g/1-A")
assert cmd == ("s --project src/A/A.csproj --test-project t/U.csproj --test-project t/I.csproj "
               "--mutate '**/A.cs' --mutate '!**/tests/**' --output StrykerOutput/g/1-A"), cmd
assert run.render_command("x {project:--project}|{output}", []) == "x |''"
P
}

run_tests
