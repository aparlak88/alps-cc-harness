#!/usr/bin/env bash
# Alps CC Harness - Master Test Suite Runner (Parallel + Bash 3.2 Compatible)
# Usage: bash tests/run-all.sh [--jobs N | -j N | --serial]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"

detect_cpus() {
  local n=""
  n=$(sysctl -n hw.ncpu 2>/dev/null || nproc 2>/dev/null || echo 4)
  if ! [[ "$n" =~ ^[0-9]+$ ]] || [ "$n" -lt 1 ]; then
    n=4
  fi
  echo "$n"
}

TOTAL_JOBS="${HARNESS_TEST_JOBS:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    -j|--jobs)
      if [ $# -lt 2 ]; then
        echo "Option $1 requires a numeric argument" >&2
        exit 2
      fi
      TOTAL_JOBS="$2"
      shift 2
      ;;
    --serial)
      TOTAL_JOBS=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--jobs N | -j N | --serial]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [ -z "$TOTAL_JOBS" ]; then
  TOTAL_JOBS="$(detect_cpus)"
fi
if ! [[ "$TOTAL_JOBS" =~ ^[0-9]+$ ]] || [ "$TOTAL_JOBS" -lt 1 ]; then
  TOTAL_JOBS=1
fi

# Split concurrency across suites and per-suite test functions
if [ "$TOTAL_JOBS" -eq 1 ]; then
  SUITE_JOBS=1
  FUNC_JOBS=1
elif [ "$TOTAL_JOBS" -le 3 ]; then
  SUITE_JOBS="$TOTAL_JOBS"
  FUNC_JOBS=1
elif [ "$TOTAL_JOBS" -le 6 ]; then
  SUITE_JOBS=3
  FUNC_JOBS=2
else
  SUITE_JOBS=4
  FUNC_JOBS=$(( (TOTAL_JOBS + SUITE_JOBS - 1) / SUITE_JOBS ))
  if [ "$FUNC_JOBS" -gt 4 ]; then
    FUNC_JOBS=4
  fi
fi

if [ -n "${HARNESS_TEST_FUNC_JOBS:-}" ]; then
  FUNC_JOBS="$HARNESS_TEST_FUNC_JOBS"
fi

test_files=()
for f in "$SCRIPT_DIR"/test-*.sh; do
  [ -f "$f" ] || continue
  [ "$(basename "$f")" = "test-helpers.sh" ] && continue
  test_files+=("$f")
done

if [ ${#test_files[@]} -eq 0 ]; then
  echo "No test suites found matching $SCRIPT_DIR/test-*.sh" >&2
  exit 1
fi

sorted_files=()
while IFS= read -r line; do
  [ -n "$line" ] && sorted_files+=("$line")
done < <(printf '%s\n' "${test_files[@]}" | sort)

start_ts=$(date +%s)
echo "=================================================="
echo " Alps CC Harness - Test Suite Runner"
echo " Found ${#sorted_files[@]} suite(s) | suite_jobs=$SUITE_JOBS func_jobs=$FUNC_JOBS"
echo "=================================================="

failed=0
total=${#sorted_files[@]}
passed=0

if [ "$SUITE_JOBS" -eq 1 ]; then
  for tf in "${sorted_files[@]}"; do
    rel_path="${tf#"$REPO_ROOT"/}"
    echo ""
    echo ">>> [SUITE] $rel_path"
    if HARNESS_TEST_FUNC_JOBS="$FUNC_JOBS" "${BASH:-bash}" "$tf"; then
      passed=$((passed + 1))
      echo ">>> [PASS] $rel_path"
    else
      failed=$((failed + 1))
      echo ">>> [FAIL] $rel_path" >&2
    fi
  done
else
  run_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-runall.XXXXXX")
  trap 'rm -rf "$run_dir" 2>/dev/null || true' EXIT INT TERM

  active_pids=()
  idx=0
  for tf in "${sorted_files[@]}"; do
    while [ ${#active_pids[@]} -ge "$SUITE_JOBS" ]; do
      next_pids=()
      for pid in "${active_pids[@]}"; do
        if kill -0 "$pid" 2>/dev/null; then
          next_pids+=("$pid")
        else
          wait "$pid" 2>/dev/null || true
        fi
      done
      active_pids=("${next_pids[@]+"${next_pids[@]}"}")
      if [ ${#active_pids[@]} -ge "$SUITE_JOBS" ]; then
        sleep 0.1
      fi
    done

    (
      s_start=$(date +%s)
      set +e
      HARNESS_TEST_FUNC_JOBS="$FUNC_JOBS" "${BASH:-bash}" "$tf" > "$run_dir/$idx.log" 2>&1
      rc=$?
      set -e
      s_end=$(date +%s)
      printf '%d\n' "$rc" > "$run_dir/$idx.rc"
      printf '%d\n' "$((s_end - s_start))" > "$run_dir/$idx.sec"
    ) &
    active_pids+=("$!")
    idx=$((idx + 1))
  done

  for pid in "${active_pids[@]+"${active_pids[@]}"}"; do
    wait "$pid" 2>/dev/null || true
  done

  i=0
  while [ "$i" -lt "$total" ]; do
    tf="${sorted_files[$i]}"
    rel_path="${tf#"$REPO_ROOT"/}"
    rc=1
    sec=0
    [ -f "$run_dir/$i.rc" ] && rc=$(cat "$run_dir/$i.rc")
    [ -f "$run_dir/$i.sec" ] && sec=$(cat "$run_dir/$i.sec")
    echo ""
    echo ">>> [SUITE] $rel_path (${sec}s)"
    if [ -f "$run_dir/$i.log" ]; then
      cat "$run_dir/$i.log"
    fi
    if [ "$rc" -eq 0 ]; then
      passed=$((passed + 1))
      echo ">>> [PASS] $rel_path (${sec}s)"
    else
      failed=$((failed + 1))
      echo ">>> [FAIL] $rel_path (${sec}s)" >&2
    fi
    i=$((i + 1))
  done
fi

end_ts=$(date +%s)
elapsed=$((end_ts - start_ts))
echo ""
echo "=================================================="
echo " Overall Result: $passed passed, $failed failed, $total total (${elapsed}s)"
echo "=================================================="

if [ "$failed" -gt 0 ]; then
  exit 1
fi
exit 0
