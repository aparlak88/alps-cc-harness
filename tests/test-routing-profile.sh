#!/usr/bin/env bash
# Alps CC Harness - HARNESS_ROUTING_PROFILE (quality | economy) model routing tests (test-routing-profile.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

PRE_SUBAGENT_GUARD="$REPO_ROOT/scripts/hooks/pre-subagent-guard.sh"
STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"
COMMON_SH="$REPO_ROOT/scripts/hooks/common.sh"
TIERS=("trivial_lookup" "bounded_execution" "multi_module_integration" "critical_architecture_or_audit")

agent_payload() {
  jq -nc --arg ws "$1" --arg type "$2" --arg desc "$3" --arg prompt "$4" --arg sid "${5:-}" --arg effort "${6:-}" '{
    cwd: $ws, session_id: $sid, hook_event_name: "PreToolUse", tool_name: "Agent",
    tool_input: {subagent_type: $type, description: $desc, prompt: $prompt}
  } + (if $effort == "" then {} else {effort: {level: $effort}} end)'
}

seed_parent_session() {
  local sd="$1/.harness/state" prev='{}'
  mkdir -p "$sd"
  [ -f "$sd/parent-session.json" ] && prev=$(cat "$sd/parent-session.json")
  jq -c --arg sid "$2" --arg m "$3" '.sessions[$sid] = {model: $m, ts: now}' <<< "$prev" > "$sd/parent-session.json"
}

# Merge KEY=VALUE into the project .claude/settings.json env block.
set_settings_env() {
  local f="$1/.claude/settings.json"
  jq --arg k "$2" --arg v "$3" '.env[$k] = $v' "$f" > "$f.tmp" && mv "$f.tmp" "$f"
}

# Run dispatch + guard for one cell and print the resolved model ("inherit" when the model key is removed).
resolve_cell() {
  local repo="$1" sid="$2" tier="$3" effort="$4" role out
  role="Cell $sid $tier $effort $RANDOM"
  "$STAMP_GATE" dispatch --role "$role" --type "general-purpose" --tier "$tier" --workspace "$repo" >/dev/null
  out=$(agent_payload "$repo" "general-purpose" "$role" "Do work." "$sid" "$effort" | "$PRE_SUBAGENT_GUARD")
  jq -r '.hookSpecificOutput.updatedInput | if has("model") then .model else "inherit" end' <<< "$out"
}

# Row: parent | parent effort | trivial | bounded | multi | critical
QUALITY_ROWS=(
  "claude-opus-5-5||haiku|opus|inherit|inherit"
  "enterprise-tuned-v1||haiku|opus|inherit|inherit"
  "fable||haiku|opus|opus|opus"
  "claude-sonnet-5-5||haiku|inherit|opus|opus"
  "opusplan||haiku|inherit|opus|opus"
  "claude-haiku-4-5||haiku|sonnet|opus|opus"
  "claude-opus-5-5|low|haiku|inherit|opus|opus"
)

run_matrix() { # run_matrix <repo> <label> <economy:0|1>
  local repo="$1" label="$2" economy="$3" row n=0 idx expected got
  local -a cols
  for row in "${QUALITY_ROWS[@]}"; do
    IFS='|' read -r -a cols <<< "$row"
    n=$((n + 1))
    seed_parent_session "$repo" "m-$label-$n" "${cols[0]}"
    for idx in 0 1 2 3; do
      expected="${cols[$((idx + 2))]}"
      # economy: ONLY the opus/fable/custom column x bounded_execution cell becomes sonnet.
      if [ "$economy" = "1" ] && [ "$idx" = "1" ] && [ "$expected" = "opus" ]; then expected="sonnet"; fi
      got=$(resolve_cell "$repo" "m-$label-$n" "${TIERS[$idx]}" "${cols[1]}")
      assert_eq "$expected" "$got" "$label: parent '${cols[0]}' effort '${cols[1]}' tier ${TIERS[$idx]}"
    done
  done
}

test_quality_matrix_is_unchanged_when_unset_and_when_explicit() {
  export HARNESS_DISABLE_DAEMON=1
  local repo; repo=$(make_temp_repo)
  unset HARNESS_ROUTING_PROFILE
  run_matrix "$repo" "unset" 0
  HARNESS_ROUTING_PROFILE=quality run_matrix "$repo" "quality" 0
}

test_economy_changes_only_opus_column_bounded_execution() {
  export HARNESS_DISABLE_DAEMON=1
  local repo; repo=$(make_temp_repo)
  HARNESS_ROUTING_PROFILE=economy run_matrix "$repo" "economy" 1
}

test_profile_read_from_settings_env_and_shell_overrides_it() {
  export HARNESS_DISABLE_DAEMON=1
  local repo; repo=$(make_temp_repo)
  seed_parent_session "$repo" "s1" "claude-opus-5-5"
  unset HARNESS_ROUTING_PROFILE
  set_settings_env "$repo" HARNESS_ROUTING_PROFILE economy
  assert_eq "sonnet" "$(resolve_cell "$repo" s1 bounded_execution "")" "settings.json env economy applies"
  assert_eq "opus" "$(HARNESS_ROUTING_PROFILE=quality resolve_cell "$repo" s1 bounded_execution "")" "shell env overrides settings env"
}

test_economy_leaves_fixed_agents_canon_floor_and_upper_tiers_alone() {
  export HARNESS_DISABLE_DAEMON=1
  local repo out; repo=$(make_temp_repo)
  seed_parent_session "$repo" "s2" "claude-opus-5-5"
  export HARNESS_ROUTING_PROFILE=economy
  for t in security-reviewer pr-auditor; do
    out=$(agent_payload "$repo" "alps-cc-harness:$t" "Fixed $t" "Audit." "s2" | "$PRE_SUBAGENT_GUARD")
    assert_json_field "$out" ".hookSpecificOutput.updatedInput | has(\"model\")" "false" "$t stays inherit under economy"
  done
  seed_parent_session "$repo" "s2b" "claude-sonnet-5-5"
  out=$(agent_payload "$repo" "alps-cc-harness:pr-auditor" "Fixed sonnet PR" "Audit." "s2b" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "opus" "pr-auditor on sonnet parent stays opus under economy"
  # canon-auditor: bounded_execution is lifted to the multi_module floor (inherit on opus), never sonnet
  "$STAMP_GATE" dispatch --role "Canon Eco" --type "alps-cc-harness:canon-auditor" --tier bounded_execution --workspace "$repo" >/dev/null
  out=$(agent_payload "$repo" "alps-cc-harness:canon-auditor" "Canon Eco" "Verify." "s2" | "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput | has(\"model\")" "false" "canon-auditor floor unaffected by economy"
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.effort" "high" "canon-auditor effort floor unchanged"
  unset HARNESS_ROUTING_PROFILE
}

test_economy_keeps_effort_lock_unchanged() {
  export HARNESS_DISABLE_DAEMON=1
  local repo role out; repo=$(make_temp_repo)
  seed_parent_session "$repo" "s3" "claude-opus-5-5"
  role="Effort Lock"
  HARNESS_ROUTING_PROFILE=economy "$STAMP_GATE" dispatch --role "$role" --type general-purpose --tier bounded_execution --effort XHIGH --workspace "$repo" >/dev/null
  out=$(HARNESS_ROUTING_PROFILE=economy bash -c "$(declare -f agent_payload); agent_payload '$repo' general-purpose '$role' 'Do work.' s3 | '$PRE_SUBAGENT_GUARD'")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "sonnet" "economy locks model to sonnet"
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.effort" "xhigh" "effort remains xhigh"
  assert_contains "$(jq -r '.hookSpecificOutput.updatedInput.prompt' <<< "$out")" "[EFFORT_PROFILE: XHIGH" "effort header remains"
}

test_profile_is_reported_in_dispatch_guard_select_model_and_metrics() {
  export HARNESS_DISABLE_DAEMON=1
  local repo out sel reason; repo=$(make_temp_repo)
  seed_parent_session "$repo" "s4" "claude-opus-5-5"
  HARNESS_ROUTING_PROFILE=economy "$STAMP_GATE" dispatch --role "Report" --type general-purpose --tier bounded_execution --workspace "$repo" >/dev/null
  assert_eq "economy" "$(jq -r '.entries.Report.routingProfile' "$repo/.harness/state/"*/subagent-dispatch.json)" "dispatch entry records routingProfile"
  assert_eq "economy" "$(jq -r 'select(.routingProfile != null) | .routingProfile' "$repo/.harness/metrics.jsonl" | tail -1)" "metrics.jsonl records routingProfile"
  out=$(HARNESS_ROUTING_PROFILE=economy bash -c "$(declare -f agent_payload); agent_payload '$repo' general-purpose Report 'x' s4 | '$PRE_SUBAGENT_GUARD'")
  reason=$(jq -r '.hookSpecificOutput.permissionDecisionReason // ""' <<< "$out")
  assert_contains "$reason" "routing profile: economy" "guard output names the profile"
  sel=$(HARNESS_ROUTING_PROFILE=economy "$STAMP_GATE" select-model --tier bounded_execution --parent-model claude-opus-5-5 --workspace "$repo")
  assert_json_field "$sel" ".routingProfile" "economy" "select-model reports profile"
  assert_json_field "$sel" ".model" "sonnet" "select-model economy -> sonnet"
  sel=$("$STAMP_GATE" select-model --tier bounded_execution --parent-model claude-opus-5-5 --workspace "$repo")
  assert_json_field "$sel" ".routingProfile" "quality" "default profile is quality"
  assert_json_field "$sel" ".model" "opus" "select-model quality unchanged"
}

test_invalid_profile_is_rejected_loudly() {
  export HARNESS_DISABLE_DAEMON=1
  local repo out rc err; repo=$(make_temp_repo)
  seed_parent_session "$repo" "s5" "claude-opus-5-5"
  rc=0; err=$(HARNESS_ROUTING_PROFILE=cheap "$STAMP_GATE" dispatch --role "Bad" --type general-purpose --tier bounded_execution --workspace "$repo" 2>&1 >/dev/null) || rc=$?
  assert_eq "1" "$rc" "dispatch with invalid profile exits 1"
  assert_contains "$err" "HARNESS_ROUTING_PROFILE" "error names the variable"
  assert_contains "$err" "quality" "error lists valid values"
  rc=0; HARNESS_ROUTING_PROFILE=cheap "$STAMP_GATE" select-model --tier bounded_execution --parent-model opus --workspace "$repo" >/dev/null 2>&1 || rc=$?
  assert_eq "1" "$rc" "select-model with invalid profile exits 1"
  # Guard fails safe to quality but never silently.
  "$STAMP_GATE" dispatch --role "Bad Guard" --type general-purpose --tier bounded_execution --workspace "$repo" >/dev/null
  out=$(HARNESS_ROUTING_PROFILE=cheap bash -c "$(declare -f agent_payload); agent_payload '$repo' general-purpose 'Bad Guard' 'x' s5 | '$PRE_SUBAGENT_GUARD'")
  assert_json_field "$out" ".hookSpecificOutput.updatedInput.model" "opus" "invalid profile falls back to quality"
  assert_contains "$(jq -r '.hookSpecificOutput.permissionDecisionReason // ""' <<< "$out")" "invalid HARNESS_ROUTING_PROFILE" "guard warns about invalid value"
}

test_bash_python_parity_for_both_profiles() {
  # shellcheck source=/dev/null
  source "$COMMON_SH"
  local py='import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.resolve_subagent_model(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]))'
  local model tier effort profile
  for profile in quality economy; do
    for model in "claude-opus-5-5" "claude-sonnet-5-5" "opusplan" "claude-haiku-4-5" "fable" "enterprise-tuned-v1" ""; do
      for tier in "${TIERS[@]}"; do
        for effort in "" LOW XHIGH; do
          assert_eq "$(python3 -B -c "$py" "$REPO_ROOT/scripts/lib" "$model" "$tier" "$effort" "$profile")" \
            "$(harness_resolve_subagent_model "$model" "$tier" "$effort" "$profile")" \
            "parity profile=$profile model='$model' tier=$tier effort='$effort'"
        done
      done
    done
  done
}

test_doctor_and_session_start_show_profile() {
  export HARNESS_DISABLE_DAEMON=1
  local repo out; repo=$(make_temp_repo)
  set_settings_env "$repo" HARNESS_ROUTING_PROFILE economy
  out=$(cd "$repo" && "$REPO_ROOT/scripts/harness-doctor.sh" 2>&1 || true)
  assert_contains "$out" "Routing profile: economy" "doctor shows the profile"
  set_settings_env "$repo" HARNESS_ROUTING_PROFILE nope
  out=$(cd "$repo" && "$REPO_ROOT/scripts/harness-doctor.sh" 2>&1 || true)
  assert_contains "$out" "invalid HARNESS_ROUTING_PROFILE" "doctor flags an invalid profile"
}

run_tests
