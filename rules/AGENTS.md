# Alps CC Harness — Universal Orchestration Contract

Wraps `superpowers` with `hooks.json` gates, `jev`, Clean Architecture & context-rot protection. Your shell lacks `${CLAUDE_PLUGIN_ROOT}`: replace `"${CLAUDE_PLUGIN_ROOT}"/scripts` with the SessionStart `Harness scripts:` path.

## 1. Session Intake, `jev` Routing & Two-Phase `opusplan` (`harness-orchestrator`)
- Classify via `jev_classify` (`act_above: 0.80`):
  - `quick_fix`: `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh quick-fix` (`track.json` exempts Pre-PR & Walkthrough; late registration triggers `ask`); skip Spec, micro `allowedFiles`, surgical TDD.
  - `bug_investigation`: `superpowers:systematic-debugging` -> root-cause plan -> TDD (+ `docs/canon/lessons.md`).
  - `small_change`: Plan (`<= 5` tasks; skip Spec unless trade-offs exist) -> SDD/inline TDD.
  - `full_project`: `superpowers:brainstorming` -> Spec -> `superpowers:writing-plans` -> SDD/inline execution.
  - `pr_review`: `review-pr` (`pr-auditor`). *(If `< 0.80`, default to `brainstorming`.)*
- **Two-Phase `opusplan` (Opus Planner in plan mode ↔ Sonnet Executor):**
  - **Planner:** `jev_classify`, research, `jev_check` (`ADR` options), `context7`, `AskUserQuestion`; hand off via `ExitPlanMode` + `Re-plan if:`.
  - **Executor:** Branch/worktree, Spec/Plan/code, `stamp-gate.sh`, `run-quiet.sh`, PR gates; `EnterPlanMode` on failures/gaps.
- **Zero-Fallback:** `jev` (`TYPESAFE_API_KEY`) is mandatory; if unreachable, **STOP** and run `"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh`.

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

## 7. Hybrid `jev`, Model/Effort Routing & `Workflow`
- **Tiers:** `Agent` `model` and `Workflow` script `model:` accept `inherit|haiku|sonnet|opus`. Any other model is denied; an unsupported parent resolves `inherit` to `opus`.
- **Fixed** (`subagent_type`/`--type` `alps-cc-harness:<name>`): `security-reviewer` (on-demand) -> `inherit`|`opus` (`MAX`); `pr-auditor` -> `inherit`|`opus` (`HIGH`/`XHIGH`/`MAX`).
- **Dynamic (`general-purpose`, `Explore`, `Plan`, `canon-auditor` [on-demand], custom):** Score via `jev_classify`/`jev_score` (`>= 0.75`) and register `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh dispatch --role "<Role>" --type "<TypeName>" --tier "<tier>" [--effort LOW|MEDIUM|HIGH|XHIGH|MAX]` (effort -> `low|medium|high|xhigh|max`):

  | Tier by parent | opus / custom | sonnet | opusplan | haiku / unset |
  |-|-|-|-|-|
  | `trivial_lookup` (`LOW`) | `haiku` | `haiku` | `haiku` | `haiku` |
  | `bounded_execution` (`MEDIUM`/`XHIGH`) | `opus` | `inherit` | `inherit` | `sonnet` |
  | `multi_module_integration` (`HIGH`; `canon-auditor` floor) | `inherit` | `opus` | `opus` | `opus` |
  | `critical_architecture_or_audit` (`MAX`) | `inherit` | `opus` | `opus` | `opus` |
- **Routing profile (`HARNESS_ROUTING_PROFILE`, `quality` | `economy`; env or project `.claude/settings.json` `env`; default `quality`):** `quality` is the table above. `economy` changes exactly one cell: opus/fable/custom parent + `bounded_execution` -> `sonnet`. All other cells, `multi_module_integration`, `critical_architecture_or_audit`, the fixed agents (`pr-auditor`, `security-reviewer`), the `canon-auditor` floor and the effort lock are unchanged. An invalid value makes `dispatch`/`select-model` exit 1; the guard falls back to `quality` and reports the warning. The applied profile is stored in the dispatch entry (`routingProfile`), shown in the guard's `permissionDecisionReason` and written to `.harness/metrics.jsonl`.
- **`hooks/hooks.json` Guard (`Agent|Workflow`):** Locks model/effort via `updatedInput`.

## 8. Context Window Shield (`run-quiet.sh` & `mobile-logs.sh`)
- Wrap noisy build/test/lint in `"${CLAUDE_PLUGIN_ROOT}"/scripts/run-quiet.sh <label> -- <cmd...>` (1-line summary; log `.harness/logs/last.log`).
- Replace `adb logcat`/`xcrun simctl ... log stream` with `"${CLAUDE_PLUGIN_ROOT}"/scripts/mobile-logs.sh --platform ios|android`.

## 9. Bilingual & Mandatory Glossary Standard
- **English Code:** Code, identifiers, docstrings (`XMLDoc`, `TSDoc`, `Swift DocC`, `KDoc`), fitness checks (`REMEDIATION: ...`) MUST be English matching `docs/canon/glossary.md` (tests exempt).
- **Turkish Docs & Glossary:** Only `README.md` & `docs/**/*.md` (Specs, Plans, `docs/walkthroughs/*.md`, `docs/canon/{flows,lessons}.md`) default to Turkish and MUST end with non-empty `## Teknik Terimler Sözlüğü` (`## Technical Glossary`); `docs/canon/glossary.md`, `docs/parking-lot.md`, `PRODUCT.md`, `DESIGN.md`, and `.impeccable/**` are exempt.

## 10. Unified Pre-PR CLI (`agy -p`), UI (`impeccable`) & Single-Pass Post-PR Gates
- **External CLI (`stamp-gate.sh review --kind spec-plan|pre-pr`):** Primary `agy -p` (`gemini-4-neon-medium`/`medium`; per review `HARNESS_AGY_{MODEL,EFFORT}_<KIND>`, e.g. `gemini-4-carbon-high`), 2-round `full`->`regression`. On `exit 42`, report `reason` and `AskUserQuestion` whether to use OpenRouter; if yes re-run it with `--provider openrouter` (model from `HARNESS_OPENROUTER_MODEL_SPEC_PLAN`/`_PRE_PR`/`_TDD`, key `OPENROUTER_API_KEY`; the harness never picks a model), on no STOP and report. Manual `PASS`/`--reset-rounds`/`--circuit-breaker-override`/`--llm-report` triggers `ask`.
- **Before `gh pr create` (`pre-pr-readiness`):** Skip (2),(3),(4),(6) when `track.json == "quick_fix"`; else cheap gates first, mutation last:
  1. `run-quiet.sh` build/test/fitness (+ `playwright-e2e`/`mobile-logs.sh`).
  2. Conditional UI: if UI changed & `impeccable` installed, `stamp-gate.sh ui` -> `ui-pass.json` (`DO_NOT_TRACK=1`, `IMPECCABLE_LIVE_COPY_AGENT=chat|off`).
  3. Unified 2-round Pre-PR: `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind pre-pr --auto-stamp` (Canon/Clean Arch, 7-Surface Security, TDD). Round 1 `PASS` -> `pr-review-pass.json`; `FAIL` -> 1 batch fix + commit -> Round 2 regression-only; Round 2 `FAIL`/3 errors -> `exit 43` (STOP).
  4. Mutation gate (warns if no Pre-PR): `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh mutation --auto-stamp [--threshold N] [--full]` -> `mutation.json` (`pass`/`skipped`+reason). Changed code -> incremental; test-only change keeps it; `--full` forces full. `FAIL` -> 1 test fix; 2nd `FAIL`/3 errors -> `exit 43` (STOP). `needs_llm` -> 5-10 mutants via `--llm-report` (`ask`). Single-HTML (`index.html`): stamps `skipped`; add `os.tmpdir()` `tests/mutation-fitness.test.*`.
  5. Retro (`harness-retro`): `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh retro [--last N] [--out FILE]` prints PROPOSED changes only; NEVER auto-edit `hooks.json`/guards/rules; `AskUserQuestion` first.
  6. Post-freeze: prune resolved `docs/parking-lot.md`, write `docs/walkthroughs/YYYY-MM-DD-<topic>.md` (`>= 2` `mermaid`, `## Dosya Bazlı Değişiklik Analizi` *Ne*/*Neden* per diff file, glossary; `codeTreeSha` unchanged).
  7. `stamp-gate.sh verify-pr-stamps` (test-only drift = valid) + clean `git status` -> `gh pr create`.
- **Post-PR (`review-pr`):** `stop-gate.sh` holds exit until **single-pass** `pr-auditor` finishes (`quick_fix` Walkthrough `N/A`) & runs `stamp-gate.sh clear-pr-audit` (<= 1 fix commit + `git push`; no re-loop).

## 11. Local-Only Harness Outputs
- `docs/superpowers/{specs,plans}/`, `docs/walkthroughs/`, `docs/canon/`, `docs/parking-lot.md` and `.harness/` are never `git add`ed or committed (`pre-command-guard.sh` denies it).
