#!/usr/bin/env bash
# Alps CC Harness - Plugin Bundle, Templates, README, and End-to-End Lifecycle Tests
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"
# shellcheck source=/dev/null
source "$REPO_ROOT/scripts/hooks/common.sh"

SESSION_START="$REPO_ROOT/scripts/hooks/session-start.sh"
PRE_EDIT_GUARD="$REPO_ROOT/scripts/hooks/pre-edit-guard.sh"
PRE_COMMAND_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
PRE_SUBAGENT_GUARD="$REPO_ROOT/scripts/hooks/pre-subagent-guard.sh"
POST_COMMAND_HOOKS="$REPO_ROOT/scripts/hooks/post-command-hooks.sh"
STOP_GATE="$REPO_ROOT/scripts/hooks/stop-gate.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

EXPECTED_SKILLS=(
  "harness-orchestrator"
  "harness-ops"
  "spec-governance"
  "domain-canon"
  "pre-pr-readiness"
  "review-pr"
  "entropy-sweep"
  "mobile-diagnostics"
  "revenuecat-integration"
)
RETIRED_SKILLS=(
  "harness-doctor"
  "harness-retro"
  "architecture-tradeoffs"
  "dependency-versions"
  "playwright-e2e"
)

test_all_v2_skills_frontmatter_and_folder_match() {
  # 1. Verify each of the 9 v2 skill folders and its SKILL.md (exact set; retired v1 skills are gone)
  local actual_skills expected_sorted
  actual_skills=$(find "$REPO_ROOT/skills" -mindepth 2 -maxdepth 2 -name SKILL.md | awk -F/ '{print $(NF-1)}' | LC_ALL=C sort | tr '\n' ' ')
  expected_sorted=$(printf '%s\n' "${EXPECTED_SKILLS[@]}" | LC_ALL=C sort | tr '\n' ' ')
  assert_eq "$expected_sorted" "$actual_skills" "skills/ must contain exactly the v2 skill set"
  for skill in "${RETIRED_SKILLS[@]}"; do
    [ ! -e "$REPO_ROOT/skills/$skill" ] || { echo "Retired skill must be removed: skills/$skill" >&2; return 1; }
  done
  for skill in "${EXPECTED_SKILLS[@]}"; do
    local skill_dir="$REPO_ROOT/skills/$skill"
    local skill_file="$skill_dir/SKILL.md"

    [ -d "$skill_dir" ] || { echo "Skill directory missing: $skill_dir" >&2; return 1; }
    [ -f "$skill_file" ] || { echo "SKILL.md missing in: $skill_dir" >&2; return 1; }

    # Size check (< 24000 bytes Antigravity limit)
    local size
    size=$(wc -c < "$skill_file" | tr -d '[:space:]')
    [ "$size" -lt 24000 ] || { echo "Skill $skill_file exceeds 24000 bytes ($size bytes)" >&2; return 1; }
    [ "$size" -gt 100 ] || { echo "Skill $skill_file is suspiciously small ($size bytes)" >&2; return 1; }

    # Frontmatter check
    local first_line
    first_line=$(head -n 1 "$skill_file")
    assert_eq "---" "$first_line" "$skill_file must start with YAML frontmatter delimiter '---'"

    # Extract frontmatter name
    local name_val
    name_val=$(awk '/^name:[[:space:]]*/{sub(/^name:[[:space:]]*/, ""); print; exit}' "$skill_file")
    assert_eq "$skill" "$name_val" "$skill_file frontmatter 'name' must match folder name '$skill' verbatim"

    # Extract description
    local desc_val
    desc_val=$(awk '/^description:[[:space:]]*/{sub(/^description:[[:space:]]*/, ""); print; exit}' "$skill_file")
    [ -n "$desc_val" ] || { echo "$skill_file frontmatter 'description' must not be empty" >&2; return 1; }
    desc_val="${desc_val#\"}"; desc_val="${desc_val%\"}"
    local desc_len
    desc_len=$(printf '%s' "$desc_val" | python3 -c 'import sys; print(len(sys.stdin.read()))')
    [ "$desc_len" -le 140 ] || { echo "$skill_file description must be <= 140 chars, got $desc_len" >&2; return 1; }
  done

  # 2. K2: playwright-e2e is folded into pre-pr-readiness and the angular JIT contract
  local pre_pr_k2 plat_content
  pre_pr_k2=$(cat "$REPO_ROOT/skills/pre-pr-readiness/SKILL.md")
  plat_content=$(cat "$REPO_ROOT/skills/spec-governance/references/platform-contracts.md")
  assert_contains "$pre_pr_k2" "@playwright/mcp" "pre-pr-readiness must document the playwright MCP runtime gate"
  assert_contains "$pre_pr_k2" "page.on('pageerror')" "pre-pr-readiness must require the pageerror fixture"
  assert_contains "$pre_pr_k2" "ui --verdict PASS --p0 0 --p1 0" "pre-pr-readiness must use the single ui stamp"
  assert_contains "$plat_content" "page.on('pageerror'" "platform-contracts must keep the zero-console Playwright fixture"
  assert_contains "$plat_content" "REMEDIATION:" "platform-contracts must include English REMEDIATION: messages"
  local pid
  for pid in dotnet android angular ios; do
    assert_contains "$plat_content" "<!-- JIT_START:$pid -->" "platform-contracts must open JIT block $pid"
    assert_contains "$plat_content" "<!-- JIT_END:$pid -->" "platform-contracts must close JIT block $pid"
  done
  [ ! -e "$REPO_ROOT/rules/android-kotlin.md" ] || { echo "v1 rules/*.md platform files must be removed" >&2; return 1; }
  local rules_bytes
  rules_bytes=$(wc -c < "$REPO_ROOT/rules/AGENTS.md" | tr -d '[:space:]')
  [ "$rules_bytes" -le 3072 ] || { echo "rules/AGENTS.md must be <= 3072 bytes, got $rules_bytes" >&2; return 1; }

  # 3. Specific contract assertions on mobile-diagnostics/SKILL.md
  local mob_file="$REPO_ROOT/skills/mobile-diagnostics/SKILL.md"
  local mob_content
  mob_content=$(cat "$mob_file")
  assert_contains "$mob_content" "mobile-logs --platform" "mobile-diagnostics must document harness.py mobile-logs"
  assert_contains "$mob_content" "--screenshot .harness/logs/ios-screen.png" "mobile-diagnostics must pass explicit path to --screenshot for ios"
  assert_contains "$mob_content" "--screenshot .harness/logs/android-screen.png" "mobile-diagnostics must pass explicit path to --screenshot for android"
  if grep -Eq -- '--screenshot[[:space:]]*$' "$mob_file"; then
    echo "mobile-diagnostics/SKILL.md must not contain bare --screenshot without output file path argument!" >&2
    return 1
  fi

  # 3b. Specific contract assertions on pre-pr-readiness, harness-orchestrator, review-pr, and entropy-sweep skills
  local pre_pr_file="$REPO_ROOT/skills/pre-pr-readiness/SKILL.md"
  local orch_file="$REPO_ROOT/skills/harness-orchestrator/SKILL.md"
  local review_pr_file="$REPO_ROOT/skills/review-pr/SKILL.md"
  local entropy_file="$REPO_ROOT/skills/entropy-sweep/SKILL.md"
  local pre_pr_content orch_content review_pr_content entropy_content
  pre_pr_content=$(cat "$pre_pr_file")
  orch_content=$(cat "$orch_file")
  review_pr_content=$(cat "$review_pr_file")
  entropy_content=$(cat "$entropy_file")

  assert_contains "$pre_pr_content" "docs/parking-lot.md" "pre-pr-readiness must inspect docs/parking-lot.md before PR"
  assert_contains "$pre_pr_content" "codeTreeSha" "pre-pr-readiness must explain docs/parking-lot.md exclusion from codeTreeSha"
  assert_contains "$pre_pr_content" "çözülmüş" "pre-pr-readiness must instruct cleaning resolved parking-lot items"
  assert_contains "$pre_pr_content" "track.json" "pre-pr-readiness must document quick_fix track.json exemption"
  assert_contains "$pre_pr_content" "quick_fix" "pre-pr-readiness must document quick_fix exemption check"
  assert_contains "$pre_pr_content" "pr-review-pass.json" "pre-pr-readiness must document unified pr-review-pass.json stamp"
  assert_contains "$pre_pr_content" "review --kind pre-pr --auto-stamp" "pre-pr-readiness must document the unified review --kind pre-pr --auto-stamp step"
  assert_contains "$pre_pr_content" "pre-pr-run" "pre-pr-readiness must run the v2 pre-pr-run pipeline"
  assert_contains "$pre_pr_content" "exit 42" "pre-pr-readiness must document no-provider exit 42"
  assert_contains "$pre_pr_content" '["agy_cli", "openrouter"]' "pre-pr-readiness must lock the cross-family agy_cli -> openrouter chain"
  assert_not_contains "$pre_pr_content" "exit 44" "pre-pr-readiness must not port the AGY exit 44 workflow"
  assert_contains "$pre_pr_content" "exit 43" "pre-pr-readiness must document 2-round circuit breaker exit 43"
  assert_contains "$pre_pr_content" "verify-pr-stamps" "pre-pr-readiness must verify stamps before gh pr create"
  assert_contains "$pre_pr_content" "UI varsa \`ui\` damgasını tazeleyin" "pre-pr-readiness round-2 fix note must refresh the ui stamp"
  assert_not_contains "$pre_pr_content" "git add docs/parking-lot.md" "pre-pr-readiness must never git add docs/parking-lot.md (harness output)"
  assert_contains "$pre_pr_content" "asla \`git add\` etmeyin" "pre-pr-readiness must state harness outputs are never git added or committed"
  assert_not_contains "$pre_pr_content" "Swarm Entegrasyon Dalı Kuralı" "pre-pr-readiness must remove legacy Swarm integration branch rule"
  assert_not_contains "$pre_pr_content" "integrator" "pre-pr-readiness must remove legacy Swarm integrator references"

  # Post-freeze Walkthrough ordering: unified pre-pr review MUST appear before Walkthrough creation/commit
  local review_line wt_line
  review_line=$(grep -nE 'review --kind pre-pr --auto-stamp' "$pre_pr_file" | head -n 1 | cut -d: -f1)
  wt_line=$(grep -nE 'docs/walkthroughs/YYYY-MM-DD' "$pre_pr_file" | head -n 1 | cut -d: -f1)
  [ -n "$review_line" ] && [ -n "$wt_line" ] && [ "$review_line" -lt "$wt_line" ] || {
    echo "pre-pr-readiness must order unified pre-pr review (line ${review_line:-?}) before post-freeze Walkthrough (line ${wt_line:-?})" >&2
    return 1
  }

  assert_not_contains "$orch_content" "swarm" "harness-orchestrator must not reference swarm (removed in the Claude Code port)"
  assert_contains "$orch_content" "python3 <cli> quick-fix" "harness-orchestrator must document quick-fix track shortcut"
  assert_contains "$orch_content" "superpowers:writing-plans" "harness-orchestrator must keep the superpowers wrapping (K1)"
  assert_contains "$orch_content" "validate-plan" "harness-orchestrator must route plans through validate-plan"
  assert_contains "$orch_content" "phase-brief.md" "harness-orchestrator must honor phase capsules"
  assert_contains "$orch_content" "[TIER: " "harness-orchestrator must document the subagent tier tag"
  assert_not_contains "$orch_content" "Coordinator-Only" "harness-orchestrator must remove Swarm Coordinator-Only orchestration"
  assert_not_contains "$orch_content" "swarm-quota" "harness-orchestrator must remove swarm-quota recovery instructions"

  assert_contains "$review_pr_content" "quick_fix" "review-pr must document quick_fix Walkthrough exemption"
  assert_contains "$review_pr_content" "tek geçişli" "review-pr must document the single-pass Post-PR rule"
  assert_contains "$review_pr_content" "clear-pr-audit --dimensions" "review-pr must document dimension-tagged clear-pr-audit"
  assert_contains "$review_pr_content" "alps-cc-harness:pr-auditor" "review-pr must dispatch the plugin pr-auditor subagent"
  assert_contains "$(cat "$REPO_ROOT/agents/pr-auditor.md")" "N/A (quick_fix exempt)" "pr-auditor must document N/A (quick_fix exempt) walkthrough rule"

  assert_contains "$entropy_content" "docs/parking-lot.md" "entropy-sweep must inspect docs/parking-lot.md"
  assert_contains "$entropy_content" "jev_ask" "entropy-sweep must score surviving entries with one batched jev_ask"
  assert_contains "$entropy_content" "mikro-PR" "entropy-sweep must remove stale entries without opening mikro-PR"
  assert_contains "$entropy_content" "pre-pr-readiness" "entropy-sweep must reference pre-pr-readiness post-freeze ordering"
  assert_contains "$entropy_content" "pre-pr-run" "entropy-sweep must run the pre-pr-run pipeline"
  assert_contains "$entropy_content" "verify-pr-stamps" "entropy-sweep must verify stamps via verify-pr-stamps"
  assert_not_contains "$entropy_content" '`canon` ve `security` damgaları' "entropy-sweep must remove retired canon and security stamp requirement"
  assert_not_contains "$entropy_content" "canon ve security damgaları" "entropy-sweep must remove retired canon and security stamp requirement"

  # 4. Verify total tracked/staged/working plugin bundle file count (excluding project lifecycle docs)
  local bundle_count
  bundle_count=$(git -C "$REPO_ROOT" ls-files -c -o --exclude-standard | grep -Ev "^docs/(superpowers|walkthroughs|canon)/|^docs/parking-lot\.md$" | grep -Ev "^(PLAN|SPEC)\.md$|^scripts/harness\.py$|^scripts/harness_lib/|^scripts/run-jev-mcp\.py$|^tests/test_[a-z_]+\.py$" | wc -l | tr -d '[:space:]')
  assert_eq "124" "$bundle_count" "Plugin bundle must have exactly 124 core files (v2 engine paths PLAN/SPEC.md, scripts/harness.py, scripts/harness_lib/, scripts/run-jev-mcp.py, tests/test_*.py are counted by the v2 suite; also excluding docs/superpowers/, docs/walkthroughs/, docs/canon/, docs/parking-lot.md)"
}

test_templates_and_readme_glossary_and_mermaid_contracts() {
  local wt_tpl="$REPO_ROOT/skills/pre-pr-readiness/templates/walkthrough-template.md"
  local canon_tpl="$REPO_ROOT/skills/domain-canon/templates/canon-templates.md"
  local readme="$REPO_ROOT/README.md"

  # 1. Existence checks (the three v1 canon templates are consolidated into canon-templates.md)
  [ -f "$wt_tpl" ] || { echo "Walkthrough template missing: $wt_tpl" >&2; return 1; }
  [ -f "$canon_tpl" ] || { echo "Canon templates missing: $canon_tpl" >&2; return 1; }
  [ -f "$readme" ] || { echo "README.md missing: $readme" >&2; return 1; }
  local old_tpl
  for old_tpl in glossary flows lessons; do
    [ ! -e "$REPO_ROOT/skills/domain-canon/templates/$old_tpl-template.md" ] || { echo "Retired canon template must be removed: $old_tpl-template.md" >&2; return 1; }
  done

  # 2. Glossary section contract: harness_has_glossary_section must return 0
  local doc
  for doc in "$readme" "$wt_tpl"; do
    if ! harness_has_glossary_section "$(cat "$doc")"; then
      echo "Document missing valid ending ## Teknik Terimler Sözlüğü section: $doc" >&2
      return 1
    fi
  done

  # 3. Canon templates: glossary table columns, Executable Lesson Guard, vendor-neutral lessons section
  local canon_content lessons_section domain_canon_skill_content
  canon_content=$(cat "$canon_tpl")
  lessons_section=$(awk '/^## Şablon 3/{f=1} f{print}' "$canon_tpl")
  domain_canon_skill_content=$(cat "$REPO_ROOT/skills/domain-canon/SKILL.md")
  assert_contains "$canon_content" "İngilizce Kod Terimi" "Glossary template must have canonical identifier column"
  assert_contains "$canon_content" "Türkçe Karşılığı" "Glossary template must have Turkish column"
  assert_contains "$canon_content" "Bounded Context" "Glossary template must have Bounded Context column"
  assert_contains "$canon_content" "Invariants" "Glossary template must have Invariants column"
  assert_contains "$canon_content" "Forbidden Aliases" "Glossary template must have Forbidden Aliases column"
  assert_contains "$canon_content" "docs/canon/flows.md" "Canon templates must include the flows template"
  assert_contains "$lessons_section" "## Teknik Terimler Sözlüğü" "lessons template (fenced) must end with the Turkish glossary section"
  assert_contains "$(awk '/^## Şablon 2/{f=1} /^## Şablon 3/{f=0} f{print}' "$canon_tpl")" "## Teknik Terimler Sözlüğü" "flows template (fenced) must end with the Turkish glossary section"
  assert_contains "$lessons_section" "Executable Lesson Guard" "lessons template must enforce Executable Lesson Guard"
  assert_contains "$lessons_section" "[Runtime-Only]" "lessons template must document [Runtime-Only] exemption"
  assert_not_contains "$lessons_section" "RevenueCat" "lessons template must remain vendor-neutral without RevenueCat references"
  assert_contains "$domain_canon_skill_content" "Executable Lesson Guard" "domain-canon/SKILL.md must enforce Executable Lesson Guard"
  assert_contains "$domain_canon_skill_content" "[Runtime-Only]" "domain-canon/SKILL.md must document [Runtime-Only] exemption"
  assert_contains "$domain_canon_skill_content" "templates/canon-templates.md" "domain-canon/SKILL.md must link the consolidated canon templates"
  assert_contains "$domain_canon_skill_content" "alps-cc-harness:canon-auditor" "domain-canon/SKILL.md must dispatch canon-auditor on demand"

  # 4. Walkthrough template checks: >= 2 mermaid diagrams and all 5 mandatory deep engineering sections
  local wt_content mermaid_count
  wt_content=$(cat "$wt_tpl")
  mermaid_count=$(grep -c '```mermaid' "$wt_tpl" || true)
  [ "$mermaid_count" -ge 2 ] || { echo "Walkthrough template must contain >= 2 mermaid blocks, found $mermaid_count" >&2; return 1; }
  assert_contains "$wt_content" "Problem Bağlamı ve Mimari Kararlar" "Walkthrough template Section 1 required"
  assert_contains "$wt_content" "Mimari ve Veri Akışı Diyagramları" "Walkthrough template Section 2 required"
  assert_contains "$wt_content" "Dosya Bazlı Değişiklik Analizi" "Walkthrough template Section 3 (per-file analysis) required"
  assert_contains "$wt_content" "Ne Değişti / Ne Üretildi" "Walkthrough template per-file 'What' prompt required"
  assert_contains "$wt_content" "Neden Değişti / Neden Üretildi" "Walkthrough template per-file 'Why' prompt required"
  assert_contains "$wt_content" "Kenar Durumlar, Hata Zarfı ve Kaynak Yönetimi" "Walkthrough template Section 4 required"
  assert_contains "$wt_content" "Somut Doğrulama Kanıtları" "Walkthrough template Section 5 required"
  assert_contains "$wt_content" "Kapsam Dışı" "Walkthrough template Section 6 required"
  assert_contains "$wt_content" "pr-review-pass.json" "Walkthrough template verification checklist must reference pr-review-pass.json"
  assert_contains "$wt_content" "pre-pr-run" "Walkthrough template must reference the pre-pr-run pipeline"
  assert_not_contains "$wt_content" "stamp-gate.sh" "Walkthrough template must not reference the retired stamp-gate.sh"
  assert_not_contains "$wt_content" "canon-pass.json" "Walkthrough template must not require legacy canon-pass.json"

  # 5. README.md v2 contract: three sections, project-only install, cross-family review, zero secrets
  local readme_content
  readme_content=$(cat "$readme")
  local section
  for section in "## Ne İşe Yarar?" "## Çalışma Akışı" "## Kurulum"; do
    assert_contains "$readme_content" "$section" "README.md must contain section '$section'"
  done
  local token
  for token in "jev" "context7" "playwright" "superpowers" "--scope project" "enabledPlugins" ".harness/secrets.env" \
    "TYPESAFE_API_KEY" "OPENROUTER_API_KEY" "agy -p" "exit 42" "exit 43" "pr-review-pass.json" "track.json" "quick_fix" \
    "harness.py\" doctor" "validate-plan" "init-worktrees" "| **Workflow" "| **OpenRouter"; do
    assert_contains "$readme_content" "$token" "README.md must document '$token'"
  done
  for token in "stamp-gate.sh" "run-quiet.sh" "harness-doctor.sh" "impeccable" "filesystem" "harness-ignore"; do
    assert_not_contains "$readme_content" "$token" "README.md must not document retired '$token'"
  done
  assert_not_contains "$(printf '%s' "$readme_content" | tr '[:upper:]' '[:lower:]')" "swarm" "README.md must not reference swarm"

  # Zero real secret patterns in README.md
  if grep -Eq 'ts_live_[a-zA-Z0-9]{16,}|sk-[a-zA-Z0-9]{16,}|ghp_[a-zA-Z0-9]{20,}|AIza[0-9A-Za-z-_]{35}' "$readme"; then
    echo "README.md contains real-looking secret token pattern! Must use <YOUR_TYPESAFE_API_KEY> placeholders." >&2
    return 1
  fi
}

test_end_to_end_simulated_feature_lifecycle() {
  export HARNESS_WALKTHROUGH=on # walkthrough is opt-in (default OFF)
  local repo
  repo=$(make_temp_repo)

  # Initial commit on main
  echo "# Test Project" > "$repo/README.md"
  cat << 'EOF' >> "$repo/README.md"

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| CI | Continuous Integration |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: initial commit" --quiet

  # ---------------------------------------------------------------------------
  # Step 1: SessionStart Hook
  # ---------------------------------------------------------------------------
  local p_start
  p_start=$(jq -nc --arg ws "$repo" '{session_id: "e2e-session", cwd: $ws, hook_event_name: "SessionStart", source: "startup"}')
  local out_start
  out_start=$(printf '%s' "$p_start" | "$SESSION_START")

  local msg_start
  msg_start=$(printf '%s' "$out_start" | jq -r '.hookSpecificOutput.additionalContext // empty')
  [ -n "$msg_start" ] || { echo "SessionStart failed to output additionalContext: $out_start" >&2; return 1; }
  assert_contains "$msg_start" "jev_classify" "SessionStart must inject jev_classify protocol"
  assert_contains "$msg_start" "run-quiet.sh" "SessionStart must inject run-quiet.sh protocol"

  # ---------------------------------------------------------------------------
  # Step 2: PreToolUse (pre-edit-guard) blocks source write on main
  # ---------------------------------------------------------------------------
  local p_edit_main
  p_edit_main=$(jq -nc --arg ws "$repo" --arg path "$repo/src/Billing.ts" \
    '{session_id: "e2e-session", cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Write", tool_input: {file_path: $path, content: "export class Billing {}"}}')
  local out_edit_main
  out_edit_main=$(printf '%s' "$p_edit_main" | "$PRE_EDIT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_edit_main")" "Direct src write on main must be denied"

  # ---------------------------------------------------------------------------
  # Step 3: Switch to feat/billing -> allow src write, enforce doc glossary gate
  # ---------------------------------------------------------------------------
  git -C "$repo" checkout -b "feat/billing" --quiet

  local out_edit_feat
  out_edit_feat=$(printf '%s' "$p_edit_main" | "$PRE_EDIT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_edit_feat")" "Src write on feature branch must be allowed"

  # Write spec doc without glossary -> denied
  local p_spec_bad
  p_spec_bad=$(jq -nc --arg ws "$repo" --arg path "$repo/docs/superpowers/specs/billing-spec.md" \
    '{session_id: "e2e-session", cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Write", tool_input: {file_path: $path, content: "# Billing Spec\n\nNo glossary here."}}')
  local out_spec_bad
  out_spec_bad=$(printf '%s' "$p_spec_bad" | "$PRE_EDIT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_spec_bad")" "Spec doc without glossary must be denied"

  # Write spec doc with valid glossary -> allowed
  local spec_good_content
  spec_good_content=$(cat << 'EOF'
# Billing Spec

Intent: Handle subscription billing.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Billing | Faturalandırma ve abonelik yönetimi |
EOF
)
  local p_spec_good
  p_spec_good=$(jq -nc --arg ws "$repo" --arg path "$repo/docs/superpowers/specs/billing-spec.md" --arg content "$spec_good_content" \
    '{session_id: "e2e-session", cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Write", tool_input: {file_path: $path, content: $content}}')
  local out_spec_good
  out_spec_good=$(printf '%s' "$p_spec_good" | "$PRE_EDIT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_spec_good")" "Spec doc with glossary must be allowed"

  # Actually write the files into the workspace
  mkdir -p "$repo/src" "$repo/docs/superpowers/specs"
  printf '%s\n' "export class Billing { public amount = 100; }" > "$repo/src/Billing.ts"
  printf '%s\n' "$spec_good_content" > "$repo/docs/superpowers/specs/billing-spec.md"
  git -C "$repo" add src/Billing.ts docs/superpowers/specs/billing-spec.md
  git -C "$repo" commit -m "feat(billing): initial billing module and spec" --quiet

  # ---------------------------------------------------------------------------
  # Step 4: Package Installation Gate (pre-command-guard + stamp-gate context7)
  # ---------------------------------------------------------------------------
  local p_pkg_cmd
  p_pkg_cmd=$(jq -nc --arg ws "$repo" --arg cmd "npm install zod@^3.23.0" \
    '{session_id: "e2e-session", cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: {command: $cmd}}')
  local out_pkg_cmd
  out_pkg_cmd=$(printf '%s' "$p_pkg_cmd" | "$PRE_COMMAND_GUARD")
  assert_eq "deny" "$(hook_decision "$out_pkg_cmd")" "Package install without context7 stamp must be denied"

  # Stamp context7 verification
  "$STAMP_GATE" context7 --workspace "$repo" --package "zod" --version "3.23.0" --source "greenfield-latest"

  # Now package install is allowed
  local out_pkg_cmd2
  out_pkg_cmd2=$(printf '%s' "$p_pkg_cmd" | "$PRE_COMMAND_GUARD")
  assert_eq "allow" "$(hook_decision "$out_pkg_cmd2")" "Package install with context7 stamp must be allowed"

  # Verify .git/info/exclude has .harness/
  local exclude_content
  exclude_content=$(cat "$repo/.git/info/exclude" 2>/dev/null || true)
  assert_contains "$exclude_content" ".harness/" ".git/info/exclude must exclude .harness/"

  # ---------------------------------------------------------------------------
  # Step 5: Subagent Dispatch & Overwrite (pre-subagent-guard)
  # ---------------------------------------------------------------------------
  "$STAMP_GATE" dispatch --workspace "$repo" --role "Billing Subagent" --type "general-purpose" --tier "bounded_execution"

  local p_subagent
  p_subagent=$(jq -nc --arg ws "$repo" '{
    session_id: "e2e-session",
    cwd: $ws,
    hook_event_name: "PreToolUse",
    tool_name: "Agent",
    tool_input: {
      description: "Billing Subagent",
      subagent_type: "general-purpose",
      model: "inherit",
      prompt: "Implement billing unit tests."
    }
  }')
  local out_subagent
  out_subagent=$(printf '%s' "$p_subagent" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_subagent")" "Dispatched subagent must be allowed"
  assert_json_field "$out_subagent" ".hookSpecificOutput.updatedInput.model" "sonnet" "bounded_execution must set updatedInput model to sonnet"
  assert_contains "$(printf '%s' "$out_subagent" | jq -r '.hookSpecificOutput.updatedInput.prompt')" "[EFFORT_PROFILE: MEDIUM" "Must inject MEDIUM effort header"

  # Verify dispatch entry marked consumed
  assert_json_field "$repo/.harness/state/feat-billing/subagent-dispatch.json" '.entries["Billing Subagent"].consumed' "true" "Dispatch entry must be marked consumed"

  # ---------------------------------------------------------------------------
  # Step 6: Unified Pre-PR Review -> Post-Freeze Walkthrough -> 5-Point Hard PR Gate
  # ---------------------------------------------------------------------------
  local p_pr_create
  p_pr_create=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{session_id: "e2e-session", cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: {command: $cmd}}')

  # PR create before stamps -> blocked
  local out_pr_blocked
  out_pr_blocked=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_eq "deny" "$(hook_decision "$out_pr_blocked")" "gh pr create before stamps must be denied"

  # Unified Pre-PR external review with --auto-stamp -> writes pr-review-pass.json BEFORE Walkthrough
  local mock_agy_dir mock_agy
  mock_agy_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-e2e-agy.XXXXXX")
  echo "$mock_agy_dir" >> "$_HARNESS_TEMP_TRACKER"
  mock_agy="$mock_agy_dir/agy"
  cat << 'EOF' > "$mock_agy"
#!/usr/bin/env bash
printf '%s\n' 'VERDICT_JSON: {"verdict":"PASS","criticalCount":0,"importantCount":0,"summary":"Unified pre-pr review passed"}'
EOF
  chmod +x "$mock_agy"
  HARNESS_AGY_BIN="$mock_agy" "$STAMP_GATE" review --workspace "$repo" --kind pre-pr --allow-file "src/Billing.ts" --allow-file "docs/superpowers/specs/billing-spec.md" --auto-stamp >/dev/null
  [ -f "$repo/.harness/state/feat-billing/pr-review-pass.json" ] || { echo "pr-review-pass.json was not written by --auto-stamp" >&2; return 1; }
  assert_json_field "$repo/.harness/state/feat-billing/pr-review-pass.json" ".verdict" "PASS" "pr-review-pass.json must record PASS"
  stamp_mutation_pass "$repo"

  local sha_before_wt
  sha_before_wt=$("$STAMP_GATE" tree-sha --workspace "$repo")

  # PR create before Walkthrough -> still blocked (missing walkthrough)
  local out_pr_no_wt
  out_pr_no_wt=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_eq "deny" "$(hook_decision "$out_pr_no_wt")" "gh pr create before Walkthrough must still be denied"

  # Post-freeze Walkthrough created & committed AFTER code freeze
  mkdir -p "$repo/docs/walkthroughs"
  local wt_doc_content
  wt_doc_content=$(cat << 'EOF'
# Pull Request Mühendislik Rehberi: Faturalandırma Modülü

## 1. Problem Bağlamı ve Mimari Kararlar
Abonelik ödemelerinde tutar hesaplamasını sunum katmanından ayırmak için saf `Billing` domain sınıfı ve ilgili abonelik tasarım spesifikasyonu oluşturuldu.

## 2. Mimari ve Veri Akışı Diyagramları
```mermaid
flowchart LR
    Spec["docs/superpowers/specs/billing-spec.md"] --> Billing["Domain: Billing (src/Billing.ts)"]
```

```mermaid
sequenceDiagram
    Client->>Billing: new Billing()
    Billing-->>Client: amount = 100
```

## 3. Dosya Bazlı Değişiklik Analizi

### `src/Billing.ts` — [ÜRETİLDİ] (`Domain`)
- **Ne Değişti / Ne Üretildi?:** Varsayılan faturalandırma tutarını (`amount = 100`) barındıran `Billing` domain sınıfı dışa aktarıldı.
- **Neden Değişti / Neden Üretildi?:** Abonelik ücretlendirme kurallarını altyapı ve arayüz bağımlılıklarından arındırılmış çekirdek modülde temsil etmek için üretildi.

### `docs/superpowers/specs/billing-spec.md` — [ÜRETİLDİ] (`Architecture Spec`)
- **Ne Değişti / Ne Üretildi?:** Faturalandırma modülünün iş amacını (`Intent`) ve temel terim sözlüğünü tanımlayan spesifikasyon dokümanı eklendi.
- **Neden Değişti / Neden Üretildi?:** Kodlama öncesinde abonelik faturalandırma kapsamını ve kanonik terimleri kayıt altına almak için üretildi.

## 4. Kritik İş Mantığı, Kenar Durumlar (Edge Cases) ve Hata Yönetimi
Varsayılan tutar sabit olarak başlatılır; negatif tutar girişleri sonraki iterasyonda Value Object doğrulaması ile engellenecektir.

## 5. Somut Doğrulama Kanıtları
`stamp-gate.sh review --kind pre-pr --auto-stamp` ile `pr-review-pass.json` (`PASS`) damgası alındı; `pre-edit-guard.sh` ve `pre-command-guard.sh` uçtan uca doğrulandı.

## 6. Kapsam Dışı (`docs/parking-lot.md`) ve Operasyonel Notlar
Taksitli ödemeler V2 otoparkına bırakıldı.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Checkout | Satın alma ve ödeme adımı |
| PaymentGateway | Ödeme sağlayıcı adaptörü |
EOF
)
  printf '%s\n' "$wt_doc_content" > "$repo/docs/walkthroughs/2026-11-12-billing.md"
  git -C "$repo" add docs/walkthroughs/2026-11-12-billing.md
  git -C "$repo" commit -m "docs: add post-freeze billing walkthrough" --quiet

  # Verify post-freeze Walkthrough commit did NOT mutate codeTreeSha
  local sha_after_wt
  sha_after_wt=$("$STAMP_GATE" tree-sha --workspace "$repo")
  assert_eq "$sha_before_wt" "$sha_after_wt" "Post-freeze Walkthrough commit must leave codeTreeSha unchanged"

  # verify-pr-stamps passes and gh pr create is allowed
  "$STAMP_GATE" verify-pr-stamps --workspace "$repo"
  local out_pr_allowed
  out_pr_allowed=$(printf '%s' "$p_pr_create" | "$PRE_COMMAND_GUARD")
  assert_eq "allow" "$(hook_decision "$out_pr_allowed")" "gh pr create with valid stamps and post-freeze Walkthrough must be allowed"

  # ---------------------------------------------------------------------------
  # Step 7: PostToolUse Hook sets pr-audit-pending.json
  # ---------------------------------------------------------------------------
  local p_post_pr
  p_post_pr=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" --arg url "https://github.com/example/repo/pull/42" \
    '{session_id: "e2e-session", cwd: $ws, hook_event_name: "PostToolUse", tool_name: "Bash", tool_input: {command: $cmd}, tool_response: {stdout: $url}}')
  local out_post_pr
  out_post_pr=$(printf '%s' "$p_post_pr" | "$POST_COMMAND_HOOKS")
  assert_eq "{}" "$out_post_pr" "PostToolUse must output {}"

  local pending_file="$repo/.harness/state/feat-billing/pr-audit-pending.json"
  [ -f "$pending_file" ] || { echo "pr-audit-pending.json was not created by PostToolUse" >&2; return 1; }
  assert_json_field "$pending_file" ".stopRetries" "0" "Initial stopRetries must be 0"

  # ---------------------------------------------------------------------------
  # Step 8: Stop Gate blocks premature stop requesting pr-auditor, then pr-auditor dispatch runs
  # ---------------------------------------------------------------------------
  local p_stop
  p_stop=$(jq -nc --arg ws "$repo" '{session_id: "e2e-session", cwd: $ws, hook_event_name: "Stop", stop_hook_active: false}')
  local out_stop
  out_stop=$(printf '%s' "$p_stop" | "$STOP_GATE")
  assert_json_field "$out_stop" ".decision" "block" "Stop gate must block premature exit"
  assert_contains "$(printf '%s' "$out_stop" | jq -r '.reason')" "pr-auditor" "Stop gate reason must request pr-auditor"
  assert_json_field "$pending_file" ".stopRetries" "1" "stopRetries must be incremented to 1"

  # Dispatch pr-auditor subagent
  "$STAMP_GATE" dispatch --workspace "$repo" --role "PR Auditor" --type "pr-auditor" --tier "critical_architecture_or_audit"
  local p_pr_auditor out_pr_auditor
  p_pr_auditor=$(jq -nc --arg ws "$repo" '{
    session_id: "e2e-session",
    cwd: $ws,
    hook_event_name: "PreToolUse",
    tool_name: "Agent",
    tool_input: {
      description: "PR Auditor",
      subagent_type: "pr-auditor",
      model: "inherit",
      prompt: "Audit PR #42 across 7 dimensions."
    }
  }')
  out_pr_auditor=$(printf '%s' "$p_pr_auditor" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_pr_auditor")" "Dispatched pr-auditor subagent must be allowed"
  assert_contains "$(printf '%s' "$out_pr_auditor" | jq -r '.hookSpecificOutput.updatedInput.prompt')" "[EFFORT_PROFILE: MAX" "pr-auditor dispatch must inject MAX effort header"
  assert_json_field "$pending_file" ".auditDispatched" "true" "pr-auditor dispatch must mark auditDispatched true"

  # ---------------------------------------------------------------------------
  # Step 9: Clear PR audit stamp -> Stop Gate allows clean termination
  # ---------------------------------------------------------------------------
  "$STAMP_GATE" clear-pr-audit --workspace "$repo"
  [ ! -f "$pending_file" ] || { echo "clear-pr-audit failed to remove pr-audit-pending.json" >&2; return 1; }

  local out_stop_clean
  out_stop_clean=$(printf '%s' "$p_stop" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_stop_clean" "Stop gate after clearing pr-audit must output {} allowing clean exit"
}

run_tests
