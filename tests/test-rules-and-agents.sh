#!/usr/bin/env bash
# Alps CC Harness - Rules & Agents Contract Tests (test-rules-and-agents.sh)
# v2 asset contracts: slim rules/AGENTS.md constitution, JIT platform contracts and read-only auditor subagents.
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

RULES_DIR="$REPO_ROOT/rules"
AGENTS_DIR="$REPO_ROOT/agents"
PLATFORM_CONTRACTS="$REPO_ROOT/skills/spec-governance/references/platform-contracts.md"

# Helper: extract YAML frontmatter block (lines between first --- and second ---)
extract_frontmatter() {
  local file="$1"
  awk '
    NR == 1 {
      if ($0 != "---") exit 1
      in_fm = 1
      next
    }
    in_fm && $0 == "---" {
      found_end = 1
      exit 0
    }
    in_fm { print }
    END {
      if (!in_fm || !found_end) exit 1
    }
  ' "$file"
}

test_agents_md_no_frontmatter_and_under_3kb() {
  local agents_md="$RULES_DIR/AGENTS.md"
  [ -f "$agents_md" ] || { echo "Missing rules/AGENTS.md: $agents_md" >&2; return 1; }

  local first_line
  first_line="$(head -n 1 "$agents_md")"
  if [ "$first_line" = "---" ]; then
    echo "rules/AGENTS.md must NOT start with YAML frontmatter '---'" >&2
    return 1
  fi

  local byte_size
  byte_size="$(wc -c < "$agents_md" | tr -d ' ')"
  if [ "$byte_size" -le 0 ] || [ "$byte_size" -gt 3072 ]; then
    echo "rules/AGENTS.md byte size must be > 0 and <= 3072, got: $byte_size" >&2
    return 1
  fi

  local content
  content="$(cat "$agents_md")"
  local token
  for token in \
    'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"' \
    "phase-brief.md" "modifyFiles" "createFiles" \
    "harness-orchestrator" "jev_classify" "act_above: 0.80" "full_project" "doctor" "quick-fix" \
    "spec-governance" "superpowers:writing-plans" "validate-plan" "init-worktrees" "Görev" "Faz" \
    "main|master|trunk" "reference-transaction" "--ff-only" \
    ".harness/secrets.env" "\`Read\`/\`Write\`/\`Edit\`/\`Bash\`" \
    "docs/{canon,superpowers,walkthroughs,parking-lot.md}" "HARNESS_EVOLVED_START" "AGR-<NNN>" "evolve" \
    "*Helper" "Rule of Three" "docs/parking-lot.md" "context7 --package" \
    "dotnet|android|angular|ios" "quiet" "mobile-logs" \
    "Agent" "Workflow" "[TIER: " "trivial_lookup" "bounded_execution" "multi_module_integration" "critical_architecture_or_audit" \
    "jev_ask" "jev_triage" "docs/canon/glossary.md" "REMEDIATION:" \
    "pre-pr-readiness" "review-pr" "quick_fix" "pre-pr-run" "agy_cli" "openrouter" "exit 42" "exit 43" \
    "ui" "verify-pr-stamps" "pr-auditor" "clear-pr-audit" "--dimensions" "single-pass"; do
    assert_contains "$content" "$token" "AGENTS.md must reference '$token'"
  done

  # Retired v1 surfaces must not leak back into the v2 constitution
  for token in "stamp-gate.sh" "run-quiet.sh" "mobile-logs.sh" "harness-doctor.sh" "dependency-versions" \
    "architecture-tradeoffs" "harness-retro" "playwright-e2e" "impeccable" "graphify" "exit 44" "run_workflow" \
    "agy_opus" "claude_cli" "read_file" "run_command" "invoke_subagent" "swarm" "harness-ignore"; do
    assert_not_contains "$content" "$token" "AGENTS.md must not reference retired '$token'"
  done
}

test_platform_contracts_jit_blocks_replace_v1_rule_files() {
  local legacy
  for legacy in android-kotlin.md angular-typescript.md dotnet-clean-arch.md ios-swift.md; do
    [ ! -e "$RULES_DIR/$legacy" ] || { echo "v1 platform rule must be removed (now a JIT block): rules/$legacy" >&2; return 1; }
  done
  [ -f "$PLATFORM_CONTRACTS" ] || { echo "Missing $PLATFORM_CONTRACTS" >&2; return 1; }

  local content
  content="$(cat "$PLATFORM_CONTRACTS")"
  local pid block
  for pid in dotnet android angular ios; do
    block="$(awk -v s="<!-- JIT_START:$pid -->" -v e="<!-- JIT_END:$pid -->" '$0==s{f=1;next} $0==e{f=0} f{print}' "$PLATFORM_CONTRACTS")"
    [ -n "$block" ] || { echo "platform-contracts.md missing JIT block for $pid" >&2; return 1; }
    assert_contains "$block" "harness.py quiet" "JIT block $pid must wrap verification in harness.py quiet"
    assert_contains "$block" "harness.py ui --verdict PASS --p0 0 --p1 0" "JIT block $pid must document the single ui stamp"
    assert_contains "$block" "REMEDIATION:" "JIT block $pid must require REMEDIATION: fitness checks"
  done

  local dotnet_block android_block angular_block ios_block
  dotnet_block="$(awk '/<!-- JIT_START:dotnet -->/{f=1} /<!-- JIT_END:dotnet -->/{f=0} f' "$PLATFORM_CONTRACTS")"
  android_block="$(awk '/<!-- JIT_START:android -->/{f=1} /<!-- JIT_END:android -->/{f=0} f' "$PLATFORM_CONTRACTS")"
  angular_block="$(awk '/<!-- JIT_START:angular -->/{f=1} /<!-- JIT_END:angular -->/{f=0} f' "$PLATFORM_CONTRACTS")"
  ios_block="$(awk '/<!-- JIT_START:ios -->/{f=1} /<!-- JIT_END:ios -->/{f=0} f' "$PLATFORM_CONTRACTS")"
  for token in "XMLDoc" "RFC 7807" "IAsyncDisposable" "Directory.Packages.props" "NetArchTest"; do
    assert_contains "$dotnet_block" "$token" "dotnet JIT block missing '$token'"
  done
  for token in "KDoc" "kotlin(\"jvm\")" "EncryptedSharedPreferences" "collectAsStateWithLifecycle()" "mobile-logs --platform android" "Konsist"; do
    assert_contains "$android_block" "$token" "android JIT block missing '$token'"
  done
  for token in "TSDoc" "OnPush" "@playwright/mcp" "pageerror" "typescript-lsp" "@softarc/sheriff"; do
    assert_contains "$angular_block" "$token" "angular JIT block missing '$token'"
  done
  for token in "Swift DocC" "Keychain" "@Observable" "mobile-logs --platform ios" "XcodeBuildMCP"; do
    assert_contains "$ios_block" "$token" "ios JIT block missing '$token'"
  done

  # Task-1 fitness templates live outside the JIT tags (consulted on demand)
  assert_contains "$content" "ArchitectureFitnessTests" "platform-contracts must keep Task-1 fitness templates"
  assert_contains "$content" "docs/canon/glossary.md" "platform-contracts must align docstrings with docs/canon/glossary.md"
  assert_contains "$content" "PreToolUse" "platform-contracts must document PreToolUse JIT injection"
  assert_not_contains "$content" "PreInvocation" "platform-contracts must not reference the Antigravity PreInvocation event"
  assert_not_contains "$content" "run-quiet.sh" "platform-contracts must not reference retired run-quiet.sh"
}

assert_subagent_frontmatter() {
  local filename="$1"
  local expected_name="$2"
  local filepath="$AGENTS_DIR/$filename"

  [ -f "$filepath" ] || { echo "Missing subagent file: $filepath" >&2; return 1; }

  local byte_size
  byte_size="$(wc -c < "$filepath" | tr -d ' ')"
  if [ "$byte_size" -le 500 ] || [ "$byte_size" -ge 24000 ]; then
    echo "$filename byte size must be > 500 and < 24000 (24 KB limit), got: $byte_size" >&2
    return 1
  fi

  local fm
  if ! fm="$(extract_frontmatter "$filepath")"; then
    echo "$filename does not have valid opening/closing '---' YAML frontmatter" >&2
    return 1
  fi

  local unexpected_lines
  unexpected_lines="$(printf '%s\n' "$fm" | grep -Ev '^(name|description|tools|model):' || true)"
  if [ -n "$unexpected_lines" ]; then
    echo "$filename frontmatter contains unexpected lines/fields: $unexpected_lines" >&2
    return 1
  fi

  local line_count
  line_count="$(printf '%s\n' "$fm" | wc -l | tr -d ' ')"
  assert_eq "4" "$line_count" "$filename frontmatter must have exactly 4 single-line YAML fields"

  assert_eq "name: $expected_name" "$(printf '%s\n' "$fm" | grep -E '^name:' || true)" "$filename frontmatter name must equal $expected_name"
  assert_eq "model: inherit" "$(printf '%s\n' "$fm" | grep -E '^model:' || true)" "$filename frontmatter model must stay inherit"
  assert_eq "tools: Read, Grep, Glob, Bash" "$(printf '%s\n' "$fm" | grep -E '^tools:' || true)" "$filename must be a read-only auditor"
  local desc_line
  desc_line="$(printf '%s\n' "$fm" | grep -E '^description:' || true)"
  [ -n "$desc_line" ] || { echo "$filename frontmatter missing description:" >&2; return 1; }

  local content
  content="$(cat "$filepath")"
  assert_contains "$content" "[EFFORT_PROFILE:" "$filename must honor injected [EFFORT_PROFILE: ...] directives"
  assert_contains "$content" "TYPESAFE_API_KEY" "$filename must enforce zero-fallback jev / TYPESAFE_API_KEY policy"
  assert_contains "$content" "BLOCKED" "$filename must stop with BLOCKED when jev fails"
  assert_contains "$content" "doctor" "$filename must instruct running harness.py doctor on jev failure"
  assert_contains "$content" "mcp__plugin_alps-cc-harness_jev__jev_" "$filename must call jev through the plugin MCP server"
  assert_contains "$content" "jev_ask" "$filename must batch findings in a single jev_ask"
  assert_contains "$content" "jev_triage" "$filename must gate jev_triage by file count"
  assert_contains "$content" "Read-Only" "$filename must declare a strict read-only posture"
  local token
  for token in "stamp-gate.sh" "harness-doctor.sh" "read_file" "run_command" "call_mcp_tool" "alps-jev" "alps-agy-harness" ".agents/plugins"; do
    assert_not_contains "$content" "$token" "$filename must not reference '$token'"
  done
}

test_subagents_frontmatter_and_audit_contracts() {
  assert_subagent_frontmatter "canon-auditor.md" "canon-auditor"
  assert_subagent_frontmatter "security-reviewer.md" "security-reviewer"
  assert_subagent_frontmatter "pr-auditor.md" "pr-auditor"

  local canon_content sec_content pr_content
  canon_content="$(cat "$AGENTS_DIR/canon-auditor.md")"
  sec_content="$(cat "$AGENTS_DIR/security-reviewer.md")"
  pr_content="$(cat "$AGENTS_DIR/pr-auditor.md")"

  # 1. canon-auditor contracts
  local token
  for token in "Intent Backtranslation" "docs/canon/glossary.md" "Rule of Three" "docs/parking-lot.md" "REMEDIATION:" \
    "Teknik Terimler Sözlüğü" "Dosya Bazlı Değişiklik Analizi" "<= 8" "entropy-sweep"; do
    assert_contains "$canon_content" "$token" "canon-auditor missing '$token'"
  done

  # 2. security-reviewer 7-surface contracts and incremental security-scope stamping
  for token in "IDOR" "FixedTimeEquals" "timingSafeEqual" "hmac.compare_digest" "SHA-256" "allowlist" "RequestUri" \
    "?api_key=" "firestore.rules" "storage.rules" "Keychain" "EncryptedSharedPreferences" "Keystore" "UserDefaults" \
    "7. **CI/CD Workflow, Runner Isolation & Transport Hardening:**" "pull_request_target" "self-hosted" "40-character" \
    '${{' "always()" "rejectUnauthorized: false" "InsecureSkipVerify" "docker-compose" "127.0.0.1:" \
    "security-scope" "securityTreeSha" "auditedHeadOid" "mergeBaseOid" "incremental" "<auditedHeadOid>..HEAD" "<base>..HEAD" \
    "harness.py security" "--verdict PASS --critical 0 --important 0" "--verdict FAIL"; do
    assert_contains "$sec_content" "$token" "security-reviewer missing '$token'"
  done

  # 3. pr-auditor: hybrid / full / lite profiles, 7 dimensions, dimension-tagged clearance
  for token in "Intent Backtranslation" "pr-auditor-lite" "<= 6" "Hybrid Complementary" "Full 7-Dimensional" \
    "clear-pr-audit" "--dimensions" "CHANGES_REQUESTED" "pr-audit-pending.json" \
    "\`d1\` — Code Documentation Quality" "XMLDoc" "TSDoc" "DocC" "KDoc" "parrot" \
    "\`d2\` — Test Coverage & Behavioral Rigor" "FOR UPDATE" \
    "\`d3\` — Type Safety & API/Schema Contract Integrity" "RFC 7807" \
    "\`d4\` — Silent Failure & Runtime Resource Semantics" "2xx" "finally" "await using" "defer" \
    "\`d5\` — DDD & Clean Architecture Boundary Compliance" "REMEDIATION:" \
    "\`d6\` — Anti-Overengineering, Budgets & Scope Creep Penalty" "Rule of Three" "docs/parking-lot.md" \
    "\`d7\` — Readability, Naming, Canon & Parametric Ceremonies" "docs/canon/glossary.md" "N/A (quick_fix exempt)" \
    "jev_ask >= 0.70"; do
    assert_contains "$pr_content" "$token" "pr-auditor missing '$token'"
  done
}

run_tests "test_"
