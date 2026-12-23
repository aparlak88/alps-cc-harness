# Changelog

## 2.1.2

### Removed - `ssh` block and review-override approval prompt
- The Bash guard no longer blocks `ssh`. Commands sent to the remote host are not inspected by the harness, so protected-branch, secrets and stamp gates do not apply there. Claude Code's own permission settings still apply. Other wrappers (`tmux`, `screen`, `watch`, `osascript`, ...) stay blocked.
- `review` and `pre-pr-run` no longer ask for approval when the provider, model, effort or `--max-rounds` differs from `.harness/config.json` (`GUARD-PROVIDER-OVERRIDE`), whether set by a flag or a `HARNESS_*` variable. The mid-cycle lock after round 1 is unchanged, and resetting rounds, overriding the circuit breaker and injecting verdicts by hand still ask.

## 2.1.1

### Removed - harness approval prompts for MCP tools
- `PreToolUse` no longer matches `mcp__*`, so the harness neither asks for nor blocks any MCP tool, including ones that change data (for example `merge_pull_request`). Claude Code's own permission settings still apply. The Bash, file, Agent and Workflow guards are unchanged.

## 2.1.0

### Fixed - `exclude` now narrows the mutation scope (all profiles)
- `exclude` in `.harness/mutation.json` used to reach only the `{exclude:--mutate}` placeholder, verbatim: `["tests", "Migrations"]` became `--mutate tests --mutate Migrations` (positive patterns, so nothing was excluded), and the changed-file list was never filtered. EF migration files, their `.Designer.cs` and the model snapshot were mutated.
- Entries are now normalized and applied **before** the run plan, so they work for every profile (Stryker, PIT, muter, mutmut, go-mutesting, cargo-mutants), not only `dotnet-stryker`:
  - a bare name (`"Migrations"`, `"tests"`) matches that directory or file name at any depth;
  - a glob or sub-path (`"**/Migrations/**"`, `"Persistence/*.cs"`) matches as a path suffix;
  - a leading `!` (Stryker style, as the bundled dotnet profile writes it) is accepted and means the same;
  - `..` or absolute entries are a config error (exit 2, no counter consumed).
- Excluded files leave `changedFiles`, the unit file lists, `rerunFiles` and `fileResults`; Stryker additionally gets `--mutate '!**/Migrations/**'` (belt and braces). `--dry-run` lists them under `excludedFiles` with the matching pattern.
- Generated sources are always excluded: `*.Designer.cs`, `*.g.cs`, `*.g.i.cs`, `*.generated.cs`, `*.AssemblyInfo.cs`, `*.pb.go`, `*_pb2.py`, `*_pb2_grpc.py`, `*.g.dart`, `*.freezed.dart`.
- Changing `exclude` changes `configHash`, so the next run is full once.

### Added - content-based carry-over (split phases, rebase, amend)
- When the same-branch base cannot be used (no approval yet on this branch, `stamp commit … is not an ancestor of HEAD` after rebase/amend, another branch's approval), the gate no longer goes straight to a full run. It looks at the verified tool-mode `PASS` approvals of **every** branch in `.harness/state/*/mutation.json` (this branch first, then newest; at most 8) and reuses a per-file result when:
  - `configHash` is the same;
  - the files of the result are byte-identical between the approval's `headOid` and HEAD (git blob equality: the content hash; the two trees are compared directly, no ancestry needed);
  - no in-scope build/config file changed between the two, and the result's group lost no test or production file (same rules as the same-branch mode);
  - every file of the result is still a mutation target (multi-file results are never split).
- Everything else is re-run. The stamp records `incremental.source: "content"`, `contentSources` (branch, `headOid`, reused entries) and `contentFallbackReason` (why the same-branch base was not usable).
- Effect: after phase A (`1F-2a`) is squash-merged, the stacked branch B (`1F-2b`) mutates only B's files; A's files are `carried`. A rebase that changed none of the mutated files re-stamps with `runKind: "carried"` and no tool run; `verify-pr-stamps` then passes because the new stamp is bound to the current tree. `--full` still forces a full run.
- Why the approvals and not a separate cache: each branch's latest approval already holds complete per-file results for its final content, is protected by the command guard and is bound to its commit (`codeTreeSha` of `headOid`). Approvals already on disk count, so the first run after upgrading benefits too. The approval's commit must still exist locally (it does after a rebase or squash merge until `git gc` prunes it).
- Why tests are not part of the key: the same-branch mode already treats added/modified tests as harmless and deleted tests as group re-runs. A test-project hash in the key would invalidate every result as soon as a branch adds a test to a shared test project, which is what every phase does.

### Changed - build/config drift is scoped to the profile root
- A build/config change (anything that is not source, test or documentation) triggers a full run only when it is under the profile `root` or directly in one of its ancestor directories (repo-level `Directory.Build.props`, `Directory.Packages.props`, `global.json`, `nuget.config`, a root `package.json`, which the build reads from parent directories). Sibling trees such as `frontend/`, `.github/` or `docker/` no longer force a full backend run. Without `root` nothing changes.

### Docs - test project cost (`dotnet-stryker`)
Ordering `testProjects` ("fast projects first, skip the rest once a mutant is killed") is **not** implemented: Stryker.NET does that per mutant already, and a staged harness-side run could not be verified without a real Stryker.
- `coverage-analysis` (default `perTest`) runs each mutant only against the tests that cover it; mutants no test covers become `NoCoverage` without starting any test. Keep the default; `off` runs every test for every mutant.
- Bail is on by default: a mutant's test run stops at the first failing test. Do not pass `--disable-bail` in the gate.
- `--test-case-filter` (`dotnet test --filter` syntax) limits which tests run at all, e.g. to keep slow container tests out of a group whose unit tests already cover it: `"groupRun": "dotnet stryker {project:--project} {test_project:--test-project} {repeat:--mutate} {exclude:--mutate} --test-case-filter 'Category!=Container' --reporter json --output {output}"`. A filtered-out test kills no mutant, so only exclude tests the unit suite fully replaces, and note that changing `groupRun` changes `configHash` (one full run).
- Split groups by test cost: put modules whose logic is unit-testable in a group with only `tests/Unit/Unit.csproj`, and give the Integration/Api projects only to groups that really need them (persistence, endpoints). Container start-up then happens only for those units.

## 2.0.0

The v2 engine is live: one stdlib-only Python CLI (`scripts/harness.py` + `scripts/harness_lib/`) replaces the v1 bash hooks, the stamp-gate router and the background daemon. No pip dependencies, no `.sh` wrappers, no daemon, no writes outside the project.

### Migration from 1.x
- **Hooks:** every Claude Code event runs `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" hook <event>` (`session-start`, `pre-tool`, `post-tool`, `post-tool-failure`, `stop`). `PreToolUse` now also covers `Read|Grep|MultiEdit|NotebookEdit` and `mcp__*` tools (read-only `alps-jev`/`context7` tools are allowed, other MCP tools ask). `PostToolUse` runs for every tool.
- **Removed:** `sidecars/` (daemon), `scripts/hooks/`, `scripts/lib/`, `scripts/*.sh` (`stamp-gate.sh`, `harness-doctor.sh`, `run-quiet.sh`, `mobile-logs.sh`) and the bash test suite. The old command names are still recognised by the command guard. Use `harness.py <subcommand>` (`doctor`, `quiet`, `mobile-logs`, `track`, `review`, `pre-pr-run`, ...). `dispatch`, `tdd` and `canon-pass` are gone.
- **MCP:** the plugin now starts the project-scoped launcher `scripts/run-jev-mcp.py` as server `alps-jev` (child command: `HARNESS_JEV_MCP_CMD`, else `jev-mcp` on PATH, else `npx -y jev-mcp`; `TYPESAFE_API_KEY` comes from `.harness/secrets.env`). The `graphify` MCP entry is removed; an installed `graphify` CLI is still used when `graphify-out/` exists.
- **Review providers:** `doctor` needs at least one ready provider. `openrouter` is ready when `OPENROUTER_API_KEY` is set in `.harness/secrets.env` or the environment. The check cannot see keys added by an egress proxy, so behind a credential-injecting proxy (for example a Claude Code cloud environment) put a placeholder such as `OPENROUTER_API_KEY=dummy` in `.harness/secrets.env`; the proxy replaces it on the wire.
- **Review lock:** `--effort` is not a provider override. Like `--provider`, `--model` and `--max-rounds`, it is frozen once round 1 of a review cycle is recorded (`effort-locked-mid-cycle:use-reset-rounds`); only provider/model drift asks for approval in `PreToolUse`.
- **Protected refs:** the git `reference-transaction` hook enforces fast-forward-only moves of `main`/`master`/`trunk`. A configured `baseBranch` (for example `release/v2`) is protected by the command guard (push, update-ref, rebase, reset, merge), not by the git hook; keep server-side branch protection for it.
- **Self-hosting:** in the plugin repo itself the root `/AGENTS.md` must be git-ignored (`harness.py doctor --fix --only gitignore`); `doctor --fix --only agents-md` creates it.
- **CI:** the `test` and `test-macos` jobs run `python3 -m unittest discover -s tests -v`; shellcheck and the bash suite are gone.

### Acceptance (AGY SPEC §11, Claude Code edition)
Certified by `tests/test_e2e_self_hosting.py` on this release:
- No writes outside the project (`sys.addaudithook`) during SessionStart, 80 `PreToolUse` calls, `PostToolUse`, `Stop` and `doctor`.
- `tools/list` 2,548 bytes (limit 3,500); `rules/AGENTS.md` 3,057 bytes (limit 3,072); fixed context ~2,780 tokens (limit 8,000).
- `validate-plan --plan PLAN.md --check-assets` is `OK`; production `nanoFileCount` is 0; 15,636 tracked lines (limit 17,500).
- `PreToolUse` handler p95 ~18 ms (limit 100 ms, no daemon). A full hook process, including interpreter start-up and imports, measured ~110 ms p50 / ~130 ms p95 in a Linux container.

## 1.2.0

### Changed - walkthrough is opt-in (`HARNESS_WALKTHROUGH`)
- Walkthrough generation and its `gh pr create` / local `git merge` gates are now **off by default**. Set `HARNESS_WALKTHROUGH` to `on` (also `1`/`true`/`yes`/`enabled`/`required`) in the process env or the `env` block of `.claude/settings.local.json` / `.claude/settings.json` to require it. Parking-lot pruning is unaffected; `pr-auditor` reports `N/A (walkthrough disabled)` when off.

## 1.1.0

Per-project routing profile for subagent model selection.

### Added - `HARNESS_ROUTING_PROFILE` (`quality` | `economy`)
- Read like `HARNESS_AGY_MODEL_*`: process env (forwarded to the daemon as `parentEnv`), else the `env` blocks of `.claude/settings.local.json`, `.claude/settings.json`, `~/.claude/settings.json`. Default `quality`.
- `quality` is the previous behaviour, cell for cell. `economy` changes exactly one cell: opus/fable/custom parent + `bounded_execution` -> `sonnet`. Other columns and tiers, `multi_module_integration`, `critical_architecture_or_audit`, the fixed agents (`pr-auditor`, `security-reviewer`), the `canon-auditor` floor and the effort lock (`effort`, `[EFFORT_PROFILE: ...]`) are unchanged.
- Invalid value: `stamp-gate.sh dispatch` / `select-model` exit 1 with a message; the guard falls back to `quality` and reports the warning in `permissionDecisionReason`; `harness-doctor` shows a `WARN`.
- Visibility: dispatch entries carry `routingProfile`, `select-model` prints it, the guard's `permissionDecisionReason` says `routing profile: <profile>`, `.harness/metrics.jsonl` gets a `kind: dispatch` record, and `harness-doctor` prints `Routing profile: <profile> (source: ...)`.
- Docs: `rules/AGENTS.md` §7, `harness-orchestrator` §4, `harness-doctor`, README.

## 1.0.6

Mutation moves behind Pre-PR and gets incremental re-approval, so a Pre-PR fix no longer re-pays a multi-hour mutation run.

### Changed - gate order
- New order in `rules/AGENTS.md` §10 (copied to projects by `harness-doctor.sh --fix`), `skills/pre-pr-readiness`, `harness-orchestrator`, `entropy-sweep`, `harness-retro` and README:
  `1` build/test (+ e2e/mobile) → `2` UI (conditional) → `3` Pre-PR (2 rounds) → `4` **mutation** → `5` retro → `6` post-freeze (parking-lot, walkthrough) → `7` `verify-pr-stamps` → `gh pr create`. The old `1b`/`1c` numbering is gone.
- **Dependency, non-blocking:** `stamp-gate.sh mutation` without a valid Pre-PR approval prints a warning (stderr + `warnings[]` in the JSON) and continues. `verify-pr-stamps` requires both approvals to belong to the current code tree - or to be valid under the test-only rules below.
- Mutation `FAIL` keeps the single test-fix round. A test-only fix does not invalidate Pre-PR; a production change makes Pre-PR run in regression mode only.

### Added - incremental mutation (`stamp-gate.sh mutation`)
- `mutation.json` now records its base: `schemaVersion: 2`, `headOid`, `runKind` (`full` | `incremental` | `carried`), `basedOn` (the approval it was built on), `chain` (previous links, max 25), `configHash`, `mutatedFiles`, `carriedFiles`, `fullReason`, `durationSec`, `prePrCodeTreeSha` and per-file `fileResults` (`killed`, `timeout`, `survived`, `noCoverage`, `survivedMutants`, `group`, `project`). `survived` includes `noCoverage` mutants (as the score always did); `noCoverage` is the subset.
- **Automatic incremental run** (why automatic: every doubtful case already falls back to a wider run and records why, so the default is safe; the multi-hour surprise is avoided with `--incremental`). When the previous approval is a usable base, only the production files changed between the base and HEAD are mutated (group mode: only the groups/units that own them), all other results are carried over, re-run files replace their old results, and the combined weighted score `(killed+timeout)/(all relevant mutants)` is compared with the threshold and stamped with the new `codeTreeSha`.
- **Flags:** `--full` always forces a full run (`fullReason: "forced by --full"`); `--incremental` fails with a config error (exit 2, no counter consumed) instead of silently starting a full run; they are mutually exclusive. `--dry-run` now also shows the planned `runKind`, `rerunFiles` and `carriedFiles`.
- **A base is usable only if** it is a tool-mode `pass` stamp of the same branch with `schemaVersion >= 2`, its `codeTreeSha` equals the tree digest of its own `headOid` (chain integrity), `headOid` is an ancestor of HEAD, and `configHash` (profile, groups, test patterns, root; not the threshold) is unchanged.
- **Safe fallbacks (recorded in `fullReason` / `incremental`):** no/corrupt/legacy (1.0.5) base, broken chain, profile or group configuration changed, `.csproj`/build/config files changed → full run. A deleted or renamed production file → its group re-runs completely (no groups configured → full). A deleted test → every group whose `testProjects` contain the owning test project re-runs (unknown owner → all groups). A multi-file result that could not be attributed per file is carried or re-run as one unit, never split.
- Per-file results come from the Stryker JSON report (`parsers.parse_stryker` now returns `per_file`); parsers without per-file data (PIT, mutmut, …) simply never become a base, so they keep running full.

### Added - test-only changes (`testPatterns`)
- `testPatterns` (globs, profile field, overridable in `.harness/mutation.json`; defaults cover `tests/`, `__tests__/`, `*.test.*`, `*.spec.*`, `*_test.*`, `*Tests.cs`, …; `dotnet-stryker` ships `tests/**`, `**/*.Tests/**`, `**/*Tests.cs`, `**/*Test.cs`, …). Anything that is neither test, source code nor documentation (`.csproj`, `.json`, `.yml`, …) counts as build/config and is never harmless.
- **Mutation:** added/modified tests keep the approval valid and start no tool (`runKind: "carried"` when re-stamped; adding tests cannot lower the score). Risk accepted: a *modified* test can also get weaker - same trade-off as before, Pre-PR/TDD review covers test quality. Deleted tests re-run the affected groups (see above). Documentation changes keep the mutation stamp valid.
- **Pre-PR (`pr-review-pass.json`, decision for item 10):** after a `PASS` the engine classifies the diff since the approved `headOid`. Test add/modify → approval stays valid, `review --kind pre-pr` answers from the approval (`cached: true`, `driftClass: "test-only"`), no external call, the stamp file is not rewritten. Production files changed → `mode: "regression"` over `approvedHead..HEAD` only (round/circuit-breaker accounting unchanged: max 2 rounds, 2nd FAIL / 3 errors → `exit 43`). Deleted tests, documentation changes, build/config changes or an unrelatable base → the approval is not carried (deleting a test can silently lower TDD coverage; docs fall under the glossary rule). Why only test-only is relaxed: Pre-PR reviews the production surface (canon, clean architecture, 7-surface security).
- **`verify-pr-stamps` classifies instead of failing flatly:** test-only → exit 0 with a note (`mutation.json: test-only change (added: 1, modified: 1) since the mutation stamp - mutation stamp still valid`); production → exit 1 with `production files changed: <list>; run ... mutation --auto-stamp (incremental: only changed files re-run)` or `... review --kind pre-pr --auto-stamp (regression mode over the changed files)`. The original `codeTreeSha (...) does not match current HEAD codeTreeSha (...)` text is kept. `ui-pass.json` and the local `git merge` gate stay strict (exact `codeTreeSha`).

### Added - retro
- `stamp-gate.sh retro` lists full / incremental / carried mutation runs separately (runs, average and total seconds, re-run and carried file counts) and the incremental-vs-full time ratio. Metrics records gain `runKind`, `durationSec`, `rerunFileCount`, `carriedFileCount`, `fullReason`; records without `runKind` (1.0.5) count as full.

### Unchanged (verified by tests)
- Threshold (`>= 70`, `--threshold < 70` asks), the mutation circuit breaker (2nd FAIL / 3 errors → `exit 43`), `ask` locks for `--llm-report`, `--reset-rounds`, manual `PASS`, `--circuit-breaker-override`; the new `--full`/`--incremental` flags add no way around them.

### Example (incremental stamp, abridged)
```json
{
  "status": "pass", "score": 71.43, "threshold": 70, "schemaVersion": 2, "runKind": "incremental",
  "codeTreeSha": "<new>", "headOid": "<HEAD>",
  "basedOn": {"codeTreeSha": "<previous>", "headOid": "<previous HEAD>", "runKind": "full", "timestamp": "..."},
  "chain": [{"codeTreeSha": "<previous>", "headOid": "<previous HEAD>", "runKind": "full", "timestamp": "..."}],
  "mutatedFiles": ["backend/src/Core/A.cs"],
  "carriedFiles": ["backend/src/Core/B.cs", "backend/src/Cache/C.cs", "backend/src/Pers/P.cs", "backend/src/Pers/Q.cs"],
  "incremental": {"rerunGroups": ["core"], "carriedGroups": ["pers"], "droppedFiles": [],
                  "classification": {"state": "production", "prodModified": ["backend/src/Core/A.cs"], "testAdded": []}},
  "fileResults": [{"files": ["backend/src/Core/A.cs"], "group": "core", "project": "src/Core/Core.csproj",
                   "killed": 2, "timeout": 0, "survived": 8, "noCoverage": 0,
                   "survivedMutants": [{"file": "backend/src/Core/A.cs", "line": 100, "mutator": "Cond"}]}],
  "configHash": "...", "durationSec": 612.4
}
```

### Out of scope (parking-lot)
- Parallel group runs; Stryker's own baseline/`--since` support (not used - the harness needs its own per-file results and chain, and it would have to be verified against a real Stryker); multi-language/multi-profile incremental mode (only profiles whose parser returns per-file data take part); optional re-test of previously survived mutants in groups that received new tests (could raise the score after a mutation FAIL without a full run); Pre-PR approval carry-over for the local `git merge` gate.

### Notes
- Not verified against a real dotnet-stryker 5.x install (no .NET SDK in the dev sandbox). Behaviour is covered by a stub that mutates exactly the `--mutate` globs it receives and logs each call; the first real incremental run should be checked with `--dry-run`.
- Fixed two tests that already failed before this change: the daemon now fails closed (logs and exits 1) when stat-ing a stale socket raises (Python 3.13 `is_symlink` could raise outside the `try`), and the reference-transaction user-hook test accepts git 2.43's symbolic `HEAD` first ref line.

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
