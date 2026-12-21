# Alps CC Harness

Project-scoped; run gates via the SessionStart `cli` (`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" <cmd>`).

## 1. Intake & Parallel Phases
- **Capsule:** When `.harness/state/<slug>/{phase-brief.md,track.json}` exist:
  - Read `phase-brief.md` first; skip `jev_classify` and `spec-governance`.
  - Touch ONLY `modifyFiles` and `createFiles`.
- **Intake (`harness-orchestrator`):**
  - `jev_classify` (`act_above: 0.80`; `< 0.80` -> `full_project`); stamp `track --class <track>` (`quick-fix` for `quick_fix`).
  - If `jev` fails, STOP & run `doctor`.
- **Plan (`spec-governance`, `superpowers:writing-plans`):** `Plan -> Fazlar (Faz 0..N) -> Görevler (Görev 1..K)`.
  - No sub-phases (`Faz 1A`, `Phase 1.1` rejected by `validate-plan`).
  - Multi-phase: `Faz 0` -> merge -> `init-worktrees`.
  - Commit per green **Görev**; one PR per **Faz**.

## 2. Branch Lock & State Guard
- **Protected `main|master|trunk`:** No prod edits or direct ref moves (`reference-transaction` + `PreToolUse` deny).
  - Advance `main` only via stamped PR merge, `git merge --ff-only` or `git pull --ff-only`.
  - Exceptions: `/AGENTS.md`, `PRODUCT.md`, `DESIGN.md`, `docs/superpowers/specs/*`, `docs/canon/*`.
- **State:** Never read `.harness/secrets.env` or write `.harness/{config.json,state/**,evolution.jsonl,mutation.json}` via `Read`/`Write`/`Edit`/`Bash`.
- **Local:** Never stage `.harness/` or `docs/{canon,superpowers,walkthroughs,parking-lot.md}`.
- **Root `/AGENTS.md`:** Keep `<!-- HARNESS_EVOLVED_START/END -->` (`sha256`-locked); evolve `AGR-<NNN>` via `evolve`.

## 3. Anti-Bloat, Architecture & Packages
- **Anti-Bloat:** `modifyFiles` default; justify `createFiles`; no `*Helper`/`*Utils`/`*Wrapper` or `part1`/`bridge` files; honor file/LOC caps.
- **Layers:** Co-locate `Command/Query+Validator+Handler+Result` & `Aggregate+VOs` (`<= ~300` LOC).
  - Inward deps (`Domain` pure); Rule of Three; park debt in `docs/parking-lot.md`.
- **Packages:** Keep lockfiles; stamp `context7 --package <p> --version <v> --source locked|greenfield-latest`.

## 4. JIT, Shield, Subagents & PR Gates
- **JIT & Shield:** `PreToolUse` (`Read|Write|Edit`) injects `dotnet|android|angular|ios` slices; `Bash` builds/tests run via `quiet`, device logs via `mobile-logs`.
- **Subagents & `jev`:** Prefix `Agent`/`Workflow` with `[TIER: trivial_lookup|bounded_execution|multi_module_integration|critical_architecture_or_audit]`; guard locks `model`/`effort`. Batch findings in 1 `jev_ask` (`jev_triage` only `> 8` files).
- **Standards:** English code, `docs/canon/glossary.md` (`0` `forbiddenAliases`), boundary docstrings (no parrot), `REMEDIATION:` checks; `glossary`/`walkthrough` default `"off"`.
- **Gates (`pre-pr-readiness`, `review-pr`):**
  - `quick_fix` (`0` new, `<= 80` LOC): green `quiet` tests.
  - Others: `pre-pr-run` (cross-family `agy_cli` -> `openrouter`; `exit 42` none ready, `exit 43` breaker) + UI-diff `ui` + `verify-pr-stamps`.
  - `Stop`: single-pass `pr-auditor` + `clear-pr-audit` (`--dimensions` on `CHANGES_REQUESTED`).
