# Alps CC Harness — Universal Orchestration Contract

Wraps `superpowers` with `hooks.json` gates, `jev` calibration, Clean Architecture, and context-rot protection.

## 1. Session Intake, `jev` Routing & Two-Phase `Orchestrator` (`harness-orchestrator`)
- Classify via `jev_classify` (`act_above: 0.80`):
  - `quick_fix`: `./scripts/stamp-gate.sh quick-fix` (`track.json` exempts Pre-PR & Walkthrough; late registration triggers `force_ask`); skip Spec, micro `allowedFiles`, surgical TDD.
  - `bug_investigation`: `superpowers:systematic-debugging` -> root-cause plan -> TDD (+ `docs/canon/lessons.md`).
  - `small_change`: Plan (`<= 5` tasks; skip Spec unless trade-offs exist) -> SDD/inline TDD.
  - `full_project`: `superpowers:brainstorming` -> Spec -> `superpowers:writing-plans` -> SDD/inline execution.
  - `pr_review`: `review-pr` (`pr-auditor`). *(If `< 0.80`, default to `brainstorming`.)*
- **Two-Phase `Orchestrator` (`Neon`/`Carbon`/`Opus 5.5` Planner ↔ `Hydrogen`/`Sonnet 5.5` Executor):**
  - **Planner:** `jev_classify`, research, `jev_check` (`ADR` options), `context7`, `ask_question`; hand off via `exit_plan_mode` + `Re-plan if:`.
  - **Executor:** Branch/worktree, Spec/Plan/code, `stamp-gate.sh`, `run-quiet.sh`, PR gates; `enter_plan_mode` on failures/gaps.
- **Zero-Fallback:** `jev` (`TYPESAFE_API_KEY`) is mandatory; if unreachable, **STOP** and run `./scripts/harness-doctor.sh`.

## 2. Branch & Worktree Isolation
- Never edit/commit/merge/push on `main`/`master`/`trunk` (`pre-edit-guard.sh` & `pre-command-guard.sh` deny); switch to `superpowers:using-git-worktrees` or `feat/*`/`fix/*` first.

## 3. Dependency Version Governance (`dependency-versions` + `context7`)
- **Brownfield:** Read lockfiles/manifests & Spec `Global Constraints`; preserve locked major/minor versions.
- **Greenfield:** Verify latest stable via `context7`, record in `Global Constraints`, run `stamp-gate.sh context7 --package "<pkg>" --version "<ver>" --source locked|greenfield-latest`.

## 4. Architectural Trade-Off Protocol (`architecture-tradeoffs`)
- Before finalizing Spec (`jev_check >= 0.65`), present **2–3 options** (pros/cons + YAGNI pick) in Spec `## Architectural Decisions (ADR)`.

## 5. Three-Part Domain Canon (`domain-canon`)
- **`docs/canon/glossary.md`:** Canonical English identifiers in Specs, Plans, code, docstrings; forbidden aliases block merge.
- **`docs/canon/flows.md`:** Preserve ordered step contracts/invariants unless approved.
- **`docs/canon/lessons.md`:** Pre-screen via `jev_triage`/`jev_ask` (`>= 0.50`); record non-obvious root causes only.

## 6. Proportionality, Scope Lock & Anti-Overengineering
- **Boundary Over Ceremony:** Keep deps inward (`Domain` free of outer/ORM/UI/SDK deps), no pass-through layers.
- **Rule of Three:** No single-use `IFooHelper`, `AbstractBase`, `Factory`, or speculative flags before 3 uses.
- **Scope Lock:** Declare Plan budget, abstraction rationale, `Out-of-Scope` (`jev_ask`), edit only `allowedFiles`, log extras in `docs/parking-lot.md` (`entropy-sweep`).

## 7. Hybrid `jev`, Gemini 4 / `Orchestrator` Routing & `run_workflow`
- **Tiers:** `invoke_subagent` & `run_workflow` `agent(model=...)` accept `inherit | flash_lite | flash | pro`. `Argon`, `3.8 Flash`, `GPT-OSS`, `Claude 4.6` retire `2026-11-30` (`SessionStart` warning).
- **Fixed:** `security-reviewer` (on-demand) -> `inherit`|`pro` (`MAX`); `pr-auditor` -> `inherit`|`pro` (`HIGH`/`XHIGH`/`MAX`, `Extra`->`XHIGH`); `browser` -> `flash`; `image-generator` -> pass-through.
- **Dynamic (`self`, `research`, `canon-auditor` [on-demand], custom):** Score via `jev_classify`/`jev_score` (`>= 0.75`) and register `./scripts/stamp-gate.sh dispatch --role "<Role>" --type "<TypeName>" --tier "<tier>" [--effort LOW|MEDIUM|HIGH|XHIGH|MAX]`:
  - `trivial_lookup` -> `flash_lite` (`LOW`)
  - `bounded_execution` -> `inherit` (`Orchestrator`/Hydrogen/`frontier_low`/`claude_sonnet`), `pro` (Neon/Carbon/`claude_opus`/Argon/custom), else `flash` (`MEDIUM`/`XHIGH`)
  - `multi_module_integration` -> `pro` (`Orchestrator`/Hydrogen/`claude_sonnet`/`frontier_low`/Flash), `inherit` (`claude_opus`/Argon/custom, or Neon/Carbon if `Model: "inherit"`) (`HIGH`; `canon-auditor` floor)
  - `critical_architecture_or_audit` -> `inherit` (Neon/Carbon/`claude_opus`/Argon/custom) else `pro` (`Orchestrator` turns escalate to `pro`) (`MAX`)
- **`hooks.json` Guard (`invoke_subagent|swarm|run_workflow`):** Denies `swarm`, enforces model/effort `overwrite`, and blocks raw `subprocess`/`os.system`, embedded keys, and invalid `model=` tiers in `run_workflow`.

## 8. Context Window Shield (`run-quiet.sh` & `mobile-logs.sh`)
- Wrap noisy build/test/lint in `./scripts/run-quiet.sh <label> -- <cmd...>` (1-line summary; log `.harness/logs/last.log`).
- Replace `adb logcat` / `xcrun simctl ... log stream` with `./scripts/mobile-logs.sh --platform ios|android`.

## 9. Bilingual & Mandatory Glossary Standard
- **English Code:** Code, identifiers, docstrings (`XMLDoc`, `TSDoc`, `Swift DocC`, `KDoc`), and fitness checks (`REMEDIATION: ...`) MUST be English matching `docs/canon/glossary.md` (tests exempt).
- **Turkish Docs & Glossary:** Only `README.md` & `docs/**/*.md` (Specs, Plans, `docs/walkthroughs/*.md`, `docs/canon/{flows,lessons}.md`) default to Turkish and MUST end with non-empty `## Teknik Terimler Sözlüğü` (`## Technical Glossary`); `docs/canon/glossary.md`, `docs/parking-lot.md`, `PRODUCT.md`, `DESIGN.md`, and `.impeccable/**` are exempt.

## 10. Unified Pre-PR CLI (`claude -p`/`agy -p`), UI (`impeccable`) & Single-Pass Post-PR Gates
- **External CLI (`stamp-gate.sh review --kind spec-plan|pre-pr`):** Primary `claude -p` (2-round `full`->`regression`). On `exit 42`, report `reason`, ask user, set `schedule(DurationSeconds=30, TimerCondition="any")`, then `agy -p`: `spec-plan` (`opus`/`medium` -> `claude-opus-5-5-medium`/`gemini-4-carbon-high`); `pre-pr` (`opus`/`high` -> `claude-opus-5-5-high`/`gemini-4-carbon-high`). Manual `PASS`/`--reset-rounds`/`--circuit-breaker-override`/`--llm-report` triggers `force_ask`.
- **Before `gh pr create` (`pre-pr-readiness`):** Skip (2)–(4) when `track.json == "quick_fix"`; else post-freeze order:
  1. `run-quiet.sh` build/test/fitness (+ `playwright-e2e`/`mobile-logs.sh`).
  1b. Mutation gate (TDD green -> mutation -> Pre-PR): `./scripts/stamp-gate.sh mutation --auto-stamp [--threshold N]` -> `mutation.json` (`codeTreeSha`; `pass` or `skipped`+reason; `quick_fix` exempt). `FAIL` -> 1 test-fix round; 2nd `FAIL`/3 errors -> `exit 43` (STOP). `needs_llm` -> 5-10 mutants via `--llm-report` (`force_ask`). Single-HTML (`index.html` inline `<script>`): `SRC_EXT` stamps `skipped`; add `os.tmpdir()` `tests/mutation-fitness.test.*`.
  1c. Retro (`harness-retro`): `./scripts/stamp-gate.sh retro [--last N] [--out FILE]` prints PROPOSED changes only; NEVER auto-edit `hooks.json`/guards/rules; `ask_question` first, then branch + PR.
  2. Conditional UI: if UI changed & `impeccable` installed, `stamp-gate.sh ui` -> `ui-pass.json` (`DO_NOT_TRACK=1`, `IMPECCABLE_LIVE_COPY_AGENT=chat|off`).
  3. Unified 2-round Pre-PR: `./scripts/stamp-gate.sh review --kind pre-pr --auto-stamp` (Canon/Clean Arch, 7-Surface Security, TDD). Round 1 `PASS` -> `pr-review-pass.json`; `FAIL` -> 1 batch fix + commit -> Round 2 regression-only; Round 2 `FAIL`/3 errors -> `exit 43` (STOP & ask user).
  4. Post-freeze: prune resolved `docs/parking-lot.md`, commit `docs/walkthroughs/YYYY-MM-DD-<topic>.md` (`>= 2` `mermaid`, `## Dosya Bazlı Değişiklik Analizi` *Ne*/*Neden* per diff file, glossary; `codeTreeSha` unchanged).
  5. `stamp-gate.sh verify-pr-stamps` + clean `git status` -> `gh pr create`.
- **Post-PR (`review-pr`):** `stop-gate.sh` holds exit until **single-pass** `pr-auditor` finishes (`quick_fix` Walkthrough `N/A`) & runs `stamp-gate.sh clear-pr-audit` (<= 1 fix commit + `git push`; no re-loop).

## 11. Swarm Hard-Deny Policy
- `/swarm` & all `swarm` tool calls are blocked (unless `.harness-ignore`) with `"Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."` Run all work via Section 1 (`jev_classify`).
