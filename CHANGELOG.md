# Changelog

## 1.0.5

### Fixed
- **Group mode failed in any repo with a `.sln`/`.slnx` in the run directory.** Stryker 5.x switches to solution mode when the cwd holds a solution file and then rejects `--test-project` ("Test projects cannot be specified when running Stryker in solution context"). Every group ended with `report not produced`.
  - New override field **`unitCwd`**: `"project"` (default) runs each unit from its source project's directory, `"root"` from the override `root` (1.0.4 layout). `--project`, `--test-project`, `--output` are rewritten relative to that cwd (harness-generated paths may contain `..`, e.g. `--test-project ../../tests/T/T.csproj`; `--mutate` was already project-relative). Why `"project"` is the default: a project directory practically never contains a solution file, so it works for the usual `backend/X.slnx` layout without any config change, while `root` stays available for repos without a solution file.
  - User-supplied paths are still validated: `..`, absolute paths and globs/symlinks resolving outside `root` are rejected.
  - If the chosen cwd still contains a `.sln`/`.slnx`, the gate stops **before** starting Stryker with an explicit message (folder, file, how to fix).

### Added
- **Diagnostics:** the combined stdout/stderr of each Stryker run is written to `StrykerOutput/<group>/<n>-<project>/stryker.log`. On a failed unit the last 25 lines go into the group summary (`logTail`, `logFile`) and into `reason`. Successful runs clean everything with `cleanupPaths`. Failed units' logs are copied to `.harness/mutation-logs/<group>/<n>-<project>.log` (git-excluded) before cleanup, because leaving files under `StrykerOutput` would make the next gate run refuse a "dirty" working tree.
- **Dry run:** `stamp-gate.sh mutation --dry-run` (runner: `run.py --dry-run`) validates the configuration and prints status `dry_run` with groups, units, each unit's full command, cwd and log path. It starts no tool (not even the availability check) and does not touch stamps, rounds, `consecutiveErrors` or metrics.

### Changed
- **Circuit breaker:** results carry `errorKind: "config"` for problems found before any tool started (invalid override, unmatched glob, invalid threshold/timeouts, solution-context detection, ambiguous solution/profile, mixed-language files). These still exit 2 / `status: error` but do **not** increment `consecutiveErrors`. Errors after the tool ran (crash, timeout, missing report) count as before; unknown errors count too (fail-safe).

### Example override (`backend/Kedo.slnx`, tests under `backend/tests`)
```json
{
  "profile": "dotnet-stryker",
  "root": "backend",
  "skipTrivialProjects": true,
  "groups": [
    {"name": "core",
     "projects": ["src/BuildingBlocks/Kedo.BuildingBlocks/Kedo.BuildingBlocks.csproj"],
     "testProjects": ["tests/Kedo.UnitTests/Kedo.UnitTests.csproj"]}
  ]
}
```
Each unit runs as `cd backend/src/BuildingBlocks/Kedo.BuildingBlocks && dotnet stryker --project Kedo.BuildingBlocks.csproj --test-project ../../../tests/Kedo.UnitTests/Kedo.UnitTests.csproj --mutate '**/…' --output ../../../StrykerOutput/core/1-Kedo.BuildingBlocks …`. Check it first with `stamp-gate.sh mutation --dry-run`.

### Notes
- Not verified against a real dotnet-stryker 5.x install (no .NET SDK in the CI/dev sandbox); the solution-context behaviour is reproduced by a stub modelled on the observed message. Verify the first real run with `--dry-run`, then a normal run.

## 1.0.4

### Added (`dotnet-stryker`, opt-in; without the fields below the 1.0.3 behaviour is unchanged)
- **Mutation groups** (`.harness/mutation.json` → `groups`): each group maps source projects to the test projects that cover them. Every group runs Stryker with `--project <proje>` and one `--test-project` per test project. Stryker 5.x accepts a single `--project` per run, so a group with several projects is split into one run per project (only projects with changed files run). `--mutate` files are given as `**/<path relative to the project>` and only for files of that project.
- **Sequential execution:** groups (and the runs inside a group) never overlap; exactly one Stryker process at a time. A timed-out process is killed with its whole process group.
- **Per-group output** in `StrykerOutput/<group>/<n>-<project>/`; `cleanupPaths` removes it all.
- **Weighted merged score:** `(Σ killed + Σ timeout) / Σ relevant mutants` over all groups (not a mean of group scores). `survived` is merged, each entry gets a `group` field. JSON gains `groups[]` (`name, status, reason, durationSec, projects, testProjects, killed, survived, timeout, score`).
- **Failure handling:** a group with no report, crash or timeout makes the gate `status: error` (exit 2, `score: null`, `partialScore` for the finished groups) with `group: reason`; other groups are still run and reported. A group without changed files is `skipped` and reported.
- **Project selection:** `projects` / `excludeProjects` (globs relative to the working directory) and `testProjects` (default test projects). Without `groups` they define one implicit group `default` (needs `testProjects`; `projects` defaults to every non-test `.csproj`).
- **`skipTrivialProjects: true`** drops projects that cannot yield mutants: no `.cs` files (ignoring `bin/`/`obj/`), or only declarations (types, enums, interfaces, records, abstract signatures, empty bodies, auto-properties, `const`/uninitialised fields, members returning a literal/`typeof`/`nameof`). Any logic, non-literal initialiser, `.razor`/`.cshtml`, unreadable file or unparsable syntax keeps the project. Skipped projects are listed with reasons in `skippedProjects`; changed files that no group runs are listed in `unmappedFiles`.
- **Timeouts:** `timeout` is the total budget of the gate, `groupTimeout` (optional) the budget per group.
- New placeholders `{project:--flag}`, `{test_project:--flag}`, `{output}` and profile fields `groupRun`, `outputDir`.

### Example override
```json
{
  "profile": "dotnet-stryker",
  "root": "backend",
  "skipTrivialProjects": true,
  "excludeProjects": ["src/Legacy/*/*.csproj"],
  "timeout": 5400,
  "groupTimeout": 1800,
  "groups": [
    {"name": "core",
     "projects": ["src/BuildingBlocks/Kedo.BuildingBlocks/Kedo.BuildingBlocks.csproj",
                  "src/BuildingBlocks/Kedo.Caching.InMemory/Kedo.Caching.InMemory.csproj"],
     "testProjects": ["tests/Kedo.UnitTests/Kedo.UnitTests.csproj"]},
    {"name": "persistence",
     "projects": ["src/BuildingBlocks/Kedo.BuildingBlocks.Persistence/*.csproj"],
     "testProjects": ["tests/Kedo.IntegrationTests/Kedo.IntegrationTests.csproj",
                      "tests/Kedo.UnitTests/Kedo.UnitTests.csproj"]}
  ]
}
```

### Notes
- Stryker's `--project`/`--test-project` handling could not be exercised against a real 5.x install in CI (tests use a stub); verify on the first real run.
- Invalid group config (bad name, duplicate name, glob matching nothing, missing `testProjects`, non-positive timeouts) is a hard `error`, never a silent pass.

### Known limitations (parking-lot)
- Parallel group execution (out of scope; Docker resources are limited).
- Multiple languages/profiles per repo (unchanged from 1.0.3).
- Testcontainers container reuse across groups/runs.
- Skipping trivial projects without groups in plain solution mode (needs a Stryker project-ignore option).

## 1.0.3

### Fixed
- `dotnet-stryker`: availability check now uses `dotnet stryker --help` (Stryker 5.x exits 1 on `--version`), so an installed tool no longer falls back to `needs_llm`.
- Mutation tools run in the directory where the profile matched (repo root or one level down, e.g. `backend/`), with report path and `cleanupPaths` resolved there. Nothing is hard-coded to a folder name. `.harness/mutation.json` overrides use the same resolution (previously always the repo root).
- Changed-file paths passed via `{repeat:…}`, `{changed_files}` and `{changed_files_space}` are relative to the working directory; files outside it are dropped.
- Test support projects (`**/tests/**`) are excluded from mutation by default for `dotnet-stryker`.

### Added
- Placeholders `{solution}`, `{solution:--flag}` and `{exclude:--flag}`; `dotnet-stryker` run uses `--solution <file>` for `.sln`/`.slnx` matches and drops it for `.csproj`-only matches.
- Profile/override fields: `exclude` (list of `--mutate` patterns), `solution` (explicit solution file) and override `root` (relative path, may be deeper than one level).
- `dotnet-stryker` default `timeout` of 5400 s (other profiles keep 1800 s).
- Same profile matching several sub-directories is now an explicit `error` (use `root` in `.harness/mutation.json`) instead of silently picking the first.

### Behaviour change
- An override that names a profile but has no `root` now runs in the profile's marker directory instead of the repo root. Overrides that `cd backend && …` themselves should drop the `cd` (or set `"root"`).

### Known limitations (parking-lot)
- One profile per repo: with different languages in different sub-directories (e.g. `backend/` .NET + `admin/` TypeScript) the first match wins (root, then alphabetical) and other languages' files are reported as uncovered. Multi-profile support is out of scope.
