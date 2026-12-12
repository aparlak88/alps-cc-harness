# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _record_pre_pr_consecutive_error(
    state_dir: Path,
    profile: dict[str, str],
    base_state: dict[str, Any],
    err_payload: dict[str, Any],
    default_rc: int,
    error_tree_sha: str = "",
) -> tuple[dict[str, Any], int]:
    """Increment ``consecutiveErrors`` without burning a round; trip ``exit 43`` once ``>= MAX_PRE_PR_CONSECUTIVE_ERRORS``."""
    with locked_state_file(state_dir, "pre-pr-review"):
        cur = read_json_file(state_dir / profile["stateFile"]) or dict(base_state)
        completed_rounds = cur.get("completedRounds") if type(cur.get("completedRounds")) is int and cur.get("completedRounds") >= 0 else 0
        prev_errors = cur.get("consecutiveErrors") if type(cur.get("consecutiveErrors")) is int and cur.get("consecutiveErrors") >= 0 else 0
        rebase_resets = (
            base_state.get("rebaseResets")
            if type(base_state.get("rebaseResets")) is int and base_state.get("rebaseResets") >= 0
            else (cur.get("rebaseResets") if type(cur.get("rebaseResets")) is int and cur.get("rebaseResets") >= 0 else 0)
        )
        new_errors = prev_errors + 1
        tripped = new_errors >= MAX_PRE_PR_CONSECUTIVE_ERRORS
        underlying_status = str(err_payload.get("status") or "error")
        cur_state = {
            "status": "circuit_breaker_tripped" if tripped else underlying_status,
            "kind": "pre-pr",
            "mergeBaseOid": str(base_state.get("mergeBaseOid") or cur.get("mergeBaseOid") or ""),
            "codeTreeSha": str(base_state.get("codeTreeSha") or ""),
            "lastErrorTreeSha": error_tree_sha or str(cur.get("lastErrorTreeSha") or ""),
            "completedRounds": completed_rounds,
            "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
            "consecutiveErrors": new_errors,
            "rebaseResets": rebase_resets,
            "circuitBreakerTripped": tripped,
            "latestVerdict": str(base_state.get("latestVerdict") if "latestVerdict" in base_state else cur.get("latestVerdict") or ""),
            "plan": str(base_state.get("plan") or ""),
            "allowedFiles": list(base_state.get("allowedFiles") or []),
            "rounds": list(base_state.get("rounds") or []),
            "timestamp": utc_now_iso(),
        }
        _reg_from = str(base_state.get("regressionFromHeadOid") or "")
        if _reg_from:
            cur_state["regressionFromHeadOid"] = _reg_from
            cur_state["regressionReportPath"] = str(base_state.get("regressionReportPath") or "")
        atomic_write_json(state_dir, profile["stateFile"], cur_state)

    _metrics_ws = state_dir.parents[2]
    append_metric(
        _metrics_ws,
        {
            "gate": "pre-pr",
            "verdict": "error",
            "round": completed_rounds + 1,
            "tool": str(err_payload.get("provider") or ""),
            "mode": str(err_payload.get("mode") or ""),
            "branch": get_branch_name(_metrics_ws),
            "circuitBreakerTripped": tripped,
        },
    )

    out_payload = dict(err_payload)
    out_payload["completedRounds"] = completed_rounds
    out_payload["maxRounds"] = MAX_PRE_PR_REVIEW_ROUNDS
    out_payload["consecutiveErrors"] = new_errors
    out_payload["circuitBreakerTripped"] = tripped
    out_payload["plan"] = cur_state["plan"]
    out_payload["allowedFiles"] = cur_state["allowedFiles"]
    if tripped:
        out_payload["lastErrorStatus"] = underlying_status
        out_payload["status"] = "circuit_breaker_tripped"
        out_payload["reason"] = (
            f"Pre-PR review circuit breaker tripped after {new_errors} consecutive errors "
            f"(last error: {err_payload.get('reason', underlying_status)})."
        )
        return out_payload, REVIEW_CIRCUIT_BREAKER_EXIT
    return out_payload, default_rc


def _pre_pr_post_pass_drift(workspace: Path, rounds: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Classify what changed since the last Pre-PR PASS round (None when it cannot be related)."""
    if not rounds:
        return None
    last = rounds[-1]
    if str(last.get("verdict") or "").upper() != "PASS":
        return None  # manual override / non-reviewed PASS: no approved report to regress from
    head = str(last.get("headOid") or "").strip()
    if not _stamp_chain_intact(workspace, head, str(last.get("codeTreeSha") or "")):
        return None
    cls = _classify_since(workspace, head)
    cls["passHeadOid"] = head
    cls["passReportPath"] = str(last.get("reportPath") or "")
    return cls


def _pre_pr_drift_keeps_approval(cls: Optional[dict[str, Any]]) -> bool:
    """A Pre-PR PASS survives only test ADD/MODIFY changes (no deleted tests, no docs, no production)."""
    return bool(cls) and cls.get("state") in ("test-only", "unchanged") and not cls.get("docChanged")


def _run_pre_pr_external_review_phase1(clean_allowed, clean_plan, merge_base_oid, pre_sha, profile, state_dir):
    with locked_state_file(state_dir, "pre-pr-review"):
        raw_state = read_json_file(state_dir / profile["stateFile"])
        if not isinstance(raw_state, dict):
            raw_state = _pre_pr_default_state(merge_base_oid=merge_base_oid)

        completed_rounds = (
            raw_state.get("completedRounds")
            if type(raw_state.get("completedRounds")) is int and raw_state.get("completedRounds") >= 0
            else 0
        )
        consecutive_errors = (
            raw_state.get("consecutiveErrors")
            if type(raw_state.get("consecutiveErrors")) is int and raw_state.get("consecutiveErrors") >= 0
            else 0
        )
        rebase_resets = (
            raw_state.get("rebaseResets")
            if type(raw_state.get("rebaseResets")) is int and raw_state.get("rebaseResets") >= 0
            else 0
        )
        breaker_tripped = raw_state.get("circuitBreakerTripped") is True
        latest_verdict = str(raw_state.get("latestVerdict") or "")
        recorded_mb = str(raw_state.get("mergeBaseOid") or "").strip()
        last_err_sha = str(raw_state.get("lastErrorTreeSha") or "").strip()
        rounds: list[dict[str, Any]] = [r for r in (raw_state.get("rounds") or []) if isinstance(r, dict)]
        prev_plan = _normalize_rel_path(str(raw_state.get("plan") or ""))
        prev_allowed = [
            _normalize_rel_path(str(x))
            for x in (raw_state.get("allowedFiles") or [])
            if isinstance(x, str) and _normalize_rel_path(x)
        ]

        effective_plan = clean_plan or prev_plan
        effective_allowed = sorted(set(prev_allowed) | set(clean_allowed))

        lifecycle_reset = False
        last_pass_sha = str(raw_state.get("codeTreeSha") or (rounds[-1].get("codeTreeSha") if rounds else "") or "")
        regression_from = str(raw_state.get("regressionFromHeadOid") or "") if not latest_verdict else ""
        regression_report = str(raw_state.get("regressionReportPath") or "") if regression_from else ""
        # 1. Post-PASS new commit (or new commit after transient Round-0 CLI errors) resets fresh state.
        #    v1.0.6: a post-PASS commit that only adds/modifies tests keeps the approval (answered from cache);
        #    one that changes production files re-runs Pre-PR in regression mode over that diff only.
        if latest_verdict == "PASS" and last_pass_sha and pre_sha != last_pass_sha:
            post_pass_cls = _pre_pr_post_pass_drift(state_dir.parents[2], rounds)
            if _pre_pr_drift_keeps_approval(post_pass_cls):
                pass
            else:
                if post_pass_cls and post_pass_cls.get("state") in ("production", "test-removed", "test-only", "unchanged"):
                    regression_from = str(post_pass_cls["passHeadOid"])
                    regression_report = str(post_pass_cls["passReportPath"])
                completed_rounds = 0
                consecutive_errors = 0
                rebase_resets = 0
                last_err_sha = ""
                breaker_tripped = False
                latest_verdict = ""
                rounds = []
                lifecycle_reset = True
        elif completed_rounds == 0 and not breaker_tripped and consecutive_errors > 0 and last_err_sha and pre_sha != last_err_sha:
            consecutive_errors = 0
            last_err_sha = ""
            lifecycle_reset = True
        # 2. Genuine upstream rebase / branch recreation onto a NEW mergeBaseOid resets at most once;
        #    git commit --amend on the same mergeBaseOid does NOT reset and advances to Round 2 Regression Mode.
        elif (
            completed_rounds == 1
            and latest_verdict == "FAIL"
            and recorded_mb
            and merge_base_oid
            and merge_base_oid != recorded_mb
            and rebase_resets < 1
        ):
            completed_rounds = 0
            consecutive_errors = 0
            regression_from = regression_report = ""
            rebase_resets += 1
            last_err_sha = ""
            breaker_tripped = False
            latest_verdict = ""
            rounds = []
            lifecycle_reset = True

        # 3. Circuit breaker check (existing trip, max rounds without PASS, or consecutive errors cap).
        if (
            breaker_tripped
            or (completed_rounds >= MAX_PRE_PR_REVIEW_ROUNDS and latest_verdict != "PASS")
            or consecutive_errors >= MAX_PRE_PR_CONSECUTIVE_ERRORS
        ):
            tripped_state = {
                "status": "circuit_breaker_tripped",
                "kind": "pre-pr",
                "mergeBaseOid": merge_base_oid or recorded_mb,
                "completedRounds": completed_rounds,
                "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
                "consecutiveErrors": consecutive_errors,
                "rebaseResets": rebase_resets,
                "circuitBreakerTripped": True,
                "latestVerdict": latest_verdict,
                "plan": effective_plan,
                "allowedFiles": effective_allowed,
                "rounds": rounds,
                "timestamp": utc_now_iso(),
            }
            atomic_write_json(state_dir, profile["stateFile"], tripped_state)
            return ("R", ((
                {
                    "status": "circuit_breaker_tripped",
                    "kind": "pre-pr",
                    "completedRounds": completed_rounds,
                    "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
                    "consecutiveErrors": consecutive_errors,
                    "rebaseResets": rebase_resets,
                    "circuitBreakerTripped": True,
                    "latestVerdict": latest_verdict,
                    "plan": effective_plan,
                    "allowedFiles": effective_allowed,
                    "stamped": False,
                    "reason": (
                        f"Pre-PR review circuit breaker tripped (completedRounds={completed_rounds}/{MAX_PRE_PR_REVIEW_ROUNDS}, "
                        f"consecutiveErrors={consecutive_errors}/{MAX_PRE_PR_CONSECUTIVE_ERRORS}). "
                        "Present remaining findings to the user instead of retrying automated loops."
                    ),
                },
                REVIEW_CIRCUIT_BREAKER_EXIT,
            )), None)

        base_state = {
            "status": "ok",
            "kind": "pre-pr",
            "mergeBaseOid": merge_base_oid or recorded_mb,
            "codeTreeSha": "" if lifecycle_reset else str(raw_state.get("codeTreeSha") or ""),
            "lastErrorTreeSha": last_err_sha,
            "completedRounds": completed_rounds,
            "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
            "consecutiveErrors": consecutive_errors,
            "rebaseResets": rebase_resets,
            "circuitBreakerTripped": False,
            "latestVerdict": latest_verdict,
            "plan": effective_plan,
            "allowedFiles": effective_allowed,
            "rounds": rounds,
            "timestamp": utc_now_iso(),
        }
        if regression_from:
            base_state["regressionFromHeadOid"] = regression_from
            base_state["regressionReportPath"] = regression_report
        if lifecycle_reset or not (state_dir / profile["stateFile"]).is_file():
            atomic_write_json(state_dir, profile["stateFile"], base_state)
    return (None, None, _pick(locals(), ('base_state', 'completed_rounds', 'consecutive_errors', 'effective_allowed', 'effective_plan', 'last_pass_sha', 'latest_verdict', 'rebase_resets', 'rounds')))


def _run_pre_pr_external_review_phase2(auto_stamp, completed_rounds, consecutive_errors, effective_allowed, effective_plan, head_oid, last_pass_sha, latest_verdict, pre_sha, profile, provider, rebase_resets, rounds, state_dir, targets, use_effort, use_model, workspace):
    # 4. Pre-flight guards: UNBORN, dirty working tree, post-PASS same-tree idempotency, unchanged SHA after Round 1.
    if head_oid == "UNBORN" or pre_sha == "UNBORN":
        return ("R", ((
            {
                "status": "error",
                "kind": "pre-pr",
                "completedRounds": completed_rounds,
                "consecutiveErrors": consecutive_errors,
                "circuitBreakerTripped": False,
                "stamped": False,
                "reason": "Repository HEAD is UNBORN; commit changes before running pre-pr review.",
            },
            1,
        )), None)

    if _has_dirty_code_working_tree(workspace):
        return ("R", ((
            {
                "status": "error",
                "kind": "pre-pr",
                "dirtyWorkingTree": True,
                "completedRounds": completed_rounds,
                "consecutiveErrors": consecutive_errors,
                "circuitBreakerTripped": False,
                "stamped": False,
                "reason": "Working tree has uncommitted code/test changes; commit or stash changes before running pre-pr review.",
            },
            1,
        )), None)

    post_pass_cls: Optional[dict[str, Any]] = None
    if latest_verdict == "PASS" and last_pass_sha and pre_sha != last_pass_sha:
        _c = _pre_pr_post_pass_drift(workspace, rounds)
        post_pass_cls = _c if _pre_pr_drift_keeps_approval(_c) else None
    if latest_verdict == "PASS" and last_pass_sha and (pre_sha == last_pass_sha or post_pass_cls is not None):
        last_round = rounds[-1] if rounds else {}
        cached_provider = str(last_round.get("provider") or ("agy-cli" if provider == "agy" else "openrouter"))
        cached_model = str(last_round.get("model") or use_model)
        cached_effort = str(last_round.get("effort") or use_effort)
        cached_round_num = int(last_round.get("round") or max(1, completed_rounds))
        branch_all_diff = _collect_branch_diff_files(workspace, include_deleted=True)
        norm_targets = {_normalize_rel_path(t) for t in (targets or []) if _normalize_rel_path(t)}
        covers_branch = (not norm_targets) or all(cf in norm_targets for cf in branch_all_diff)
        existing_stamp_ok, _, _ = _validate_pr_review_stamp_data(
            state_dir / "pr-review-pass.json", last_pass_sha if post_pass_cls is not None else pre_sha, "Error"
        )
        stamped = existing_stamp_ok
        if auto_stamp and covers_branch and not existing_stamp_ok:
            ok_s, _, _ = pr_review_stamp_register(
                workspace,
                verdict="PASS",
                critical=0,
                important=0,
                provider=cached_provider,
                model=cached_model,
                effort=cached_effort,
                plan=effective_plan,
                allowed_files=effective_allowed,
                round_num=cached_round_num,
            )
            stamped = ok_s
        return ("R", ((
            {
                "status": "ok",
                "kind": "pre-pr",
                "cached": True,
                "mode": str(last_round.get("mode") or ("full" if cached_round_num == 1 else "regression")),
                "round": cached_round_num,
                "completedRounds": completed_rounds,
                "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
                "consecutiveErrors": 0,
                "rebaseResets": rebase_resets,
                "circuitBreakerTripped": False,
                "provider": cached_provider,
                "model": cached_model,
                "effort": cached_effort,
                "headOid": head_oid,
                "codeTreeSha": pre_sha,
                "verdict": "PASS",
                "criticalCount": 0,
                "importantCount": 0,
                "criticalGaps": 0,
                "importantGaps": 0,
                "summary": str(last_round.get("summary") or "Cached PASS for unchanged codeTreeSha."),
                **(
                    {
                        "driftClass": str(post_pass_cls.get("state")),
                        "approvedCodeTreeSha": last_pass_sha,
                        "reason": (
                            "Pre-PR approval still valid: "
                            + _drift_module().summarize(post_pass_cls)
                            + " since the approved head; no review round consumed."
                        ),
                    }
                    if post_pass_cls is not None
                    else {}
                ),
                "reportPath": str(last_round.get("reportPath") or (state_dir / profile["reportFile"])),
                "plan": effective_plan,
                "allowedFiles": effective_allowed,
                "stamped": stamped,
                "staleDuringReview": False,
                "dirtyWorkingTree": False,
                "timestamp": utc_now_iso(),
            },
            0,
        )), None)

    if completed_rounds == 1 and rounds and pre_sha == str(rounds[0].get("codeTreeSha") or ""):
        return ("R", ((
            {
                "status": "error",
                "kind": "pre-pr",
                "codeTreeSha": pre_sha,
                "completedRounds": completed_rounds,
                "consecutiveErrors": consecutive_errors,
                "circuitBreakerTripped": False,
                "stamped": False,
                "reason": (
                    f"codeTreeSha ({pre_sha}) is unchanged since Round 1 ({rounds[0].get('verdict', 'FAIL')}); "
                    "commit batch fixes before invoking Round 2."
                ),
            },
            1,
        )), None)
    return (None, None, {})


def _run_pre_pr_external_review_phase3(base_state, completed_rounds, consecutive_errors, effective_allowed, effective_plan, merge_base_oid, pre_sha, profile, provider, rounds, state_dir, targets, timeout_sec, use_effort, use_model, workspace):
    next_round = completed_rounds + 1
    # v1.0.6: after a PASS, a production change re-reviews ONLY the diff since the approved head.
    reg_from = str(base_state.get("regressionFromHeadOid") or "").strip() if next_round == 1 else ""
    if reg_from and not (
        HEX_OID_RE.fullmatch(reg_from)
        and _run_git(workspace, ["rev-parse", "--verify", "--quiet", f"{reg_from}^{{tree}}"]).returncode == 0
        and _run_git(workspace, ["merge-base", "--is-ancestor", reg_from, "HEAD"]).returncode == 0
    ):
        reg_from = ""
    mode = "full" if next_round == 1 and not reg_from else "regression"

    # 5. Materialize diff patches before invoking read-only CLI reviewers (fail-closed on git diff failure).
    full_diff_range = f"{merge_base_oid}..HEAD" if merge_base_oid else "4b825dc642cb6eb9a060e54bf8d69288fbee4904..HEAD"
    with locked_state_file(state_dir, "pre-pr-review"):
        diff_patch_path, diff_err = _materialize_pre_pr_diff_patch(workspace, full_diff_range, state_dir, "pre-pr-diff.patch")
        if diff_patch_path is None:
            return ("R", ((
                {
                    "status": "error",
                    "kind": "pre-pr",
                    "completedRounds": completed_rounds,
                    "consecutiveErrors": consecutive_errors,
                    "circuitBreakerTripped": False,
                    "stamped": False,
                    "reason": f"Failed to materialize branch diff patch: {diff_err}",
                },
                1,
            )), None)
        round1_report_path: Optional[Path] = None
        fix_diff_patch_path: Optional[Path] = None
        if next_round == 1 and reg_from:
            fix_diff_patch_path, fix_err = _materialize_pre_pr_diff_patch(
                workspace, f"{reg_from}..HEAD", state_dir, "pre-pr-fix-diff.patch"
            )
            if fix_diff_patch_path is None:
                return ("R", ((
                    {
                        "status": "error",
                        "kind": "pre-pr",
                        "completedRounds": completed_rounds,
                        "consecutiveErrors": consecutive_errors,
                        "circuitBreakerTripped": False,
                        "stamped": False,
                        "reason": f"Failed to materialize post-PASS regression diff patch: {fix_err}",
                    },
                    1,
                )), None)
            round1_report_path = Path(str(base_state.get("regressionReportPath") or "")) if base_state.get("regressionReportPath") else None
        if next_round == 2 and rounds:
            r1_head = str(rounds[0].get("headOid") or "").strip()
            r1_tree_exists = (
                bool(r1_head)
                and bool(HEX_OID_RE.fullmatch(r1_head))
                and _run_git(workspace, ["rev-parse", "--verify", "--quiet", f"{r1_head}^{{tree}}"]).returncode == 0
            )
            fix_range = f"{r1_head}..HEAD" if r1_tree_exists else full_diff_range
            fix_diff_patch_path, fix_err = _materialize_pre_pr_diff_patch(
                workspace, fix_range, state_dir, "pre-pr-fix-diff.patch"
            )
            if fix_diff_patch_path is None:
                return ("R", ((
                    {
                        "status": "error",
                        "kind": "pre-pr",
                        "completedRounds": completed_rounds,
                        "consecutiveErrors": consecutive_errors,
                        "circuitBreakerTripped": False,
                        "stamped": False,
                        "reason": f"Failed to materialize Round 2 fix diff patch: {fix_err}",
                    },
                    1,
                )), None)
            round1_report_path = Path(str(rounds[0].get("reportPath") or (state_dir / "pre-pr-review-round-1.md")))

    with inline_oversize_scope() as oversized_files:
        prompt_text = _build_pre_pr_review_prompt(
            workspace=workspace,
            round_num=next_round,
            targets=targets,
            plan=effective_plan,
            allowed_files=effective_allowed,
            diff_patch_path=diff_patch_path,
            round1_report_path=round1_report_path,
            fix_diff_patch_path=fix_diff_patch_path,
            inline=provider == "openrouter",
            post_pass_regression=bool(reg_from),
        )

    ok_cli, provider_label, report_text, err_payload, cli_rc = _invoke_external_review_cli(
        workspace=workspace,
        kind="pre-pr",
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
        return ("R", (_record_pre_pr_consecutive_error(state_dir, profile, base_state, err_payload, cli_rc, error_tree_sha=pre_sha)), None)

    round_report_name = f"pre-pr-review-round-{next_round}.md"
    return (None, None, _pick(locals(), ('diff_patch_path', 'fix_diff_patch_path', 'mode', 'next_round', 'provider_label', 'report_text', 'round_report_name', 'reg_from')))


def _run_pre_pr_external_review_phase4(base_state, completed_rounds, consecutive_errors, diff_patch_path, mode, next_round, pre_sha, profile, provider_label, report_text, round_report_name, state_dir, use_effort, use_model, workspace):
    with locked_state_file(state_dir, "pre-pr-review"):
        round_report_path = _atomic_write_text(state_dir, round_report_name, report_text)
        _atomic_write_text(state_dir, profile["reportFile"], report_text)

    post_sha = compute_code_tree_sha(workspace)
    stale_during_review = pre_sha != post_sha
    dirty_working_tree = _has_dirty_code_working_tree(workspace)
    parsed_verdict = _extract_verdict_json(report_text)

    if parsed_verdict is None:
        invalid_payload = {
            "status": "invalid_verdict_output",
            "kind": "pre-pr",
            "mode": mode,
            "round": next_round,
            "provider": provider_label,
            "model": use_model,
            "effort": use_effort,
            "codeTreeSha": pre_sha,
            "verdict": "UNKNOWN",
            "criticalCount": -1,
            "importantCount": -1,
            "criticalGaps": -1,
            "importantGaps": -1,
            "summary": "",
            "reportPath": str(round_report_path),
            "diffPatchPath": str(diff_patch_path),
            "stamped": False,
            "staleDuringReview": stale_during_review,
            "dirtyWorkingTree": dirty_working_tree,
            "reason": "Reviewer output omitted or contained malformed final VERDICT_JSON line.",
            "timestamp": utc_now_iso(),
        }
        return ("R", (_record_pre_pr_consecutive_error(state_dir, profile, base_state, invalid_payload, 1, error_tree_sha=pre_sha)), None)

    if stale_during_review or dirty_working_tree:
        return ("R", ((
            {
                "status": "error",
                "kind": "pre-pr",
                "mode": mode,
                "round": next_round,
                "completedRounds": completed_rounds,
                "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
                "consecutiveErrors": consecutive_errors,
                "circuitBreakerTripped": False,
                "provider": provider_label,
                "model": use_model,
                "effort": use_effort,
                "codeTreeSha": pre_sha,
                "verdict": str(parsed_verdict["verdict"]),
                "criticalCount": int(parsed_verdict["criticalCount"]),
                "importantCount": int(parsed_verdict["importantCount"]),
                "criticalGaps": int(parsed_verdict["criticalCount"]),
                "importantGaps": int(parsed_verdict["importantCount"]),
                "summary": str(parsed_verdict.get("summary") or ""),
                "reportPath": str(round_report_path),
                "diffPatchPath": str(diff_patch_path),
                "stamped": False,
                "staleDuringReview": stale_during_review,
                "dirtyWorkingTree": dirty_working_tree,
                "reason": "Repository changed or became dirty during review; round not recorded.",
                "timestamp": utc_now_iso(),
            },
            1,
        )), None)

    verdict_val = str(parsed_verdict["verdict"])
    crit_count = int(parsed_verdict["criticalCount"])
    imp_count = int(parsed_verdict["importantCount"])
    summary_val = str(parsed_verdict.get("summary") or "")
    return (None, None, _pick(locals(), ('crit_count', 'imp_count', 'round_report_path', 'summary_val', 'verdict_val')))
