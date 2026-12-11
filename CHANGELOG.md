# Changelog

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
