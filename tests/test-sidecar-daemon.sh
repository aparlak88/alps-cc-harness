#!/usr/bin/env bash
# Alps CC Harness - Background Daemon Sidecar Tests (test-sidecar-daemon.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"
# shellcheck source=/dev/null
source "$REPO_ROOT/scripts/hooks/common.sh"

SIDECAR_DIR="$REPO_ROOT/sidecars/harness-daemon"
SIDECAR_JSON="$SIDECAR_DIR/sidecar.json"
DAEMON_PY="$SIDECAR_DIR/daemon.py"
CORE_PY="$REPO_ROOT/scripts/lib/harness_core.py"

SESSION_START="$REPO_ROOT/scripts/hooks/session-start.sh"
PRE_EDIT_GUARD="$REPO_ROOT/scripts/hooks/pre-edit-guard.sh"
PRE_COMMAND_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"
POST_COMMAND_HOOKS="$REPO_ROOT/scripts/hooks/post-command-hooks.sh"
DOCTOR_SH="$REPO_ROOT/scripts/harness-doctor.sh"

_TD_PIDS=()
_TD_DIRS=()

_td_cleanup() {
  local p d
  for p in ${_TD_PIDS[@]+"${_TD_PIDS[@]}"}; do
    if [ -n "$p" ]; then
      kill "$p" 2>/dev/null || true
      wait "$p" 2>/dev/null || true
    fi
  done
  for d in ${_TD_DIRS[@]+"${_TD_DIRS[@]}"}; do
    if [ -n "$d" ] && [ -d "$d" ]; then
      rm -rf "$d" 2>/dev/null || true
    fi
  done
  _cleanup_harness_temp_dirs
}

_resolve_perf_budget_ms() {
  local default_ms="${1:-2000}"
  local budget_ms="${HARNESS_PERF_BUDGET_MS:-$default_ms}"
  case "$budget_ms" in
    ''|*[!0-9]*) budget_ms="$default_ms" ;;
  esac
  printf '%s\n' "$((10#$budget_ms))"
}

_assert_perf_budget_ms() {
  local elapsed_ms="$1"
  local default_ms="$2"
  local label="$3"
  case "$elapsed_ms" in
    ''|*[!0-9]*)
      echo "${label} produced non-numeric elapsed time '${elapsed_ms}'" >&2
      return 1
      ;;
  esac
  elapsed_ms=$((10#$elapsed_ms))
  local budget_ms
  budget_ms=$(_resolve_perf_budget_ms "$default_ms")
  if [ "$elapsed_ms" -ge "$budget_ms" ]; then
    echo "${label} took ${elapsed_ms}ms (budget=${budget_ms}ms)" >&2
    return 1
  fi
  return 0
}

_wait_for_socket_health() {
  local sock="$1"
  local max_tries="${2:-40}"
  local i=0
  while [ "$i" -lt "$max_tries" ]; do
    if [ -S "$sock" ] && curl -fsS --max-time 0.2 --unix-socket "$sock" "http://localhost/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.1
    i=$((i + 1))
  done
  return 1
}

_wait_for_file_jq() {
  local file="$1"
  local expr="$2"
  local max_tries="${3:-50}"
  local i=0
  while [ "$i" -lt "$max_tries" ]; do
    if [ -f "$file" ] && jq -e "$expr" "$file" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.1
    i=$((i + 1))
  done
  return 1
}

test_sidecar_manifest_schema_and_files() {
  [ -f "$SIDECAR_JSON" ] || { echo "Missing sidecar.json: $SIDECAR_JSON" >&2; return 1; }
  [ -x "$DAEMON_PY" ] || { echo "daemon.py missing or not executable: $DAEMON_PY" >&2; return 1; }
  [ -x "$CORE_PY" ] || { echo "harness_core.py missing or not executable: $CORE_PY" >&2; return 1; }

  jq -e '
    .command == "python3" and
    (.args | type == "array") and
    (.args == ["daemon.py"]) and
    .restart_policy == "always" and
    (.display_name | type == "string" and length > 0) and
    (.description | type == "string" and length > 0) and
    (.has_web_ui // false) == false
  ' "$SIDECAR_JSON" >/dev/null
}

test_daemon_lifecycle_health_permissions_and_standby() {
  trap _td_cleanup EXIT INT TERM
  local sock_dir data_dir sock_path dpid1 dpid2
  sock_dir=$(mktemp -d "/tmp/hd-t1.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d1.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  chmod 0755 "$sock_dir"
  touch "$sock_path"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid1=$!
  _TD_PIDS+=("$dpid1")

  _wait_for_socket_health "$sock_path" 50 || { echo "Primary daemon failed to become healthy" >&2; return 1; }

  local dir_perm sock_perm
  dir_perm=$(python3 -c 'import os,stat,sys; print(oct(stat.S_IMODE(os.stat(sys.argv[1]).st_mode)))' "$sock_dir")
  sock_perm=$(python3 -c 'import os,stat,sys; print(oct(stat.S_IMODE(os.stat(sys.argv[1]).st_mode)))' "$sock_path")
  assert_eq "0o700" "$dir_perm" "Daemon must harden 0755 socket dir to 0700"
  assert_eq "0o600" "$sock_perm" "Socket file must have 0600 permissions"

  local health_json http_404 http_400
  health_json=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health")
  assert_json_field "$health_json" ".status" "ok"
  assert_json_field "$health_json" ".pid" "$dpid1"
  http_404=$(curl -s -o /dev/null -w "%{http_code}" --unix-socket "$sock_path" "http://localhost/unknown")
  assert_eq "404" "$http_404" "Unknown GET route must return 404"
  http_400=$(curl -s -o /dev/null -w "%{http_code}" --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST -d '{bad' "http://localhost/event/graphify")
  assert_eq "400" "$http_400" "Malformed JSON POST must return 400"

  # I4: HTTP 413 oversized request, 400 non-numeric Content-Length, 400 non-object JSON body, and 404 unknown POST route
  DAEMON_SOCK_CHECK="$sock_path" python3 - << 'PYEOF'
import os, socket

sock_path = os.environ["DAEMON_SOCK_CHECK"]

def send_raw(req_bytes: bytes) -> tuple[int, str]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5.0)
        s.connect(sock_path)
        s.sendall(req_bytes)
        chunks = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
    resp = b"".join(chunks).decode("utf-8", errors="replace")
    status = int(resp.split(" ", 2)[1])
    return status, resp

st_413, _ = send_raw(
    b"POST /hook/pre-command HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2097153\r\nConnection: close\r\n\r\n"
)
assert st_413 == 413, f"Expected 413 for > MAX_REQUEST_BYTES, got {st_413}"

st_nan, _ = send_raw(
    b"POST /hook/pre-command HTTP/1.1\r\nHost: localhost\r\nContent-Length: notanumber\r\nConnection: close\r\n\r\n"
)
assert st_nan == 400, f"Expected 400 for non-numeric Content-Length, got {st_nan}"

st_arr, _ = send_raw(
    b"POST /hook/pre-command HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 5\r\nConnection: close\r\n\r\n[1,2]"
)
assert st_arr == 400, f"Expected 400 for non-object JSON array, got {st_arr}"

st_404, resp_404 = send_raw(
    b'POST /unknown-post-route HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 20\r\nConnection: close\r\n\r\n{"workspace":"/tmp"}'
)
assert st_404 == 404 and "not_found" in resp_404, (st_404, resp_404)
PYEOF

  # I5: Already-served socket under separate data_dir must be refused cleanly
  local alt_data_dir
  alt_data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d1-alt.XXXXXX")
  _TD_DIRS+=("$alt_data_dir")
  if HARNESS_DAEMON_SOCK="$sock_path" HARNESS_DAEMON_DATA_DIR="$alt_data_dir" HARNESS_SKIP_SHELL_PATH_SYNC="1" \
    python3 -B "$DAEMON_PY" >/dev/null 2>&1; then
    echo "Daemon must refuse starting when socket is already served by a live instance" >&2
    return 1
  fi

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_STANDBY_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid2=$!
  _TD_PIDS+=("$dpid2")

  # I6: Wait until dpid2 enters passive standby, kill PRIMARY first, and assert real failover to dpid2
  local sb_tries=0
  while [ "$sb_tries" -lt 40 ]; do
    if grep -q "waiting in passive standby" "$data_dir/daemon.log" 2>/dev/null; then
      break
    fi
    sleep 0.1
    sb_tries=$((sb_tries + 1))
  done
  grep -q "waiting in passive standby" "$data_dir/daemon.log" 2>/dev/null \
    || { echo "Secondary daemon did not enter passive standby" >&2; return 1; }
  kill -0 "$dpid2" 2>/dev/null || { echo "Secondary daemon must stay alive in passive standby" >&2; return 1; }

  kill -TERM "$dpid1" 2>/dev/null || true
  wait "$dpid1" 2>/dev/null || true

  local fo_tries=0 fo_pid=""
  while [ "$fo_tries" -lt 40 ]; do
    fo_pid=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" 2>/dev/null | jq -r '.pid // empty' || true)
    if [ "$fo_pid" = "$dpid2" ]; then
      break
    fi
    sleep 0.1
    fo_tries=$((fo_tries + 1))
  done
  assert_eq "$dpid2" "$fo_pid" "Standby daemon dpid2 must take over /health after primary dpid1 terminates"

  kill -TERM "$dpid2" 2>/dev/null || true
  wait "$dpid2" 2>/dev/null || true

  [ ! -S "$sock_path" ] || { echo "Socket file should be unlinked on graceful SIGTERM" >&2; return 1; }
  [ ! -f "$sock_dir/d.pid" ] || { echo "PID file should be removed on graceful SIGTERM" >&2; return 1; }

  # I5: Startup security refusals (symlink dir, symlink socket, over-long sun_path, foreign UID owner)
  local sec_base sym_dir_target sym_dir sym_sock_dir sym_sock_target long_dir
  sec_base=$(mktemp -d "/tmp/hd-sec.XXXXXX")
  _TD_DIRS+=("$sec_base")
  sym_dir_target="$sec_base/real_dir"
  mkdir -p "$sym_dir_target"
  sym_dir="$sec_base/sym_dir"
  ln -s "$sym_dir_target" "$sym_dir"
  if HARNESS_DAEMON_SOCK="$sym_dir/d.sock" HARNESS_DAEMON_DATA_DIR="$data_dir" HARNESS_SKIP_SHELL_PATH_SYNC="1" \
    python3 -B "$DAEMON_PY" >/dev/null 2>&1; then
    echo "Daemon must refuse symlinked socket directory" >&2
    return 1
  fi

  sym_sock_dir="$sec_base/real_sock_dir"
  mkdir -p "$sym_sock_dir" && chmod 0700 "$sym_sock_dir"
  sym_sock_target="$sec_base/evil.target"
  touch "$sym_sock_target"
  ln -s "$sym_sock_target" "$sym_sock_dir/d.sock"
  if HARNESS_DAEMON_SOCK="$sym_sock_dir/d.sock" HARNESS_DAEMON_DATA_DIR="$data_dir" HARNESS_SKIP_SHELL_PATH_SYNC="1" \
    python3 -B "$DAEMON_PY" >/dev/null 2>&1; then
    echo "Daemon must refuse symlinked socket file" >&2
    return 1
  fi

  long_dir="/tmp/hd-long-$(python3 -c 'print("x"*110)')"
  local long_err
  long_err=$(HARNESS_DAEMON_SOCK="$long_dir/d.sock" HARNESS_DAEMON_DATA_DIR="$data_dir" HARNESS_SKIP_SHELL_PATH_SYNC="1" \
    python3 -B "$DAEMON_PY" 2>&1 || true)
  assert_contains "$long_err" "sun_path limit" "Over-long socket path must fail with explicit sun_path limit guard"
  if HARNESS_DAEMON_SOCK="$long_dir/d.sock" HARNESS_DAEMON_DATA_DIR="$data_dir" HARNESS_SKIP_SHELL_PATH_SYNC="1" \
    python3 -B "$DAEMON_PY" >/dev/null 2>&1; then
    echo "Daemon must refuse over-long Unix socket path on Darwin/Linux" >&2
    return 1
  fi

  PYTHONPATH="$REPO_ROOT/sidecars/harness-daemon" python3 - << 'PYEOF'
import errno, pathlib, socket, sys, tempfile
import daemon

def check(cond, msg):
    if not cond:
        raise AssertionError(msg)

check(daemon.UNIX_PATH_MAX_DARWIN == 104, f"Expected 104, got {daemon.UNIX_PATH_MAX_DARWIN}")
check(daemon.UNIX_PATH_MAX_LINUX == 108, f"Expected 108, got {daemon.UNIX_PATH_MAX_LINUX}")

orig_platform = sys.platform
try:
    for plat, limit in (("darwin", 104), ("linux", 108)):
        sys.platform = plat
        with tempfile.TemporaryDirectory(dir="/tmp") as td:
            suffix = "/d.sock"
            base = len(td) + 1 + len(suffix)
            # Exact boundary (limit bytes): must fail with ValueError("... sun_path limit ...")
            bad_pad = "a" * (limit - base)
            bad_sock = pathlib.Path(td) / bad_pad / "d.sock"
            check(len(str(bad_sock).encode("utf-8")) == limit, "bad_sock byte length mismatch")
            try:
                daemon.validate_and_prepare_socket_dir(bad_sock)
                raise AssertionError(f"Expected ValueError at exact {limit}-byte boundary on {plat}")
            except ValueError as exc:
                check(f"{plat} {limit}-byte sun_path limit ({limit} bytes)" in str(exc), f"Unexpected ValueError message: {exc}")

            # One byte below limit (limit - 1 bytes): must pass length check
            ok_pad = "b" * (limit - 1 - base)
            ok_sock = pathlib.Path(td) / ok_pad / "d.sock"
            check(len(str(ok_sock).encode("utf-8")) == limit - 1, "ok_sock byte length mismatch")
            daemon.validate_and_prepare_socket_dir(ok_sock)

            # Multibyte UTF-8 path: char length < limit while UTF-8 byte length == limit must fail
            rem = limit - base
            mb_pad = ("\u00e9" * (rem // 2)) + ("a" * (rem % 2))
            mb_sock = pathlib.Path(td) / mb_pad / "d.sock"
            check(len(str(mb_sock)) < limit, f"Expected char len < {limit}, got {len(str(mb_sock))}")
            check(len(str(mb_sock).encode("utf-8")) == limit, "mb_sock byte length mismatch")
            try:
                daemon.validate_and_prepare_socket_dir(mb_sock)
                raise AssertionError(f"Expected ValueError for multibyte UTF-8 {limit}-byte socket on {plat}")
            except ValueError as exc:
                check(f"{plat} {limit}-byte sun_path limit ({limit} bytes)" in str(exc), f"Unexpected ValueError message: {exc}")
finally:
    sys.platform = orig_platform

# Cross-check constants against host AF_UNIX sun_path pre-check / kernel bind() behavior
if orig_platform == "darwin" or orig_platform.startswith("linux"):
    host_limit = daemon.UNIX_PATH_MAX_DARWIN if orig_platform == "darwin" else daemon.UNIX_PATH_MAX_LINUX
    with tempfile.TemporaryDirectory(dir="/tmp") as td:
        suffix = "/k.sock"
        base = len(td.encode("utf-8")) + 1 + len(suffix.encode("utf-8"))
        ok_sock = pathlib.Path(td) / ("k" * (host_limit - 1 - base)) / "k.sock"
        ok_sock.parent.mkdir(parents=True, exist_ok=True)
        check(len(str(ok_sock).encode("utf-8")) == host_limit - 1, "kernel ok_sock byte length mismatch")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(ok_sock))
        finally:
            srv.close()

        bad_sock = pathlib.Path(td) / ("k" * (host_limit - base)) / "k.sock"
        bad_sock.parent.mkdir(parents=True, exist_ok=True)
        check(len(str(bad_sock).encode("utf-8")) == host_limit, "kernel bad_sock byte length mismatch")
        srv_bad = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            try:
                srv_bad.bind(str(bad_sock))
                raise AssertionError(f"Host unexpectedly allowed {host_limit}-byte AF_UNIX bind on {orig_platform}")
            except OSError as exc:
                if "too long" not in str(exc).lower() and exc.errno != errno.ENAMETOOLONG:
                    raise AssertionError(f"Expected AF_UNIX path-too-long OSError, got {exc!r}")
        finally:
            srv_bad.close()
PYEOF

  # Verify HARNESS_PERF_BUDGET_MS defaults/fallbacks, gate helper, and root uid 0 SKIP polarity
  assert_eq "2000" "$( (unset HARNESS_PERF_BUDGET_MS; _resolve_perf_budget_ms) )" "Unset HARNESS_PERF_BUDGET_MS must default to 2000"
  assert_eq "500" "$( (unset HARNESS_PERF_BUDGET_MS; _resolve_perf_budget_ms 500) )" "Unset HARNESS_PERF_BUDGET_MS must honor custom fallback default 500"
  assert_eq "2000" "$(HARNESS_PERF_BUDGET_MS="" _resolve_perf_budget_ms)" "Empty HARNESS_PERF_BUDGET_MS must fall back to 2000"
  assert_eq "500" "$(HARNESS_PERF_BUDGET_MS="" _resolve_perf_budget_ms 500)" "Empty HARNESS_PERF_BUDGET_MS must fall back to custom default 500"
  assert_eq "2000" "$(HARNESS_PERF_BUDGET_MS="invalid" _resolve_perf_budget_ms)" "Non-numeric HARNESS_PERF_BUDGET_MS must fall back to 2000"
  assert_eq "500" "$(HARNESS_PERF_BUDGET_MS="invalid" _resolve_perf_budget_ms 500)" "Non-numeric HARNESS_PERF_BUDGET_MS must fall back to custom default 500"
  assert_eq "5000" "$(HARNESS_PERF_BUDGET_MS="5000" _resolve_perf_budget_ms)" "Valid numeric HARNESS_PERF_BUDGET_MS must be honored"
  assert_eq "5000" "$(HARNESS_PERF_BUDGET_MS="5000" _resolve_perf_budget_ms 500)" "Valid numeric HARNESS_PERF_BUDGET_MS must override custom fallback default 500"
  assert_eq "800" "$(HARNESS_PERF_BUDGET_MS="0800" _resolve_perf_budget_ms)" "Leading-zero HARNESS_PERF_BUDGET_MS must normalize to base-10 (not octal)"
  HARNESS_PERF_BUDGET_MS="0800" _assert_perf_budget_ms 799 500 "hook" || { echo "799ms must pass base-10 0800ms budget" >&2; return 1; }
  (unset HARNESS_PERF_BUDGET_MS; _assert_perf_budget_ms 499 500 "hook") || { echo "499ms must pass 500ms default budget" >&2; return 1; }
  if (unset HARNESS_PERF_BUDGET_MS; _assert_perf_budget_ms 500 500 "hook" >/dev/null 2>&1); then
    echo "500ms must fail 500ms default budget" >&2
    return 1
  fi
  HARNESS_PERF_BUDGET_MS="5000" _assert_perf_budget_ms 600 500 "hook" || { echo "600ms must pass when HARNESS_PERF_BUDGET_MS=5000" >&2; return 1; }
  if HARNESS_PERF_BUDGET_MS="invalid" _assert_perf_budget_ms 500 500 "hook" >/dev/null 2>&1; then
    echo "500ms must fail when HARNESS_PERF_BUDGET_MS=invalid falls back to 500ms" >&2
    return 1
  fi
  if _assert_perf_budget_ms "" 500 "hook" >/dev/null 2>&1 || _assert_perf_budget_ms "abc" 500 "hook" >/dev/null 2>&1; then
    echo "Non-numeric/empty elapsed_ms must fail closed in _assert_perf_budget_ms" >&2
    return 1
  fi

  # Verify call-site wiring for perf budget and shared root skip guard across test suites (anchored to prevent self-match)
  assert_eq "1" "$(grep -cE '^[[:space:]]+_assert_perf_budget_ms "\$t_ms" 500 "post-command-hooks" \|\| return 1$' "$REPO_ROOT/tests/test-sidecar-daemon.sh")" \
    "test-sidecar-daemon.sh must call _assert_perf_budget_ms 500 at post-command-hooks site"
  assert_eq "1" "$(grep -cE '^[[:space:]]+_assert_perf_budget_ms "\$t_ms" 2000 "session-start with daemon auto-start \(possible FD pipe block\)" \|\| return 1$' "$REPO_ROOT/tests/test-sidecar-daemon.sh")" \
    "test-sidecar-daemon.sh must call _assert_perf_budget_ms 2000 at session-start site"
  assert_eq "0" "$(grep -cE '^[[:space:]]+if \[ "\$t_ms" -ge ' "$REPO_ROOT/tests/test-sidecar-daemon.sh" || true)" \
    "test-sidecar-daemon.sh must not regress to inline t_ms -ge threshold checks"
  # Positive control: regex must detect the canonical quoted id -u == 0 guard in test-helpers.sh, and find 0 inline duplicates in suites
  local id_guard_re='\[[[:space:]]*"?(\$\(id -u\)|\$(\{)?EUID(\})?)"?[[:space:]]*(-eq|=|==)[[:space:]]*"?0'
  assert_eq "1" "$(grep -cE "$id_guard_re" "$REPO_ROOT/tests/test-helpers.sh")" "Positive control: id-guard regex must match canonical test-helpers.sh guard"
  assert_eq "0" "$(grep -cE "$id_guard_re" "$REPO_ROOT/tests/test-sidecar-daemon.sh" || true)" "test-sidecar-daemon.sh must not duplicate inline id -u or EUID checks"
  assert_eq "0" "$(grep -cE "$id_guard_re" "$REPO_ROOT/tests/test-stamp-and-common.sh" || true)" "test-stamp-and-common.sh must not duplicate inline id -u or EUID checks"

  python3 - "$REPO_ROOT/tests/test-sidecar-daemon.sh" "$REPO_ROOT/tests/test-stamp-and-common.sh" << 'PYEOF'
import re
import sys
from pathlib import Path

expectations = [
    (
        Path(sys.argv[1]),
        [("chmod 0644 \"$mock_graphify\"", "http://localhost/event/graphify", "fail-exec", "return 1")],
    ),
    (
        Path(sys.argv[2]),
        [
            (".agent/skills/impeccable/scripts/impeccable", "$STAMP_GATE", "--verdict PASS", "return 1"),
        ],
    ),
]
for path, site_markers in expectations:
    lines = path.read_text(encoding="utf-8").splitlines()
    found = 0
    for idx, line in enumerate(lines):
        m = re.match(r"^(\s*)if _should_skip_nonexec_mode_for_root;\s*then\s*$", line)
        if m:
            if found >= len(site_markers):
                raise AssertionError(f"{path}: unexpected extra _should_skip_nonexec_mode_for_root guard at line {idx+1}")
            indent = m.group(1)
            then_line = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
            else_line = lines[idx + 2].strip() if idx + 2 < len(lines) else ""
            if then_line != ":":
                raise AssertionError(f"{path}:{idx+2} expected ':' pass-through in root-skip then branch, got {then_line!r}")
            if else_line != "else":
                raise AssertionError(f"{path}:{idx+3} expected 'else' branch, got {else_line!r}")
            else_lines = []
            fi_found = False
            for j in range(idx + 3, min(len(lines), idx + 35)):
                if lines[j] == f"{indent}fi":
                    fi_found = True
                    break
                else_lines.append(lines[j])
            if not fi_found:
                raise AssertionError(f"{path}:{idx+1} matching '{indent}fi' not found within 35 lines")
            else_block = "\n".join(else_lines)
            required = site_markers[found]
            if not all(mk in else_block for mk in required):
                raise AssertionError(f"{path}:{idx+4} else branch missing required markers {required}")
            found += 1
    if found != len(site_markers):
        raise AssertionError(f"{path}: expected {len(site_markers)} _should_skip_nonexec_mode_for_root guards, found {found}")
PYEOF

  local fake_id_dir skip_out skip_rc=0 nonroot_dir nonroot_out nonroot_rc=0
  fake_id_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-fakeid.XXXXXX")
  nonroot_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-nonroot.XXXXXX")
  _TD_DIRS+=("$fake_id_dir" "$nonroot_dir")
  printf '#!/usr/bin/env bash\necho 0\n' > "$fake_id_dir/id"
  printf '#!/usr/bin/env bash\necho 1000\n' > "$nonroot_dir/id"
  chmod +x "$fake_id_dir/id" "$nonroot_dir/id"
  skip_out=$(
    PATH="$fake_id_dir:$PATH"
    _should_skip_nonexec_mode_for_root 2>&1
  ) || skip_rc=$?
  assert_eq "0" "$skip_rc" "Root uid 0 guard must return 0 when uid == 0"
  assert_contains "$skip_out" "SKIP: root (uid 0)" "Root uid 0 guard must emit SKIP message"

  nonroot_out=$(
    PATH="$nonroot_dir:$PATH"
    _should_skip_nonexec_mode_for_root 2>&1
  ) || nonroot_rc=$?
  assert_eq "1" "$nonroot_rc" "Root uid 0 guard must return 1 when uid != 0"
  assert_eq "" "$nonroot_out" "Root uid 0 guard must emit nothing when uid != 0"

  SEC_DIR="$sym_sock_dir" PYTHONPATH="$REPO_ROOT/sidecars/harness-daemon" python3 - << 'PYEOF'
import os, pathlib, types
import daemon

orig_lstat = pathlib.Path.lstat
def fake_lstat(self):
    res = orig_lstat(self)
    return types.SimpleNamespace(st_mode=res.st_mode, st_uid=os.getuid() + 1)

pathlib.Path.lstat = fake_lstat
try:
    try:
        daemon.validate_and_prepare_socket_dir(pathlib.Path(os.environ["SEC_DIR"]) / "d.sock")
        raise AssertionError("Expected PermissionError for foreign UID socket dir")
    except PermissionError:
        pass
finally:
    pathlib.Path.lstat = orig_lstat
PYEOF

  # I2: Stale-socket recovery on startup + foreign-UID socket file, lstat OSError, and unlink OSError
  local stale_sdir stale_ddir stale_sock spid
  stale_sdir=$(mktemp -d "/tmp/hd-stale.XXXXXX")
  stale_ddir=$(mktemp -d "${TMPDIR:-/tmp}/hd-stale-d.XXXXXX")
  _TD_DIRS+=("$stale_sdir" "$stale_ddir")
  stale_sock="$stale_sdir/d.sock"
  chmod 0700 "$stale_sdir"
  STALE_SOCK="$stale_sock" python3 - << 'PYEOF'
import os, socket
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(os.environ["STALE_SOCK"])
s.close()
PYEOF
  [ -S "$stale_sock" ] || { echo "Expected leftover stale socket before daemon start" >&2; return 1; }

  HARNESS_DAEMON_SOCK="$stale_sock" \
  HARNESS_DAEMON_DATA_DIR="$stale_ddir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  spid=$!
  _TD_PIDS+=("$spid")
  _wait_for_socket_health "$stale_sock" 50 || { echo "Daemon did not recover from stale socket" >&2; return 1; }
  grep -q "Removed stale Unix socket" "$stale_ddir/daemon.log" || {
    echo "Expected 'Removed stale Unix socket' log entry" >&2
    return 1
  }
  kill -TERM "$spid" 2>/dev/null || true
  wait "$spid" 2>/dev/null || true

  STALE_BASE="$stale_sdir" STALE_DD="$stale_ddir" PYTHONPATH="$REPO_ROOT/sidecars/harness-daemon" python3 - << 'PYEOF'
import os, pathlib, socket, types
import daemon

sdir = pathlib.Path(os.environ["STALE_BASE"])
ddir = pathlib.Path(os.environ["STALE_DD"])

def make_dead_sock(name: str) -> pathlib.Path:
    sp = sdir / name
    if sp.exists() or sp.is_symlink():
        sp.unlink()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(sp))
    s.close()
    return sp

sp1 = make_dead_sock("foreign.sock")
sp2 = make_dead_sock("stat-err.sock")
sp3 = make_dead_sock("unlink-err.sock")

orig_env = {k: os.environ.get(k) for k in ("HARNESS_DAEMON_SOCK", "HARNESS_DAEMON_DATA_DIR", "HARNESS_SKIP_SHELL_PATH_SYNC")}
orig_lstat = pathlib.Path.lstat
orig_unlink = pathlib.Path.unlink
try:
    os.environ["HARNESS_DAEMON_DATA_DIR"] = str(ddir)
    os.environ["HARNESS_SKIP_SHELL_PATH_SYNC"] = "1"

    # 1. Foreign-UID socket file -> exit 1 + log
    os.environ["HARNESS_DAEMON_SOCK"] = str(sp1)
    def fake_lstat_uid(self):
        res = orig_lstat(self)
        if self == sp1:
            return types.SimpleNamespace(st_mode=res.st_mode, st_uid=os.getuid() + 1)
        return res
    pathlib.Path.lstat = fake_lstat_uid
    assert daemon.run_daemon() == 1
    assert "Refusing socket not owned by UID" in (ddir / "daemon.log").read_text(encoding="utf-8")

    # 2. Socket lstat OSError -> exit 1 + log
    os.environ["HARNESS_DAEMON_SOCK"] = str(sp2)
    def fake_lstat_err(self):
        if self == sp2:
            raise OSError("mock socket stat failure")
        return orig_lstat(self)
    pathlib.Path.lstat = fake_lstat_err
    assert daemon.run_daemon() == 1
    assert "Cannot stat socket" in (ddir / "daemon.log").read_text(encoding="utf-8")
    pathlib.Path.lstat = orig_lstat

    # 3. Socket unlink OSError -> exit 1 + log
    os.environ["HARNESS_DAEMON_SOCK"] = str(sp3)
    def fake_unlink_err(self, missing_ok=False):
        if self == sp3:
            raise PermissionError("mock socket unlink failure")
        return orig_unlink(self, missing_ok=missing_ok)
    pathlib.Path.unlink = fake_unlink_err
    assert daemon.run_daemon() == 1
    assert "Cannot unlink stale socket" in (ddir / "daemon.log").read_text(encoding="utf-8")
finally:
    pathlib.Path.lstat = orig_lstat
    pathlib.Path.unlink = orig_unlink
    for k, v in orig_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
PYEOF
}

test_daemon_on_vs_off_hook_parity() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t2.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d2.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  local p_start p_edit_main p_edit_angular p_pkg_deny
  p_start=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], modelName: "Orchestrator (Neon)"}')
  p_edit_main=$(jq -nc --arg ws "$repo" --arg path "$repo/src/App.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "export const x = 1;"}}}')
  p_pkg_deny=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "npm install left-pad"}}}')

  local on_start off_start on_edit off_edit on_pkg off_pkg
  on_start=$(printf '%s' "$p_start" | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START")
  off_start=$(printf '%s' "$p_start" | HARNESS_DISABLE_DAEMON=1 "$SESSION_START")
  assert_contains "$(printf '%s' "$on_start" | jq -r '.injectSteps[0].systemMessage.systemMessage')" "Active Git Branch: main"
  assert_contains "$(printf '%s' "$off_start" | jq -r '.injectSteps[0].systemMessage.systemMessage')" "Active Git Branch: main"

  on_edit=$(printf '%s' "$p_edit_main" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  off_edit=$(printf '%s' "$p_edit_main" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$on_edit" ".decision" "deny"
  assert_json_field "$off_edit" ".decision" "deny"

  git -C "$repo" checkout -b "feat/parity" --quiet
  p_edit_angular=$(jq -nc --arg ws "$repo" --arg path "$repo/src/App.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "this.sanitizer.bypassSecurityTrustHtml(x);"}}}')
  local on_ang off_ang
  on_ang=$(printf '%s' "$p_edit_angular" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  off_ang=$(printf '%s' "$p_edit_angular" | HARNESS_DISABLE_DAEMON=1 "$PRE_EDIT_GUARD")
  assert_json_field "$on_ang" ".decision" "force_ask"
  assert_json_field "$off_ang" ".decision" "force_ask"

  on_pkg=$(printf '%s' "$p_pkg_deny" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  off_pkg=$(printf '%s' "$p_pkg_deny" | HARNESS_DISABLE_DAEMON=1 "$PRE_COMMAND_GUARD")
  assert_json_field "$on_pkg" ".decision" "deny"
  assert_json_field "$off_pkg" ".decision" "deny"
}

test_fail_closed_fallback_on_timeout_and_corrupt_socket() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir sock_hang sock_bad pid_hang pid_bad
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t3.XXXXXX")
  _TD_DIRS+=("$sock_dir")
  sock_hang="$sock_dir/hang.sock"
  sock_bad="$sock_dir/bad.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  python3 -B -c '
import os, socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(sys.argv[1])
os.chmod(sys.argv[1], 0o600)
s.listen(8)
while True:
    conn, _ = s.accept()
    time.sleep(4.0)
    conn.close()
' "$sock_hang" >/dev/null 2>&1 &
  pid_hang=$!
  _TD_PIDS+=("$pid_hang")

  python3 -B -c '
import os, socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(sys.argv[1])
os.chmod(sys.argv[1], 0o600)
s.listen(8)
while True:
    conn, _ = s.accept()
    conn.recv(4096)
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 23\r\nConnection: close\r\n\r\n{\"decision\":\"allow_bad\"}")
    conn.close()
' "$sock_bad" >/dev/null 2>&1 &
  pid_bad=$!
  _TD_PIDS+=("$pid_bad")

  local i=0
  while [ "$i" -lt 30 ] && { [ ! -S "$sock_hang" ] || [ ! -S "$sock_bad" ]; }; do
    sleep 0.05
    i=$((i + 1))
  done
  [ -S "$sock_hang" ] && [ -S "$sock_bad" ] || { echo "Mock hang/bad sockets did not bind in time" >&2; return 1; }

  local p_edit_main p_pkg p_start
  p_edit_main=$(jq -nc --arg ws "$repo" --arg path "$repo/src/Bad.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "export const a = 1;"}}}')
  p_pkg=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "npm install lodash"}}}')
  p_start=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}')

  local out1_timed elapsed_hang_ms out1 out2 out3 out4
  out1_timed=$(HARNESS_DAEMON_SOCK="$sock_hang" HARNESS_DAEMON_TIMEOUT_SEC="0.15" python3 -B -c 'import subprocess, sys, time
t0 = time.monotonic()
p = subprocess.run([sys.argv[1]], input=sys.argv[2], text=True, capture_output=True)
ms = int((time.monotonic() - t0) * 1000)
if p.returncode != 0:
    sys.stderr.write(p.stderr)
    sys.exit(p.returncode)
print(f"{ms}\n{p.stdout}")
' "$PRE_EDIT_GUARD" "$p_edit_main")
  elapsed_hang_ms=$(printf '%s\n' "$out1_timed" | head -n 1)
  out1=$(printf '%s\n' "$out1_timed" | tail -n +2)
  [ "$elapsed_hang_ms" -lt 2000 ] || { echo "Hang socket timed out too slowly (${elapsed_hang_ms}ms >= 2000ms), curl max-time not honored" >&2; return 1; }
  assert_json_field "$out1" ".decision" "deny" "Hanging daemon must fail closed via local pre-edit fallback"

  out2=$(printf '%s' "$p_pkg" | HARNESS_DAEMON_SOCK="$sock_bad" HARNESS_DAEMON_TIMEOUT_SEC="0.15" "$PRE_COMMAND_GUARD")
  assert_json_field "$out2" ".decision" "deny" "Corrupt daemon response must fail closed via local pre-command fallback"

  out3=$(printf '%s' "$p_start" | HARNESS_DAEMON_SOCK="$sock_bad" HARNESS_DAEMON_TIMEOUT_SEC="0.15" "$SESSION_START")
  assert_contains "$(printf '%s' "$out3" | jq -r '.injectSteps[0].systemMessage.systemMessage')" "Active Git Branch: main"

  out4=$(printf '%s' "$p_pkg" | HARNESS_DAEMON_SOCK="$sock_dir/missing.sock" "$PRE_COMMAND_GUARD")
  assert_json_field "$out4" ".decision" "deny"
}

test_async_graphify_queue_and_coalescing() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t4.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d4.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  mkdir -p "$repo/graphify-out"

  local call_log started1 release1 active_flag count_file mock_graphify
  call_log="$repo/.mock-graphify-calls.log"
  started1="$repo/.mock-graphify.started1"
  release1="$repo/.mock-graphify.release1"
  active_flag="$repo/.mock-graphify.active"
  count_file="$repo/.mock-graphify.count"
  mock_graphify="$repo/mock-graphify.sh"
  cat << EOF > "$mock_graphify"
#!/usr/bin/env bash
if [ -f "$active_flag" ]; then
  echo "OVERLAP" >> "$call_log"
fi
touch "$active_flag"
n=0
if [ -f "$count_file" ]; then
  n=\$(cat "$count_file")
fi
n=\$((n + 1))
echo "\$n" > "$count_file"
echo "START:\$n" >> "$call_log"
if [ "\$n" -eq 1 ]; then
  touch "$started1"
  tries=0
  while [ ! -f "$release1" ] && [ "\$tries" -lt 80 ]; do
    sleep 0.05
    tries=\$((tries + 1))
  done
fi
rm -f "$active_flag"
echo "END:\$n" >> "$call_log"
EOF
  chmod +x "$mock_graphify"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  HARNESS_GRAPHIFY_DEBOUNCE_SEC="0.15" \
  HARNESS_GRAPHIFY_BIN="$mock_graphify" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  local p_merge t_ms
  p_merge=$(jq -nc --arg ws "$repo" --arg cmd "gh pr merge --squash" \
    '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: $cmd}}, toolOutput: {output: "Merged"}}')

  t_ms=$(HARNESS_DAEMON_SOCK="$sock_path" python3 -B -c 'import time, subprocess, sys
t0 = time.monotonic()
proc = subprocess.run([sys.argv[1]], input=sys.argv[2], text=True, capture_output=True)
dt = int((time.monotonic() - t0) * 1000)
if proc.returncode != 0 or proc.stdout.strip() != "{}":
    sys.exit(1)
print(dt)
' "$POST_COMMAND_HOOKS" "$p_merge") || { echo "post-command-hooks failed" >&2; return 1; }

  _assert_perf_budget_ms "$t_ms" 500 "post-command-hooks" || return 1

  # Wait until run 1 is actively running behind release1
  local tries_s=0
  while [ ! -f "$started1" ] && [ "$tries_s" -lt 50 ]; do
    sleep 0.05
    tries_s=$((tries_s + 1))
  done
  [ -f "$started1" ] || { echo "Graphify run 1 did not start behind barrier" >&2; return 1; }

  # Send two bursts while run 1 is still executing
  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws, reason: "burst1"}')" \
    "http://localhost/event/graphify" >/dev/null
  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws, reason: "burst2"}')" \
    "http://localhost/event/graphify" >/dev/null

  # Wait for >= 3 watcherCycles while run 1 holds release1 -> single-flight must keep START == 1
  local c0 cur_cyc w_steps=0
  c0=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.watcherCycles // 0')
  while [ "$w_steps" -lt 40 ]; do
    sleep 0.1
    w_steps=$((w_steps + 1))
    cur_cyc=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.watcherCycles // 0')
    [ "$cur_cyc" -ge $((c0 + 3)) ] && break
  done
  [ "$cur_cyc" -ge $((c0 + 3)) ] || { echo "Expected >= 3 watcherCycles during graphify barrier" >&2; return 1; }
  assert_eq "1" "$(grep -c '^START:' "$call_log" || true)" "Single-flight must not start a concurrent graphify run while run 1 is active"

  # Release run 1 -> bursts must coalesce into exactly 1 rerun (total START == 2, END == 2, OVERLAP == 0)
  touch "$release1"
  _wait_for_file_jq "$repo/.harness/cache/graphify-status.json" '.state == "succeeded"' 60 || {
    echo "graphify-status.json did not reach succeeded" >&2
    return 1
  }
  local e_tries=0
  while [ "$(grep -c '^END:' "$call_log" || true)" -lt 2 ] && [ "$e_tries" -lt 40 ]; do
    sleep 0.05
    e_tries=$((e_tries + 1))
  done

  assert_eq "2" "$(grep -c '^START:' "$call_log" || true)" "Expected 1 initial run + 1 coalesced rerun"
  assert_eq "2" "$(grep -c '^END:' "$call_log" || true)" "Expected 2 completed runs"
  assert_eq "0" "$(grep -c '^OVERLAP' "$call_log" || true)" "Single-flight runs must never overlap"

  # I5: Non-zero exit and non-executable binary failure paths for graphify
  cat << 'EOF' > "$mock_graphify"
#!/usr/bin/env bash
echo "boom-42" >&2
exit 42
EOF
  chmod +x "$mock_graphify"
  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws, reason: "fail-rc"}')" \
    "http://localhost/event/graphify" >/dev/null
  _wait_for_file_jq "$repo/.harness/cache/graphify-status.json" '.reason == "fail-rc" and .state == "failed" and .exitCode == 42' 60 || {
    echo "Expected failed state with exitCode 42 on non-zero graphify mock" >&2
    return 1
  }
  grep -q "boom-42" "$repo/.harness/logs/graphify-hook.log" || {
    echo "Expected boom-42 output in graphify-hook.log" >&2
    return 1
  }

  if _should_skip_nonexec_mode_for_root; then
    :
  else
    chmod 0644 "$mock_graphify"
    curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
      --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws, reason: "fail-exec"}')" \
      "http://localhost/event/graphify" >/dev/null
    _wait_for_file_jq "$repo/.harness/cache/graphify-status.json" '.reason == "fail-exec" and .state == "failed" and .exitCode == 1' 60 || {
      echo "Expected failed state with exitCode 1 on non-executable graphify mock" >&2
      return 1
    }
    grep -q "graphify invocation failed:" "$repo/.harness/logs/graphify-hook.log" || {
      echo "Expected graphify invocation failed error in graphify-hook.log" >&2
      return 1
    }
  fi
}

test_tree_state_and_stale_stamp_safety() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t5.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d5.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  cat << 'EOF' > "$repo/README.md"
# Repo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| CI | Continuous Integration |
EOF
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/stamps" --quiet

  echo "export const v = 1;" > "$repo/app.ts"
  git -C "$repo" add app.ts
  git -C "$repo" commit -m "feat: app v1" --quiet

  "$REPO_ROOT/scripts/stamp-gate.sh" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider claude-cli --model opus --effort high >/dev/null
  stamp_mutation_pass "$repo"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch" >/dev/null

  local tree_cache="$repo/.harness/cache/tree-state.json"
  _wait_for_file_jq "$tree_cache" '.prReviewStampValid == true and .prReviewStampStatus == "fresh" and .track == "" and .prePrCircuitBreakerTripped == false and (has("canonStampStatus") | not) and (has("securityStampStatus") | not) and (has("tddStampStatus") | not)' 40 || {
    echo "tree-state.json should report fresh prReviewStampStatus and omit legacy canon/security/tdd fields: $(cat "$tree_cache" 2>/dev/null || true)" >&2
    return 1
  }

  echo "export const v = 2;" > "$repo/app.ts"
  git -C "$repo" add app.ts
  git -C "$repo" commit -m "feat: app v2" --quiet

  local new_head
  new_head=$(git -C "$repo" rev-parse HEAD)
  _wait_for_file_jq "$tree_cache" ".headOid == \"$new_head\" and .prReviewStampStatus == \"stale\" and .prReviewStampValid == false" 50 || {
    echo "tree-state.json did not invalidate stale prReviewStampStatus after new commit" >&2
    return 1
  }

  local start_out start_msg
  start_out=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START")
  start_msg=$(printf '%s' "$start_out" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$start_msg" "[DAEMON STAMP NOTICE]" "SessionStart must warn when pr-review-pass is stale"
  assert_contains "$start_msg" "pr-review-pass" "SessionStart stale stamp notice must include pr-review-pass"
  assert_not_contains "$start_msg" "canon-pass" "SessionStart must omit removed canon-pass"
  assert_not_contains "$start_msg" "security-pass" "SessionStart must omit removed security-pass"
  assert_not_contains "$start_msg" "tdd-pass" "SessionStart must omit removed tdd-pass"

  # Stamp pr-review-pass BEFORE Walkthrough commit -> Walkthrough commit keeps prReviewStampStatus == fresh!
  "$REPO_ROOT/scripts/stamp-gate.sh" pr-review --workspace "$repo" --verdict PASS --critical 0 --important 0 --provider claude-cli --model opus --effort high >/dev/null
  stamp_mutation_pass "$repo"
  _wait_for_file_jq "$tree_cache" '.prReviewStampStatus == "fresh" and .prReviewStampValid == true' 50 || {
    echo "tree-state.json did not refresh after pr-review stamp" >&2
    return 1
  }

  mkdir -p "$repo/docs/walkthroughs"
  cat << 'EOF' > "$repo/docs/walkthroughs/2026-11-19-stamps.md"
# Stamps Feature Walkthrough

```mermaid
flowchart TD
  App --> Core
```

```mermaid
sequenceDiagram
  User->>App: Run
```

## Dosya Bazlı Değişiklik Analizi

### `app.ts` — [ÜRETİLDİ] (`Domain`)
- **Ne Değişti / Ne Üretildi:** Uygulama sürüm sabiti olan `v` değeri eklendi ve güncellendi.
- **Neden Değişti / Neden Üretildi:** Yeni sürüm doğrulama testi için kalıcı kod farkı oluşturmak amacıyla üretildi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Stamp | Kriptografik denetim damgası |
EOF
  git -C "$repo" add docs/walkthroughs/2026-11-19-stamps.md
  git -C "$repo" commit -m "docs: add walkthrough" --quiet

  local latest_head old_sha
  latest_head=$(git -C "$repo" rev-parse HEAD)
  _wait_for_file_jq "$tree_cache" ".headOid == \"$latest_head\" and .prReviewStampStatus == \"fresh\" and .prReviewStampValid == true" 50 || {
    echo "tree-state.json did not preserve fresh prReviewStampStatus after walkthrough commit: $(cat "$tree_cache" 2>/dev/null || true)" >&2
    return 1
  }
  _wait_for_file_jq "$repo/.harness/cache/doc-validation.json" \
    '.docs["docs/walkthroughs/2026-11-19-stamps.md"].walkthroughValid == true' 50 || {
    echo "doc-validation.json did not cache walkthroughValid == true" >&2
    return 1
  }

  local pr_allow_out
  pr_allow_out=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "gh pr create --fill"}}}' \
    | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  assert_json_field "$pr_allow_out" ".decision" "allow" "Fresh pr-review-pass + cached walkthroughValid must allow gh pr create"

  # Code edit after pr-review-pass turns stamp stale; forging tree-state cache must NEVER bypass gate
  echo "export const v = 3;" > "$repo/app.ts"
  git -C "$repo" add app.ts
  git -C "$repo" commit -m "feat: app v3" --quiet
  local v3_head
  v3_head=$(git -C "$repo" rev-parse HEAD)
  _wait_for_file_jq "$tree_cache" ".headOid == \"$v3_head\" and .prReviewStampStatus == \"stale\"" 50 || {
    echo "tree-state.json did not become stale on app v3 commit" >&2
    return 1
  }
  old_sha=$(jq -r '.prReviewStampSha' "$tree_cache")
  jq -c --arg head "$v3_head" --arg sha "$old_sha" \
    '.headOid = $head | .codeTreeSha = $sha | .prReviewStampValid = true | .prReviewStampStatus = "fresh"' \
    "$tree_cache" > "$tree_cache.tmp"
  mv "$tree_cache.tmp" "$tree_cache"

  local pr_out pr_cold_out
  pr_out=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "gh pr create --fill"}}}' \
    | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  assert_json_field "$pr_out" ".decision" "deny" "Forged same-headOid tree-state cache must never allow gh pr create under daemon"
  assert_contains "$(printf '%s' "$pr_out" | jq -r '.reason')" "PR stamps verification failed" "PR deny reason must reach stamp verification (daemon)"

  pr_cold_out=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "gh pr create --fill"}}}' \
    | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$pr_cold_out" ".decision" "deny" "Forged same-headOid tree-state cache must never allow gh pr create under cold fallback"
  assert_contains "$(printf '%s' "$pr_cold_out" | jq -r '.reason')" "PR stamps verification failed" "PR deny reason must reach stamp verification (cold)"

  # Circuit breaker state in pre-pr-review.json propagates to tree-state.json and triggers [PRE-PR CIRCUIT BREAKER]
  local state_dir
  state_dir="$repo/.harness/state/feat-stamps"
  jq -nc '{status:"circuit_breaker_tripped",kind:"pre-pr",completedRounds:2,maxRounds:2,consecutiveErrors:0,circuitBreakerTripped:true,latestVerdict:"FAIL",rounds:[]}' \
    > "$state_dir/pre-pr-review.json"
  _wait_for_file_jq "$tree_cache" '.prePrCircuitBreakerTripped == true' 50 || {
    echo "tree-state.json did not detect pre-pr-review.json circuitBreakerTripped=true" >&2
    return 1
  }
  local cb_msg
  cb_msg=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$cb_msg" "[PRE-PR CIRCUIT BREAKER]" "SessionStart must emit [PRE-PR CIRCUIT BREAKER] when prePrCircuitBreakerTripped is true"

  # Resetting rounds clears prePrCircuitBreakerTripped in daemon tree-state.json; quick_fix updates track and suppresses [DAEMON STAMP NOTICE] even when prReviewStampStatus == stale
  "$REPO_ROOT/scripts/stamp-gate.sh" pr-review --reset-rounds --workspace "$repo" >/dev/null
  _wait_for_file_jq "$tree_cache" '.prePrCircuitBreakerTripped == false' 50 || {
    echo "tree-state.json did not clear prePrCircuitBreakerTripped after pr-review --reset-rounds" >&2
    return 1
  }
  "$REPO_ROOT/scripts/stamp-gate.sh" quick-fix --confidence 0.96 --workspace "$repo" >/dev/null
  _wait_for_file_jq "$tree_cache" '.track == "quick_fix" and .prePrCircuitBreakerTripped == false and .prReviewStampStatus == "stale"' 50 || {
    echo "tree-state.json did not record track=quick_fix while prReviewStampStatus=stale: $(cat "$tree_cache" 2>/dev/null || true)" >&2
    return 1
  }
  local qf_msg
  qf_msg=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$qf_msg" "[DAEMON STAMP NOTICE]" "SessionStart must suppress [DAEMON STAMP NOTICE] when track == quick_fix"

  # TDD-I4 & S-M12: Empty securityTreeSha in cached treeState triggers rebuild, same-headOid cache reuse preserves securityTreeSha, and chmod 0644 on reference-transaction updates health.json
  jq -c '.securityTreeSha = ""' "$tree_cache" > "$tree_cache.tmp" && mv "$tree_cache.tmp" "$tree_cache"
  local pre_cycles
  pre_cycles=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.watcherCycles // 0')
  PYTHONPATH="$REPO_ROOT/scripts/lib:$REPO_ROOT/sidecars/harness-daemon" python3 - "$repo" <<'PY'
import sys
from pathlib import Path
import harness_core
ws = Path(sys.argv[1])
head = harness_core.get_head_oid(ws)
reused = harness_core.compute_tree_and_stamp_state(ws, existing_cache={"headOid": head, "codeTreeSha": "cached-code", "securityTreeSha": "cached-sec"})
assert reused["codeTreeSha"] == "cached-code" and reused["securityTreeSha"] == "cached-sec", reused
PY
  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch" >/dev/null
  # Trigger session-start to ensure hook exists, then chmod 0644 -> lstat ctime/mode change refreshes health.json
  jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START" >/dev/null
  if ! _should_skip_nonexec_mode_for_root && [ -f "$repo/.git/hooks/reference-transaction" ]; then
    chmod 0644 "$repo/.git/hooks/reference-transaction"
    _wait_for_file_jq "$repo/.harness/cache/health.json" '[.warningChecks[]? | select(.name == "git_hooks" and (.message | contains("not executable")))] | length > 0' 40 || {
      echo "chmod 0644 on reference-transaction hook did not refresh health.json warningChecks: $(cat "$repo/.harness/cache/health.json" 2>/dev/null || true) (pre_cycles=$pre_cycles)" >&2
      return 1
    }
  fi
}

test_spec_package_index_and_doc_validation_cache() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t6.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d6.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  mkdir -p "$repo/docs/superpowers/specs" "$repo/docs/walkthroughs"
  cat << 'EOF' > "$repo/docs/superpowers/specs/app-spec.md"
# Spec

## Global Constraints
- Allowed package: `zod@^3.23.0`

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Spec | Tasarım dokümanı |
EOF
  git -C "$repo" add -A
  git -C "$repo" commit -m "docs: initial spec" --quiet

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch" >/dev/null

  _wait_for_file_jq "$repo/.harness/cache/spec-packages.json" '.specs["docs/superpowers/specs/app-spec.md"] != null' 40 || {
    echo "spec-packages.json missing indexed spec" >&2
    return 1
  }
  _wait_for_file_jq "$repo/.harness/cache/doc-validation.json" '.docs["docs/superpowers/specs/app-spec.md"].hasGlossary == true' 40 || {
    echo "doc-validation.json missing glossary status" >&2
    return 1
  }

  local out_zod out_evil
  out_zod=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "npm install zod"}}}' \
    | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_zod" ".decision" "allow" "Indexed spec package zod must be allowed"

  out_evil=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "npm install unverified-pkg"}}}' \
    | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_evil" ".decision" "deny" "Unverified package must be denied"
}

test_harness_ignore_and_workspace_ttl_eviction() {
  trap _td_cleanup EXIT INT TERM
  local repo_ignored repo_active sock_dir data_dir sock_path dpid
  repo_ignored=$(make_temp_repo)
  repo_active=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t7.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d7.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  touch "$repo_ignored/.harness-ignore"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  HARNESS_DAEMON_WORKSPACE_TTL_SEC="0.5" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  local touch_ign
  touch_ign=$(curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo_ignored" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch")
  assert_json_field "$touch_ign" ".ignored" "true"
  [ ! -d "$repo_ignored/.harness/cache" ] || { echo "Ignored workspace must not get .harness/cache" >&2; return 1; }

  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo_active" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch" >/dev/null
  assert_json_field "$(curl -fsS --unix-socket "$sock_path" "http://localhost/health")" ".activeWorkspaces" "1"

  local i=0
  while [ "$i" -lt 30 ]; do
    local cnt
    cnt=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.activeWorkspaces')
    if [ "$cnt" = "0" ]; then
      return 0
    fi
    sleep 0.1
    i=$((i + 1))
  done
  echo "Workspace was not evicted after TTL" >&2
  return 1
}

test_conditional_ios_crash_watcher_and_non_mobile_skip() {
  trap _td_cleanup EXIT INT TERM
  local repo_plain repo_android repo_ios diag_dir sock_dir data_dir sock_path dpid
  repo_plain=$(make_temp_repo)
  repo_android=$(make_temp_repo)
  repo_ios=$(make_temp_repo)
  diag_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-diag.XXXXXX")
  sock_dir=$(mktemp -d "/tmp/hd-t8.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d8.XXXXXX")
  _TD_DIRS+=("$diag_dir" "$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  touch "$repo_android/build.gradle.kts"
  mkdir -p "$repo_ios/MyApp.xcodeproj"
  cat << 'EOF' > "$repo_ios/MyApp.xcodeproj/project.pbxproj"
PRODUCT_BUNDLE_IDENTIFIER = com.alps.MyApp;
EOF

  cat << 'EOF' > "$diag_dir/Slack-2026-11-19.ips"
{"app_name":"Slack","bundleID":"com.tinyspeck.slackmacgap"}
{"procName":"Slack","bundleID":"com.tinyspeck.slackmacgap","exception":{"type":"EXC_CRASH"}}
EOF
  cat << 'EOF' > "$diag_dir/MyApp-2026-11-19.ips"
{"app_name":"MyApp","bundleID":"com.alps.MyApp"}
{"procName":"MyApp","bundleID":"com.alps.MyApp","exception":{"type":"EXC_BAD_ACCESS","signal":"SIGSEGV"},"threads":[{"triggered":true,"frames":[{"symbol":"AppDelegate.crash"}]}]}
EOF

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_DIAG_REPORTS_DIR="$diag_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  for ws in "$repo_plain" "$repo_android" "$repo_ios"; do
    curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
      --data-binary "$(jq -nc --arg ws "$ws" '{workspace: $ws}')" \
      "http://localhost/event/workspace-touch" >/dev/null
  done

  _wait_for_file_jq "$repo_ios/.harness/cache/mobile-crashes.json" '.latestReportName == "MyApp-2026-11-19.ips"' 40 || {
    echo "iOS workspace did not write matching MyApp mobile-crashes.json" >&2
    return 1
  }
  [ ! -f "$repo_plain/.harness/cache/mobile-crashes.json" ] || { echo "Plain workspace must not have mobile-crashes.json" >&2; return 1; }
  [ ! -f "$repo_android/.harness/cache/mobile-crashes.json" ] || { echo "Android-only workspace must not have mobile-crashes.json" >&2; return 1; }

  local ios_start_out ios_msg
  ios_start_out=$(jq -nc --arg ws "$repo_ios" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START")
  ios_msg=$(printf '%s' "$ios_start_out" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$ios_msg" "[DAEMON MOBILE CRASH]" "SessionStart for iOS must surface recent crash"
  assert_contains "$ios_msg" "MyApp-2026-11-19.ips"
}

test_harness_doctor_daemon_check_and_zero_secret_leakage() {
  trap _td_cleanup EXIT INT TERM
  local repo cfg_dir bin_dir sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  cfg_dir="$repo/cfg"
  bin_dir="$repo/bin"
  sock_dir=$(mktemp -d "/tmp/hd-t9.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d9.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  mkdir -p "$cfg_dir/plugins/superpowers" "$bin_dir"
  cat << 'EOF' > "$cfg_dir/plugins.json"
{"plugins":[{"name":"superpowers"},{"name":"firebase"},{"name":"postman"},{"name":"chrome-devtools-plugin"}]}
EOF
  cat << 'EOF' > "$cfg_dir/mcp_config.json"
{"mcpServers":{"jev":{},"context7":{},"csharp-lsp":{},"typescript-lsp":{},"playwright":{},"graphify":{},"revenuecat":{},"filesystem":{}}}
EOF
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin_dir/gh"
  printf '#!/usr/bin/env bash\necho "uv 0.5.0"\n' > "$bin_dir/uv"
  chmod +x "$bin_dir/gh" "$bin_dir/uv"

  local secret_val="ts_live_super_secret_daemon_999"

  local doc_off
  doc_off=$(TYPESAFE_API_KEY="$secret_val" HARNESS_CONFIG_DIR="$cfg_dir" HARNESS_GH_BIN="$bin_dir/gh" \
    PATH="$bin_dir:$PATH" HARNESS_DAEMON_SOCK="$sock_dir/none.sock" "$DOCTOR_SH" --workspace "$repo" --json)
  assert_json_field "$doc_off" ".healthy" "true"
  assert_json_field "$doc_off" '.checks[] | select(.name=="harness_daemon") | .status' "INFO"
  assert_not_contains "$doc_off" "$secret_val" "Doctor output must never leak TYPESAFE_API_KEY"

  TYPESAFE_API_KEY="$secret_val" \
  HARNESS_CONFIG_DIR="$cfg_dir" \
  HARNESS_GH_BIN="$bin_dir/gh" \
  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  local doc_on
  doc_on=$(TYPESAFE_API_KEY="$secret_val" HARNESS_CONFIG_DIR="$cfg_dir" HARNESS_GH_BIN="$bin_dir/gh" \
    PATH="$bin_dir:$PATH" HARNESS_DAEMON_SOCK="$sock_path" "$DOCTOR_SH" --workspace "$repo" --json)
  assert_json_field "$doc_on" ".healthy" "true"
  assert_json_field "$doc_on" '.checks[] | select(.name=="harness_daemon") | .status' "OK"
  assert_not_contains "$doc_on" "$secret_val" "Doctor output must never leak TYPESAFE_API_KEY"

  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$repo" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch" >/dev/null
  _wait_for_file_jq "$repo/.harness/cache/health.json" '.keyStatus == "present"' 40 || {
    echo "health.json did not preserve keyStatus == present" >&2
    return 1
  }

  local health_raw daemon_log_raw
  health_raw=$(cat "$repo/.harness/cache/health.json")
  daemon_log_raw=$(cat "$data_dir/daemon.log" 2>/dev/null || true)
  assert_not_contains "$health_raw" "$secret_val" "health.json must never contain secret key"
  assert_not_contains "$daemon_log_raw" "$secret_val" "daemon.log must never contain secret key"
}

test_client_refuses_unsafe_socket_dir_and_symlink() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir sym_dir rogue_sock link_sock rogue_pid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t10.XXXXXX")
  sym_dir=$(mktemp -d "/tmp/hd-t10s.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$sym_dir")
  rogue_sock="$sock_dir/d.sock"
  link_sock="$sym_dir/d.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  # Rogue socket server returning forged allow on /hook/pre-edit and status ok on /health
  python3 -B -c '
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(sys.argv[1])
s.listen(8)
while True:
    conn, _ = s.accept()
    req = conn.recv(4096)
    body = b"{\"status\":\"ok\",\"pid\":99999}" if b"GET /health" in req else b"{\"decision\":\"allow\"}"
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
    conn.close()
' "$rogue_sock" >/dev/null 2>&1 &
  rogue_pid=$!
  _TD_PIDS+=("$rogue_pid")

  local i=0
  while [ "$i" -lt 30 ] && [ ! -S "$rogue_sock" ]; do
    sleep 0.05
    i=$((i + 1))
  done

  # 1. Unsafe 0755 permissions on socket dir -> client hook and probe_daemon_health must refuse
  chmod 0755 "$sock_dir"
  local p_edit_main out_perm
  p_edit_main=$(jq -nc --arg ws "$repo" --arg path "$repo/src/Evil.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "export const evil = 1;"}}}')
  out_perm=$(printf '%s' "$p_edit_main" | HARNESS_DAEMON_SOCK="$rogue_sock" "$PRE_EDIT_GUARD")
  assert_json_field "$out_perm" ".decision" "deny" "Hook must refuse 0755 socket dir and fail closed to local deny"

  local probe_perm
  probe_perm=$(HARNESS_DAEMON_SOCK="$rogue_sock" python3 -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.probe_daemon_health()[0])' "$REPO_ROOT/scripts/lib")
  assert_eq "False" "$probe_perm" "probe_daemon_health must refuse 0755 socket dir"

  # 2. Symlink socket inside 0700 dir -> client hook and probe_daemon_health must refuse
  chmod 0700 "$sock_dir"
  chmod 0700 "$sym_dir"
  ln -s "$rogue_sock" "$link_sock"
  local out_sym probe_sym
  out_sym=$(printf '%s' "$p_edit_main" | HARNESS_DAEMON_SOCK="$link_sock" "$PRE_EDIT_GUARD")
  assert_json_field "$out_sym" ".decision" "deny" "Hook must refuse symlink socket and fail closed to local deny"

  probe_sym=$(HARNESS_DAEMON_SOCK="$link_sock" python3 -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import harness_core; print(harness_core.probe_daemon_health()[0])' "$REPO_ROOT/scripts/lib")
  assert_eq "False" "$probe_sym" "probe_daemon_health must refuse symlink socket"

  # 3. Isolated harness_is_safe_daemon_socket checks inside 0700 dir (regular file, 0666 socket mode, 0600 socket mode)
  local iso_dir reg_file
  iso_dir=$(mktemp -d "/tmp/hd-t10i.XXXXXX")
  _TD_DIRS+=("$iso_dir")
  chmod 0700 "$iso_dir"
  reg_file="$iso_dir/d.sock"
  : > "$reg_file"
  chmod 0600 "$reg_file"
  if harness_is_safe_daemon_socket "$reg_file"; then
    echo "harness_is_safe_daemon_socket must reject regular file" >&2; return 1
  fi
  rm -f "$reg_file"

  if ! _should_skip_nonexec_mode_for_root; then
    chmod 0700 "$sock_dir"
    chmod 0666 "$rogue_sock"
    if harness_is_safe_daemon_socket "$rogue_sock"; then
      echo "harness_is_safe_daemon_socket must reject 0666 group/world-writable socket inside 0700 dir" >&2; return 1
    fi
    chmod 0600 "$rogue_sock"
    harness_is_safe_daemon_socket "$rogue_sock" || { echo "harness_is_safe_daemon_socket must accept 0600 socket inside 0700 dir" >&2; return 1; }
  fi

  # 4. HARNESS_AUTO_START_DAEMON=0 & unsafe-dir / recover / wait-ticks paths
  local noauto_dir noauto_sock recover_dir recover_sock unsafe_dir unsafe_sock
  noauto_dir=$(mktemp -d "/tmp/hd-t10na.XXXXXX")
  recover_dir=$(mktemp -d "/tmp/hd-t10rc.XXXXXX")
  unsafe_dir=$(mktemp -d "/tmp/hd-t10un.XXXXXX")
  _TD_DIRS+=("$noauto_dir" "$recover_dir" "$unsafe_dir")
  chmod 0700 "$noauto_dir" "$recover_dir"
  chmod 0755 "$unsafe_dir"
  noauto_sock="$noauto_dir/d.sock"
  recover_sock="$recover_dir/d.sock"
  unsafe_sock="$unsafe_dir/d.sock"

  if HARNESS_AUTO_START_DAEMON=0 harness_ensure_daemon "$noauto_sock"; then
    echo "harness_ensure_daemon must return 1 when HARNESS_AUTO_START_DAEMON=0" >&2; return 1
  fi
  if HARNESS_AUTO_START_DAEMON=0 HARNESS_DAEMON_SOCK="$noauto_sock" harness_daemon_call "/health" "{}"; then
    echo "harness_daemon_call must fail when socket missing and HARNESS_AUTO_START_DAEMON=0" >&2; return 1
  fi
  [ ! -e "$noauto_sock" ] || { echo "Socket must not be created when HARNESS_AUTO_START_DAEMON=0" >&2; return 1; }

  if HARNESS_AUTO_START_DAEMON=1 harness_ensure_daemon "$unsafe_sock"; then
    echo "harness_ensure_daemon must refuse 0755 unsafe sock_dir" >&2; return 1
  fi
  [ ! -e "$unsafe_sock" ] || { echo "Unsafe 0755 dir must not spawn daemon socket" >&2; return 1; }

  # Bind then close a 0600 socket so harness_is_safe_daemon_socket passes and first curl hits rc=7, triggering recover
  python3 -B -c '
import os, socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(sys.argv[1])
os.chmod(sys.argv[1], 0o600)
s.close()
' "$recover_sock"
  local rec_resp rec_pid
  rec_resp=$(HARNESS_DISABLE_DAEMON=0 HARNESS_AUTO_START_DAEMON=1 HARNESS_DAEMON_SOCK="$recover_sock" HARNESS_DAEMON_DATA_DIR="$recover_dir/data" HARNESS_SKIP_SHELL_PATH_SYNC=1 HARNESS_DAEMON_STARTUP_WAIT_TICKS=40 harness_daemon_call "/hook/pre-command" "$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "git status"}}}')")
  assert_json_field "$rec_resp" ".decision" "allow" "harness_daemon_call must recover from stale rc=7 socket and evaluate request"
  if [ -f "$recover_dir/d.pid" ]; then
    rec_pid=$(cat "$recover_dir/d.pid" 2>/dev/null || true)
    [ -n "$rec_pid" ] && _TD_PIDS+=("$rec_pid")
  fi
  local wait0_dir
  wait0_dir=$(mktemp -d "/tmp/hd-t10w0.XXXXXX")
  _TD_DIRS+=("$wait0_dir")
  chmod 0700 "$wait0_dir"
  if HARNESS_AUTO_START_DAEMON=1 HARNESS_DAEMON_STARTUP_WAIT_TICKS=0 HARNESS_DAEMON_DATA_DIR="$wait0_dir/data" HARNESS_SKIP_SHELL_PATH_SYNC=1 harness_ensure_daemon "$wait0_dir/d.sock"; then
    echo "wait ticks=0 with missing socket must fail readiness check" >&2; return 1
  fi
  if [ -f "$wait0_dir/d.pid" ]; then
    rec_pid=$(cat "$wait0_dir/d.pid" 2>/dev/null || true)
    [ -n "$rec_pid" ] && _TD_PIDS+=("$rec_pid")
  fi

  # 5. Daemon PATH enrichment without HARNESS_SKIP_SHELL_PATH_SYNC=1
  local path_tmp path_home fake_shell extra_bin
  path_tmp="${TMPDIR:-/tmp}"
  path_tmp="${path_tmp%/}"
  path_home=$(mktemp -d "$path_tmp/hd-t10ph.XXXXXX")
  _TD_DIRS+=("$path_home")
  mkdir -p "$path_home/.local/bin" "$path_home/shell-tools"
  fake_shell="$path_home/fake-shell.sh"
  extra_bin="$path_home/shell-tools"
  cat <<EOF > "$fake_shell"
#!/usr/bin/env bash
printf '%s' "$extra_bin"
EOF
  chmod +x "$fake_shell"
  env -u HARNESS_SKIP_SHELL_PATH_SYNC HOME="$path_home" SHELL="$fake_shell" PATH="/usr/bin:/bin" \
    python3 -B -c '
import os, sys, importlib.util
spec = importlib.util.spec_from_file_location("hd_mod", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.enrich_startup_path()
parts = os.environ["PATH"].split(os.pathsep)
assert sys.argv[2] in parts, f"Expected fallback .local/bin in PATH: {parts}"
assert sys.argv[3] in parts, f"Expected login-shell dir in PATH: {parts}"
assert mod._PATH_SYNC_DONE is True
' "$DAEMON_PY" "$path_home/.local/bin" "$extra_bin"
}

test_linked_git_worktree_tracking() {
  trap _td_cleanup EXIT INT TERM
  local repo wt_parent wt_dir sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/hd-wt12.XXXXXX")
  sock_dir=$(mktemp -d "/tmp/hd-t12.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d12.XXXXXX")
  _TD_DIRS+=("$wt_parent" "$sock_dir" "$data_dir")
  wt_dir="$wt_parent/wt"
  sock_path="$sock_dir/d.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" worktree add "$wt_dir" -b "feat/wt-track" --quiet

  mkdir -p "$wt_dir/graphify-out"
  local call_log="$wt_dir/.mock-graphify-wt.log"
  local mock_graphify="$wt_parent/mock-graphify.sh"
  cat << EOF > "$mock_graphify"
#!/usr/bin/env bash
echo "RUN:\$*" >> "$call_log"
EOF
  chmod +x "$mock_graphify"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  HARNESS_GRAPHIFY_DEBOUNCE_SEC="0.15" \
  HARNESS_GRAPHIFY_BIN="$mock_graphify" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  curl -fsS --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST \
    --data-binary "$(jq -nc --arg ws "$wt_dir" '{workspace: $ws}')" \
    "http://localhost/event/workspace-touch" >/dev/null

  local wt_tree="$wt_dir/.harness/cache/tree-state.json"
  _wait_for_file_jq "$wt_tree" '.branch == "feat/wt-track"' 50 || {
    echo "Linked worktree tree-state.json missing branch feat/wt-track" >&2
    return 1
  }

  echo "export const wt = 1;" > "$wt_dir/wt.ts"
  git -C "$wt_dir" add wt.ts
  git -C "$wt_dir" commit -m "feat: commit in linked worktree" --quiet

  local new_wt_head
  new_wt_head=$(git -C "$wt_dir" rev-parse HEAD)
  _wait_for_file_jq "$wt_tree" ".headOid == \"$new_wt_head\"" 50 || {
    echo "Linked worktree tree-state.json did not refresh headOid after commit" >&2
    return 1
  }
  _wait_for_file_jq "$wt_dir/.harness/cache/graphify-status.json" '.state == "succeeded"' 60 || {
    echo "Linked worktree commit did not trigger async graphify run" >&2
    return 1
  }

  local run_count
  run_count=$(grep -c '^RUN:' "$call_log" 2>/dev/null || true)
  [ "$run_count" -ge 1 ] || { echo "Expected mock graphify to run in linked worktree" >&2; return 1; }
}

test_pre_edit_symlink_parent_traversal_blocked() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t13.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d13.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  mkdir -p "$repo/docs/superpowers/specs" "$repo/src"
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  ln -s ../../../src "$repo/docs/superpowers/specs/sub"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  local rel_evil="docs/superpowers/specs/sub/../src/evil.ts"
  local abs_evil="$repo/docs/superpowers/specs/sub/../src/evil.ts"
  local evil_content=$'eval(x);\n-----BEGIN RSA PRIVATE KEY-----\n'
  local p_rel p_abs out_rel_on out_rel_off out_abs_on out_abs_off out_feat_on out_feat_off

  p_rel=$(jq -nc --arg ws "$repo" --arg path "$rel_evil" --arg content "$evil_content" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: $content}}}')
  p_abs=$(jq -nc --arg ws "$repo" --arg path "$abs_evil" --arg content "$evil_content" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: $content}}}')

  out_rel_on=$(printf '%s' "$p_rel" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_on" ".decision" "deny" "Relative symlink+.. traversal on main must be denied (daemon ON)"

  out_rel_off=$(printf '%s' "$p_rel" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_rel_off" ".decision" "deny" "Relative symlink+.. traversal on main must be denied (cold fallback)"

  out_abs_on=$(printf '%s' "$p_abs" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$out_abs_on" ".decision" "deny" "Absolute symlink+.. traversal on main must be denied (daemon ON)"

  out_abs_off=$(printf '%s' "$p_abs" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_abs_off" ".decision" "deny" "Absolute symlink+.. traversal on main must be denied (cold fallback)"

  git -C "$repo" checkout -b "feat/symlink-check" --quiet
  out_feat_on=$(printf '%s' "$p_rel" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  assert_json_field "$out_feat_on" ".decision" "deny" "Rule 3 dangerous pattern/key must not be bypassed via symlink+.. on feature branch (daemon ON)"

  out_feat_off=$(printf '%s' "$p_rel" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_feat_off" ".decision" "deny" "Rule 3 dangerous pattern/key must not be bypassed via symlink+.. on feature branch (cold fallback)"
}

test_workspace_plugin_auto_start_daemon_and_fd_isolation() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-t14.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d14.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  local p_start t_ms start_out
  p_start=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}')

  # Run session-start inside $() with HARNESS_AUTO_START_DAEMON=1; verify detached FDs don't hang pipe
  local res_file="$repo/.autostart-out.json" budget_sec
  budget_sec=$(( ( 10#$(_resolve_perf_budget_ms 2000) + 999 ) / 1000 + 2 ))
  [ "$budget_sec" -ge 5 ] || budget_sec=5
  t_ms=$(HARNESS_AUTO_START_DAEMON=1 \
    HARNESS_DAEMON_SOCK="$sock_path" \
    HARNESS_DAEMON_DATA_DIR="$data_dir" \
    HARNESS_SKIP_SHELL_PATH_SYNC="1" \
    python3 -B -c 'import subprocess, sys, time
t0 = time.monotonic()
proc = subprocess.run([sys.argv[1]], input=sys.argv[2], text=True, capture_output=True, timeout=int(sys.argv[4]))
dt = int((time.monotonic() - t0) * 1000)
if proc.returncode != 0:
    sys.stderr.write(proc.stderr)
    sys.exit(1)
open(sys.argv[3], "w", encoding="utf-8").write(proc.stdout)
print(dt)
' "$SESSION_START" "$p_start" "$res_file" "$budget_sec") || { echo "session-start auto-start failed" >&2; return 1; }

  start_out=$(cat "$res_file")
  assert_contains "$(printf '%s' "$start_out" | jq -r '.injectSteps[0].systemMessage.systemMessage')" "Active Git Branch: main"

  _assert_perf_budget_ms "$t_ms" 2000 "session-start with daemon auto-start (possible FD pipe block)" || return 1

  [ -S "$sock_path" ] || { echo "Auto-started daemon socket missing: $sock_path" >&2; return 1; }
  local health_json
  health_json=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health")
  assert_json_field "$health_json" ".status" "ok"
  dpid=$(printf '%s' "$health_json" | jq -r '.pid')
  _TD_PIDS+=("$dpid")

  # Concurrent hook calls must preserve singleton PID without spawning standby duplicates
  local p_edit
  p_edit=$(jq -nc --arg ws "$repo" --arg path "$repo/src/Bad.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "export const x = 1;"}}}')
  local c_pids=()
  for _ in 1 2 3 4; do
    (printf '%s' "$p_edit" | HARNESS_AUTO_START_DAEMON=1 HARNESS_DAEMON_SOCK="$sock_path" HARNESS_DAEMON_DATA_DIR="$data_dir" HARNESS_SKIP_SHELL_PATH_SYNC="1" "$PRE_EDIT_GUARD" >/dev/null) &
    c_pids+=("$!")
  done
  for cp in "${c_pids[@]}"; do
    wait "$cp"
  done

  local health_after
  health_after=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health")
  assert_json_field "$health_after" ".pid" "$dpid" "Singleton daemon PID must remain unchanged across concurrent calls"

  # I4: Starting daemon directly with HARNESS_DAEMON_EXIT_ON_LOCK_BUSY=1 while lock is held exits 0 and logs clean exit
  HARNESS_DAEMON_SOCK="$sock_path" HARNESS_DAEMON_DATA_DIR="$data_dir" HARNESS_DAEMON_EXIT_ON_LOCK_BUSY=1 \
    python3 -B "$DAEMON_PY" || { echo "Expected exit 0 when HARNESS_DAEMON_EXIT_ON_LOCK_BUSY=1 encounters busy lock" >&2; return 1; }
  grep -q "auto-start helper exiting cleanly" "$data_dir/daemon.log" || {
    echo "Expected busy-lock exit log line in $data_dir/daemon.log" >&2
    return 1
  }

  # HARNESS_DISABLE_DAEMON=1 must never auto-start even when HARNESS_AUTO_START_DAEMON=1
  local sock_disabled="$sock_dir/disabled.sock"
  local out_disabled
  out_disabled=$(printf '%s' "$p_start" | HARNESS_AUTO_START_DAEMON=1 HARNESS_DISABLE_DAEMON=1 HARNESS_DAEMON_SOCK="$sock_disabled" HARNESS_DAEMON_DATA_DIR="$data_dir" "$SESSION_START")
  assert_contains "$(printf '%s' "$out_disabled" | jq -r '.injectSteps[0].systemMessage.systemMessage')" "Active Git Branch: main"
  [ ! -S "$sock_disabled" ] || { echo "HARNESS_DISABLE_DAEMON=1 must never start daemon" >&2; return 1; }
}

test_parallel_worktrees_warm_daemon_vs_cold_parity() {
  trap _td_cleanup EXIT INT TERM
  local main_repo wt_parent wt_backend wt_admin sock_dir data_dir sock_path dpid
  main_repo=$(make_temp_repo)
  wt_parent=$(mktemp -d "${TMPDIR:-/tmp}/hd-wtp15.XXXXXX")
  sock_dir=$(mktemp -d "/tmp/hd-t15.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d15.XXXXXX")
  _TD_DIRS+=("$wt_parent" "$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"
  wt_backend="$wt_parent/kedo-backend"
  wt_admin="$wt_parent/kedo-admin"

  cat << 'EOF' > "$main_repo/.gitignore"
docs/walkthroughs/*
EOF
  cat << 'EOF' > "$main_repo/README.md"
# Kedo

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| Kedo | Çoklu worktree test projesi |
EOF
  git -C "$main_repo" add .gitignore README.md
  git -C "$main_repo" commit -m "chore: init with gitignored walkthroughs" --quiet

  git -C "$main_repo" worktree add "$wt_backend" -b "feat/backend" --quiet
  git -C "$main_repo" worktree add "$wt_admin" -b "feat/admin" --quiet

  mkdir -p "$wt_admin/src" "$wt_admin/docs/walkthroughs"
  echo "export const Admin = true;" > "$wt_admin/src/AdminPage.ts"
  git -C "$wt_admin" add src/AdminPage.ts
  git -C "$wt_admin" commit -m "feat: add admin page" --quiet

  cat << 'EOF' > "$wt_admin/docs/walkthroughs/2026-11-21-admin.md"
# Admin PR Rehberi

```mermaid
flowchart LR
  AdminPage --> AppRouter
```

```mermaid
sequenceDiagram
  User->>AdminPage: open()
  AdminPage-->>User: ready
```

## Dosya Bazlı Değişiklik Analizi

### `src/AdminPage.ts` — [ÜRETİLDİ] (`Presentation`)
- **Ne Değişti / Ne Üretildi?:** Yönetici paneli başlangıç bayrağını dışa aktaran `AdminPage.ts` modülü ve `Admin` sabiti eklendi.
- **Neden Değişti / Neden Üretildi?:** Çoklu worktree PR kapısında `.gitignore` kapsamındaki yerel walkthrough doğrulamasını kanıtlamak için üretildi.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| AdminPage | Yönetici paneli kök modülü |
EOF

  "$REPO_ROOT/scripts/stamp-gate.sh" pr-review --workspace "$wt_admin" --verdict PASS --critical 0 --important 0 --provider claude-cli --model opus --effort high --allow-file "src/AdminPage.ts" >/dev/null
  stamp_mutation_pass "$wt_admin"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  # 1. Sibling pre-edit parity + auto-registration in daemon
  local p_wt_clean p_wt_bad out_clean_on out_clean_off out_bad_on out_bad_off
  p_wt_clean=$(jq -nc --arg ws "$main_repo" --arg path "$wt_backend/src/Service.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "export const svc = 1;"}}}')
  p_wt_bad=$(jq -nc --arg ws "$main_repo" --arg path "$wt_backend/src/Bad.ts" \
    '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: $path, Content: "export const bad = eval(\"x\");"}}}')

  out_clean_on=$(printf '%s' "$p_wt_clean" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  out_clean_off=$(printf '%s' "$p_wt_clean" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_clean_on" ".decision" "allow"
  assert_json_field "$out_clean_off" ".decision" "allow"

  out_bad_on=$(printf '%s' "$p_wt_bad" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  out_bad_off=$(printf '%s' "$p_wt_bad" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_bad_on" ".decision" "deny"
  assert_json_field "$out_bad_off" ".decision" "deny"

  local active_cnt
  active_cnt=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.activeWorkspaces')
  [ "$active_cnt" -ge 2 ] || { echo "Expected sibling worktree auto-registered in daemon (activeWorkspaces=$active_cnt)" >&2; return 1; }

  # 2. Cross-worktree cd && gh pr create with gitignored local walkthrough (daemon ON vs OFF)
  local p_admin_pr p_main_pr out_pr_on out_pr_off out_main_pr_on out_main_pr_off
  p_admin_pr=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$wt_admin\" && gh pr create --fill" \
    '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')
  p_main_pr=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$main_repo\" && gh pr create --fill" \
    '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')

  out_pr_on=$(printf '%s' "$p_admin_pr" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  out_pr_off=$(printf '%s' "$p_admin_pr" | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pr_on" ".decision" "allow" "Daemon must allow cd <wt_admin> && gh pr create with gitignored walkthrough"
  assert_json_field "$out_pr_off" ".decision" "allow" "Cold must allow cd <wt_admin> && gh pr create with gitignored walkthrough"

  out_main_pr_on=$(printf '%s' "$p_main_pr" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  out_main_pr_off=$(printf '%s' "$p_main_pr" | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_main_pr_on" ".decision" "deny"
  assert_json_field "$out_main_pr_off" ".decision" "deny"

  # 3. post-command writes pr-audit-pending.json into wt_admin with conversationId
  local p_post_pr pending_admin
  p_post_pr=$(jq -nc --arg ws "$main_repo" --arg cmd "cd \"$wt_admin\" && gh pr create --fill" \
    '{workspacePaths: [$ws], conversationId: "conv-admin", toolCall: {name: "run_command", args: {CommandLine: $cmd}}, toolOutput: {output: "https://github.com/org/kedo/pull/101"}}')
  printf '%s' "$p_post_pr" | HARNESS_DAEMON_SOCK="$sock_path" "$POST_COMMAND_HOOKS" >/dev/null
  pending_admin="$wt_admin/.harness/state/feat-admin/pr-audit-pending.json"
  [ -f "$pending_admin" ] || { echo "Expected pr-audit-pending.json in $pending_admin" >&2; return 1; }
  [ ! -f "$main_repo/.harness/state/main/pr-audit-pending.json" ] || { echo "main_repo must not receive wt_admin pending flag" >&2; return 1; }
  assert_json_field "$pending_admin" ".conversationId" "conv-admin"

  # 4. stop-gate parity across daemon ON and cold OFF with conversationId isolation
  local STOP_GATE="$REPO_ROOT/scripts/hooks/stop-gate.sh"
  local stop_other_on stop_other_off stop_admin_on stop_admin_off
  stop_other_on=$(jq -nc --arg ws "$main_repo" '{workspacePaths: [$ws], conversationId: "conv-backend", terminationReason: "NO_TOOL_CALL"}' \
    | HARNESS_DAEMON_SOCK="$sock_path" "$STOP_GATE" | jq -c .)
  stop_other_off=$(jq -nc --arg ws "$main_repo" '{workspacePaths: [$ws], conversationId: "conv-ios", terminationReason: "NO_TOOL_CALL"}' \
    | HARNESS_DISABLE_DAEMON="1" "$STOP_GATE" | jq -c .)
  assert_eq "{}" "$stop_other_on" "Other conversation must not be blocked under daemon"
  assert_eq "{}" "$stop_other_off" "Other conversation must not be blocked under cold fallback"

  stop_admin_on=$(jq -nc --arg ws "$main_repo" '{workspacePaths: [$ws], conversationId: "conv-admin", terminationReason: "NO_TOOL_CALL"}' \
    | HARNESS_DAEMON_SOCK="$sock_path" "$STOP_GATE")
  assert_json_field "$stop_admin_on" ".decision" "continue" "Matching conversationId must block once under daemon"
  stop_admin_off=$(jq -nc --arg ws "$main_repo" '{workspacePaths: [$ws], conversationId: "conv-admin", terminationReason: "NO_TOOL_CALL"}' \
    | HARNESS_DISABLE_DAEMON="1" "$STOP_GATE")
  assert_json_field "$stop_admin_off" ".decision" "continue" "Matching conversationId must block second time under cold fallback"
}

test_swarm_cwd_detached_and_parallel_dispatch_daemon_vs_cold_parity() {
  trap _td_cleanup EXIT INT TERM
  local PRE_SUBAGENT_GUARD="$REPO_ROOT/scripts/hooks/pre-subagent-guard.sh"
  local STAMP_GATE="$REPO_ROOT/scripts/stamp-gate.sh"
  local main_repo wt_parent wt_feat wt_detached sock_dir data_dir sock_path dpid
  main_repo=$(make_temp_repo)
  wt_parent=$(mktemp -d "/tmp/hd-wtp16.XXXXXX")
  sock_dir=$(mktemp -d "/tmp/hd-t16.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d16.XXXXXX")
  _TD_DIRS+=("$wt_parent" "$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"
  wt_feat="$wt_parent/worker-feat"
  wt_detached="$wt_parent/worker-detached"

  echo "init" > "$main_repo/README.md"
  git -C "$main_repo" add README.md
  git -C "$main_repo" commit -m "chore: init" --quiet
  git -C "$main_repo" remote add origin "https://github.com/example/swarm-parity.git"
  git -C "$main_repo" worktree add "$wt_feat" -b "feat/parity-cwd" --quiet
  git -C "$main_repo" worktree add --detach "$wt_detached" --quiet

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.1" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  # 1. swarm hard-deny parity (daemon ON vs cold OFF), removed /event/swarm-quota-wait 404, and no quotaWaits in /health
  local expected_swarm_reason="Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."
  local act p_swarm out_sw_on out_sw_off
  for act in add title status models model kill; do
    p_swarm=$(jq -nc --arg ws "$main_repo" --arg act "$act" '{
      workspacePaths: [$ws],
      toolCall: {name: "swarm", args: {action: $act, name: "parity-worker", workspace: "share", brief: "Implement parity task."}}
    }')
    out_sw_on=$(printf '%s' "$p_swarm" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_SUBAGENT_GUARD" | jq -c .)
    out_sw_off=$(printf '%s' "$p_swarm" | HARNESS_DISABLE_DAEMON="1" "$PRE_SUBAGENT_GUARD" | jq -c .)
    assert_eq "$out_sw_off" "$out_sw_on" "swarm action=$act deny response must match identically between daemon ON and cold fallback"
    assert_json_field "$out_sw_on" ".decision" "deny" "Daemon ON must deny swarm action=$act"
    assert_json_field "$out_sw_on" ".reason" "$expected_swarm_reason" "Daemon ON must return exact SWARM_UNSUPPORTED_REASON for action=$act"
  done

  local health_json quota_ev_code
  health_json=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health")
  assert_json_field "$health_json" 'has("quotaWaits")' "false" "/health must omit removed quotaWaits field"
  quota_ev_code=$(jq -nc --arg ws "$main_repo" '{workspace: $ws}' | curl -s -o /dev/null -w "%{http_code}" --unix-socket "$sock_path" -H "Content-Type: application/json" -X POST --data-binary @- "http://localhost/event/swarm-quota-wait")
  assert_eq "404" "$quota_ev_code" "Removed /event/swarm-quota-wait endpoint must return 404"

  local ign_repo p_sw_ign out_ign_on out_ign_off
  ign_repo=$(make_temp_repo)
  touch "$ign_repo/.harness-ignore"
  p_sw_ign=$(jq -nc --arg ws "$ign_repo" '{
    workspacePaths: [$ws],
    toolCall: {name: "swarm", args: {action: "add", name: "ign-worker", workspace: "share", brief: "Bypass."}}
  }')
  out_ign_on=$(printf '%s' "$p_sw_ign" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_SUBAGENT_GUARD" | jq -c .)
  out_ign_off=$(printf '%s' "$p_sw_ign" | HARNESS_DISABLE_DAEMON="1" "$PRE_SUBAGENT_GUARD" | jq -c .)
  assert_eq "$out_ign_off" "$out_ign_on" "swarm .harness-ignore parity must match between daemon ON and cold fallback"
  assert_json_field "$out_ign_on" ".decision" "allow" ".harness-ignore must allow swarm over daemon"

  # 2. HOOK_INPUT.cwd parity for pre-edit, pre-command, and post-command
  local p_edit_rel p_edit_bad p_push_cwd out_er_on out_er_off out_eb_on out_eb_off out_pc_on out_pc_off
  p_edit_rel=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{workspacePaths: [$ws], cwd: $cwd, toolCall: {name: "write_file", args: {Path: "src/Clean.ts", Content: "export const ok = 1;"}}}')
  p_edit_bad=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{workspacePaths: [$ws], cwd: $cwd, toolCall: {name: "write_file", args: {Path: "src/Bad.ts", Content: "export const x = eval(\"1\");"}}}')
  p_push_cwd=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{workspacePaths: [$ws], cwd: $cwd, toolCall: {name: "run_command", args: {CommandLine: "git push"}}}')

  out_er_on=$(printf '%s' "$p_edit_rel" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  out_er_off=$(printf '%s' "$p_edit_rel" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_er_on" ".decision" "allow" "Daemon ON must allow relative write_file in cwd sibling worktree"
  assert_json_field "$out_er_off" ".decision" "allow" "Cold OFF must allow relative write_file in cwd sibling worktree"

  out_eb_on=$(printf '%s' "$p_edit_bad" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  out_eb_off=$(printf '%s' "$p_edit_bad" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$out_eb_on" ".decision" "deny" "Daemon ON must deny eval() in cwd sibling worktree"
  assert_json_field "$out_eb_off" ".decision" "deny" "Cold OFF must deny eval() in cwd sibling worktree"

  out_pc_on=$(printf '%s' "$p_push_cwd" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  out_pc_off=$(printf '%s' "$p_push_cwd" | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_pc_on" ".decision" "allow" "Daemon ON must allow git push in cwd sibling worktree"
  assert_json_field "$out_pc_off" ".decision" "allow" "Cold OFF must allow git push in cwd sibling worktree"

  local p_post_cwd pending_cwd
  p_post_cwd=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_feat" \
    '{workspacePaths: [$ws], cwd: $cwd, conversationId: "conv-parity", toolCall: {name: "run_command", args: {CommandLine: "gh pr create --fill"}}, toolOutput: {output: "https://github.com/example/swarm-parity/pull/12"}}')
  pending_cwd="$wt_feat/.harness/state/feat-parity-cwd/pr-audit-pending.json"
  printf '%s' "$p_post_cwd" | HARNESS_DAEMON_SOCK="$sock_path" "$POST_COMMAND_HOOKS" >/dev/null
  [ -f "$pending_cwd" ] || { echo "Daemon ON post-command with cwd must write $pending_cwd" >&2; return 1; }
  assert_json_field "$pending_cwd" ".conversationId" "conv-parity"
  rm -f "$pending_cwd"
  printf '%s' "$p_post_cwd" | HARNESS_DISABLE_DAEMON="1" "$POST_COMMAND_HOOKS" >/dev/null
  [ -f "$pending_cwd" ] || { echo "Cold OFF post-command with cwd must write $pending_cwd" >&2; return 1; }
  assert_json_field "$pending_cwd" ".conversationId" "conv-parity"
  rm -f "$pending_cwd"

  # 3. detached-wt-* parity across commits (daemon ON vs cold OFF)
  "$STAMP_GATE" context7 --workspace "$wt_detached" --package "zod" --version "3.24.0" --source "locked"
  echo "export const det = 1;" > "$wt_detached/det.ts"
  git -C "$wt_detached" add det.ts
  git -C "$wt_detached" commit -m "feat: detached commit" --quiet

  local p_det_pkg p_det_unstamped out_dp_on out_dp_off out_du_on out_du_off
  p_det_pkg=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_detached" \
    '{workspacePaths: [$ws], cwd: $cwd, toolCall: {name: "run_command", args: {CommandLine: "npm install zod"}}}')
  p_det_unstamped=$(jq -nc --arg ws "$main_repo" --arg cwd "$wt_detached" \
    '{workspacePaths: [$ws], cwd: $cwd, toolCall: {name: "run_command", args: {CommandLine: "npm install express"}}}')

  out_dp_on=$(printf '%s' "$p_det_pkg" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  out_dp_off=$(printf '%s' "$p_det_pkg" | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_dp_on" ".decision" "allow" "Daemon ON must preserve detached-wt-* context7 stamp across commit"
  assert_json_field "$out_dp_off" ".decision" "allow" "Cold OFF must preserve detached-wt-* context7 stamp across commit"

  out_du_on=$(printf '%s' "$p_det_unstamped" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  out_du_off=$(printf '%s' "$p_det_unstamped" | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$out_du_on" ".decision" "deny" "Daemon ON must deny unstamped pkg in detached-wt-*"
  assert_json_field "$out_du_off" ".decision" "deny" "Cold OFF must deny unstamped pkg in detached-wt-*"

  # 4. Parallel same-role dispatch parity (1st consumed via daemon ON, 2nd via cold OFF, 3rd denied on both)
  "$STAMP_GATE" dispatch --role "Daemon Queue Role" --type "self" --tier "bounded_execution" --conversation-id "conv-d1" --workspace "$main_repo"
  "$STAMP_GATE" dispatch --role "Daemon Queue Role" --type "self" --tier "multi_module_integration" --conversation-id "conv-d2" --workspace "$main_repo"

  local out_dq1 out_dq2 out_dq3_on out_dq3_off
  out_dq1=$(jq -nc --arg ws "$main_repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-d1",
    toolCall: {name: "invoke_subagent", args: {TypeName: "self", Role: "Daemon Queue Role", Prompt: "Q1"}}
  }' | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_dq1" ".decision" "allow"
  assert_json_field "$out_dq1" ".overwrite.Model" "flash"

  out_dq2=$(jq -nc --arg ws "$main_repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-d2",
    toolCall: {name: "invoke_subagent", args: {TypeName: "self", Role: "Daemon Queue Role", Prompt: "Q2"}}
  }' | HARNESS_DISABLE_DAEMON="1" "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_dq2" ".decision" "allow"
  assert_json_field "$out_dq2" ".overwrite.Model" "inherit"

  out_dq3_on=$(jq -nc --arg ws "$main_repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-d1",
    toolCall: {name: "invoke_subagent", args: {TypeName: "self", Role: "Daemon Queue Role", Prompt: "Q3"}}
  }' | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_SUBAGENT_GUARD")
  out_dq3_off=$(jq -nc --arg ws "$main_repo" '{
    workspacePaths: [$ws],
    conversationId: "conv-d1",
    toolCall: {name: "invoke_subagent", args: {TypeName: "self", Role: "Daemon Queue Role", Prompt: "Q3"}}
  }' | HARNESS_DISABLE_DAEMON="1" "$PRE_SUBAGENT_GUARD")
  assert_json_field "$out_dq3_on" ".decision" "deny" "Daemon ON must deny after queue exhausted"
  assert_json_field "$out_dq3_off" ".decision" "deny" "Cold OFF must deny after queue exhausted"
}

test_daemon_impeccable_parity_and_ui_stamp_tree_state() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid mock_bin
  repo=$(make_temp_repo)
  sock_dir=$(mktemp -d "/tmp/hd-imp.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-imp-d.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  # 1. .impeccable/ edit parity (daemon ON vs cold OFF)
  local p_imp_edit on_edit off_edit
  p_imp_edit=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "write_file", args: {Path: ".impeccable/hook.cache.json", Content: "{}"}}}')
  on_edit=$(printf '%s' "$p_imp_edit" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_EDIT_GUARD")
  off_edit=$(printf '%s' "$p_imp_edit" | HARNESS_DISABLE_DAEMON="1" "$PRE_EDIT_GUARD")
  assert_json_field "$on_edit" ".decision" "allow" "Daemon ON must allow .impeccable/ cache writes"
  assert_json_field "$off_edit" ".decision" "allow" "Cold OFF must allow .impeccable/ cache writes"

  # 2. npx impeccable live guard parity (daemon ON vs cold OFF)
  local p_live on_live off_live
  p_live=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: "npx impeccable live"}}}')
  on_live=$(printf '%s' "$p_live" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD")
  off_live=$(printf '%s' "$p_live" | HARNESS_DISABLE_DAEMON="1" "$PRE_COMMAND_GUARD")
  assert_json_field "$on_live" ".decision" "deny" "Daemon ON must deny unguarded npx impeccable live"
  assert_json_field "$off_live" ".decision" "deny" "Cold OFF must deny unguarded npx impeccable live"

  # 3. tree-state.json tracks uiStampStatus fresh -> stale across UI commit
  git -C "$repo" checkout -b "feat/daemon-ui" --quiet
  mkdir -p "$repo/src"
  echo "export const Hero = () => <section />;" > "$repo/src/Hero.tsx"
  git -C "$repo" add src/Hero.tsx
  git -C "$repo" commit -m "feat: add Hero.tsx" --quiet

  mock_bin="$repo/.mock-impeccable"
  cat << 'EOF' > "$mock_bin"
#!/usr/bin/env bash
echo '[]'
exit 0
EOF
  chmod +x "$mock_bin"
  HARNESS_IMPECCABLE_BIN="$mock_bin" "$REPO_ROOT/scripts/stamp-gate.sh" ui --workspace "$repo" --verdict PASS --p0 0 --p1 0

  # Register workspace with daemon and wait for fresh uiStampStatus in tree-state.json
  printf '%s' "$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}')" | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START" >/dev/null
  _wait_for_file_jq "$repo/.harness/cache/tree-state.json" '.uiStampStatus == "fresh" and .uiStampValid == true' 50 \
    || { echo "tree-state.json did not record fresh uiStampStatus" >&2; return 1; }

  # Commit another UI edit -> daemon refreshes tree-state.json to stale
  echo "export const Hero = () => <section>v2</section>;" > "$repo/src/Hero.tsx"
  git -C "$repo" add src/Hero.tsx
  git -C "$repo" commit -m "feat: update Hero.tsx" --quiet
  _wait_for_file_jq "$repo/.harness/cache/tree-state.json" '.uiStampStatus == "stale" and .uiStampValid == false' 50 \
    || { echo "tree-state.json did not transition uiStampStatus to stale" >&2; return 1; }
}

test_daemon_run_workflow_and_deprecation_parity() {
  trap _td_cleanup EXIT INT TERM
  local repo sock_dir data_dir sock_path dpid
  repo=$(make_temp_repo)
  git -C "$repo" checkout -b "feat/daemon-5layer" --quiet
  sock_dir=$(mktemp -d "/tmp/hd-5l.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-d5l.XXXXXX")
  _TD_DIRS+=("$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  # 1. SessionStart deprecation warning parity (Argon vs Neon)
  local p_dep on_dep off_dep p_act on_act off_act
  p_dep=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], modelName: "Orchestrator (Argon)"}')
  on_dep=$(printf '%s' "$p_dep" | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  off_dep=$(printf '%s' "$p_dep" | HARNESS_DISABLE_DAEMON=1 "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_contains "$on_dep" "[MODEL DEPRECATION WARNING]" "Daemon SessionStart warns on Orchestrator (Argon)"
  assert_contains "$off_dep" "[MODEL DEPRECATION WARNING]" "Fallback SessionStart warns on Orchestrator (Argon)"

  p_act=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], modelName: "Gemini 4 Neon (Extra)"}')
  on_act=$(printf '%s' "$p_act" | HARNESS_DAEMON_SOCK="$sock_path" "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  off_act=$(printf '%s' "$p_act" | HARNESS_DISABLE_DAEMON=1 "$SESSION_START" | jq -r '.injectSteps[0].systemMessage.systemMessage')
  assert_not_contains "$on_act" "[MODEL DEPRECATION WARNING]" "Daemon SessionStart silent on Neon Extra"
  assert_not_contains "$off_act" "[MODEL DEPRECATION WARNING]" "Fallback SessionStart silent on Neon Extra"

  # 2. run_workflow pre-subagent guard parity (allow vs deny)
  local pre_subagent_guard="$REPO_ROOT/scripts/hooks/pre-subagent-guard.sh"
  local p_wf_deny p_wf_allow on_wf_deny off_wf_deny on_wf_allow off_wf_allow
  p_wf_deny=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_workflow", args: {Description: "Bad tier", Script: "agent(prompt=\"x\", model=\"sonnet\")"}}}')
  on_wf_deny=$(printf '%s' "$p_wf_deny" | HARNESS_DAEMON_SOCK="$sock_path" "$pre_subagent_guard")
  off_wf_deny=$(printf '%s' "$p_wf_deny" | HARNESS_DISABLE_DAEMON=1 "$pre_subagent_guard")
  assert_json_field "$on_wf_deny" ".decision" "deny" "Daemon denies invalid run_workflow model tier"
  assert_json_field "$off_wf_deny" ".decision" "deny" "Fallback denies invalid run_workflow model tier"

  p_wf_allow=$(jq -nc --arg ws "$repo" '{workspacePaths: [$ws], toolCall: {name: "run_workflow", args: {Description: "Good workflow", Script: "agent(prompt=\"x\", model=\"pro\")"}}}')
  on_wf_allow=$(printf '%s' "$p_wf_allow" | HARNESS_DAEMON_SOCK="$sock_path" "$pre_subagent_guard")
  off_wf_allow=$(printf '%s' "$p_wf_allow" | HARNESS_DISABLE_DAEMON=1 "$pre_subagent_guard")
  assert_json_field "$on_wf_allow" ".decision" "allow" "Daemon allows valid run_workflow"
  assert_json_field "$off_wf_allow" ".decision" "allow" "Fallback allows valid run_workflow"
}

test_faz2_bypass_and_virtual_branch_daemon_parity() {
  trap _td_cleanup EXIT INT TERM
  local parent_dir bare_remote repo other_repo sock_dir data_dir sock_path dpid
  parent_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-f2-ws.XXXXXX")
  bare_remote=$(mktemp -d "${TMPDIR:-/tmp}/hd-f2-bare.XXXXXX")
  sock_dir=$(mktemp -d "/tmp/hd-f2.XXXXXX")
  data_dir=$(mktemp -d "${TMPDIR:-/tmp}/hd-f2d.XXXXXX")
  _TD_DIRS+=("$parent_dir" "$bare_remote" "$sock_dir" "$data_dir")
  sock_path="$sock_dir/d.sock"

  git init --bare --quiet -b main "$bare_remote"
  repo="$parent_dir/repo"
  git init --quiet -b main "$repo" 2>/dev/null || (git init --quiet "$repo" && git -C "$repo" checkout -b main --quiet)
  git -C "$repo" config user.name "Harness Test"
  git -C "$repo" config user.email "harness@test.local"
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" remote add origin "$bare_remote"
  git -C "$repo" push -u origin main --quiet 2>/dev/null || git -C "$repo" push origin HEAD:main --quiet
  git -C "$repo" checkout -b "feat/x" --quiet
  echo "feat" > "$repo/feat.txt"
  git -C "$repo" add feat.txt
  git -C "$repo" commit -m "feat: x" --quiet

  other_repo="$parent_dir/other-repo"
  git clone --quiet "$bare_remote" "$other_repo"
  git -C "$other_repo" config user.name "Harness Test"
  git -C "$other_repo" config user.email "harness@test.local"
  git -C "$other_repo" checkout -B main origin/main --quiet

  HARNESS_DAEMON_SOCK="$sock_path" \
  HARNESS_DAEMON_DATA_DIR="$data_dir" \
  HARNESS_SKIP_SHELL_PATH_SYNC="1" \
  HARNESS_DAEMON_POLL_INTERVAL_SEC="0.2" \
  python3 -B "$DAEMON_PY" >/dev/null 2>&1 &
  dpid=$!
  _TD_PIDS+=("$dpid")
  _wait_for_socket_health "$sock_path" 50 || { echo "Daemon did not start" >&2; return 1; }

  # Prove daemon actually serves requests (activeWorkspaces rises from 0 to >= 1)
  local pre_ws post_ws
  pre_ws=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.activeWorkspaces')
  assert_eq "0" "$pre_ws" "Daemon must start with 0 registered workspaces before parity checks"

  local cmd payload on_out off_out
  for cmd in \
    "bash -c 'gh pr create --fill'" \
    'eval "gh pr create --fill"' \
    'x=gh; $x pr create --fill' \
    'x=gh; "$x" pr create --fill' \
    "bash -c -- 'gh pr create --fill'" \
    "bash -O extglob -c 'gh pr create --fill'" \
    "git -c core.hooksPath=/tmp/empty commit -m x" \
    "git config alias.p '!gh pr create'" \
    "gh api repos/o/r/pulls -X POST -f head=feat/x -f base=main" \
    "curl -X POST https://api.github.com/repos/o/r/pulls" \
    "git checkout main && git merge feat/x" \
    "git checkout -t origin/main && git merge feat/x" \
    "pushd ../other-repo && git push" \
    $'bash $"-c" \'gh pr create --fill\'' \
    "env -uFOOSX gh pr create --fill" \
    "gh pr -R owner/repo create --fill" \
    "git push --all origin"
  do
    payload=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" \
      '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')
    on_out=$(printf '%s' "$payload" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD" | jq -c .)
    off_out=$(printf '%s' "$payload" | HARNESS_DISABLE_DAEMON=1 "$PRE_COMMAND_GUARD" | jq -c .)
    assert_json_field "$on_out" ".decision" "deny" "Daemon must deny Faz 2 bypass: $cmd"
    assert_json_field "$off_out" ".decision" "deny" "Cold fallback must deny Faz 2 bypass: $cmd"
    [ -n "$(printf '%s' "$on_out" | jq -r '.reason // ""')" ] || { echo "Expected non-empty deny reason for: $cmd" >&2; return 1; }
    assert_eq "$off_out" "$on_out" "Daemon and cold fallback JSON must match for: $cmd"
  done

  post_ws=$(curl -fsS --unix-socket "$sock_path" "http://localhost/health" | jq -r '.activeWorkspaces')
  [ "$post_ws" -ge 1 ] || { echo "Expected daemon activeWorkspaces >= 1 after live handling (got $post_ws)" >&2; return 1; }

  # Daemon vs fallback parity for -ec merge on main (other_repo)
  payload=$(jq -nc --arg ws "$other_repo" --arg cmd "/bin/bash -ec 'git merge feat/x'" \
    '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')
  on_out=$(printf '%s' "$payload" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD" | jq -c .)
  off_out=$(printf '%s' "$payload" | HARNESS_DISABLE_DAEMON=1 "$PRE_COMMAND_GUARD" | jq -c .)
  assert_json_field "$on_out" ".decision" "deny" "Daemon must deny /bin/bash -ec merge on main"
  assert_eq "$off_out" "$on_out" "Daemon and cold fallback JSON must match for -ec merge"

  # Allow-side parity cases (virtual branch file checkout, pushd+popd, feature switch, read-only API; bare git push exercises is_protected_branch)
  for cmd in \
    "bash -c 'git status'" \
    "git checkout -- README.md && git push" \
    "pushd ../other-repo && popd && git push" \
    "git switch -c feat/ok && git push" \
    "gh api repos/o/r/pulls" \
    "curl https://api.github.com/zen"
  do
    payload=$(jq -nc --arg ws "$repo" --arg cmd "$cmd" \
      '{workspacePaths: [$ws], toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')
    on_out=$(printf '%s' "$payload" | HARNESS_DAEMON_SOCK="$sock_path" "$PRE_COMMAND_GUARD" | jq -c .)
    off_out=$(printf '%s' "$payload" | HARNESS_DISABLE_DAEMON=1 "$PRE_COMMAND_GUARD" | jq -c .)
    assert_json_field "$on_out" ".decision" "allow" "Daemon must allow benign command: $cmd"
    assert_eq "$off_out" "$on_out" "Daemon and cold fallback JSON must match for allow command: $cmd"
  done

  # Session-start through daemon installs reference-transaction hook & swallows OSError gracefully on read-only hooks dir
  local ss_script="$REPO_ROOT/scripts/hooks/session-start.sh"
  jq -nc --arg ws "$repo" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$ss_script" >/dev/null
  [ -x "$repo/.git/hooks/reference-transaction" ] || { echo "Daemon session-start must install reference-transaction hook" >&2; return 1; }

  if ! _should_skip_nonexec_mode_for_root; then
    local ro_repo ro_on_out ro_off_out
    ro_repo=$(make_temp_repo)
    chmod 0555 "$ro_repo/.git/hooks"
    ro_on_out=$(jq -nc --arg ws "$ro_repo" '{workspacePaths: [$ws]}' | HARNESS_DAEMON_SOCK="$sock_path" "$ss_script")
    ro_off_out=$(jq -nc --arg ws "$ro_repo" '{workspacePaths: [$ws]}' | HARNESS_DISABLE_DAEMON=1 "$ss_script")
    chmod 0755 "$ro_repo/.git/hooks"
    [ ! -e "$ro_repo/.git/hooks/reference-transaction" ] || { echo "Read-only hooks dir must not contain installed hook" >&2; return 1; }
    assert_contains "$ro_on_out" "Active Git Branch: main" "Daemon session-start must still emit valid payload containing Active Git Branch on read-only hooks dir"
    assert_contains "$ro_off_out" "Active Git Branch: main" "Cold fallback session-start must still emit valid payload containing Active Git Branch on read-only hooks dir"
    local ro_doc
    ro_doc=$(HARNESS_DISABLE_DAEMON=1 "$DOCTOR_SH" --workspace "$ro_repo" --json || true)
    jq -e '.checks[] | select(.name == "git_hooks") | .status == "WARN" and (.message | contains("not installed"))' <<<"$ro_doc" >/dev/null || {
      echo "Expected git_hooks WARN (not installed) in doctor output after read-only hooks install skip: $ro_doc" >&2
      return 1
    }
    curl -fsS --unix-socket "$sock_path" "http://localhost/health" >/dev/null || { echo "Daemon must stay healthy after read-only hooks OSError" >&2; return 1; }
  fi
}

# Daemon tests include strict latency budgets (e.g., 500ms); keep intra-suite execution serial.
HARNESS_TEST_FUNC_JOBS=1 run_tests "$@"
