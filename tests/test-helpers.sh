#!/usr/bin/env bash
# Alps CC Harness - Shared POSIX Bash Test Helpers
set -euo pipefail

# Dynamic REPO_ROOT resolution (tests/ -> repo root)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export REPO_ROOT
export HARNESS_AUTO_START_DAEMON="${HARNESS_AUTO_START_DAEMON:-0}"
unset HARNESS_CONVERSATION_ID ANTIGRAVITY_CONVERSATION_ID ANTIGRAVITY_SOURCE_METADATA CLAUDE_PROJECT_DIR CLAUDE_EFFORT CLAUDE_CODE_EFFORT_LEVEL 2>/dev/null || true

_cleanup_harness_temp_dirs() {
  if [ -n "${_HARNESS_TEMP_TRACKER:-}" ] && [ -f "$_HARNESS_TEMP_TRACKER" ]; then
    while IFS= read -r d; do
      if [ -n "$d" ] && [ -d "$d" ]; then
        rm -rf "$d" 2>/dev/null || true
      fi
    done < "$_HARNESS_TEMP_TRACKER"
    rm -f "$_HARNESS_TEMP_TRACKER" 2>/dev/null || true
  fi
}

# Tracker file for temporary directories to clean up on exit across subshells (unexported)
if [ "${_HARNESS_TRACKER_PID:-}" != "$$" ]; then
  _HARNESS_TRACKER_PID="$$"
  _HARNESS_TEMP_TRACKER=$(mktemp "${TMPDIR:-/tmp}/harness-temp-tracker.XXXXXX")
  trap _cleanup_harness_temp_dirs EXIT INT TERM
fi

# Assert equality of two strings/values
assert_eq() {
  local expected="$1"
  local actual="$2"
  local msg="${3:-Values should be equal}"
  if [ "$expected" != "$actual" ]; then
    echo "  [FAIL] $msg" >&2
    echo "    Expected: '$expected'" >&2
    echo "    Actual:   '$actual'" >&2
    return 1
  fi
}

# Assert haystack contains needle
assert_contains() {
  local haystack="$1"
  local needle="$2"
  local msg="${3:-Expected string to contain needle}"
  if [[ "$haystack" != *"$needle"* ]]; then
    echo "  [FAIL] $msg" >&2
    echo "    Haystack: '$haystack'" >&2
    echo "    Needle:   '$needle'" >&2
    return 1
  fi
}

# Assert haystack does NOT contain needle
assert_not_contains() {
  local haystack="$1"
  local needle="$2"
  local msg="${3:-Expected string to not contain needle}"
  if [[ "$haystack" == *"$needle"* ]]; then
    echo "  [FAIL] $msg" >&2
    echo "    Haystack:   '$haystack'" >&2
    echo "    Not-Needle: '$needle'" >&2
    return 1
  fi
}

# Assert JSON field matches expected value using jq
assert_json_field() {
  local json_input="$1"
  local expr="$2"
  local expected="$3"
  local msg="${4:-JSON field assertion failed for expression: $expr}"
  local actual

  if [ -f "$json_input" ]; then
    actual=$(jq -r "$expr" "$json_input" 2>/dev/null || true)
  else
    actual=$(echo "$json_input" | jq -r "$expr" 2>/dev/null || true)
  fi

  if [ "$expected" != "$actual" ]; then
    echo "  [FAIL] $msg" >&2
    echo "    Expected: '$expected'" >&2
    echo "    Actual:   '$actual'" >&2
    return 1
  fi
}

# Print the PreToolUse permission decision of a hook output (argument or stdin); `{}` means allow
hook_decision() {
  if [ "$#" -gt 0 ]; then
    printf '%s' "$1" | jq -r '.hookSpecificOutput.permissionDecision // "allow"'
  else
    jq -r '.hookSpecificOutput.permissionDecision // "allow"'
  fi
}

# Enable the harness plugin at project scope in $1 (git-excluded so fixtures keep a clean status)
enable_harness_plugin() {
  local dir="$1"
  mkdir -p "$dir/.claude"
  printf '%s\n' '{"enabledPlugins":{"alps-cc-harness@alps-cc-harness":true}}' > "$dir/.claude/settings.json"
  if [ -d "$dir/.git" ]; then
    printf '.claude/\n' >> "$dir/.git/info/exclude"
  fi
}

# Create an isolated temporary git repo with git config preset, project-scope plugin enablement, and auto cleanup
make_temp_repo() {
  local tmp_dir
  tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-repo.XXXXXX")
  if [ -n "${_HARNESS_TEMP_TRACKER:-}" ] && [ -f "$_HARNESS_TEMP_TRACKER" ]; then
    echo "$tmp_dir" >> "$_HARNESS_TEMP_TRACKER"
  fi
  (
    cd "$tmp_dir"
    git init --quiet -b main 2>/dev/null || (git init --quiet && git checkout -b main --quiet)
    git config user.name "Harness Test"
    git config user.email "harness@test.local"
  )
  enable_harness_plugin "$tmp_dir"
  echo "$tmp_dir"
}

_should_skip_nonexec_mode_for_root() {
  if [ "$(id -u)" -eq 0 ]; then
    echo "SKIP: root (uid 0) bypasses non-executable file mode check" >&2
    return 0
  fi
  return 1
}

# Write a valid (skipped) mutation.json stamp bound to the current codeTreeSha (test fixture helper)
stamp_mutation_pass() {
  local ws="$1" slug sha dir
  slug="$(bash -c 'source "$1/scripts/hooks/common.sh"; harness_branch_slug "$2"' _ "$REPO_ROOT" "$ws")"
  sha="$("$REPO_ROOT/scripts/stamp-gate.sh" tree-sha --workspace "$ws")"
  dir="$ws/.harness/state/$slug"
  mkdir -p "$dir"
  jq -n --arg sha "$sha" '{status:"skipped",reason:"test fixture",codeTreeSha:$sha,score:null,mode:"skipped"}' > "$dir/mutation.json"
}

# Standard test runner: discovers and executes all test_* functions in caller script.
# Supports parallel execution via HARNESS_TEST_FUNC_JOBS (default: 4; set 1 for serial).
run_tests() {
  local pattern="${1:-test_}"
  local funcs=()
  while IFS= read -r fn; do
    [ -n "$fn" ] && funcs+=("$fn")
  done < <(compgen -A function "$pattern" || true)

  if [ ${#funcs[@]} -eq 0 ]; then
    echo "No tests found matching pattern '$pattern'" >&2
    return 1
  fi

  # Sort function names
  local sorted_funcs=()
  local fn_line
  while IFS= read -r fn_line; do
    [ -n "$fn_line" ] && sorted_funcs+=("$fn_line")
  done < <(printf '%s\n' "${funcs[@]}" | sort)
  funcs=("${sorted_funcs[@]}")

  local caller_name
  caller_name="$(basename "${BASH_SOURCE[1]:-$0}")"

  local func_jobs="${HARNESS_TEST_FUNC_JOBS:-4}"
  if ! [[ "$func_jobs" =~ ^[0-9]+$ ]] || [ "$func_jobs" -lt 1 ]; then
    func_jobs=1
  fi

  echo "=== Running ${#funcs[@]} tests in $caller_name (jobs=$func_jobs) ==="

  local passed=0
  local failed=0
  local total=${#funcs[@]}

  if [ "$func_jobs" -eq 1 ] || [ "$total" -eq 1 ]; then
    local fn output status
    for fn in "${funcs[@]}"; do
      printf "  %-55s " "$fn"
      set +e
      output=$( (set -euo pipefail; "$fn") 2>&1 )
      status=$?
      set -e

      if [ "$status" -eq 0 ]; then
        echo "PASS"
        passed=$((passed + 1))
        if [ -n "$output" ] && printf '%s\n' "$output" | grep -q 'SKIP:'; then
          printf '%s\n' "$output" | grep 'SKIP:' | sed 's/^/      /'
        fi
      else
        echo "FAIL"
        failed=$((failed + 1))
        if [ -n "$output" ]; then
          echo "$output" | sed 's/^/    /' >&2
        fi
      fi
    done
  else
    local res_dir
    res_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-func-res.XXXXXX")
    if [ -n "${_HARNESS_TEMP_TRACKER:-}" ] && [ -f "$_HARNESS_TEMP_TRACKER" ]; then
      echo "$res_dir" >> "$_HARNESS_TEMP_TRACKER"
    fi

    local active_pids=()
    local idx=0
    local fn
    for fn in "${funcs[@]}"; do
      # Throttle to func_jobs concurrent subshells (Bash 3.2 compatible, no wait -n)
      while [ ${#active_pids[@]} -ge "$func_jobs" ]; do
        local next_pids=()
        local pid
        for pid in "${active_pids[@]}"; do
          if kill -0 "$pid" 2>/dev/null; then
            next_pids+=("$pid")
          else
            wait "$pid" 2>/dev/null || true
          fi
        done
        active_pids=("${next_pids[@]+"${next_pids[@]}"}")
        if [ ${#active_pids[@]} -ge "$func_jobs" ]; then
          sleep 0.05
        fi
      done

      (
        # Isolate per-test temp dir tracker so parallel subshells never race on cleanup
        _HARNESS_TEMP_TRACKER=$(mktemp "${TMPDIR:-/tmp}/harness-temp-tracker.XXXXXX")
        trap _cleanup_harness_temp_dirs EXIT INT TERM
        set +e
        (set -euo pipefail; "$fn") > "$res_dir/$idx.out" 2>&1
        printf '%d\n' "$?" > "$res_dir/$idx.rc"
      ) &
      active_pids+=("$!")
      idx=$((idx + 1))
    done

    local pid
    for pid in "${active_pids[@]+"${active_pids[@]}"}"; do
      wait "$pid" 2>/dev/null || true
    done

    local i=0
    local status output
    while [ "$i" -lt "$total" ]; do
      fn="${funcs[$i]}"
      printf "  %-55s " "$fn"
      status=1
      if [ -f "$res_dir/$i.rc" ]; then
        status=$(cat "$res_dir/$i.rc")
      fi
      output=""
      if [ -f "$res_dir/$i.out" ]; then
        output=$(cat "$res_dir/$i.out")
      fi

      if [ "$status" -eq 0 ]; then
        echo "PASS"
        passed=$((passed + 1))
        if [ -n "$output" ] && printf '%s\n' "$output" | grep -q 'SKIP:'; then
          printf '%s\n' "$output" | grep 'SKIP:' | sed 's/^/      /'
        fi
      else
        echo "FAIL"
        failed=$((failed + 1))
        if [ -n "$output" ]; then
          echo "$output" | sed 's/^/    /' >&2
        fi
      fi
      i=$((i + 1))
    done
    rm -rf "$res_dir" 2>/dev/null || true
  fi

  echo "Summary ($caller_name): $passed passed, $failed failed, $total total"
  if [ "$failed" -gt 0 ]; then
    return 1
  fi
  return 0
}
