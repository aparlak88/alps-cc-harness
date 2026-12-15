# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _run_pre_pr_external_review_phase5(auto_stamp, base_state, crit_count, diff_patch_path, effective_allowed, effective_plan, fix_diff_patch_path, head_oid, imp_count, merge_base_oid, mode, next_round, pre_sha, profile, provider_label, rebase_resets, round_report_path, rounds, state_dir, summary_val, targets, use_effort, use_model, verdict_val, workspace):
    round_entry = {
        "round": next_round,
        "mode": mode,
        "headOid": head_oid,
        "codeTreeSha": pre_sha,
        "provider": provider_label,
        "model": use_model,
        "effort": use_effort,
        "verdict": verdict_val,
        "criticalCount": crit_count,
        "importantCount": imp_count,
        "summary": summary_val,
        "reportPath": str(round_report_path),
        "timestamp": utc_now_iso(),
    }
    if next_round == 1 and mode == "regression" and base_state.get("regressionFromHeadOid"):
        round_entry["regressionFromHeadOid"] = str(base_state["regressionFromHeadOid"])
    updated_rounds = [*rounds, round_entry]
    tripped_after_round = next_round >= MAX_PRE_PR_REVIEW_ROUNDS and verdict_val == "FAIL"
    top_status = "circuit_breaker_tripped" if tripped_after_round else "ok"
    exit_code = REVIEW_CIRCUIT_BREAKER_EXIT if tripped_after_round else 0

    branch_all_diff = _collect_branch_diff_files(workspace, include_deleted=True)
    norm_targets = {_normalize_rel_path(t) for t in (targets or []) if _normalize_rel_path(t)}
    covers_branch = (not norm_targets) or all(cf in norm_targets for cf in branch_all_diff)
    stamped = False
    if auto_stamp and covers_branch and verdict_val == "PASS" and crit_count == 0 and imp_count == 0:
        ok_stamp, _, _ = pr_review_stamp_register(
            workspace,
            verdict="PASS",
            critical=0,
            important=0,
            provider=provider_label,
            model=use_model,
            effort=use_effort,
            plan=effective_plan,
            allowed_files=effective_allowed,
            round_num=next_round,
        )
        stamped = ok_stamp

    state_payload = {
        "status": top_status,
        "kind": "pre-pr",
        "mergeBaseOid": merge_base_oid or str(base_state.get("mergeBaseOid") or ""),
        "codeTreeSha": pre_sha,
        "lastErrorTreeSha": "",
        "completedRounds": next_round,
        "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
        "consecutiveErrors": 0,
        "rebaseResets": rebase_resets,
        "circuitBreakerTripped": tripped_after_round,
        "latestVerdict": verdict_val,
        "plan": effective_plan,
        "allowedFiles": effective_allowed,
        "rounds": updated_rounds,
        "timestamp": utc_now_iso(),
    }
    with locked_state_file(state_dir, "pre-pr-review"):
        atomic_write_json(state_dir, profile["stateFile"], state_payload)

    meta: dict[str, Any] = {
        "status": top_status,
        "kind": "pre-pr",
        "mode": mode,
        "round": next_round,
        "completedRounds": next_round,
        "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
        "consecutiveErrors": 0,
        "circuitBreakerTripped": tripped_after_round,
        "provider": provider_label,
        "model": use_model,
        "effort": use_effort,
        "headOid": head_oid,
        "codeTreeSha": pre_sha,
        "mergeBaseOid": state_payload["mergeBaseOid"],
        "verdict": verdict_val,
        "criticalCount": crit_count,
        "importantCount": imp_count,
        "criticalGaps": crit_count,
        "importantGaps": imp_count,
        "summary": summary_val,
        "plan": effective_plan,
        "allowedFiles": effective_allowed,
        "diffPatchPath": str(diff_patch_path),
        "reportPath": str(round_report_path),
        "stamped": stamped,
        "staleDuringReview": False,
        "dirtyWorkingTree": False,
        "timestamp": state_payload["timestamp"],
    }
    append_metric(
        workspace,
        {
            "gate": "pre-pr",
            "verdict": verdict_val,
            "round": next_round,
            "criticalCount": crit_count,
            "importantCount": imp_count,
            "tool": provider_label,
            "mode": mode,
            "branch": get_branch_name(workspace),
            "circuitBreakerTripped": tripped_after_round,
        },
    )
    if fix_diff_patch_path is not None:
        meta["fixDiffPatchPath"] = str(fix_diff_patch_path)
    if tripped_after_round:
        meta["reason"] = (
            f"Pre-PR Round 2 returned FAIL (criticalCount={crit_count}, importantCount={imp_count}); "
            "circuit breaker tripped. Present remaining findings to the user."
        )
    return ("R", (meta, exit_code), None)
    return (None, None, {})


def _run_pre_pr_external_review(
    workspace: Path,
    provider: str,
    use_model: str,
    use_effort: str,
    targets: Optional[list[str]],
    auto_stamp: bool,
    plan: str,
    allowed_files: Optional[list[str]],
    reset_rounds: bool,
    timeout_sec: int,
) -> tuple[dict[str, Any], int]:
    """Execute the unified 2-round Pre-PR review state machine with circuit breaker and diff materialization."""
    profile = REVIEW_PROFILES["pre-pr"]
    if reset_rounds:
        reset_pre_pr_rounds(workspace)

    clean_plan = _normalize_rel_path(plan)
    clean_allowed = [_normalize_rel_path(f) for f in (allowed_files or []) if _normalize_rel_path(f)]

    state_dir = get_state_dir(workspace)
    head_oid = get_head_oid(workspace)
    pre_sha = compute_code_tree_sha(workspace)
    merge_base_oid = _resolve_pre_pr_merge_base(workspace)

    _sig, _val, _out = _run_pre_pr_external_review_phase1(clean_allowed, clean_plan, merge_base_oid, pre_sha, profile, state_dir)
    if _sig == "R":
        return _val
    base_state = _out["base_state"]
    completed_rounds = _out["completed_rounds"]
    consecutive_errors = _out["consecutive_errors"]
    effective_allowed = _out["effective_allowed"]
    effective_plan = _out["effective_plan"]
    last_pass_sha = _out["last_pass_sha"]
    latest_verdict = _out["latest_verdict"]
    rebase_resets = _out["rebase_resets"]
    rounds = _out["rounds"]

    _sig, _val, _out = _run_pre_pr_external_review_phase2(auto_stamp, completed_rounds, consecutive_errors, effective_allowed, effective_plan, head_oid, last_pass_sha, latest_verdict, pre_sha, profile, provider, rebase_resets, rounds, state_dir, targets, use_effort, use_model, workspace)
    if _sig == "R":
        return _val

    _sig, _val, _out = _run_pre_pr_external_review_phase3(base_state, completed_rounds, consecutive_errors, effective_allowed, effective_plan, merge_base_oid, pre_sha, profile, provider, rounds, state_dir, targets, timeout_sec, use_effort, use_model, workspace)
    if _sig == "R":
        return _val
    diff_patch_path = _out["diff_patch_path"]
    fix_diff_patch_path = _out["fix_diff_patch_path"]
    mode = _out["mode"]
    next_round = _out["next_round"]
    provider_label = _out["provider_label"]
    report_text = _out["report_text"]
    round_report_name = _out["round_report_name"]
    _sig, _val, _out = _run_pre_pr_external_review_phase4(base_state, completed_rounds, consecutive_errors, diff_patch_path, mode, next_round, pre_sha, profile, provider_label, report_text, round_report_name, state_dir, use_effort, use_model, workspace)
    if _sig == "R":
        return _val
    crit_count = _out["crit_count"]
    imp_count = _out["imp_count"]
    round_report_path = _out["round_report_path"]
    summary_val = _out["summary_val"]
    verdict_val = _out["verdict_val"]

    _sig, _val, _out = _run_pre_pr_external_review_phase5(auto_stamp, base_state, crit_count, diff_patch_path, effective_allowed, effective_plan, fix_diff_patch_path, head_oid, imp_count, merge_base_oid, mode, next_round, pre_sha, profile, provider_label, rebase_resets, round_report_path, rounds, state_dir, summary_val, targets, use_effort, use_model, verdict_val, workspace)
    if _sig == "R":
        return _val


def _run_spec_plan_external_review(
    workspace: Path,
    provider: str,
    use_model: str,
    use_effort: str,
    targets: Optional[list[str]],
    reset_rounds: bool,
    timeout_sec: int,
) -> tuple[dict[str, Any], int]:
    """Execute lightweight 2-round Spec/Plan review (Round 1 Full -> Round 2 Regression-Only + cap)."""
    profile = REVIEW_PROFILES["spec-plan"]
    target_key = sorted({_normalize_rel_path(t) for t in (targets or []) if _normalize_rel_path(t)})
    state_dir = get_state_dir(workspace)

    with locked_state_file(state_dir, "spec-plan-review"):
        if reset_rounds:
            atomic_write_json(
                state_dir,
                profile["stateFile"],
                {
                    "status": "ok",
                    "kind": "spec-plan",
                    "targets": target_key,
                    "completedRounds": 0,
                    "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
                    "circuitBreakerTripped": False,
                    "verdict": "",
                    "timestamp": utc_now_iso(),
                },
            )
            completed_rounds = 0
            breaker_tripped = False
            prev_verdict = ""
        else:
            raw_state = read_json_file(state_dir / profile["stateFile"])
            if isinstance(raw_state, dict):
                prev_targets = sorted(
                    {
                        _normalize_rel_path(str(x))
                        for x in (raw_state.get("targets") or [])
                        if isinstance(x, str) and _normalize_rel_path(str(x))
                    }
                )
                prev_verdict = str(raw_state.get("verdict") or "")
                completed_rounds = (
                    raw_state.get("completedRounds")
                    if type(raw_state.get("completedRounds")) is int and raw_state.get("completedRounds") >= 0
                    else 0
                )
                breaker_tripped = raw_state.get("circuitBreakerTripped") is True
                if prev_targets != target_key or prev_verdict == "PASS":
                    completed_rounds = 0
                    breaker_tripped = False
                    prev_verdict = ""
            else:
                completed_rounds = 0
                breaker_tripped = False
                prev_verdict = ""

        if breaker_tripped or (completed_rounds >= MAX_PRE_PR_REVIEW_ROUNDS and prev_verdict == "FAIL"):
            tripped_meta: dict[str, Any] = {
                "status": "circuit_breaker_tripped",
                "kind": "spec-plan",
                "targets": target_key,
                "completedRounds": completed_rounds,
                "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
                "circuitBreakerTripped": True,
                "verdict": prev_verdict or "FAIL",
                "stamped": False,
                "reason": (
                    f"Spec/Plan review circuit breaker tripped (completedRounds={completed_rounds}/{MAX_PRE_PR_REVIEW_ROUNDS}). "
                    "Present remaining findings to the user/orchestrator instead of retrying automated loops."
                ),
                "timestamp": utc_now_iso(),
            }
            atomic_write_json(state_dir, profile["stateFile"], tripped_meta)
            return tripped_meta, REVIEW_CIRCUIT_BREAKER_EXIT

    round1_report_path: Optional[Path] = None
    if completed_rounds == 1 and prev_verdict == "FAIL":
        cand_r1 = state_dir / "spec-plan-review-round-1.md"
        cand_rep = state_dir / profile["reportFile"]
        round1_report_path = cand_r1 if cand_r1.is_file() else (cand_rep if cand_rep.is_file() else None)
    next_round = 2 if round1_report_path is not None else 1
    mode = "regression" if next_round == 2 else "full"

    pre_sha = compute_code_tree_sha(workspace)
    with inline_oversize_scope() as oversized_files:
        prompt_text = _build_external_review_prompt(
            workspace,
            "spec-plan",
            targets=targets,
            round_num=next_round,
            round1_report_path=round1_report_path,
            inline=provider == "openrouter",
        )
    ok_cli, provider_label, report_text, err_payload, cli_rc = _invoke_external_review_cli(
        workspace=workspace,
        kind="spec-plan",
        provider=provider,
        use_model=use_model,
        use_effort=use_effort,
        prompt_text=prompt_text,
        profile=profile,
        timeout_sec=timeout_sec,
        oversized_files=oversized_files,
    )
    if not ok_cli:
        assert err_payload is not None
        return err_payload, cli_rc

    with locked_state_file(state_dir, "spec-plan-review"):
        round_report_path = _atomic_write_text(state_dir, f"spec-plan-review-round-{next_round}.md", report_text)
        _atomic_write_text(state_dir, profile["reportFile"], report_text)

    post_sha = compute_code_tree_sha(workspace)
    stale_during_review = pre_sha != post_sha
    dirty_working_tree = _has_dirty_code_working_tree(workspace)

    parsed_verdict = _extract_verdict_json(report_text)
    verdict_val = str(parsed_verdict.get("verdict")) if parsed_verdict else "UNKNOWN"
    raw_crit = parsed_verdict.get("criticalGaps") if parsed_verdict else None
    raw_imp = parsed_verdict.get("importantGaps") if parsed_verdict else None
    crit_gaps = raw_crit if (type(raw_crit) is int and raw_crit >= 0) else -1
    imp_gaps = raw_imp if (type(raw_imp) is int and raw_imp >= 0) else -1
    summary_val = str(parsed_verdict.get("summary") or "") if parsed_verdict else ""

    new_completed = next_round if verdict_val in ("PASS", "FAIL") else completed_rounds
    tripped = bool(next_round >= MAX_PRE_PR_REVIEW_ROUNDS and verdict_val == "FAIL")
    top_status = "circuit_breaker_tripped" if tripped else "ok"
    exit_code = REVIEW_CIRCUIT_BREAKER_EXIT if tripped else 0

    meta: dict[str, Any] = {
        "status": top_status,
        "kind": "spec-plan",
        "mode": mode,
        "round": next_round,
        "completedRounds": new_completed,
        "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
        "circuitBreakerTripped": tripped,
        "targets": target_key,
        "provider": provider_label,
        "model": use_model,
        "effort": use_effort,
        "codeTreeSha": pre_sha,
        "verdict": verdict_val,
        "criticalGaps": crit_gaps,
        "importantGaps": imp_gaps,
        "summary": summary_val,
        "reportPath": str(round_report_path),
        "stamped": False,
        "staleDuringReview": stale_during_review,
        "dirtyWorkingTree": dirty_working_tree,
        "timestamp": utc_now_iso(),
    }
    if tripped:
        meta["reason"] = (
            f"Spec/Plan Round 2 returned FAIL (criticalGaps={crit_gaps}, importantGaps={imp_gaps}); "
            "circuit breaker tripped. Present remaining findings to the user/orchestrator."
        )
    with locked_state_file(state_dir, "spec-plan-review"):
        atomic_write_json(state_dir, profile["stateFile"], meta)
    return meta, exit_code


def run_external_review(
    workspace: Path,
    kind: str,
    provider: str = "",
    model: str = "",
    effort: str = "",
    targets: Optional[list[str]] = None,
    auto_stamp: bool = False,
    plan: str = "",
    allowed_files: Optional[list[str]] = None,
    reset_rounds: bool = False,
) -> tuple[dict[str, Any], int]:
    """Run read-only Spec/Plan, unified Pre-PR, or TDD review via ``agy -p`` (primary) or OpenRouter (fallback).

    The provider defaults to the first entry of ``HARNESS_REVIEW_PROVIDER_ORDER`` (default ``agy,openrouter``).
    Never silently falls back to the next provider; returns exit code 42 with a structured failure reason
    and the ``fallback`` provider so the orchestrator can ask the user.
    OpenRouter uses ``HARNESS_OPENROUTER_MODEL_<KIND>``, else ``HARNESS_OPENROUTER_MODEL``, else the
    built-in default, and fails closed with exit code 42 when ``OPENROUTER_API_KEY`` is missing.
    """
    if kind not in REVIEW_PROFILES:
        return {"status": "error", "reason": f"Unknown review kind '{kind}' (expected spec-plan|pre-pr|tdd)"}, 1
    if provider not in ("", *REVIEW_PROVIDERS):
        return {"status": "error", "reason": f"Unknown review provider '{provider}' (expected agy|openrouter)"}, 1
    order, order_err = resolve_review_provider_order(workspace)
    if order_err:
        return {"status": "error", "reason": order_err}, 1
    if not provider:
        provider = order[0]

    profile = REVIEW_PROFILES[kind]
    raw_timeout = os.environ.get("HARNESS_REVIEW_TIMEOUT_SEC", str(DEFAULT_REVIEW_TIMEOUT_SEC)).strip()
    try:
        timeout_sec = max(1, int(raw_timeout))
    except ValueError:
        timeout_sec = DEFAULT_REVIEW_TIMEOUT_SEC

    if provider == "openrouter":
        if model or effort:
            return {
                "status": "error",
                "reason": f"--model/--effort are not accepted with --provider openrouter; the model comes from {profile['openrouterEnv']} / HARNESS_OPENROUTER_MODEL or the default",
            }, 1
        config_err = _openrouter_config_error(kind, workspace)
        if config_err is not None:
            return config_err, REVIEW_AGY_UNAVAILABLE_EXIT
        use_model = _resolve_openrouter_model(workspace, kind)
        use_effort = profile["openrouterEffort"]
    else:
        use_model, use_effort = _resolve_agy_model_effort(workspace, kind, model, effort)
        if not use_model or use_model.startswith("-") or use_effort.startswith("-"):
            return {"status": "error", "reason": "Invalid agy model or effort (--model/--effort or HARNESS_AGY_MODEL_*/HARNESS_AGY_EFFORT_*; must not start with '-')"}, 1

    if kind == "pre-pr":
        return _run_pre_pr_external_review(
            workspace=workspace,
            provider=provider,
            use_model=use_model,
            use_effort=use_effort,
            targets=targets,
            auto_stamp=auto_stamp,
            plan=plan,
            allowed_files=allowed_files,
            reset_rounds=reset_rounds,
            timeout_sec=timeout_sec,
        )

    if kind == "spec-plan":
        return _run_spec_plan_external_review(
            workspace=workspace,
            provider=provider,
            use_model=use_model,
            use_effort=use_effort,
            targets=targets,
            reset_rounds=reset_rounds,
            timeout_sec=timeout_sec,
        )

    pre_sha = compute_code_tree_sha(workspace)
    with inline_oversize_scope() as oversized_files:
        prompt_text = _build_external_review_prompt(workspace, kind, targets=targets, inline=provider == "openrouter")

    ok_cli, provider_label, report_text, err_payload, cli_rc = _invoke_external_review_cli(
        workspace=workspace,
        kind=kind,
        provider=provider,
        use_model=use_model,
        use_effort=use_effort,
        prompt_text=prompt_text,
        profile=profile,
        timeout_sec=timeout_sec,
        oversized_files=oversized_files,
    )
    if not ok_cli:
        assert err_payload is not None
        return err_payload, cli_rc

    state_dir = get_state_dir(workspace)
    with locked_state_file(state_dir, f"{kind}-review"):
        report_path = _atomic_write_text(state_dir, profile["reportFile"], report_text)

    post_sha = compute_code_tree_sha(workspace)
    stale_during_review = pre_sha != post_sha
    dirty_working_tree = _has_dirty_code_working_tree(workspace)

    parsed_verdict = _extract_verdict_json(report_text)
    verdict_val = str(parsed_verdict.get("verdict")) if parsed_verdict else "UNKNOWN"
    raw_crit = parsed_verdict.get("criticalGaps") if parsed_verdict else None
    raw_imp = parsed_verdict.get("importantGaps") if parsed_verdict else None
    crit_gaps = raw_crit if (type(raw_crit) is int and raw_crit >= 0) else -1
    imp_gaps = raw_imp if (type(raw_imp) is int and raw_imp >= 0) else -1
    summary_val = str(parsed_verdict.get("summary") or "") if parsed_verdict else ""

    meta = {
        "status": "ok",
        "kind": kind,
        "provider": provider_label,
        "model": use_model,
        "effort": use_effort,
        "codeTreeSha": pre_sha,
        "verdict": verdict_val,
        "criticalGaps": crit_gaps,
        "importantGaps": imp_gaps,
        "summary": summary_val,
        "reportPath": str(report_path),
        "stamped": False,
        "staleDuringReview": stale_during_review,
        "dirtyWorkingTree": dirty_working_tree,
        "timestamp": utc_now_iso(),
    }

    _, branch_code_files = requires_tdd_stamp(workspace)
    norm_targets = {_normalize_rel_path(t) for t in (targets or []) if _normalize_rel_path(t)}
    covers_branch = (not norm_targets) or all(cf in norm_targets for cf in branch_code_files)

    if (
        auto_stamp
        and kind == "tdd"
        and covers_branch
        and not stale_during_review
        and not dirty_working_tree
        and verdict_val == "PASS"
        and crit_gaps == 0
        and imp_gaps == 0
    ):
        ok_stamp, _, _ = tdd_stamp_register(
            workspace,
            verdict="PASS",
            critical_gaps=0,
            important_gaps=0,
            provider=provider_label,
            model=use_model,
            effort=use_effort,
            explicit_files=targets or None,
        )
        meta["stamped"] = ok_stamp

    with locked_state_file(state_dir, f"{kind}-review"):
        atomic_write_json(state_dir, profile["stateFile"], meta)
    return meta, 0


def _extract_segment_env_controls(raw_seg: str) -> tuple[dict[str, str], bool, set[str]]:
    """Extract per-segment KEY=VALUE assignments, ``env -i`` reset state, and ``env -u`` removals."""
    try:
        tokens = shlex.split(raw_seg)
    except Exception:
        tokens = raw_seg.split()
    env_vars: dict[str, str] = {}
    cleared_env = False
    unset_vars: set[str] = set()
    if not tokens:
        return env_vars, cleared_env, unset_vars
    idx = 0
    if tokens[0] == "export":
        idx = 1
        while idx < len(tokens):
            tok = tokens[idx]
            if "=" in tok:
                k, v = tok.split("=", 1)
                if k.isidentifier():
                    env_vars[k] = v
                    unset_vars.discard(k)
            idx += 1
        return env_vars, cleared_env, unset_vars

    while idx < len(tokens):
        tok = tokens[idx]
        if "=" in tok and tok.split("=", 1)[0].isidentifier():
            k, v = tok.split("=", 1)
            env_vars[k] = v
            unset_vars.discard(k)
            idx += 1
            continue
        if tok == "env":
            idx += 1
            while idx < len(tokens):
                etok = tokens[idx]
                if etok in ("-i", "--ignore-environment"):
                    cleared_env = True
                    env_vars.clear()
                    idx += 1
                elif etok in ("-u", "--unset") and idx + 1 < len(tokens):
                    ukey = tokens[idx + 1]
                    env_vars.pop(ukey, None)
                    unset_vars.add(ukey)
                    idx += 2
                elif etok.startswith("--unset="):
                    ukey = etok.split("=", 1)[1]
                    env_vars.pop(ukey, None)
                    unset_vars.add(ukey)
                    idx += 1
                elif etok.startswith("-"):
                    idx += 2 if etok in ("-C", "-S") else 1
                elif "=" in etok and etok.split("=", 1)[0].isidentifier():
                    k, v = etok.split("=", 1)
                    env_vars[k] = v
                    unset_vars.discard(k)
                    idx += 1
                else:
                    break
            continue
        if tok in ("sudo", "nohup", "time", "builtin", "command"):
            idx += 1
            if tok == "sudo":
                while idx < len(tokens) and tokens[idx].startswith("-"):
                    idx += 2 if tokens[idx] in ("-u", "-g", "-h", "-p", "-U") else 1
            continue
        break
    return env_vars, cleared_env, unset_vars


def _is_impeccable_pkg_and_live(tokens: list[str], start_idx: int, val_flags: frozenset[str]) -> bool:
    """Return True when runner args starting at ``start_idx`` resolve package ``impeccable`` with ``live``."""
    idx = start_idx
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok in val_flags:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        break
    if idx >= len(tokens):
        return False
    pkg = tokens[idx]
    pkg_base = pkg.split("@", 1)[0] if not pkg.startswith("@") else pkg
    if pkg_base != "impeccable" and not pkg.replace("\\", "/").endswith("/impeccable"):
        return False
    idx += 1
    while idx < len(tokens) and tokens[idx] == "--":
        idx += 1
    return idx < len(tokens) and tokens[idx] == "live"


def _is_impeccable_live_tokens(tokens: list[str]) -> bool:
    """Return True if argv tokens invoke ``impeccable live`` directly or via package/node runners."""
    if not tokens:
        return False
    exe_base = os.path.basename(tokens[0])
    norm_exe = tokens[0].replace("\\", "/")
    if (exe_base == "impeccable" or norm_exe.endswith("/scripts/impeccable")) and len(tokens) >= 2 and tokens[1] == "live":
        return True
    if exe_base in ("npx", "bunx", "pnpx"):
        if _is_impeccable_pkg_and_live(tokens, 1, frozenset(("-p", "--package", "-c", "--call", "--userconfig"))):
            return True
        # Fallback for `-p impeccable` followed by command `impeccable live`
        for j in range(1, len(tokens) - 1):
            if tokens[j] in ("-p", "--package") and tokens[j + 1].split("@", 1)[0] == "impeccable":
                rest = tokens[j + 2 :]
                for k, rt in enumerate(rest):
                    if rt == "live" or (rt == "impeccable" and k + 1 < len(rest) and rest[k + 1] == "live"):
                        return True
        return False
    if exe_base == "npm" and len(tokens) >= 3 and tokens[1] == "exec":
        return _is_impeccable_pkg_and_live(tokens, 2, frozenset(("-p", "--package", "-w", "--workspace", "--userconfig")))
    if exe_base in ("pnpm", "yarn") and len(tokens) >= 3 and tokens[1] == "dlx":
        return _is_impeccable_pkg_and_live(tokens, 2, frozenset(("--package", "-p")))
    if exe_base in ("node", "nodejs", "bun") and len(tokens) >= 3:
        for idx in range(1, len(tokens)):
            t = tokens[idx]
            if t.startswith("-"):
                continue
            tb = os.path.basename(t)
            if tb in ("impeccable", "impeccable.js", "impeccable.mjs", "impeccable.cjs") or t.replace("\\", "/").endswith("/scripts/impeccable"):
                nxt = idx + 1
                while nxt < len(tokens) and tokens[nxt] == "--":
                    nxt += 1
                return nxt < len(tokens) and tokens[nxt] == "live"
            break
    return False
