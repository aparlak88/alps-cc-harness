#!/usr/bin/env bash
# Alps CC Harness - Subagent Overwrite Guard & Post-PR Stop Gate Tests (test-subagent-and-stop-hooks.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

PRE_SUBAGENT_GUARD="$REPO_ROOT/scripts/hooks/pre-subagent-guard.sh"
STOP_GATE="$REPO_ROOT/scripts/hooks/stop-gate.sh"
POST_COMMAND_HOOKS="$REPO_ROOT/scripts/hooks/post-command-hooks.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"

EXPECTED_LOW="[EFFORT_PROFILE: LOW — Hedef odaklı çalış; en fazla 3 okuma turu yap, spekülatif dallanma yapma, yanıtı kısa tut.]"
EXPECTED_MEDIUM="[EFFORT_PROFILE: MEDIUM — Standart TDD döngüsü uygula; yalnız görev kapsamındaki dosyaları ve doğrudan bağımlılıklarını incele.]"
EXPECTED_HIGH="[EFFORT_PROFILE: HIGH — Katman sınırlarını, LSP tanılamalarını ve kenar durumları çapraz doğrula; her iddiayı dosya/satır kanıtına bağla.]"
EXPECTED_XHIGH="[EFFORT_PROFILE: XHIGH — Derin çok adımlı muhakeme uygula; katman sözleşmelerini, tip güvenliğini ve tüm hata/kenar yollarını uçtan uca doğrula.]"
EXPECTED_MAX="[EFFORT_PROFILE: MAX — Sıfır varsayım; tüm bağımlılık zincirini, karşı-örnekleri ve güvenlik/kanon değişmezlerini satır satır kanıtla.]"
EXPECTED_STOP_REASON="PR açıldı; oturumu kapatmadan önce review-pr skill'ini kullanarak pr-auditor değerlendirmesini çalıştır."

# Build a Claude Code Agent PreToolUse payload: agent_payload <ws> <subagent_type> <description> <prompt> [model] [session_id] [effort]
agent_payload() {
  jq -nc --arg ws "$1" --arg type "$2" --arg desc "$3" --arg prompt "$4" --arg model "${5:-}" --arg sid "${6:-}" --arg effort "${7:-}" '{
    cwd: $ws,
    session_id: $sid,
    hook_event_name: "PreToolUse",
    tool_name: "Agent",
    tool_input: ({subagent_type: $type, description: $desc, prompt: $prompt} + (if $model == "" then {} else {model: $model} end))
  } + (if $effort == "" then {} else {effort: {level: $effort}} end)'
}

# Record the SessionStart parent model for <session_id> at the project root: seed_parent_session <repo> <session_id> <model>
seed_parent_session() {
  local sd="$1/.harness/state"
  mkdir -p "$sd"
  jq -nc --arg sid "$2" --arg m "$3" '{sessionId: $sid, model: $m}' > "$sd/parent-session.json"
}

test_security_and_pr_auditor_auto_updated_input_to_opus() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # 1. security-reviewer called with haiku without pre-registration -> updatedInput opus + MAX, other fields preserved
  local out_sec
  out_sec=$(agent_payload "$repo" "security-reviewer" "Auth Security Audit" "Audit authentication flow." "haiku" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_sec")" "security-reviewer should be allowed"
  assert_json_field "$out_sec" ".hookSpecificOutput.updatedInput.model" "opus" "security-reviewer must route model to opus"
  assert_json_field "$out_sec" ".hookSpecificOutput.updatedInput.effort" "max" "security-reviewer must lock effort to max"
  assert_json_field "$out_sec" ".hookSpecificOutput.updatedInput.subagent_type" "security-reviewer" "updatedInput must keep subagent_type"
  assert_json_field "$out_sec" ".hookSpecificOutput.updatedInput.description" "Auth Security Audit" "updatedInput must keep description"
  assert_json_field "$out_sec" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_MAX}"$'\n\n'"Audit authentication flow." "security-reviewer must inject MAX effort profile"

  # 2. security-reviewer with pre-existing dispatch entry marks consumed = true cleanly
  "$STAMP_GATE" dispatch --role "Pre-registered Sec" --type "security-reviewer" --tier "bounded_execution" --workspace "$repo"
  local out_sec2
  out_sec2=$(agent_payload "$repo" "security-reviewer" "Pre-registered Sec" "Check tokens." | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_sec2" ".hookSpecificOutput.updatedInput.model" "opus" "security-reviewer still forces opus"
  assert_json_field "$out_sec2" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_MAX}"$'\n\n'"Check tokens." "security-reviewer still forces MAX"
  assert_json_field "$repo/.harness/state/main/subagent-dispatch.json" '.entries["Pre-registered Sec"].consumed' "true" "Pre-registered security-reviewer entry marked consumed"

  # 3. pr-auditor without dispatch -> opus + HIGH
  local out_pr_default
  out_pr_default=$(agent_payload "$repo" "pr-auditor" "PR #42 Auditor" "Review PR #42." "sonnet" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_pr_default")" "pr-auditor should be allowed"
  assert_json_field "$out_pr_default" ".hookSpecificOutput.updatedInput.model" "opus" "pr-auditor must route model to opus"
  assert_json_field "$out_pr_default" ".hookSpecificOutput.updatedInput.effort" "high" "pr-auditor defaults to high effort"
  assert_json_field "$out_pr_default" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_HIGH}"$'\n\n'"Review PR #42." "pr-auditor defaults to HIGH effort profile"

  # 4. pr-auditor with MAX dispatch -> opus + MAX and consumed = true
  "$STAMP_GATE" dispatch --role "Critical PR #99 Auditor" --type "pr-auditor" --tier "critical_architecture_or_audit" --workspace "$repo"
  local out_pr_max
  out_pr_max=$(agent_payload "$repo" "pr-auditor" "Critical PR #99 Auditor" "Deep review PR #99." "haiku" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_pr_max" ".hookSpecificOutput.updatedInput.model" "opus" "pr-auditor with MAX dispatch uses opus"
  assert_json_field "$out_pr_max" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_MAX}"$'\n\n'"Deep review PR #99." "pr-auditor upgrades to MAX when dispatch specifies MAX"
  assert_json_field "$repo/.harness/state/main/subagent-dispatch.json" '.entries["Critical PR #99 Auditor"].consumed' "true" "pr-auditor dispatch entry marked consumed"
}

test_browser_and_image_generator_routing_and_unenabled_project() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  [ -x "$STOP_GATE" ] || { echo "stop-gate.sh missing or not executable: $STOP_GATE" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # 1. browser with omitted model -> updatedInput model sonnet without touching prompt
  local out_browser_empty
  out_browser_empty=$(agent_payload "$repo" "browser" "UI Smoke Tester" "Open localhost:3000 and verify header." | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_browser_empty")" "browser should be allowed"
  assert_json_field "$out_browser_empty" ".hookSpecificOutput.updatedInput.model" "sonnet" "browser without model should route to sonnet"
  assert_json_field "$out_browser_empty" ".hookSpecificOutput.updatedInput.prompt" "Open localhost:3000 and verify header." "browser updatedInput must NOT touch prompt"

  # 2. browser with explicit model -> plain allow without updatedInput
  local out_browser_explicit
  out_browser_explicit=$(agent_payload "$repo" "browser" "Complex UI Inspector" "Debug complex canvas state." "opus" | "$PRE_SUBAGENT_GUARD" | jq -c .)
  assert_eq "{}" "$out_browser_explicit" "browser with explicit model must be a plain allow"

  # 3. image-generator -> direct allow
  local out_img
  out_img=$(agent_payload "$repo" "image-generator" "Hero Banner Designer" "Generate minimalist hero icon." | "$PRE_SUBAGENT_GUARD" | jq -c .)
  assert_eq "{}" "$out_img" "image-generator must be a plain allow"

  # 4. Plugin not enabled for the project bypasses both pre-subagent-guard.sh and stop-gate.sh
  rm -rf "$repo/.claude"
  mkdir -p "$repo/.harness/state/main"
  printf '{"prUrl":"https://github.com/org/repo/pull/1","stopRetries":0}\n' > "$repo/.harness/state/main/pr-audit-pending.json"

  local out_ignored_self
  out_ignored_self=$(agent_payload "$repo" "self" "Ignored Worker" "Work freely." | "$PRE_SUBAGENT_GUARD" | jq -c .)
  assert_eq "{}" "$out_ignored_self" "Unenabled project must allow unregistered self without updatedInput"

  local out_ignored_stop
  out_ignored_stop=$(jq -nc --arg ws "$repo" '{cwd: $ws, hook_event_name: "Stop", stop_hook_active: false}' | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_ignored_stop" "Unenabled project must return {} on Stop"
}

test_self_and_research_denied_without_jev_dispatch_and_consumed_once() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # 1. Unregistered self -> deny with actionable message
  local p_self
  p_self=$(agent_payload "$repo" "self" "Task 1 Implementer" "Implement Task 1." "opus")
  local out_deny1
  out_deny1=$(printf '%s\n' "$p_self" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_deny1")" "Unregistered self call must be denied"
  local deny_reason1
  deny_reason1=$(printf '%s\n' "$out_deny1" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  assert_contains "$deny_reason1" "jev_classify" "Deny reason should mention jev_classify"
  assert_contains "$deny_reason1" "stamp-gate.sh dispatch" "Deny reason should mention stamp-gate.sh dispatch"

  # 2. Unregistered research -> deny
  local out_res_unreg
  out_res_unreg=$(agent_payload "$repo" "research" "Codebase Finder" "Find config files." | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_res_unreg")" "Unregistered research call must be denied"

  # 3. Dispatch Task 1 Implementer (self, bounded_execution -> sonnet + MEDIUM on an unset parent)
  "$STAMP_GATE" dispatch --role "Task 1 Implementer" --type "self" --tier "bounded_execution" --workspace "$repo"

  # Calling with wrong subagent_type ("research") for that description must deny without consuming
  local out_wrong_type
  out_wrong_type=$(agent_payload "$repo" "research" "Task 1 Implementer" "Wrong type test." | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_wrong_type")" "Mismatched subagent_type must be denied"
  assert_json_field "$repo/.harness/state/main/subagent-dispatch.json" '.entries["Task 1 Implementer"].consumed' "false" "Mismatched subagent_type must not consume entry"

  # 4. First valid call succeeds with sonnet + MEDIUM and marks consumed = true
  local out_allow1
  out_allow1=$(printf '%s\n' "$p_self" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_allow1")" "Dispatched self call should be allowed"
  assert_json_field "$out_allow1" ".hookSpecificOutput.updatedInput.model" "sonnet" "bounded_execution must route model to sonnet"
  assert_json_field "$out_allow1" ".hookSpecificOutput.updatedInput.effort" "medium" "bounded_execution must lock effort to medium"
  assert_json_field "$out_allow1" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_MEDIUM}"$'\n\n'"Implement Task 1." "bounded_execution must inject MEDIUM header"
  assert_json_field "$repo/.harness/state/main/subagent-dispatch.json" '.entries["Task 1 Implementer"].consumed' "true" "Entry must be marked consumed"

  # 5. Second call with same description without re-dispatch -> deny (consumed == true)
  local out_deny2
  out_deny2=$(printf '%s\n' "$p_self" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_deny2")" "Second call on consumed Role must be denied"

  # 6. research with trivial_lookup -> haiku + LOW, custom subagent with multi_module_integration -> opus + HIGH
  "$STAMP_GATE" dispatch --role "Quick Symbol Lookup" --type "research" --tier "trivial_lookup" --workspace "$repo"
  local out_res_ok
  out_res_ok=$(agent_payload "$repo" "research" "Quick Symbol Lookup" "Locate AuthController." | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_res_ok" ".hookSpecificOutput.updatedInput.model" "haiku" "trivial_lookup must route model to haiku"
  assert_json_field "$out_res_ok" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_LOW}"$'\n\n'"Locate AuthController." "trivial_lookup must inject LOW header"

  "$STAMP_GATE" dispatch --role "Cross-Module Integrator" --type "custom-integrator" --tier "multi_module_integration" --workspace "$repo"
  local out_custom
  out_custom=$(agent_payload "$repo" "custom-integrator" "Cross-Module Integrator" "Wire API and DB adapters." | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_custom" ".hookSpecificOutput.updatedInput.model" "opus" "multi_module_integration on unset parent must route model to opus"
  assert_json_field "$out_custom" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_HIGH}"$'\n\n'"Wire API and DB adapters." "multi_module_integration must inject HIGH header"
}

test_canon_auditor_floor_upgrade() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # trivial_lookup / bounded_execution are lifted to multi_module_integration (opus) + HIGH; higher tiers keep their tier
  local tier expected_model expected_header out pair
  for pair in \
    "trivial_lookup|opus|${EXPECTED_HIGH}" \
    "bounded_execution|opus|${EXPECTED_HIGH}" \
    "multi_module_integration|opus|${EXPECTED_HIGH}" \
    "critical_architecture_or_audit|opus|${EXPECTED_MAX}"
  do
    tier="${pair%%|*}"
    expected_model="${pair#*|}"
    expected_model="${expected_model%%|*}"
    expected_header="${pair##*|}"
    "$STAMP_GATE" dispatch --role "Canon $tier" --type "canon-auditor" --tier "$tier" --workspace "$repo"
    out=$(agent_payload "$repo" "canon-auditor" "Canon $tier" "Verify canon." "haiku" | "$PRE_SUBAGENT_GUARD")
    assert_eq "allow" "$(hook_decision "$out")" "Dispatched canon-auditor ($tier) should be allowed"
    assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "$expected_model" "canon-auditor $tier model"
    assert_json_field "$out" ".hookSpecificOutput.updatedInput.prompt" "${expected_header}"$'\n\n'"Verify canon." "canon-auditor $tier effort header"
  done

  # On an opus parent the floor-upgraded tier resolves through the routing table (multi_module_integration -> inherit)
  seed_parent_session "$repo" "sess-canon" "claude-opus-5-5"
  "$STAMP_GATE" dispatch --role "Canon Opus Trivial" --type "canon-auditor" --tier "trivial_lookup" --workspace "$repo"
  out=$(agent_payload "$repo" "canon-auditor" "Canon Opus Trivial" "Verify canon." "" "sess-canon" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput | has(\"model\")" "false" "canon-auditor floor upgrade on opus parent must inherit (no model key)"
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.effort" "high" "canon-auditor floor upgrade lifts effort to high"
}

test_parent_model_routing_table() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo
  repo=$(make_temp_repo)

  # Parent model comes from the SessionStart state file; caller model is always overridden ("inherit" removes the key).
  # Row: parent model | parent effort | trivial | bounded | multi | critical
  local rows=(
    "claude-opus-5-5||haiku|opus|inherit|inherit"
    "enterprise-tuned-v1||haiku|opus|inherit|inherit"
    "claude-sonnet-5-5||haiku|inherit|opus|opus"
    "opusplan||haiku|inherit|opus|opus"
    "claude-haiku-4-5||haiku|sonnet|opus|opus"
    "claude-opus-5-5|low|haiku|inherit|opus|opus"
  )
  local tiers=("trivial_lookup" "bounded_execution" "multi_module_integration" "critical_architecture_or_audit")
  local row parent effort expected idx out role n=0
  local -a cols
  for row in "${rows[@]}"; do
    IFS='|' read -r -a cols <<< "$row"
    parent="${cols[0]}"
    effort="${cols[1]}"
    n=$((n + 1))
    seed_parent_session "$repo" "sess-$n" "$parent"
    for idx in 0 1 2 3; do
      expected="${cols[$((idx + 2))]}"
      role="Route $n ${tiers[$idx]}"
      "$STAMP_GATE" dispatch --role "$role" --type "self" --tier "${tiers[$idx]}" --workspace "$repo"
      out=$(agent_payload "$repo" "self" "$role" "Do work." "sonnet" "sess-$n" "$effort" | "$PRE_SUBAGENT_GUARD")
      assert_eq "allow" "$(hook_decision "$out")" "parent '$parent' effort '$effort' tier ${tiers[$idx]} allowed"
      if [ "$expected" = "inherit" ]; then
        assert_json_field "$out" ".hookSpecificOutput.updatedInput | has(\"model\")" "false" "parent '$parent' effort '$effort' tier ${tiers[$idx]} -> inherit (model key removed)"
      else
        assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "$expected" "parent '$parent' effort '$effort' tier ${tiers[$idx]} -> $expected"
      fi
    done
  done

  # Session id mismatch -> unset parent -> haiku/unset column
  seed_parent_session "$repo" "sess-other" "claude-opus-5-5"
  "$STAMP_GATE" dispatch --role "Unset Bounded" --type "self" --tier "bounded_execution" --workspace "$repo"
  out=$(agent_payload "$repo" "self" "Unset Bounded" "Do work." "" "sess-mine" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "sonnet" "Mismatched session id falls back to the unset column"

  # Auditors: opus parent keeps inherit, sonnet/opusplan parents escalate to opus; parent xhigh lifts pr-auditor to XHIGH
  seed_parent_session "$repo" "sess-opus" "claude-opus-5-5"
  out=$(agent_payload "$repo" "security-reviewer" "Opus Sec" "Audit." "haiku" "sess-opus" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput | has(\"model\")" "false" "Opus parent keeps security-reviewer on inherit"
  out=$(agent_payload "$repo" "pr-auditor" "Opus PR" "Audit PR." "" "sess-opus" "xhigh" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput | has(\"model\")" "false" "Opus parent keeps pr-auditor on inherit"
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.effort" "xhigh" "Parent xhigh effort lifts pr-auditor to xhigh"
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_XHIGH}"$'\n\n'"Audit PR." "Parent xhigh effort injects XHIGH header"

  out=$(agent_payload "$repo" "pr-auditor" "Opus PR Max" "Audit PR." "" "sess-opus" "max" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.effort" "max" "Parent max effort lifts pr-auditor to max"
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.prompt" "${EXPECTED_MAX}"$'\n\n'"Audit PR." "Parent max effort injects MAX header"

  seed_parent_session "$repo" "sess-plan" "opusplan"
  out=$(agent_payload "$repo" "pr-auditor" "Plan PR" "Audit PR." "" "sess-plan" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "opus" "opusplan parent locks pr-auditor to opus"
}

test_parent_model_survives_branch_and_worktree_switch() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo out wt_parent wt
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  PYTHONPATH="$REPO_ROOT/scripts/lib" python3 -c 'import sys; from pathlib import Path; import harness_core; harness_core.write_parent_session(Path(sys.argv[1]), "sess-switch", "claude-opus-5-5")' "$repo"
  [ -f "$repo/.harness/state/parent-session.json" ] || { echo "parent-session.json must live at the project root state dir" >&2; return 1; }

  git -C "$repo" checkout -b "feat/x" --quiet
  "$STAMP_GATE" dispatch --role "Branch Worker" --type "self" --tier "bounded_execution" --workspace "$repo"
  out=$(agent_payload "$repo" "self" "Branch Worker" "Do work." "" "sess-switch" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "opus" "Opus parent survives a branch switch (bounded -> opus)"

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-parent.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt="$wt_parent/wt-y"
  git -C "$repo" worktree add "$wt" -b "feat/y" --quiet
  "$STAMP_GATE" dispatch --role "Worktree Worker" --type "self" --tier "bounded_execution" --workspace "$wt"
  out=$(agent_payload "$wt" "self" "Worktree Worker" "Do work." "" "sess-switch" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "opus" "Opus parent is found from a linked worktree (bounded -> opus)"
}

test_fable_parent_never_routes_fable() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo
  repo=$(make_temp_repo)
  seed_parent_session "$repo" "sess-fable" "fable"

  local pair tier expected out
  for pair in "trivial_lookup|haiku" "bounded_execution|opus" "multi_module_integration|opus" "critical_architecture_or_audit|opus"; do
    tier="${pair%%|*}"
    expected="${pair##*|}"
    "$STAMP_GATE" dispatch --role "Fable $tier" --type "self" --tier "$tier" --workspace "$repo"
    out=$(agent_payload "$repo" "self" "Fable $tier" "Do work." "" "sess-fable" | "$PRE_SUBAGENT_GUARD")
    assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "$expected" "Fable parent $tier -> $expected"
    assert_not_contains "$out" "fable" "Fable parent output must never name fable ($tier)"
  done

  out=$(agent_payload "$repo" "security-reviewer" "Fable Sec" "Audit." "" "sess-fable" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "opus" "Fable parent security-reviewer inherit is written as opus"
}

test_agent_explicit_fable_denied() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }

  local repo out
  repo=$(make_temp_repo)
  "$STAMP_GATE" dispatch --role "Fable Caller" --type "self" --tier "bounded_execution" --workspace "$repo"
  out=$(agent_payload "$repo" "self" "Fable Caller" "Do work." "fable" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out")" "Agent call with model fable must be denied"
  assert_json_field "$out" ".hookSpecificOutput.permissionDecisionReason" "Fable modeli bu harness'ta kullanılmaz." "Fable deny reason"
  assert_json_field "$repo/.harness/state/main/subagent-dispatch.json" '.entries["Fable Caller"].consumed' "false" "Fable deny must not consume the dispatch entry"

  # Registered entries whose model is outside inherit|haiku|sonnet|opus are invalid and never routed
  local dispatch_file="$repo/.harness/state/main/subagent-dispatch.json" bad_model bad_json
  for bad_model in fable flash; do
    bad_json=$(jq --arg m "$bad_model" '.entries["Bad Model"] = {typeName: "self", tier: "bounded_execution", model: $m, effortProfile: "MEDIUM", consumed: false} | del(.pendingQueues["Bad Model"])' "$dispatch_file")
    printf '%s\n' "$bad_json" > "$dispatch_file"
    out=$(agent_payload "$repo" "self" "Bad Model" "Do work." | "$PRE_SUBAGENT_GUARD")
    assert_eq "deny" "$(hook_decision "$out")" "Dispatch entry with model '$bad_model' must be denied"
    assert_contains "$(printf '%s\n' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "geçersiz model veya effortProfile" "Model '$bad_model' entry reported as invalid"
  done
}

test_workflow_fable_model_denied() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }

  local repo out
  repo=$(make_temp_repo)

  workflow_out() {
    jq -nc --arg ws "$repo" --argjson ti "$1" '{cwd: $ws, hook_event_name: "PreToolUse", tool_name: "Workflow", tool_input: $ti}' | "$PRE_SUBAGENT_GUARD"
  }

  out=$(workflow_out '{"script": "await agent({prompt: \"Scan\", model: '"'"'fable'"'"'})"}')
  assert_eq "deny" "$(hook_decision "$out")" "Workflow script with model: 'fable' must be denied"

  out=$(workflow_out '{"script": "await agent({prompt: \"Scan\", model: \"opus\"})"}' | jq -c .)
  assert_eq "{}" "$out" "Workflow script with model: \"opus\" must be allowed"

  out=$(workflow_out '{"script": "await agent({prompt: \"Scan\"})"}' | jq -c .)
  assert_eq "{}" "$out" "Workflow script without model must be allowed"

  mkdir -p "$repo/workflows"
  printf "export default async () => agent({prompt: 'x', model : 'fable'})\n" > "$repo/workflows/wf.js"
  out=$(workflow_out "$(jq -nc --arg sp "$repo/workflows/wf.js" '{scriptPath: $sp}')")
  assert_eq "deny" "$(hook_decision "$out")" "Workflow scriptPath file with model 'fable' must be denied"
}

test_pr_auditor_dispatch_marks_pending_audit_by_session() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo pending_file
  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  pending_file="$repo/.harness/state/main/pr-audit-pending.json"
  seed_pending() {
    mkdir -p "$(dirname "$1")"
    jq -nc --arg sid "$2" '{prUrl: "https://github.com/alps/harness/pull/77", stopRetries: 0, auditDispatched: false, sessionId: $sid}' > "$1"
  }

  # 1. pr-auditor from another session must not flip the flag; the matching session flips it and keeps prUrl/stopRetries
  seed_pending "$pending_file" "sess-pr"
  agent_payload "$repo" "pr-auditor" "Other PR Audit" "Audit other." "" "sess-other" | "$PRE_SUBAGENT_GUARD" >/dev/null
  assert_json_field "$pending_file" ".auditDispatched" "false" "Other session pr-auditor must not flip auditDispatched"
  local out
  out=$(agent_payload "$repo" "pr-auditor" "PR #77 Auditor" "Audit PR #77." "" "sess-pr" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out")" "pr-auditor invocation must be allowed"
  assert_json_field "$pending_file" ".auditDispatched" "true" "Matching session pr-auditor must set auditDispatched=true"
  assert_json_field "$pending_file" ".stopRetries" "0" "stopRetries must remain 0 after pr-auditor dispatch"
  assert_json_field "$pending_file" ".prUrl" "https://github.com/alps/harness/pull/77" "prUrl must be preserved"

  # 2. Unrelated dispatched self worker (prompt mentions pr-audit-pending) must not flip the flag
  seed_pending "$pending_file" "sess-pr"
  "$STAMP_GATE" dispatch --role "Formatter Worker" --type "self" --tier "bounded_execution" --workspace "$repo"
  out=$(agent_payload "$repo" "self" "Formatter Worker" "Format files and check pr-audit-pending / clear-pr-audit docs." "" "sess-pr" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out")" "Dispatched unrelated self worker must be allowed"
  assert_json_field "$pending_file" ".auditDispatched" "false" "Unrelated self worker must leave auditDispatched=false"

  # 3. Unregistered self PR audit is denied and does not flip the flag
  out=$(agent_payload "$repo" "self" "PR Auditor" "Execute review-pr and clear-pr-audit." "" "sess-pr" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out")" "Unregistered self PR auditor must be denied"
  assert_json_field "$pending_file" ".auditDispatched" "false" "Denied self PR auditor must leave auditDispatched=false"

  # 4. Dispatched self PR auditor flips the flag
  "$STAMP_GATE" dispatch --role "Async PR Auditor" --type "self" --tier "critical_architecture_or_audit" --workspace "$repo"
  out=$(agent_payload "$repo" "self" "Async PR Auditor" "Execute review-pr and clear-pr-audit." "" "sess-pr" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out")" "Dispatched self PR auditor must be allowed"
  assert_json_field "$pending_file" ".auditDispatched" "true" "Dispatched self PR auditor must set auditDispatched=true"

  # 5. Pending audit in a sibling worktree is flipped by the matching session only
  local wt_parent wt_backend pending_be
  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-audit.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_backend="$wt_parent/kedo-backend"
  git -C "$repo" worktree add "$wt_backend" -b "feat/backend" --quiet
  pending_be="$wt_backend/.harness/state/feat-backend/pr-audit-pending.json"
  seed_pending "$pending_be" "sess-backend"
  agent_payload "$repo" "pr-auditor" "Other Audit" "Audit other." "" "sess-other" | "$PRE_SUBAGENT_GUARD" >/dev/null
  assert_json_field "$pending_be" ".auditDispatched" "false" "Other session must not flip sibling worktree pending audit"
  agent_payload "$repo" "pr-auditor" "Backend PR Audit" "Audit PR #88." "" "sess-backend" | "$PRE_SUBAGENT_GUARD" >/dev/null
  assert_json_field "$pending_be" ".auditDispatched" "true" "Matching session must flip sibling worktree pending audit"
}

test_multiline_prompt_with_quotes_backticks_and_dollar_preserved_idempotently() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  # Build input JSON completely inside jq so trailing newlines (\n\n\n), backticks, quotes,
  # backslashes, and shell variables ($HOME, $(whoami)) are encoded without bash stripping!
  local payload1
  payload1=$(jq -nc --arg ws "$repo" '{
    cwd: $ws,
    tool_name: "Agent",
    tool_input: {
      subagent_type: "security-reviewer",
      description: "Complex Prompt Audit",
      model: "sonnet",
      prompt: "Line 1 with `inline_code()` and \"double quotes\" and \u0027single quotes\u0027.\nLine 2 with $HOME, ${USER}, $(id -u), and C:\\Users\\admin\\raw\\path.\n```bash\necho \"$HOME\" && printf \u0027%s\\n\u0027 `uname`\n```\nTrailing blank lines follow:\n\n\n"
    }
  }')

  local out1
  out1=$(printf '%s\n' "$payload1" | "$PRE_SUBAGENT_GUARD")

  # Verify exact byte-for-byte preservation (including all 3 trailing newlines!) inside jq
  jq -e \
    --arg header "$EXPECTED_MAX" \
    --argjson req "$payload1" \
    '.hookSpecificOutput.permissionDecision == "allow"
     and .hookSpecificOutput.updatedInput.model == "opus"
     and .hookSpecificOutput.updatedInput.prompt == ($header + "\n\n" + $req.tool_input.prompt)
     and (.hookSpecificOutput.updatedInput.prompt | endswith("Trailing blank lines follow:\n\n\n"))' \
    <<< "$out1" >/dev/null || {
      echo "First pass failed byte-for-byte prompt preservation check!" >&2
      echo "Output was: $out1" >&2
      return 1
    }

  # Second pass (idempotency): feed already-prefixed prompt back into pre-subagent-guard.sh
  local payload2
  payload2=$(jq -nc --arg ws "$repo" --argjson prev "$out1" '{
    cwd: $ws,
    tool_name: "Agent",
    tool_input: {
      subagent_type: "security-reviewer",
      description: "Complex Prompt Audit Retry",
      model: "haiku",
      prompt: $prev.hookSpecificOutput.updatedInput.prompt
    }
  }')

  local out2
  out2=$(printf '%s\n' "$payload2" | "$PRE_SUBAGENT_GUARD")

  jq -e \
    --argjson first "$out1" \
    '.hookSpecificOutput.permissionDecision == "allow"
     and .hookSpecificOutput.updatedInput.model == "opus"
     and .hookSpecificOutput.updatedInput.prompt == $first.hookSpecificOutput.updatedInput.prompt' \
    <<< "$out2" >/dev/null || {
      echo "Second pass failed idempotency check (double-prefixed or mutated prompt)!" >&2
      echo "First:  $out1" >&2
      echo "Second: $out2" >&2
      return 1
    }
}

test_stop_gate_blocks_twice_then_releases_and_clears() {
  [ -x "$STOP_GATE" ] || { echo "stop-gate.sh missing or not executable: $STOP_GATE" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)

  local stop_no_tool
  stop_no_tool=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], terminationReason: "NO_TOOL_CALL"}')

  # 1. No pr-audit-pending.json -> returns {}
  local out_initial
  out_initial=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_initial" "Stop gate without pending PR audit must return {}"

  # 2. Trigger post-command-hooks.sh with gh pr create to write pr-audit-pending.json
  local pr_create_payload
  pr_create_payload=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    toolCall: {
      name: "run_command",
      args: {CommandLine: "gh pr create --fill"}
    },
    toolOutput: {output: "https://github.com/alps/harness/pull/15\n"}
  }')
  printf '%s\n' "$pr_create_payload" | "$POST_COMMAND_HOOKS" >/dev/null
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".stopRetries" "0" "Initial stopRetries must be 0"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".auditDispatched" "false" "Initial auditDispatched must be false"

  # 3. Non-NO_TOOL_CALL terminationReason returns {} without incrementing stopRetries
  local stop_other
  stop_other=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], terminationReason: "USER_ABORT"}')
  local out_other
  out_other=$(printf '%s\n' "$stop_other" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_other" "Non-NO_TOOL_CALL terminationReason must return {}"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".stopRetries" "0" "stopRetries must stay 0 on USER_ABORT"

  # 4. 1st NO_TOOL_CALL -> continue (stopRetries becomes 1, auditDispatched stays false)
  local out_try1
  out_try1=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE")
  assert_json_field "$out_try1" ".decision" "continue" "1st NO_TOOL_CALL must return continue"
  assert_json_field "$out_try1" ".reason" "$EXPECTED_STOP_REASON" "1st NO_TOOL_CALL reason must match contract"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".stopRetries" "1" "stopRetries must increment to 1"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".auditDispatched" "false" "auditDispatched must remain false after 1st NO_TOOL_CALL"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".prUrl" "https://github.com/alps/harness/pull/15" "prUrl must be preserved"

  # 5. 2nd NO_TOOL_CALL -> continue (stopRetries becomes 2, auditDispatched stays false)
  local out_try2
  out_try2=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE")
  assert_json_field "$out_try2" ".decision" "continue" "2nd NO_TOOL_CALL must return continue"
  assert_json_field "$out_try2" ".reason" "$EXPECTED_STOP_REASON" "2nd NO_TOOL_CALL reason must match contract"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".stopRetries" "2" "stopRetries must increment to 2"
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".auditDispatched" "false" "auditDispatched must remain false after 2nd NO_TOOL_CALL"

  # 6. 3rd NO_TOOL_CALL -> {} (escape hatch at stopRetries >= 2)
  local out_try3
  out_try3=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_try3" "3rd NO_TOOL_CALL must return {} to prevent infinite loop"

  # 7. Re-create pending PR audit and clear via stamp-gate.sh clear-pr-audit -> 1st NO_TOOL_CALL returns {}
  printf '%s\n' "$pr_create_payload" | "$POST_COMMAND_HOOKS" >/dev/null
  assert_json_field "$repo/.harness/state/main/pr-audit-pending.json" ".stopRetries" "0" "Re-seeded stopRetries is 0"

  "$STAMP_GATE" clear-pr-audit --workspace "$repo"
  local out_after_clear
  out_after_clear=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_after_clear" "After clear-pr-audit, 1st NO_TOOL_CALL must return {}"
}

test_stop_gate_allows_async_wait_when_pr_auditor_dispatched() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  [ -x "$STOP_GATE" ] || { echo "stop-gate.sh missing or not executable: $STOP_GATE" >&2; return 1; }

  local repo
  repo=$(make_temp_repo)
  local pending_file="$repo/.harness/state/main/pr-audit-pending.json"
  local stop_no_tool
  stop_no_tool=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], terminationReason: "NO_TOOL_CALL"}')

  # 1. Trigger post-command-hooks.sh on gh pr create -> stopRetries=0, auditDispatched=false
  local pr_create_payload
  pr_create_payload=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    toolCall: {
      name: "run_command",
      args: {CommandLine: "gh pr create --fill"}
    },
    toolOutput: {output: "https://github.com/alps/harness/pull/77\n"}
  }')
  printf '%s\n' "$pr_create_payload" | "$POST_COMMAND_HOOKS" >/dev/null
  assert_json_field "$pending_file" ".stopRetries" "0" "Initial stopRetries must be 0"
  assert_json_field "$pending_file" ".auditDispatched" "false" "Initial auditDispatched must be false"

  # 2. Dispatching pr-auditor flips auditDispatched=true while preserving stopRetries and prUrl
  local p_pr_auditor
  p_pr_auditor=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    toolCall: {
      name: "invoke_subagent",
      args: {
        TypeName: "pr-auditor",
        Role: "PR #77 Auditor",
        Prompt: "Audit PR #77."
      }
    }
  }')
  local out_pr_auditor
  out_pr_auditor=$(printf '%s\n' "$p_pr_auditor" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_pr_auditor" ".decision" "allow" "pr-auditor invocation must be allowed"
  assert_json_field "$pending_file" ".auditDispatched" "true" "pr-auditor invocation must set auditDispatched=true"
  assert_json_field "$pending_file" ".stopRetries" "0" "stopRetries must remain 0 after pr-auditor dispatch"
  assert_json_field "$pending_file" ".prUrl" "https://github.com/alps/harness/pull/77" "prUrl must be preserved"

  # 3. 1st NO_TOOL_CALL immediately returns {} without touching stopRetries
  local out_async_wait
  out_async_wait=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_async_wait" "stop-gate must return {} immediately while pr-auditor is dispatched"
  assert_json_field "$pending_file" ".stopRetries" "0" "stopRetries must not increment when auditDispatched=true"

  # 4. Re-seed pending state; test unrelated self, unregistered self PR audit, and dispatched self PR audit
  printf '%s\n' "$pr_create_payload" | "$POST_COMMAND_HOOKS" >/dev/null
  assert_json_field "$pending_file" ".auditDispatched" "false" "Re-seeded auditDispatched must be false"

  # (a) Unrelated self worker must NOT set auditDispatched=true (even if prompt mentions pr-audit-pending or clear-pr-audit)
  "$STAMP_GATE" dispatch --role "Formatter Worker" --type "self" --tier "bounded_execution" --workspace "$repo"
  local p_unrelated_self
  p_unrelated_self=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    toolCall: {
      name: "invoke_subagent",
      args: {
        TypeName: "self",
        Role: "Formatter Worker",
        Prompt: "Format files and check pr-audit-pending / clear-pr-audit docs."
      }
    }
  }')
  local out_unrelated
  out_unrelated=$(printf '%s\n' "$p_unrelated_self" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_unrelated" ".decision" "allow" "Dispatched unrelated self worker must be allowed"
  assert_json_field "$pending_file" ".auditDispatched" "false" "Unrelated self worker mentioning pr-audit-pending must leave auditDispatched=false"

  # (b) Unregistered self PR audit must be denied and must NOT set auditDispatched=true
  local p_unreg_self_pr
  p_unreg_self_pr=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    toolCall: {
      name: "invoke_subagent",
      args: {
        TypeName: "self",
        Role: "PR Auditor",
        Prompt: "Execute review-pr and clear-pr-audit."
      }
    }
  }')
  local out_unreg_self_pr
  out_unreg_self_pr=$(printf '%s\n' "$p_unreg_self_pr" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_unreg_self_pr" ".decision" "deny" "Unregistered self PR auditor must be denied"
  assert_json_field "$pending_file" ".auditDispatched" "false" "Denied self PR auditor must leave auditDispatched=false"

  # (c) Dispatched self PR auditor sets auditDispatched=true and allows immediate {} stop
  "$STAMP_GATE" dispatch --role "Async PR Auditor" --type "self" --tier "critical_architecture_or_audit" --workspace "$repo"
  local p_dispatched_self_pr
  p_dispatched_self_pr=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    toolCall: {
      name: "invoke_subagent",
      args: {
        TypeName: "self",
        Role: "Async PR Auditor",
        Prompt: "Execute review-pr and clear-pr-audit."
      }
    }
  }')
  local out_dispatched_self_pr
  out_dispatched_self_pr=$(printf '%s\n' "$p_dispatched_self_pr" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_dispatched_self_pr" ".decision" "allow" "Dispatched self PR auditor must be allowed"
  assert_json_field "$pending_file" ".auditDispatched" "true" "Dispatched self PR auditor must set auditDispatched=true"

  local out_async_self_wait
  out_async_self_wait=$(printf '%s\n' "$stop_no_tool" | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_async_self_wait" "stop-gate must return {} immediately after self PR auditor dispatch"
  assert_json_field "$pending_file" ".stopRetries" "0" "stopRetries must stay 0 after self PR auditor dispatch"

  # 5. clear-pr-audit removes pr-audit-pending.json cleanly
  "$STAMP_GATE" clear-pr-audit --workspace "$repo"
  [ ! -f "$pending_file" ] || { echo "clear-pr-audit must remove pr-audit-pending.json" >&2; return 1; }
}

test_parallel_subagent_dispatch_locking_and_sibling_worktree_discovery() {
  export HARNESS_DISABLE_DAEMON=1
  local main_repo wt_parent wt_backend wt_ios
  main_repo=$(make_temp_repo)
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet

  # 1. Parallel dispatch registration under flock: 8 concurrent workers must leave all 8 entries intact
  local dpids=()
  for i in 1 2 3 4 5 6 7 8; do
    "$STAMP_GATE" dispatch --role "Worker $i" --type "self" --tier "bounded_execution" --workspace "$main_repo" &
    dpids+=("$!")
  done
  for p in "${dpids[@]}"; do
    wait "$p"
  done

  local dispatch_file="$main_repo/.harness/state/main/subagent-dispatch.json"
  local entry_count
  entry_count=$(jq -r '.entries | keys | length' "$dispatch_file")
  assert_eq "8" "$entry_count" "All 8 concurrent dispatch registrations must survive without lost updates"

  # 2. Parallel consumption + duplicate race: 8 unique + 2 duplicates -> exactly 8 allow and 2 deny
  local out_dir
  out_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-sub-race.XXXXXX")
  echo "$out_dir" >> "$_HARNESS_TEMP_TRACKER"
  local cpids=()
  for i in 1 2 3 4 5 6 7 8; do
    (
      agent_payload "$main_repo" "self" "Worker $i" "Run task." \
        | "$PRE_SUBAGENT_GUARD" > "$out_dir/w-$i.json"
    ) &
    cpids+=("$!")
  done
  for d in 1 2; do
    (
      agent_payload "$main_repo" "self" "Worker 1" "Duplicate task." \
        | "$PRE_SUBAGENT_GUARD" > "$out_dir/dup-$d.json"
    ) &
    cpids+=("$!")
  done
  for p in "${cpids[@]}"; do
    wait "$p"
  done

  local allow_cnt=0 deny_cnt=0 f dec
  for f in "$out_dir"/*.json; do
    dec=$(hook_decision < "$f")
    if [ "$dec" = "allow" ]; then
      allow_cnt=$((allow_cnt + 1))
    elif [ "$dec" = "deny" ]; then
      deny_cnt=$((deny_cnt + 1))
    fi
  done
  assert_eq "8" "$allow_cnt" "Exactly 8 parallel unique invocations must be allowed"
  assert_eq "2" "$deny_cnt" "Exactly 2 duplicate invocations for Worker 1 must be denied"
  jq -e 'type == "object" and ((.entries | to_entries | all(.value.consumed == true)))' "$dispatch_file" >/dev/null || {
    echo "subagent-dispatch.json corrupted or unconsumed entries remain" >&2
    return 1
  }

  # 2b. I5 / I3: Deterministic threading.Event barrier proof for dispatch_register flock mutual exclusion
  DISPATCH_REPO="$main_repo" PYTHONPATH="$REPO_ROOT/scripts/lib" python3 - << 'PYEOF'
import fcntl, os, threading
from pathlib import Path
import harness_core

ws = Path(os.environ["DISPATCH_REPO"])
t1_in = threading.Event()
t1_rel = threading.Event()
t2_trying = threading.Event()
t2_in = threading.Event()
orig_read = harness_core.read_json_file
orig_flock = fcntl.flock
t1_tid = None

def gated_dispatch_flock(fd, op):
    if t1_tid is not None and threading.get_ident() != t1_tid and (op & fcntl.LOCK_EX):
        t2_trying.set()
    return orig_flock(fd, op)

def gated_dispatch_read(path: Path):
    data = orig_read(path)
    if path.name == "subagent-dispatch.json":
        cur = threading.get_ident()
        if t1_tid is not None and cur == t1_tid and not t1_in.is_set():
            t1_in.set()
            assert t1_rel.wait(timeout=5), "Timed out releasing dispatch lock gate"
        elif t1_tid is not None and cur != t1_tid:
            t2_in.set()
    return data

def hold_dispatch():
    global t1_tid
    t1_tid = threading.get_ident()
    harness_core.dispatch_register(ws, "BarrierRoleA", "self", "bounded_execution", "inherit", "")

fcntl.flock = gated_dispatch_flock
harness_core.read_json_file = gated_dispatch_read
try:
    th1 = threading.Thread(target=hold_dispatch)
    th1.start()
    assert t1_in.wait(timeout=5), "Thread 1 did not enter dispatch flock critical section"
    th2 = threading.Thread(target=lambda: harness_core.dispatch_register(ws, "BarrierRoleB", "self", "bounded_execution", "inherit", ""))
    th2.start()
    assert t2_trying.wait(timeout=5), "Thread 2 never reached fcntl.flock acquisition"
    assert not t2_in.wait(timeout=0.1), "Thread 2 entered subagent-dispatch read while Thread 1 held flock!"
    t1_rel.set()
    th1.join(timeout=5)
    th2.join(timeout=5)
    assert not th1.is_alive() and not th2.is_alive()
    assert t2_in.is_set(), "Thread 2 did not enter subagent-dispatch read after lock release"
finally:
    harness_core.read_json_file = orig_read
    fcntl.flock = orig_flock

disp = orig_read(harness_core.get_state_dir(ws) / "subagent-dispatch.json")
entries = disp.get("entries", {})
assert "BarrierRoleA" in entries and "BarrierRoleB" in entries, entries
PYEOF

  # 3. Sibling worktree discovery: Prompt-mentioned worktree first, then git worktree list fallback
  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-sub.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_backend="$wt_parent/kedo-backend"
  wt_ios="$wt_parent/kedo-ios"
  git -C "$main_repo" worktree add "$wt_backend" -b "feat/backend" --quiet
  git -C "$main_repo" worktree add "$wt_ios" -b "feat/ios" --quiet

  "$STAMP_GATE" dispatch --role "Shared Implementer" --type "self" --tier "multi_module_integration" --workspace "$wt_backend"
  "$STAMP_GATE" dispatch --role "Shared Implementer" --type "self" --tier "trivial_lookup" --workspace "$wt_ios"

  local p_wt_prompt out_wt_prompt
  p_wt_prompt=$(agent_payload "$main_repo" "self" "Shared Implementer" "Implement controller in $wt_backend/src/Api.cs")
  out_wt_prompt=$(printf '%s\n' "$p_wt_prompt" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_wt_prompt")"
  assert_json_field "$out_wt_prompt" ".hookSpecificOutput.updatedInput.model" "opus" "Prompt mentioning wt_backend must consume wt_backend entry first"
  assert_json_field "$wt_backend/.harness/state/feat-backend/subagent-dispatch.json" '.entries["Shared Implementer"].consumed' "true"
  assert_json_field "$wt_ios/.harness/state/feat-ios/subagent-dispatch.json" '.entries["Shared Implementer"].consumed' "false"

  local p_wt_fallback out_wt_fallback
  p_wt_fallback=$(agent_payload "$main_repo" "self" "Shared Implementer" "Lookup iOS target.")
  out_wt_fallback=$(printf '%s\n' "$p_wt_fallback" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_wt_fallback")"
  assert_json_field "$out_wt_fallback" ".hookSpecificOutput.updatedInput.model" "haiku" "Without prompt path, worktree list discovery must consume wt_ios entry"
  assert_json_field "$wt_ios/.harness/state/feat-ios/subagent-dispatch.json" '.entries["Shared Implementer"].consumed' "true"
}

test_conversation_id_isolated_pr_audit_and_stop_gate() {
  local main_repo wt_parent wt_backend
  main_repo=$(make_temp_repo)
  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet

  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/harness-wt-stop.XXXXXX")
  echo "$wt_parent" >> "$_HARNESS_TEMP_TRACKER"
  wt_backend="$wt_parent/kedo-backend"
  git -C "$main_repo" worktree add "$wt_backend" -b "feat/backend" --quiet

  # 1. post-command on cd <wt_backend> && gh pr create saves pr-audit-pending.json in wt_backend with conversationId
  local p_post_pr pending_be
  p_post_pr=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$wt_backend\" && gh pr create --fill" '{
    workspacePaths: [$ws],
    conversationId: "conv-backend",
    toolCall: {name: "run_command", args: {CommandLine: $cmd}},
    toolOutput: {output: "https://github.com/org/kedo/pull/88"}
  }')
  printf '%s\n' "$p_post_pr" | "$POST_COMMAND_HOOKS" >/dev/null
  pending_be="$wt_backend/.harness/state/feat-backend/pr-audit-pending.json"
  [ -f "$pending_be" ] || { echo "Expected pr-audit-pending.json in wt_backend" >&2; return 1; }
  assert_json_field "$pending_be" ".conversationId" "conv-backend"

  # 2. Parallel sibling conversations are NOT blocked
  local cid out_other
  for cid in conv-admin conv-ios conv-android; do
    out_other=$(jq -nc --arg ws "$main_repo" --arg cid "$cid" \
      '{workspacePaths: [$ws], conversationId: $cid, terminationReason: "NO_TOOL_CALL"}' | "$STOP_GATE" | jq -c .)
    assert_eq "{}" "$out_other" "Unrelated conversation '$cid' must not be blocked"
  done
  assert_json_field "$pending_be" ".stopRetries" "0"

  # 3. Matching conversationId IS blocked
  local out_match
  out_match=$(jq -nc --arg ws "$main_repo" \
    '{workspacePaths: [$ws], conversationId: "conv-backend", terminationReason: "NO_TOOL_CALL"}' | "$STOP_GATE")
  assert_json_field "$out_match" ".decision" "continue"
  assert_json_field "$pending_be" ".stopRetries" "1"

  # 4. pr-auditor from a different conversation must not clear conv-backend's flag; matching conv-backend must set auditDispatched=true
  local p_other_auditor p_match_auditor
  p_other_auditor=$(jq -nc --arg ws "$main_repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-other",
    toolCall: {name: "invoke_subagent", args: {TypeName: "pr-auditor", Role: "Other PR Audit", Prompt: "Audit other."}}
  }')
  printf '%s\n' "$p_other_auditor" | "$PRE_SUBAGENT_GUARD" >/dev/null
  assert_json_field "$pending_be" ".auditDispatched" "false" "Other conversation pr-auditor must not flip conv-backend auditDispatched"

  p_match_auditor=$(jq -nc --arg ws "$main_repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-backend",
    toolCall: {name: "invoke_subagent", args: {TypeName: "pr-auditor", Role: "Backend PR Audit", Prompt: "Audit PR #88."}}
  }')
  printf '%s\n' "$p_match_auditor" | "$PRE_SUBAGENT_GUARD" >/dev/null
  assert_json_field "$pending_be" ".auditDispatched" "true"

  local out_after_dispatch
  out_after_dispatch=$(jq -nc --arg ws "$main_repo" \
    '{workspacePaths: [$ws], conversationId: "conv-backend", terminationReason: "NO_TOOL_CALL"}' | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_after_dispatch" "stop-gate must allow async wait after matching pr-auditor dispatch"

  # 5. clear-pr-audit clears dispatched sibling pending file cleanly
  "$STAMP_GATE" clear-pr-audit --workspace "$main_repo"
  [ ! -f "$pending_be" ] || { echo "clear-pr-audit must remove dispatched sibling pr-audit-pending.json" >&2; return 1; }
}

test_parallel_same_role_dispatch_queue_and_conversation_affinity() {
  [ -x "$PRE_SUBAGENT_GUARD" ] || { echo "pre-subagent-guard.sh missing or not executable: $PRE_SUBAGENT_GUARD" >&2; return 1; }
  [ -x "$STAMP_GATE" ] || { echo "stamp-gate.sh missing or not executable: $STAMP_GATE" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local repo dispatch_file
  repo=$(make_temp_repo)
  dispatch_file="$repo/.harness/state/main/subagent-dispatch.json"

  # 1. Two dispatches for the SAME Role -> FIFO consumption + 3rd deny + .entries[role] sync
  "$STAMP_GATE" dispatch --role "Parallel Worker" --type "self" --tier "bounded_execution" --workspace "$repo"
  "$STAMP_GATE" dispatch --role "Parallel Worker" --type "self" --tier "multi_module_integration" --workspace "$repo"

  assert_json_field "$dispatch_file" '.pendingQueues["Parallel Worker"] | length' "2" "Two dispatches for same role must queue 2 items"
  assert_json_field "$dispatch_file" '.entries["Parallel Worker"].consumed' "false" "entries[role] must remain unconsumed"

  local p_pw out_pw1 out_pw2 out_pw3
  p_pw=$(agent_payload "$repo" "self" "Parallel Worker" "Execute parallel task.")
  out_pw1=$(printf '%s\n' "$p_pw" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_pw1")" "1st parallel same-role invocation must be allowed"
  assert_json_field "$out_pw1" ".hookSpecificOutput.updatedInput.model" "sonnet" "1st FIFO entry (bounded_execution) must use sonnet"
  assert_contains "$(printf '%s\n' "$out_pw1" | jq -r '.hookSpecificOutput.updatedInput.prompt')" "[EFFORT_PROFILE: MEDIUM" "1st FIFO entry must inject MEDIUM"
  assert_json_field "$dispatch_file" '.entries["Parallel Worker"].consumed' "false" "entries[role] must sync to remaining unconsumed entry"
  assert_json_field "$dispatch_file" '.entries["Parallel Worker"].effortProfile' "HIGH" "entries[role] must reflect next queued entry"

  out_pw2=$(printf '%s\n' "$p_pw" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_pw2")" "2nd parallel same-role invocation must be allowed"
  assert_json_field "$out_pw2" ".hookSpecificOutput.updatedInput.model" "opus" "2nd FIFO entry (multi_module_integration) must use opus"
  assert_contains "$(printf '%s\n' "$out_pw2" | jq -r '.hookSpecificOutput.updatedInput.prompt')" "[EFFORT_PROFILE: HIGH" "2nd FIFO entry must inject HIGH"
  assert_json_field "$dispatch_file" '.entries["Parallel Worker"].consumed' "true" "entries[role] must sync to consumed=true when queue empty"

  out_pw3=$(printf '%s\n' "$p_pw" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_pw3")" "3rd invocation after both queued entries consumed must deny"
  assert_contains "$(printf '%s\n' "$out_pw3" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "consumed == true" "Deny reason must preserve saw_consumed semantics"

  # 2. Legacy entries[role] seeding when pendingQueues[role] is absent
  local legacy_json
  legacy_json=$(jq 'del(.pendingQueues) | .entries["Legacy Role"] = {typeName: "self", tier: "trivial_lookup", model: "haiku", effortProfile: "LOW", consumed: false, timestamp: "2026-11-26T00:00:00Z"}' "$dispatch_file")
  printf '%s\n' "$legacy_json" > "$dispatch_file"
  "$STAMP_GATE" dispatch --role "Legacy Role" --type "self" --tier "critical_architecture_or_audit" --workspace "$repo"
  assert_json_field "$dispatch_file" '.pendingQueues["Legacy Role"] | length' "2" "Existing unconsumed legacy entry must seed pendingQueues before appending"

  local p_leg out_leg1 out_leg2 out_leg3
  p_leg=$(agent_payload "$repo" "self" "Legacy Role" "Legacy task.")
  out_leg1=$(printf '%s\n' "$p_leg" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_leg1" ".hookSpecificOutput.updatedInput.model" "haiku" "Seeded legacy entry must be consumed first (FIFO)"
  out_leg2=$(printf '%s\n' "$p_leg" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_leg2" ".hookSpecificOutput.updatedInput.model" "opus" "Newly appended entry must be consumed second"
  out_leg3=$(printf '%s\n' "$p_leg" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_leg3")" "3rd legacy queue call must deny"

  # 3. session_id affinity across parallel same-role dispatches (--conversation-id, --conversation-id=, HARNESS_CONVERSATION_ID)
  "$STAMP_GATE" dispatch --role "Conv Worker" --type "self" --tier "bounded_execution" --conversation-id "conv-1" --workspace "$repo"
  "$STAMP_GATE" dispatch --role "Conv Worker" --type "self" --tier "critical_architecture_or_audit" --conversation-id="conv-2" --workspace "$repo"
  HARNESS_CONVERSATION_ID="conv-3" "$STAMP_GATE" dispatch --role "Conv Worker" --type "self" --tier "trivial_lookup" --workspace "$repo"

  local out_c2 out_c3 out_c1 out_c_other
  out_c2=$(agent_payload "$repo" "self" "Conv Worker" "Run conv-2." "" "conv-2" | "$PRE_SUBAGENT_GUARD")
  assert_eq "allow" "$(hook_decision "$out_c2")" "conv-2 must match its queued entry"
  assert_json_field "$out_c2" ".hookSpecificOutput.updatedInput.model" "opus" "conv-2 must receive MAX/opus entry regardless of queue position"
  assert_contains "$(printf '%s\n' "$out_c2" | jq -r '.hookSpecificOutput.updatedInput.prompt')" "[EFFORT_PROFILE: MAX"
  assert_json_field "$dispatch_file" '.entries["Conv Worker"].consumed' "false" "Remaining conv-1 and conv-3 entries must keep entries[role] unconsumed"

  out_c_other=$(agent_payload "$repo" "self" "Conv Worker" "Wrong conv." "" "conv-unrelated" | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_c_other")" "Unrelated session_id must not steal conv-1 or conv-3 entries"

  out_c3=$(agent_payload "$repo" "self" "Conv Worker" "Run conv-3." "" "conv-3" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_c3" ".hookSpecificOutput.updatedInput.model" "haiku" "conv-3 must receive trivial_lookup entry"

  out_c1=$(agent_payload "$repo" "self" "Conv Worker" "Run conv-1." "" "conv-1" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_c1" ".hookSpecificOutput.updatedInput.model" "sonnet" "conv-1 must receive bounded_execution entry"
  assert_json_field "$dispatch_file" '.entries["Conv Worker"].consumed' "true" "After all conv entries consumed, entries[role].consumed must be true"

  # 4. Exact session_id beats generic (empty session id) entry even when generic is older in queue
  "$STAMP_GATE" dispatch --role "Affinity Order" --type "self" --tier "trivial_lookup" --workspace "$repo"
  "$STAMP_GATE" dispatch --role "Affinity Order" --type "self" --tier "critical_architecture_or_audit" --conversation-id "conv-vip" --workspace "$repo"
  local out_vip out_vip_fallback
  out_vip=$(agent_payload "$repo" "self" "Affinity Order" "VIP first." "" "conv-vip" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_vip" ".hookSpecificOutput.updatedInput.model" "opus" "Exact session_id entry must beat older generic entry"
  out_vip_fallback=$(agent_payload "$repo" "self" "Affinity Order" "VIP fallback." "" "conv-vip" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_vip_fallback" ".hookSpecificOutput.updatedInput.model" "haiku" "Second call falls back to older generic entry"

  # 5. Error semantics (mismatch_type & invalid_entry) preserved on queued entries without consuming
  "$STAMP_GATE" dispatch --role "Type Guard" --type "research" --tier "trivial_lookup" --workspace "$repo"
  local out_mismatch
  out_mismatch=$(agent_payload "$repo" "self" "Type Guard" "Mismatch." | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_mismatch")" "Type mismatch in queue must deny"
  assert_contains "$(printf '%s\n' "$out_mismatch" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "research" "Mismatch reason must cite registered typeName"
  assert_json_field "$dispatch_file" '.entries["Type Guard"].consumed' "false" "Type mismatch must not consume queued entry"

  local bad_queue_json
  bad_queue_json=$(jq '.pendingQueues["Invalid Role"] = [{typeName: "self", tier: "bounded_execution", model: "", effortProfile: "BAD", consumed: false}] | .entries["Invalid Role"] = {typeName: "self", tier: "bounded_execution", model: "", effortProfile: "BAD", consumed: false}' "$dispatch_file")
  printf '%s\n' "$bad_queue_json" > "$dispatch_file"
  local out_invalid
  out_invalid=$(agent_payload "$repo" "self" "Invalid Role" "Invalid." | "$PRE_SUBAGENT_GUARD")
  assert_eq "deny" "$(hook_decision "$out_invalid")" "Invalid queued entry must deny"
  assert_contains "$(printf '%s\n' "$out_invalid" | jq -r '.hookSpecificOutput.permissionDecisionReason')" "geçersiz model veya effortProfile" "Invalid queued entry must preserve invalid_entry reason"

  # 6. Queue pruning keeps at most 20 consumed items while retaining new unconsumed entry
  local prune_json
  prune_json=$(jq '
    .pendingQueues["Pruned Role"] = [range(0; 23) | {typeName: "self", tier: "trivial_lookup", model: "haiku", effortProfile: "LOW", consumed: true, timestamp: "2026-11-26T00:00:00Z"}]
    | .entries["Pruned Role"] = {typeName: "self", tier: "trivial_lookup", model: "haiku", effortProfile: "LOW", consumed: true, timestamp: "2026-11-26T00:00:00Z"}
  ' "$dispatch_file")
  printf '%s\n' "$prune_json" > "$dispatch_file"
  "$STAMP_GATE" dispatch --role "Pruned Role" --type "self" --tier "bounded_execution" --workspace "$repo"
  assert_json_field "$dispatch_file" '[.pendingQueues["Pruned Role"][] | select(.consumed == true)] | length' "20" "Pruning must retain at most 20 consumed items"
  assert_json_field "$dispatch_file" '[.pendingQueues["Pruned Role"][] | select(.consumed == false)] | length' "1" "Pruning must retain newly registered unconsumed item"
}

test_stop_gate_ignores_error_termination_without_quota_state() {
  export HARNESS_DISABLE_DAEMON=1
  local repo
  repo=$(make_temp_repo)

  # 1. Quota-like ERROR termination returns {} and never creates .harness/state/swarm
  local out_quota
  out_quota=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-err",
    lastUserInput: "/swarm continue task",
    modelName: "gemini-4-neon-high",
    terminationReason: "ERROR",
    error: "RESOURCE_EXHAUSTED: 5-hour quota exceeded. Resets at 2030-11-27T04:00:00Z"
  }' | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_quota" "Stop gate must return {} on quota ERROR"
  [ ! -d "$repo/.harness/state/swarm" ] || { echo "Stop gate must not create .harness/state/swarm on ERROR" >&2; return 1; }

  # 2. Non-quota ERROR termination also returns {} without creating .harness/state/swarm
  local out_net
  out_net=$(jq -nc --arg ws "$repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-err",
    terminationReason: "ERROR",
    error: "TCP connection reset by peer"
  }' | "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$out_net" "Stop gate must return {} on non-quota ERROR"
  [ ! -d "$repo/.harness/state/swarm" ] || { echo "Stop gate must not create .harness/state/swarm on ERROR" >&2; return 1; }
}

run_tests
