# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _check_stamp_gate_manipulation_guard(
    seg: list[str],
    seg_ws: Path,
    seg_cwd: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Return ``force_ask`` decision when a command segment tampers with breaker/state files or late-registers ``quick_fix``."""
    if not seg:
        return None
    cwd_for_paths = seg_cwd or seg_ws
    base_dirs = [cwd_for_paths, seg_ws] if cwd_for_paths != seg_ws else [seg_ws]
    exe_base = os.path.basename(seg[0])

    if exe_base in ("rm", "unlink", "mv", "tee", "truncate", "cp"):
        explicit_targets: list[str] = []
        operands: list[str] = []
        i = 1
        n = len(seg)
        saw_dd = False
        while i < n:
            tok = seg[i]
            if not saw_dd and tok == "--":
                saw_dd = True
                i += 1
                continue
            if not saw_dd and tok.startswith("-") and tok != "-":
                if exe_base in ("mv", "cp"):
                    if tok.startswith("--target-directory="):
                        explicit_targets.append(tok.split("=", 1)[1])
                        i += 1
                        continue
                    if tok == "--target-directory" and i + 1 < n:
                        explicit_targets.append(seg[i + 1])
                        i += 2
                        continue
                    if tok == "--suffix" and i + 1 < n:
                        i += 2
                        continue
                    if not tok.startswith("--"):
                        for k, ch in enumerate(tok[1:]):
                            if ch == "S":
                                if k + 1 >= len(tok) - 1 and i + 1 < n:
                                    i += 1
                                break
                            if ch == "t":
                                if k + 1 < len(tok) - 1:
                                    explicit_targets.append(tok[1 + k + 1 :])
                                elif i + 1 < n:
                                    explicit_targets.append(seg[i + 1])
                                    i += 1
                                break
                        i += 1
                        continue
                elif exe_base == "truncate" and tok in ("-s", "--size", "-r", "--reference"):
                    i += 2
                    continue
                i += 1
                continue
            operands.append(tok)
            i += 1

        if exe_base == "cp":
            check_ops = explicit_targets if explicit_targets else (operands[-1:] if operands else [])
        elif exe_base == "mv":
            check_ops = explicit_targets + operands
        else:
            check_ops = operands
        include_root = exe_base in ("rm", "unlink", "mv")
        for op in check_ops:
            if _is_protected_state_shell_target(op, base_dirs, include_harness_root=include_root):
                return {
                    "decision": "force_ask",
                    "reason": (
                        f"Shell '{exe_base}' targeting protected harness state directory or file requires explicit user confirmation."
                    ),
                }
        return None

    inv = _extract_stamp_gate_or_core_invocation(seg)
    if inv is None:
        return None
    tool_kind, raw_args = inv

    explicit_ws = ""
    clean_args: list[str] = []
    ws_min_prefix = "--work" if tool_kind == "harness-core" else "--workspace"
    ai = 0
    an = len(raw_args)
    while ai < an:
        atok = raw_args[ai]
        matched_ws, ws_val = _match_long_flag(atok, "--workspace", ws_min_prefix)
        if matched_ws:
            if ws_val is not None:
                explicit_ws = ws_val
                ai += 1
                continue
            if ai + 1 < an:
                explicit_ws = raw_args[ai + 1]
                ai += 2
                continue
        clean_args.append(atok)
        ai += 1

    target_ws = seg_ws
    if explicit_ws:
        resolved_dir = _resolve_dir_arg(cwd_for_paths, explicit_ws, physical=True)
        top_dir, _ = get_git_repo_identity(resolved_dir)
        target_ws = top_dir if top_dir is not None else resolved_dir
        if is_harness_ignored(target_ws):
            return None

    if not clean_args:
        return None
    subcmd = clean_args[0]

    reset_min_prefix = "--r" if (tool_kind == "harness-core" and subcmd == "external-review") else "--reset-r"
    if any(_match_long_flag(tok, "--reset-rounds", reset_min_prefix)[0] for tok in clean_args[1:]):
        return {
            "decision": "force_ask",
            "reason": "Resetting Pre-PR circuit breaker rounds (--reset-rounds) requires explicit user confirmation.",
        }
    cb_min_prefix = "--ci" if tool_kind == "harness-core" else "--circuit-breaker-override"
    if any(_match_long_flag(tok, "--circuit-breaker-override", cb_min_prefix)[0] for tok in clean_args[1:]):
        return {
            "decision": "force_ask",
            "reason": "Overriding Pre-PR circuit breaker (--circuit-breaker-override) requires explicit user confirmation.",
        }
    if tool_kind == "harness-core" and subcmd == "pr-review-reset":
        return {
            "decision": "force_ask",
            "reason": "Resetting Pre-PR circuit breaker rounds (pr-review-reset) requires explicit user confirmation.",
        }

    if (tool_kind == "stamp-gate" and subcmd == "pr-review") or (
        tool_kind == "harness-core" and subcmd == "pr-review-stamp"
    ):
        verdict_min_prefix = "--v" if tool_kind == "harness-core" else "--verdict"
        for idx, tok in enumerate(clean_args[1:], start=1):
            matched_v, v_val = _match_long_flag(tok, "--verdict", verdict_min_prefix)
            if matched_v:
                resolved_v = v_val if v_val is not None else (clean_args[idx + 1] if idx + 1 < len(clean_args) else "")
                if resolved_v == "PASS":
                    return {
                        "decision": "force_ask",
                        "reason": "Manual 'pr-review --verdict PASS' stamp registration bypasses automated pre-pr review and requires explicit user confirmation.",
                    }

    if (tool_kind == "stamp-gate" and subcmd == "mutation") or (
        tool_kind == "harness-core" and subcmd == "mutation-gate"
    ):
        thresh_min_prefix = "--th" if tool_kind == "harness-core" else "--threshold"
        llm_min_prefix = "--llm-r" if tool_kind == "harness-core" else "--llm-report"
        for idx, tok in enumerate(clean_args[1:], start=1):
            matched_llm, _llm_val = _match_long_flag(tok, "--llm-report", llm_min_prefix)
            if matched_llm:
                return {
                    "decision": "force_ask",
                    "reason": (
                        "Self-attested mutation report (--llm-report) bypasses automated mutation tooling "
                        "and requires explicit user confirmation."
                    ),
                }
            matched_t, t_val = _match_long_flag(tok, "--threshold", thresh_min_prefix)
            if matched_t:
                resolved_t = t_val if t_val is not None else (clean_args[idx + 1] if idx + 1 < len(clean_args) else "")
                try:
                    t_num = float(resolved_t)
                except ValueError:
                    t_num = float("nan")
                if not (t_num >= 70):
                    return {
                        "decision": "force_ask",
                        "reason": (
                            f"Lowering mutation gate threshold below 70 (--threshold {resolved_t}) "
                            "requires explicit user confirmation."
                        ),
                    }

    is_quick_fix = tool_kind == "stamp-gate" and subcmd == "quick-fix"
    if not is_quick_fix and (
        (tool_kind == "stamp-gate" and subcmd == "track")
        or (tool_kind == "harness-core" and subcmd == "track-register")
    ):
        class_min_prefix = "--cl" if tool_kind == "harness-core" else "--class"
        for idx, tok in enumerate(clean_args[1:], start=1):
            matched_cls, cls_val = _match_long_flag(tok, "--class", class_min_prefix)
            if matched_cls:
                resolved_cls = cls_val if cls_val is not None else (clean_args[idx + 1] if idx + 1 < len(clean_args) else "")
                if resolved_cls == "quick_fix":
                    is_quick_fix = True
                    break

    if is_quick_fix:
        late_reason = _check_quick_fix_late_registration(target_ws)
        if late_reason:
            return {"decision": "force_ask", "reason": late_reason}

    return None


def _evaluate_pre_command_step1(base_common_dir, pending_force_ask, seg, seg_cwd, workspace, ws_resolve_memo):
    exe_base = os.path.basename(seg[0])

    if pending_force_ask is None and (
        exe_base in ("rm", "unlink", "mv", "cp", "tee", "truncate", "stamp-gate.sh", "harness_core.py")
        or exe_base in _SHELL_C_EXES
        or exe_base.startswith("python")
    ):
        guard_ws = _resolve_segment_workspace(workspace, base_common_dir, seg_cwd, ws_resolve_memo)
        if not is_harness_ignored(guard_ws):
            manip_res = _check_stamp_gate_manipulation_guard(seg, guard_ws, seg_cwd=seg_cwd)
            if manip_res is not None:
                pending_force_ask = manip_res

    # Gate 1: Infinite mobile log stream block
    if exe_base == "adb" and "logcat" in seg:
        has_d = any(tok == "-d" or re.match(r"^-[a-zA-Z]*d[a-zA-Z]*$", tok) for tok in seg)
        if not has_d:
            return ("R", ({
                "decision": "deny",
                "reason": "Infinite mobile log stream blocked: 'adb logcat' without '-d' runs indefinitely. Use 'adb logcat -d' for snapshots or use scripts/mobile-logs.sh.",
            }), None)
    elif exe_base == "simctl" or (exe_base == "xcrun" and "simctl" in seg):
        log_idx = seg.index("log") if "log" in seg else None
        stream_idx = seg.index("stream") if "stream" in seg else None
        if log_idx is not None and stream_idx is not None and log_idx < stream_idx:
            has_bound = any(re.match(r"^--(timeout|last)(=.*)?$", tok) for tok in seg)
            if not has_bound:
                return ("R", ({
                    "decision": "deny",
                    "reason": "Infinite mobile log stream blocked: 'simctl log stream' without '--timeout' or '--last' runs indefinitely. Bound the stream or use scripts/mobile-logs.sh.",
                }), None)
    return (None, None, _pick(locals(), ('exe_base', 'pending_force_ask')))
