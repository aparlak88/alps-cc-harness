"""Operational context shields (quiet, mobile-logs), telemetry reports (retro, lessons-suggest), and the pre-pr-run pipeline.

All output and logs stay inside `<project>/.harness/`; noisy command output is reduced to a byte-capped error slice.
"""
from __future__ import annotations
import contextlib
from datetime import datetime, timedelta, timezone
import os, re, shutil, subprocess, time  # noqa: E401
from pathlib import Path
from typing import Any, Optional, Sequence
from harness_lib import (
    EXIT_CIRCUIT_BREAKER, EXIT_FAIL, EXIT_PROVIDER_UNAVAILABLE,
    GateResult, HarnessContext, TRACK_CLASSES, dispatch_command, format_gate_result, normalize_rel_path, state as state_mod)
WARN_LINE_RE = re.compile(r"\b(?:warning|warn)\b|\b(?:CS|TS)\d{4}\b", re.IGNORECASE)
ERR_SLICE_RE = re.compile(r"(?:(?<!\b0\s)error|exception|(?<!\b0\s)fail|fatal|panic|traceback|assert|syntax|remediation:)", re.IGNORECASE)
AGR_FITNESS_RE = re.compile(r"(?<![A-Za-z0-9])AGR[-_](\d{3,})(?!\d)")
IOS_NOISE_RE = re.compile(r"(?:runningboardd|SpringBoard|mDNSResponder|CoreAnalytics|symptomsd|analyticsd|distnoted|dasd|powerd)", re.IGNORECASE)
ANDROID_NOISE_RE = re.compile(r"(?:WindowManager|SurfaceFlinger|WifiService|ActivityTaskManager|AudioFlinger|InputDispatcher|system_server)", re.IGNORECASE)
ANDROID_KEEP_RE = re.compile(r"(?:FATAL EXCEPTION|ANR|AndroidRuntime|NullPointerException|Crash|Exception|Error|E/|F/)", re.IGNORECASE)
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
DUR_RE = re.compile(r"^(\d+)([smhd])?$")
# A child exiting 42/43 must never be mistaken for the harness review exit codes.
RESERVED_EXIT_CODES = frozenset({EXIT_PROVIDER_UNAVAILABLE, EXIT_CIRCUIT_BREAKER})
PINNED_LOG_NAMES = frozenset({"last.log", "mobile-ios-last.log", "mobile-android-last.log"})
def _num_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool) or (isinstance(val, str) and not val.strip()): return default
    try: return int(val)
    except (TypeError, ValueError): return default
def _num_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool) or (isinstance(val, str) and not val.strip()): return default
    try: return float(val)
    except (TypeError, ValueError): return default
def _lexical_safe_path(raw_path: str, default_base: Path, allowed_roots: Sequence[Path]) -> tuple[Optional[Path], str]:
    """Validate lexical containment inside allowed_roots BEFORE calling lstat/is_symlink/resolve."""
    if not raw_path or "\x00" in raw_path: return None, "invalid-empty-path"
    norm = os.path.normpath(raw_path if os.path.isabs(raw_path) else os.path.join(str(default_base), raw_path))
    matched_root = next((Path(os.path.normpath(str(r))) for r in allowed_roots if norm == os.path.normpath(str(r)) or norm.startswith(os.path.normpath(str(r)).rstrip(os.sep) + os.sep)), None)
    if matched_root is None: return None, "outside-allowed-roots"
    cur = matched_root
    if cur.is_symlink(): return None, "symlink-rejected"
    for part in Path(norm).relative_to(matched_root).parts:
        cur = cur / part
        if cur.is_symlink(): return None, "symlink-rejected"
    resolved = cur.resolve()
    return (resolved, "") if any(state_mod.is_path_within(r, resolved) for r in allowed_roots) else (None, "outside-allowed-roots")
def _prune_old_logs(logs_dir: Path, keep: int = 25) -> None:
    if not logs_dir.is_dir(): return
    candidates = sorted((p for p in logs_dir.glob("*.log") if p.name not in PINNED_LOG_NAMES and not p.is_symlink()), key=lambda p: p.name)
    for old_p in candidates[:-keep] if len(candidates) > keep else ():
        with contextlib.suppress(OSError): old_p.unlink()
def _extract_smart_error_slice(lines: Sequence[str], cap: int = 80, max_line_chars: int = 500, max_total_bytes: int = 12_000) -> list[str]:
    if len(lines) <= cap:
        candidates = list(lines)
    else:
        err_idx = [i for i, ln in enumerate(lines) if ERR_SLICE_RE.search(ln)]
        picked = [*err_idx[:16], *err_idx[-10:]] if len(err_idx) > 26 else err_idx
        selected: set[int] = set()
        for idx in picked:
            for i in (idx - 1, idx, idx + 1):
                if 0 <= i < len(lines) and len(selected) < cap: selected.add(i)
        rem = cap - len(selected)
        if rem > 0: selected.update(range(max(0, len(lines) - rem), len(lines)))
        candidates = [lines[i] for i in sorted(selected)[:cap]]
    notice = "... [output truncated; inspect .harness/logs/last.log]"
    notice_bytes = len(notice.encode("utf-8"))
    out: list[str] = []
    used_bytes = 0
    for ln in candidates:
        trunc = f"{ln[:max_line_chars]}... [truncated {len(ln) - max_line_chars} chars]" if len(ln) > max_line_chars else ln
        line_bytes = len(trunc.encode("utf-8")) + (1 if out else 0)
        if used_bytes + line_bytes > max_total_bytes:
            while out and used_bytes + 1 + notice_bytes > max_total_bytes:
                removed = out.pop()
                used_bytes -= len(removed.encode("utf-8")) + (1 if out else 0)
            out.append(notice)
            break
        out.append(trunc)
        used_bytes += line_bytes
    return out
def _normalize_child_rc(raw_rc: int) -> int:
    return 0 if raw_rc == 0 else ((128 + abs(raw_rc)) if raw_rc < 0 else (EXIT_FAIL if raw_rc in RESERVED_EXIT_CODES else raw_rc))
def cmd_quiet(args: Any, ctx: HarnessContext) -> GateResult:
    """Execute a noisy build/test command quietly, writing .harness/logs/last.log and emitting failing fitness rule_hits."""
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", str(getattr(args, "label", "") or "task")).strip("-") or "task"
    as_json = bool(getattr(args, "json", False))
    cmd_list = list(getattr(args, "cmd", []) or [])
    cmd_list = cmd_list[1:] if (cmd_list and cmd_list[0] == "--") else cmd_list
    if not cmd_list: return GateResult(ok=False, gate="quiet", summary="missing-command")
    ctx.logs_dir.mkdir(parents=True, exist_ok=True)
    run_log = ctx.logs_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}-{label}.log"
    last_log = ctx.logs_dir / "last.log"
    timeout_s = max(10, _num_int(os.environ.get("HARNESS_QUIET_TIMEOUT_SEC"), 900))
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd_list, cwd=str(ctx.workspace), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout_s)
        raw_out, raw_rc = proc.stdout or "", proc.returncode
    except subprocess.TimeoutExpired as exc:
        p_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        raw_out, raw_rc = f"{p_out}\nCommand timed out after {timeout_s}s\n", 124
    except OSError as exc:
        raw_out, raw_rc = f"Failed to execute {cmd_list[0]}: {exc}\n", 127
    elapsed = time.monotonic() - t0
    state_mod.atomic_write_text(run_log, raw_out)
    state_mod.atomic_write_text(last_log, raw_out)
    _prune_old_logs(ctx.logs_dir)
    raw_bytes = len(raw_out.encode("utf-8"))
    out_lines = [ln.rstrip("\r") for ln in raw_out.splitlines()]
    if raw_rc == 0:
        warnings = sum(1 for ln in out_lines if WARN_LINE_RE.search(ln))
        summary = f"[{label}] ({elapsed:.1f}s, warnings={warnings}, log=.harness/logs/last.log)"
        res = GateResult(ok=True, gate="quiet", summary=summary, data={"label": label, "exitCode": 0, "childExitCode": 0, "warnings": warnings, "logPath": str(last_log)})
        emitted_b = len((format_gate_result(res, as_json=as_json) + "\n").encode("utf-8"))
        state_mod.append_metric(ctx.main_project_root, "context_shield", {"label": label, "rawBytes": raw_bytes, "emittedBytes": emitted_b, "exitCode": 0})
        return res
    eff_rc = _normalize_child_rc(raw_rc)
    for num in dict.fromkeys(num for ln in out_lines if ERR_SLICE_RE.search(ln) for num in AGR_FITNESS_RE.findall(ln)):
        state_mod.append_metric(ctx.main_project_root, "rule_hit", {"ruleId": f"AGR-{num}", "source": "fitness_test"})
    slice_80 = _extract_smart_error_slice(out_lines, cap=80)
    summary = f"[{label}] (exit={raw_rc}, log=.harness/logs/last.log)"
    rendered_fail = f"FAIL quiet {summary}\n" + ("\n".join(slice_80) + "\n" if slice_80 else "")
    res = GateResult(
        ok=False, gate="quiet", exit_code=eff_rc, summary=summary, details=slice_80,
        data={"label": label, "exitCode": eff_rc, "childExitCode": raw_rc, "logPath": str(last_log)}, raw_stdout=None if as_json else rendered_fail,
    )
    emitted_b = len((format_gate_result(res, as_json=True) + "\n").encode("utf-8")) if as_json else len(rendered_fail.encode("utf-8"))
    state_mod.append_metric(ctx.main_project_root, "context_shield", {"label": label, "rawBytes": raw_bytes, "emittedBytes": emitted_b, "exitCode": eff_rc})
    return res
def _resolve_in_project_screenshot(ctx: HarnessContext, raw_shot: str) -> tuple[Optional[Path], str]:
    allowed_logs = [ctx.main_project_root / ".harness" / "logs", ctx.workspace / ".harness" / "logs"]
    resolved, err = _lexical_safe_path(raw_shot, ctx.workspace, allowed_logs)
    if resolved is None: return None, "screenshot-cannot-target-symlink" if err == "symlink-rejected" else "screenshot-must-be-inside-harness-logs"
    if not resolved.name.lower().endswith(".png") or resolved.name.startswith("."): return None, "screenshot-must-have-png-extension"
    return resolved, ""
def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    if target_path.is_symlink(): raise OSError("refusing symlink target")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = target_path.parent / f".{target_path.name}.tmp.{os.getpid()}"
    # O_EXCL|O_NOFOLLOW: a pre-planted temp name (file or symlink) can never redirect the bytes outside the project.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, target_path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
def _parse_android_since_arg(last_dur: str) -> list[str]:
    m = DUR_RE.fullmatch(last_dur)
    if not m: return []
    sec = int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2) or "m"]
    return ["-T", (datetime.now() - timedelta(seconds=sec)).strftime("%m-%d %H:%M:%S.000")] if sec > 0 else []
def cmd_mobile_logs(args: Any, ctx: HarnessContext) -> GateResult:
    """Capture and filter iOS simctl or Android adb logcat strictly in-project without external DiagnosticReports reads."""
    platform, as_json = str(getattr(args, "platform", "") or "").strip(), bool(getattr(args, "json", False))
    if platform not in ("ios", "android"): return GateResult(ok=False, gate="mobile-logs", summary=f"invalid-platform:{platform}")
    bundle_id, package = str(getattr(args, "bundle_id", "") or "").strip(), str(getattr(args, "package", "") or "").strip()
    last_dur, raw_shot = str(getattr(args, "last", "5m") or "5m").strip(), str(getattr(args, "screenshot", "") or "").strip()
    for ident in (bundle_id, package, last_dur):
        if ident and (ident.startswith("-") or not SAFE_ID_RE.fullmatch(ident)):
            return GateResult(ok=False, gate="mobile-logs", summary=f"invalid-identifier:{ident}")
    shot_path: Optional[Path] = None
    if raw_shot:
        shot_path, s_err = _resolve_in_project_screenshot(ctx, raw_shot)
        if shot_path is None: return GateResult(ok=False, gate="mobile-logs", summary=s_err)
    ctx.logs_dir.mkdir(parents=True, exist_ok=True)
    if platform == "ios":
        xcrun_bin = os.environ.get("HARNESS_XCRUN_BIN", "").strip() or shutil.which("xcrun") or ""
        if not xcrun_bin: return GateResult(ok=False, gate="mobile-logs", summary="xcrun-not-found")
        cmd = [xcrun_bin, "simctl", "spawn", "booted", "log", "show", "--style", "compact", "--last", last_dur]
        if bundle_id: cmd.extend(["--predicate", f"subsystem CONTAINS '{bundle_id}' OR processImagePath CONTAINS '{bundle_id}' OR composedMessage CONTAINS '{bundle_id}'"])
        try: proc = subprocess.run(cmd, cwd=str(ctx.workspace), capture_output=True, text=True, errors="replace", timeout=20)
        except (OSError, subprocess.TimeoutExpired) as exc: return GateResult(ok=False, gate="mobile-logs", summary=f"simctl-failed:{exc}")
        if proc.returncode != 0 and not (proc.stdout or "").strip(): return GateResult(ok=False, gate="mobile-logs", summary=f"simctl-exit-{proc.returncode}")
        raw_dump = f"{proc.stdout or ''}{proc.stderr or ''}"
        log_path = state_mod.atomic_write_text(ctx.logs_dir / "mobile-ios-last.log", raw_dump)
        if shot_path is not None:
            shot_path.parent.mkdir(parents=True, exist_ok=True)
            s_proc = subprocess.run([xcrun_bin, "simctl", "io", "booted", "screenshot", str(shot_path)], cwd=str(ctx.workspace), capture_output=True, timeout=15)
            if s_proc.returncode != 0: return GateResult(ok=False, gate="mobile-logs", summary=f"simctl-screenshot-failed:rc={s_proc.returncode}")
        filtered = [ln.rstrip("\r") for ln in raw_dump.splitlines() if ln.strip() and (not IOS_NOISE_RE.search(ln) or (bundle_id and bundle_id in ln))][-100:]
    else:
        adb_bin = os.environ.get("HARNESS_ADB_BIN", "").strip() or shutil.which("adb") or ""
        if not adb_bin: return GateResult(ok=False, gate="mobile-logs", summary="adb-not-found")
        pid = ""
        if package:
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                p_res = subprocess.run([adb_bin, "shell", "pidof", package], cwd=str(ctx.workspace), capture_output=True, text=True, timeout=10)
                tok = (p_res.stdout or "").strip().split()
                pid = tok[0] if (tok and tok[0].isdigit()) else ""
        since_args = _parse_android_since_arg(last_dur)
        try:
            m_proc = subprocess.run([adb_bin, "logcat", "-d", *since_args, *([f"--pid={pid}"] if pid else [])], cwd=str(ctx.workspace), capture_output=True, text=True, errors="replace", timeout=20)
            c_proc = subprocess.run([adb_bin, "logcat", "-b", "crash", "-d", *since_args], cwd=str(ctx.workspace), capture_output=True, text=True, errors="replace", timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc: return GateResult(ok=False, gate="mobile-logs", summary=f"adb-failed:{exc}")
        if m_proc.returncode != 0 and c_proc.returncode != 0: return GateResult(ok=False, gate="mobile-logs", summary=f"adb-logcat-exit-{m_proc.returncode}")
        crash_txt, main_txt = (c_proc.stdout or "").strip(), (m_proc.stdout or "")
        raw_dump = f"=== CRASH BUFFER ===\n{crash_txt}\n=== MAIN LOGCAT ===\n{main_txt}" if crash_txt else main_txt
        log_path = state_mod.atomic_write_text(ctx.logs_dir / "mobile-android-last.log", raw_dump)
        if shot_path is not None:
            s_proc = subprocess.run([adb_bin, "exec-out", "screencap", "-p"], cwd=str(ctx.workspace), capture_output=True, timeout=15)
            if s_proc.returncode != 0 or not s_proc.stdout: return GateResult(ok=False, gate="mobile-logs", summary=f"adb-screencap-failed:rc={s_proc.returncode}")
            try: _atomic_write_bytes(shot_path, s_proc.stdout)
            except OSError as exc: return GateResult(ok=False, gate="mobile-logs", summary=f"screenshot-write-failed:{exc.__class__.__name__}")
        filtered = [ln.rstrip("\r") for ln in crash_txt.splitlines() if ln.strip()]
        filtered.extend(ln.rstrip("\r") for ln in main_txt.splitlines() if ln.strip() and not ANDROID_NOISE_RE.search(ln) and ((package and package in ln) or ANDROID_KEEP_RE.search(ln)))
        filtered = filtered[-100:]
    summary = f"platform={platform} lines={len(filtered)} log=.harness/logs/{log_path.name}"
    rendered_txt = f"OK mobile-logs {summary}\n" + ("\n".join(filtered) + "\n" if filtered else "")
    res = GateResult(ok=True, gate="mobile-logs", summary=summary, data={"platform": platform, "logPath": str(log_path), "lines": filtered}, raw_stdout=None if as_json else rendered_txt)
    emitted_bytes = len((format_gate_result(res, as_json=True) + "\n").encode("utf-8")) if as_json else len(rendered_txt.encode("utf-8"))
    state_mod.append_metric(ctx.main_project_root, "context_shield", {"label": f"mobile-{platform}", "rawBytes": len(raw_dump.encode("utf-8")), "emittedBytes": emitted_bytes, "exitCode": 0})
    return res
def _sanitize_md(val: Any) -> str: return re.sub(r"[\r\n`]+", " ", str(val or "")).strip()
def _percentile(vals: Sequence[float], pct: float) -> float:
    if not vals: return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))], 2)
def _collect_lesson_candidates(records: Sequence[dict[str, Any]]) -> list[str]:
    escapes, rule_counts, survivors, catch_branches = [], {}, {}, {}
    shield_leaks, bad_provs, big_branches, mut_needs_llm, mut_skipped_big = [], {}, set(), 0, 0
    for rec in records:
        if str(rec.get("kind") or "") == "lifecycle_closed" and _num_int(rec.get("netLocDelta")) > 50 and rec.get("branch"):
            big_branches.add(str(rec["branch"]))
    for rec in records:
        kind = str(rec.get("kind") or rec.get("gate") or "")
        if kind == "escapeCount":
            c, im = _num_int(rec.get("postPrCritical")), _num_int(rec.get("postPrImportant"))
            dims = ",".join(_sanitize_md(d) for d in (rec.get("escapedDimensions") or [])) or "unspecified"
            if c + im > 0 or rec.get("escapedDimensions"):
                escapes.append(f"- [escape] branch={_sanitize_md(rec.get('branch'))} dims={dims} (critical={c}, important={im}) — promote check into Pre-PR / TDD fitness test.")
        elif kind == "rule_hit" and _sanitize_md(rec.get("ruleId")):
            rid = _sanitize_md(rec.get("ruleId"))
            rule_counts[rid] = rule_counts.get(rid, 0) + 1
        elif kind == "pre_pr_catch" and (_num_int(rec.get("criticalCount")) + _num_int(rec.get("importantCount")) > 0):
            br = _sanitize_md(rec.get("branch") or "branch")
            catch_branches[br] = catch_branches.get(br, 0) + 1
        elif kind in ("mutation_efficiency", "mutation"):
            for s in rec.get("survived") or []:
                if isinstance(s, dict) and s.get("file"):
                    key = (_sanitize_md(s.get("mutator") or "unknown"), _sanitize_md(s["file"]))
                    survivors[key] = survivors.get(key, 0) + 1
            verdict = str(rec.get("verdict") or "")
            if verdict == "needs_llm":
                mut_needs_llm += 1
            elif verdict == "skipped" and str(rec.get("branch") or "") in big_branches:
                mut_skipped_big += 1
        elif kind == "context_shield":
            emitted_b, raw_b = _num_int(rec.get("emittedBytes")), _num_int(rec.get("rawBytes"))
            if emitted_b > 12_288 or (raw_b >= 4_096 and emitted_b >= raw_b):
                shield_leaks.append(f"- [context_shield] {_sanitize_md(rec.get('label') or 'cmd')}: emitted {emitted_b}B (raw {raw_b}B) — inspect quiet/mobile-logs truncation ceiling.")
        elif kind == "provider_attempt" and rec.get("status") in ("unavailable", "insufficient_evidence"):
            pname = _sanitize_md(rec.get("provider") or "unknown")
            bad_provs[pname] = bad_provs.get(pname, 0) + 1
    out = list(escapes)
    out.extend(shield_leaks)
    total_bad_prov = sum(bad_provs.values())
    if total_bad_prov >= 2:
        out.append(f"- [provider] {','.join(sorted(bad_provs))}: {total_bad_prov} unavailable/insufficient_evidence attempt(s) — verify doctor readiness and provider keys.")
    if mut_needs_llm >= 2 or mut_skipped_big >= 1:
        out.append(f"- [mutation_blind_spot] {mut_needs_llm + mut_skipped_big} run(s) reported needs_llm/skipped on production diff — configure .harness/mutation.json or profile coverage.")
    out.extend(f"- [mutation] {fp}: `{m}` mutant survived x{n} — pin exact boundary/branch values in unit tests." for (m, fp), n in sorted(survivors.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 2)
    out.extend(f"- [rule_hit] {r} triggered x{n} — codify as a deterministic CI architectural fitness test." for r, n in sorted(rule_counts.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 2)
    out.extend(f"- [pre-pr] {b}: {n} blocking Pre-PR rounds — add recurring failure pattern to TDD checklist." for b, n in sorted(catch_branches.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 2)
    return out
def _validate_retro_out(ctx: HarnessContext, raw_out: str) -> tuple[Optional[Path], str]:
    allowed_dirs = [ctx.main_project_root / ".harness" / "state", ctx.workspace / ".harness" / "state"]
    resolved, err = _lexical_safe_path(raw_out, ctx.main_project_root, allowed_dirs)
    if resolved is None: return None, "retro-out-cannot-target-symlink" if err == "symlink-rejected" else "retro-out-must-be-md-inside-harness-state"
    if resolved.parent not in {d.resolve() for d in allowed_dirs} or not resolved.name.lower().endswith(".md"):
        return None, "retro-out-must-be-md-inside-harness-state"
    return resolved, ""
def cmd_retro(args: Any, ctx: HarnessContext) -> GateResult:
    """Render read-only quality, latency, mutation, and context-shield telemetry report from .harness/metrics.jsonl."""
    last = _num_int(getattr(args, "last", 10), -1)
    if last < 0: return GateResult(ok=False, gate="retro", summary="invalid-last-count")
    raw_out = str(getattr(args, "out", "") or "").strip()
    out_path: Optional[Path] = None
    if raw_out:
        out_path, err = _validate_retro_out(ctx, raw_out)
        if out_path is None: return GateResult(ok=False, gate="retro", summary=err)
    records = state_mod.read_metrics(ctx.main_project_root)
    window = records[-last:] if last > 0 else records
    escapes = [r for r in window if r.get("kind") == "escapeCount"]
    total_escaped = sum(_num_int(r.get("postPrCritical")) + _num_int(r.get("postPrImportant")) for r in escapes)
    muts = [r for r in window if r.get("kind") == "mutation_efficiency"]
    avg_mut = round(sum(_num_float(r.get("score")) for r in muts) / len(muts), 1) if muts else None
    hooks = [_num_float(r.get("durationMs")) for r in window if r.get("kind") == "hook_latency_ms"]
    shields = [r for r in window if r.get("kind") == "context_shield"]
    saved_b = sum(max(0, _num_int(r.get("rawBytes")) - _num_int(r.get("emittedBytes"))) for r in shields)
    hints = _collect_lesson_candidates(window)
    report = "\n".join([
        "# Harness Telemetry Retro",
        f"- Records analyzed: {len(window)} (total={len(records)})",
        f"- Post-PR escapes: {total_escaped} across {len(escapes)} audit(s)",
        f"- Mutation runs: {len(muts)}" + (f" (avg score={avg_mut}%)" if avg_mut is not None else ""),
        f"- Hook latency: p50={_percentile(hooks, 50)}ms, p95={_percentile(hooks, 95)}ms ({len(hooks)} sample(s))",
        f"- Context shield bytes saved: {saved_b}B across {len(shields)} command(s)",
        "", "## Proposed Improvements (Read-Only)", *(hints or ["- (no anomalies or recurring failures detected)"]),
    ]) + "\n"
    if out_path is not None: state_mod.atomic_write_text(out_path, report)
    return GateResult(
        ok=True, gate="retro", summary=f"records={len(window)} escapes={total_escaped} savedBytes={saved_b}" + (f" out={out_path.name}" if out_path else ""),
        data={"records": len(window), "postPrEscapes": total_escaped, "avgMutationScore": avg_mut, "savedBytes": saved_b, "report": report})
def cmd_lessons_suggest(args: Any, ctx: HarnessContext) -> GateResult:
    """Propose read-only docs/canon/lessons.md rules from recurring metrics without modifying files."""
    records = state_mod.read_metrics(ctx.main_project_root)
    suggestions = _collect_lesson_candidates(records)
    return GateResult(ok=True, gate="lessons-suggest", summary=f"records={len(records)} suggestions={len(suggestions)}", data={"records": len(records), "suggestions": suggestions})
def _mutation_stamp_fresh(ctx: HarnessContext, code_sha: str) -> bool:
    mut = state_mod.read_json_file(ctx.branch_state_dir / "mutation.json") or {}
    thr = max(_num_float(ctx.config.get("mutationThreshold"), 70.0), _num_float(mut.get("threshold"), 0.0))
    return code_sha != "UNBORN" and mut.get("verdict") == "PASS" and mut.get("codeTreeSha") == code_sha and _num_float(mut.get("score"), -1.0) >= thr
def _stage_failure(stage: str, res: GateResult, data: dict[str, Any]) -> GateResult:
    return GateResult(ok=False, gate="pre-pr-run", exit_code=res.exit_code, status=res.status, summary=f"{stage}:{res.summary}", next_cmd=res.next_cmd, details=res.details, data=data)
def cmd_pre_pr_run(args: Any, ctx: HarnessContext) -> GateResult:
    """Run quick_fix exemption or review --auto-stamp -> mutation --auto-stamp -> verify-pr-stamps; fresh stamps skip their stage.

    `--resume` is accepted for CLI compatibility: the pipeline is idempotent, so a re-run continues where it stopped.
    """
    from harness_lib.review import has_dirty_code_tree
    targets = [normalize_rel_path(t) for t in (getattr(args, "target", None) or []) if normalize_rel_path(t)]
    plan_arg, as_json = getattr(args, "plan", None), bool(getattr(args, "json", False))
    if targets: return GateResult(ok=False, gate="pre-pr-run", summary="targets-not-supported-in-pre-pr-run:use-review", next_cmd=f"python3 {ctx.cli_path} review --kind pre-pr --target {targets[0]}")
    if has_dirty_code_tree(ctx.workspace): return GateResult(ok=False, gate="pre-pr-run", summary="dirty-working-tree:commit-or-stash-changes-first")
    t_class = str((state_mod.read_json_file(ctx.branch_state_dir / "track.json") or {}).get("class") or "")
    if t_class not in TRACK_CLASSES: return GateResult(ok=False, gate="pre-pr-run", summary="missing-track-stamp", next_cmd=f"python3 {ctx.cli_path} track --class small_change")
    if t_class == "pr_review": return GateResult(ok=False, gate="pre-pr-run", summary="pr_review-track-is-read-only")
    verify_ns = type("VArgs", (), {"branch": None, "json": as_json})()
    if t_class == "quick_fix":
        v_res = dispatch_command("verify-pr-stamps", verify_ns, ctx)
        if not v_res.ok: return GateResult(ok=False, gate="pre-pr-run", exit_code=v_res.exit_code, status=v_res.status, summary=v_res.summary, next_cmd=v_res.next_cmd, details=v_res.details, data=v_res.data)
        return GateResult(ok=True, gate="pre-pr-run", summary=f"quick_fix-exempt ({v_res.summary})", data={"track": "quick_fix", "exempt": True, "verify": v_res.data})
    cur_sha = state_mod.compute_code_tree_sha(ctx.workspace)
    pr_stamp = state_mod.read_json_file(ctx.branch_state_dir / "pr-review-pass.json") or {}
    review_fresh = cur_sha != "UNBORN" and pr_stamp.get("verdict") == "PASS" and pr_stamp.get("criticalCount") == 0 and pr_stamp.get("importantCount") == 0 and pr_stamp.get("codeTreeSha") == cur_sha
    stages: dict[str, Any] = {"review": {"skipped": "fresh-stamp", **pr_stamp}} if review_fresh else {}
    if not review_fresh:
        rev_ns = type("RevArgs", (), {
            "kind": "pre-pr", "provider": None, "model": None, "effort": None, "max_rounds": None, "plan": plan_arg, "allow_file": [], "target": [],
            "auto_stamp": True, "reset_rounds": False, "prepare": False, "record_file": None, "record_stdin": False, "json": as_json})()
        rev_res = dispatch_command("review", rev_ns, ctx)
        if not rev_res.ok: return _stage_failure("review", rev_res, {"review": rev_res.data})
        if not rev_res.data.get("stamped"):
            return GateResult(ok=False, gate="pre-pr-run", summary=f"review:pass-not-stamped ({rev_res.summary})", data={"review": rev_res.data})
        stages["review"] = rev_res.data
    if _mutation_stamp_fresh(ctx, cur_sha): stages["mutation"] = {"skipped": "fresh-stamp"}
    else:
        mut_ns = type("MutArgs", (), {"auto_stamp": True, "threshold": None, "llm_report": None, "dry_run": False, "reset_rounds": False, "full": False, "incremental": False, "json": as_json})()
        mut_res = dispatch_command("mutation", mut_ns, ctx)
        if not mut_res.ok: return _stage_failure("mutation", mut_res, {**stages, "mutation": mut_res.data})
        stages["mutation"] = mut_res.data
    v_res = dispatch_command("verify-pr-stamps", verify_ns, ctx)
    if not v_res.ok: return _stage_failure("verify-pr-stamps", v_res, {**stages, "verify": v_res.data})
    return GateResult(ok=True, gate="pre-pr-run", summary=f"all-gates-passed ({v_res.summary})", data={**stages, "verify": v_res.data})
