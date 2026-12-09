# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def tdd_stamp_register(
    workspace: Path,
    verdict: str,
    critical_gaps: int,
    important_gaps: int,
    provider: str,
    model: str,
    effort: str = "",
    explicit_files: Optional[list[str]] = None,
) -> tuple[bool, str, int]:
    """Validate and atomically write ``tdd-pass.json`` bound to HEAD ``codeTreeSha``."""
    if verdict not in ("PASS", "FAIL"):
        return False, f"Error: tdd --verdict must be PASS or FAIL (got '{verdict}')", 1
    if type(critical_gaps) is not int or type(important_gaps) is not int or critical_gaps < 0 or important_gaps < 0:
        return False, "Error: tdd --critical-gaps and --important-gaps must be non-negative integers", 1
    if verdict == "PASS" and (critical_gaps != 0 or important_gaps != 0):
        return (
            False,
            f"Error: tdd stamp cannot record PASS when criticalGaps ({critical_gaps}) or importantGaps ({important_gaps}) is non-zero",
            1,
        )
    if provider not in VALID_TDD_PROVIDERS:
        return False, f"Error: tdd --provider must be agy-cli, openrouter, or subagent (got '{provider}')", 1
    clean_model = (model or "").strip()
    if not clean_model or clean_model.startswith("-"):
        return False, "Error: tdd requires a valid non-empty --model", 1

    _, code_files = requires_tdd_stamp(workspace)
    audited = [_normalize_rel_path(f) for f in (explicit_files or code_files) if _normalize_rel_path(f)]
    state_dir = get_state_dir(workspace)
    payload = {
        "verdict": verdict,
        "codeTreeSha": compute_code_tree_sha(workspace),
        "provider": provider,
        "model": clean_model,
        "effort": (effort or "").strip(),
        "criticalGaps": critical_gaps,
        "importantGaps": important_gaps,
        "auditedFiles": audited,
        "timestamp": utc_now_iso(),
    }
    with locked_state_file(state_dir, "tdd-pass"):
        atomic_write_json(state_dir, "tdd-pass.json", payload)
    return True, "", 0


def security_stamp_register(
    workspace: Path,
    verdict: str,
    critical: int,
    important: int,
    audited_head: str = "",
) -> tuple[bool, str, int]:
    """Validate and atomically write ``security-pass.json`` bound to ``securityTreeSha``, ``auditedHeadOid``, and ``mergeBaseOid``."""
    if verdict not in ("PASS", "FAIL"):
        return False, f"Error: security --verdict must be PASS or FAIL (got '{verdict}')", 1
    if type(critical) is not int or type(important) is not int or critical < 0 or important < 0:
        return False, "Error: security --critical and --important must be non-negative integers", 1
    if verdict == "PASS" and (critical != 0 or important != 0):
        return (
            False,
            f"Error: security stamp cannot record PASS when criticalCount ({critical}) or importantCount ({important}) is non-zero",
            1,
        )

    live_head = get_head_oid(workspace)
    clean_head_arg = (audited_head or "").strip()
    if clean_head_arg:
        if clean_head_arg.startswith("-"):
            return False, "Error: security --audited-head must be a valid commit OID or ref", 1
        if live_head == "UNBORN":
            return False, "Error: security --audited-head cannot be used on an UNBORN repository", 1
        ver_res = _run_git(workspace, ["rev-parse", "--verify", "--quiet", f"{clean_head_arg}^{{commit}}"])
        if ver_res.returncode != 0 or not HEX_OID_RE.fullmatch(ver_res.stdout.strip()):
            return False, f"Error: security --audited-head '{clean_head_arg}' does not resolve to a commit", 1
        target_oid = ver_res.stdout.strip()
        anc_res = _run_git(workspace, ["merge-base", "--is-ancestor", target_oid, "HEAD"])
        if anc_res.returncode != 0:
            return False, f"Error: security --audited-head '{target_oid}' must be an ancestor of current HEAD", 1
        if verdict == "PASS" and target_oid != live_head:
            return (
                False,
                "Error: security stamp cannot record PASS for historical --audited-head other than current HEAD",
                1,
            )
    else:
        target_oid = "" if live_head == "UNBORN" else live_head

    sec_sha = compute_security_tree_sha(workspace, target_oid or "HEAD")
    if verdict == "PASS" and (live_head == "UNBORN" or sec_sha == "UNBORN"):
        return False, "Error: security stamp cannot record PASS on UNBORN repository or unresolved securityTreeSha", 1
    base_ref = _resolve_base_branch(workspace)
    merge_base_oid = ""
    if base_ref and target_oid:
        mb_res = _run_git(workspace, ["merge-base", base_ref, target_oid])
        cand_mb = mb_res.stdout.strip()
        if mb_res.returncode == 0 and HEX_OID_RE.fullmatch(cand_mb):
            merge_base_oid = cand_mb

    state_dir = get_state_dir(workspace)
    payload = {
        "verdict": verdict,
        "securityTreeSha": sec_sha,
        "auditedHeadOid": target_oid,
        "mergeBaseOid": merge_base_oid,
        "baseRef": base_ref,
        "criticalCount": critical,
        "importantCount": important,
        "timestamp": utc_now_iso(),
    }
    with locked_state_file(state_dir, "security-pass"):
        atomic_write_json(state_dir, "security-pass.json", payload)
    return True, "", 0


def compute_security_audit_scope(workspace: Path) -> dict[str, Any]:
    """Compute read-only full vs. incremental delta security audit scope from ``security-pass.json``."""
    base_ref = _resolve_base_branch(workspace)
    head_oid = get_head_oid(workspace)
    current_sec_sha = compute_security_tree_sha(workspace)

    state_dir = _existing_state_dir(workspace)
    sec_data = read_json_file(state_dir / "security-pass.json") if state_dir is not None else None
    sec_status, _ = _evaluate_stamp_status(
        sec_data, current_sec_sha, require_zero_findings=True, sha_field="securityTreeSha"
    )

    prior_verdict = str(sec_data.get("verdict") or "") if isinstance(sec_data, dict) else ""
    raw_crit = sec_data.get("criticalCount") if isinstance(sec_data, dict) else None
    raw_imp = sec_data.get("importantCount") if isinstance(sec_data, dict) else None
    prior_crit = raw_crit if (type(raw_crit) is int and raw_crit >= 0) else None
    prior_imp = raw_imp if (type(raw_imp) is int and raw_imp >= 0) else None
    recorded_sec_sha = str(sec_data.get("securityTreeSha") or "") if isinstance(sec_data, dict) else ""

    raw_audited = str(sec_data.get("auditedHeadOid") or "").strip() if isinstance(sec_data, dict) else ""
    audited_head = raw_audited if HEX_OID_RE.fullmatch(raw_audited) else ""
    raw_rec_mb = str(sec_data.get("mergeBaseOid") or "").strip() if isinstance(sec_data, dict) else ""
    recorded_mb = raw_rec_mb if HEX_OID_RE.fullmatch(raw_rec_mb) else ""

    current_mb = ""
    if head_oid == "UNBORN" or not base_ref:
        mode = "full"
        reason = "unborn_or_missing_base"
        diff_range = f"{base_ref}..HEAD" if base_ref else "HEAD"
    else:
        mb_res = _run_git(workspace, ["merge-base", base_ref, "HEAD"])
        cand_mb = mb_res.stdout.strip()
        if mb_res.returncode != 0 or not HEX_OID_RE.fullmatch(cand_mb):
            mode = "full"
            reason = "merge_base_unavailable"
            diff_range = f"{base_ref}..HEAD"
        else:
            current_mb = cand_mb
            if not audited_head or not recorded_mb:
                mode = "full"
                reason = "initial_audit"
                diff_range = f"{base_ref}..HEAD"
            elif recorded_mb != current_mb:
                mode = "full"
                reason = "merge_base_changed"
                diff_range = f"{base_ref}..HEAD"
            elif _run_git(workspace, ["merge-base", "--is-ancestor", audited_head, "HEAD"]).returncode != 0:
                mode = "full"
                reason = "non_ancestor_head"
                diff_range = f"{base_ref}..HEAD"
            else:
                baseline_sec_sha = compute_security_tree_sha(workspace, audited_head)
                if (
                    baseline_sec_sha == "UNBORN"
                    or not HEX_OID_RE.fullmatch(recorded_sec_sha)
                    or recorded_sec_sha != baseline_sec_sha
                ):
                    mode = "full"
                    reason = "baseline_tree_mismatch"
                    diff_range = f"{base_ref}..HEAD"
                else:
                    mode = "incremental"
                    reason = "ancestor_same_merge_base"
                    diff_range = f"{audited_head}..HEAD"

    changed_files: list[str] = []
    diff_error = False
    files_range = f"{current_mb}..HEAD" if (mode == "full" and current_mb) else diff_range
    if head_oid != "UNBORN" and ".." in files_range:
        diff_res = _run_git(workspace, ["-c", "core.quotePath=true", "diff", "--name-only", files_range])
        if diff_res.returncode == 0:
            changed_files = [line.strip() for line in diff_res.stdout.splitlines() if line.strip()]
        else:
            diff_error = True
            mode = "full"
            reason = "diff_failed"
            diff_range = f"{base_ref}..HEAD" if base_ref else "HEAD"
    changed_security_files = [f for f in changed_files if not _is_security_tree_excluded(f)]

    return {
        "mode": mode,
        "reason": reason,
        "baseRef": base_ref,
        "headOid": head_oid,
        "auditedHeadOid": audited_head,
        "mergeBaseOid": current_mb,
        "recordedMergeBaseOid": recorded_mb,
        "diffRange": diff_range,
        "diffError": diff_error,
        "securityTreeSha": current_sec_sha,
        "recordedSecurityTreeSha": recorded_sec_sha,
        "stampFresh": bool(sec_status == "fresh" and mode == "incremental" and not diff_error),
        "priorVerdict": prior_verdict,
        "priorCriticalCount": prior_crit,
        "priorImportantCount": prior_imp,
        "changedFiles": changed_files,
        "changedSecurityFiles": changed_security_files,
    }


def _build_external_review_prompt(
    workspace: Path,
    kind: str,
    targets: Optional[list[str]] = None,
    round_num: int = 1,
    round1_report_path: Optional[Path] = None,
    inline: bool = False,
) -> str:
    """Build a focused, read-only review prompt for ``agy -p`` or, with ``inline`` file contents, OpenRouter."""
    clean_targets = [_normalize_rel_path(t) for t in (targets or []) if _normalize_rel_path(t)]

    def _tools_line(agy_line: str) -> str:
        return OPENROUTER_NO_TOOLS_NOTE if inline else agy_line

    if kind == "spec-plan":
        spec_docs: list[Any] = list(clean_targets) or sorted(
            p.relative_to(workspace).as_posix()
            for sub in ("specs", "plans")
            for p in (workspace / "docs" / "superpowers" / sub).glob("*.md")
        )
        inline_docs = _inline_review_files(workspace, spec_docs) if inline else ""
        target_block = "\n".join(f"- {t}" for t in clean_targets) if clean_targets else "- (Inspect docs/superpowers/specs/ and docs/superpowers/plans/)"
        verdict_footer = (
            "Report concrete file:line findings grouped by Critical, Important, and Minor.\n"
            "End your response with a single final line in exact JSON format:\n"
            'VERDICT_JSON: {"verdict":"PASS"|"FAIL","criticalGaps":<int>,"importantGaps":<int>,"summary":"<one sentence>"}\n'
            "(Use verdict PASS only when criticalGaps == 0 and importantGaps == 0.)\n"
        )
        if round_num >= 2:
            r1_str = str(round1_report_path) if round1_report_path else "(round 1 report unavailable)"
            return (
                "You are performing a read-only Spec & Implementation Plan Review in REGRESSION-ONLY MODE (Round 2 of 2).\n"
                f"Workspace: {workspace}\n"
                "Target document(s):\n"
                f"{target_block}\n"
                f"Round 1 findings report (Read this first): {r1_str}\n\n"
                + _tools_line("Use your read-only tools (Read, Grep, Glob) to inspect the Round 1 findings report and the updated target document(s).\n")
                +
                "Evaluate STRICTLY under Regression-Only rules:\n"
                "1. Closure Check: Verify whether every Critical and Important finding from Round 1 is resolved.\n"
                "2. Revision Regression Check: Verify whether the revisions introduce any NEW Critical or Important contradiction, Clean Architecture violation, or canon conflict.\n"
                "3. STRICTLY PROHIBITED: Do NOT invent new speculative edge cases, style preferences, or additional scope requests beyond Round 1 findings.\n"
                "(Glossary note: `## Teknik Terimler Sözlüğü` / `## Technical Glossary` applies ONLY to `README.md` and `docs/**/*.md` excluding `docs/canon/glossary.md`, `docs/parking-lot.md`, and `docs/walkthroughs/*`; `PRODUCT.md`, `DESIGN.md`, and `.impeccable/**` are exempt.)\n\n"
                f"{verdict_footer}"
                + (_inline_review_files(workspace, [round1_report_path, *spec_docs] if round1_report_path else spec_docs) if inline else "")
            )
        return (
            "You are performing a read-only Spec & Implementation Plan Review for this repository.\n"
            f"Workspace: {workspace}\n"
            "Target document(s):\n"
            f"{target_block}\n\n"
            + _tools_line("Use your read-only tools (Read, Grep, Glob) to inspect the target document(s) and any referenced code/canon files.\n")
            +
            "Evaluate:\n"
            "1. Ambiguities, contradictions, or missing edge cases/failure modes.\n"
            "2. Clean Architecture boundaries, YAGNI / Rule of Three (reject speculative bloat).\n"
            "3. Alignment with docs/canon/ (if present), testable acceptance criteria, and end-of-doc glossary (`## Teknik Terimler Sözlüğü` or `## Technical Glossary`) ONLY on `README.md` and `docs/**/*.md` (excluding `docs/canon/glossary.md`, `docs/parking-lot.md`, and `docs/walkthroughs/*`; `PRODUCT.md`, `DESIGN.md`, and `.impeccable/**` are explicitly exempt).\n"
            f"{verdict_footer}"
            + inline_docs
        )

    _, code_files = requires_tdd_stamp(workspace)
    scope_files = clean_targets or code_files
    file_block = "\n".join(f"- {f}" for f in scope_files) if scope_files else "- (Inspect current branch diff and tests)"
    return (
        "You are performing a read-only TDD Unit Test Coverage & Behavioral Rigor Audit for this repository.\n"
        f"Workspace: {workspace}\n"
        "Changed code/test files in scope:\n"
        f"{file_block}\n\n"
        + _tools_line("Use your read-only tools (Read, Grep, Glob) to inspect the changed production files and their corresponding unit/integration tests.\n")
        +
        "Evaluate strictly:\n"
        "1. Real observable behavior vs. tautological mock-echo assertions (reject tests that only verify mock calls without asserting state/output).\n"
        "2. Edge cases: null/empty inputs, boundary values, error/rollback paths, fail-closed guards, and bugfix regressions.\n"
        "3. Mutation resistance: would realistic mutations (wrong constant/arg, inverted branch, missing side effect, default return, missing validation) fail at least one test?\n"
        "4. Concurrency tests (if any): reject sleep-based synchronization; require deterministic barriers.\n"
        "Report concrete file:line gaps grouped by Critical, Important, and Minor.\n"
        "End your response with a single final line in exact JSON format:\n"
        'VERDICT_JSON: {"verdict":"PASS"|"FAIL","criticalGaps":<int>,"importantGaps":<int>,"summary":"<one sentence>"}\n'
        "(Use verdict PASS only when criticalGaps == 0 and importantGaps == 0.)\n"
        + (_inline_review_files(workspace, scope_files) if inline else "")
    )


def track_register(
    workspace: Path,
    track_class: str,
    confidence: Optional[float] = None,
) -> tuple[bool, str, int]:
    """Validate and atomically write ``track.json`` bound to branch and ``recordedHeadOid``."""
    clean_track = (track_class or "").strip()
    if clean_track not in VALID_TRACK_CLASSES:
        allowed = "|".join(sorted(VALID_TRACK_CLASSES))
        return False, f"Error: track --class must be one of {allowed} (got '{track_class}')", 1

    norm_conf: Optional[float] = None
    if confidence is not None:
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence):
            return False, f"Error: track --confidence must be a finite number in [0.0, 1.0] (got '{confidence}')", 1
        norm_conf = float(confidence)
        if norm_conf < 0.0 or norm_conf > 1.0:
            return False, f"Error: track --confidence must be in [0.0, 1.0] (got '{confidence}')", 1

    state_dir = get_state_dir(workspace)
    payload = {
        "track": clean_track,
        "confidence": norm_conf,
        "branch": get_branch_name(workspace),
        "recordedHeadOid": get_head_oid(workspace),
        "timestamp": utc_now_iso(),
    }
    with locked_state_file(state_dir, "track"):
        atomic_write_json(state_dir, "track.json", payload)
    return True, "", 0


def get_branch_track(
    workspace: Path,
    state_dir: Optional[Path] = None,
    target_ref: str = "HEAD",
) -> str:
    """Return validated ``track`` from ``track.json`` when ``recordedHeadOid`` is ``UNBORN`` or an ancestor of ``target_ref``."""
    resolved_dir = state_dir if state_dir is not None else _existing_state_dir(workspace)
    if resolved_dir is None:
        return ""
    data = read_json_file(resolved_dir / "track.json")
    if not isinstance(data, dict):
        return ""
    track_val = str(data.get("track") or "").strip()
    if track_val not in VALID_TRACK_CLASSES:
        return ""
    recorded_oid = str(data.get("recordedHeadOid") or "").strip()
    if not recorded_oid:
        return ""
    if recorded_oid == "UNBORN":
        return track_val
    if not HEX_OID_RE.fullmatch(recorded_oid):
        return ""
    clean_ref = (target_ref or "").strip()
    if not clean_ref or clean_ref.startswith("-"):
        return ""
    ver = _run_git(workspace, ["rev-parse", "--verify", "--quiet", f"{clean_ref}^{{commit}}"])
    if ver.returncode != 0:
        return ""
    anc = _run_git(workspace, ["merge-base", "--is-ancestor", recorded_oid, clean_ref])
    if anc.returncode != 0:
        return ""
    return track_val


def _pre_pr_default_state(
    merge_base_oid: str = "",
    plan: str = "",
    allowed_files: Optional[list[str]] = None,
    rebase_resets: int = 0,
) -> dict[str, Any]:
    """Return canonical initial/reset payload for ``pre-pr-review.json``."""
    return {
        "status": "ok",
        "kind": "pre-pr",
        "mergeBaseOid": merge_base_oid,
        "codeTreeSha": "",
        "lastErrorTreeSha": "",
        "completedRounds": 0,
        "maxRounds": MAX_PRE_PR_REVIEW_ROUNDS,
        "consecutiveErrors": 0,
        "rebaseResets": rebase_resets,
        "circuitBreakerTripped": False,
        "latestVerdict": "",
        "plan": plan,
        "allowedFiles": list(allowed_files or []),
        "rounds": [],
        "timestamp": utc_now_iso(),
    }


def reset_pre_pr_rounds(workspace: Path) -> dict[str, Any]:
    """Reset ``pre-pr-review.json`` round counters, error counters, allowedFiles, and circuit breaker state."""
    state_dir = get_state_dir(workspace)
    with locked_state_file(state_dir, "pre-pr-review"):
        existing = read_json_file(state_dir / "pre-pr-review.json") or {}
        merge_base_oid = str(existing.get("mergeBaseOid") or "").strip()
        existing_plan = _normalize_rel_path(str(existing.get("plan") or ""))
        payload = _pre_pr_default_state(merge_base_oid=merge_base_oid, plan=existing_plan, allowed_files=[])
        atomic_write_json(state_dir, "pre-pr-review.json", payload)
    return payload


def pr_review_stamp_register(
    workspace: Path,
    verdict: str,
    critical: int,
    important: int,
    provider: str,
    model: str,
    effort: str = "",
    plan: str = "",
    allowed_files: Optional[list[str]] = None,
    round_num: int = 1,
    circuit_breaker_override: bool = False,
    override_reason: str = "",
) -> tuple[bool, str, int]:
    """Validate and atomically write ``pr-review-pass.json`` bound to HEAD ``codeTreeSha``."""
    if verdict not in ("PASS", "FAIL"):
        return False, f"Error: pr-review --verdict must be PASS or FAIL (got '{verdict}')", 1
    if type(critical) is not int or type(important) is not int or critical < 0 or important < 0:
        return False, "Error: pr-review --critical and --important must be non-negative integers", 1
    if verdict == "PASS" and (critical != 0 or important != 0):
        return (
            False,
            f"Error: pr-review stamp cannot record PASS when criticalCount ({critical}) or importantCount ({important}) is non-zero",
            1,
        )
    if provider not in VALID_PR_REVIEW_PROVIDERS:
        return False, f"Error: pr-review --provider must be agy-cli, openrouter, or manual (got '{provider}')", 1
    clean_model = (model or "").strip()
    if not clean_model or clean_model.startswith("-"):
        return False, "Error: pr-review requires a valid non-empty --model", 1
    if type(round_num) is not int or round_num < 1:
        return False, "Error: pr-review --round must be a positive integer", 1

    state_dir = get_state_dir(workspace)
    clean_reason = (override_reason or "").strip()
    existing_pre = read_json_file(state_dir / "pre-pr-review.json")
    breaker_currently_tripped = isinstance(existing_pre, dict) and existing_pre.get("circuitBreakerTripped") is True
    if verdict == "PASS" and (provider == "manual" or breaker_currently_tripped):
        if not circuit_breaker_override or not clean_reason:
            return (
                False,
                "Error: pr-review --verdict PASS when provider is manual or circuit breaker is tripped requires --circuit-breaker-override and non-empty --reason",
                1,
            )
    elif circuit_breaker_override and not clean_reason:
        return False, "Error: pr-review --circuit-breaker-override requires a non-empty --reason", 1

    head_oid = get_head_oid(workspace)
    code_sha = compute_code_tree_sha(workspace)
    if verdict == "PASS" and (head_oid == "UNBORN" or code_sha == "UNBORN"):
        return False, "Error: pr-review stamp cannot record PASS on UNBORN repository", 1

    clean_plan = _normalize_rel_path(plan)
    clean_allowed = list(dict.fromkeys(_normalize_rel_path(f) for f in (allowed_files or []) if _normalize_rel_path(f)))
    payload = {
        "gate": "pr-review",
        "verdict": verdict,
        "round": round_num,
        "criticalCount": critical,
        "importantCount": important,
        "provider": provider,
        "model": clean_model,
        "effort": (effort or "").strip(),
        "branch": get_branch_name(workspace),
        "headOid": "" if head_oid == "UNBORN" else head_oid,
        "codeTreeSha": code_sha,
        "plan": clean_plan,
        "allowedFiles": clean_allowed,
        "circuitBreakerOverride": bool(circuit_breaker_override),
        "overrideReason": clean_reason,
        "timestamp": utc_now_iso(),
    }
    with locked_state_file(state_dir, "pr-review-pass"):
        atomic_write_json(state_dir, "pr-review-pass.json", payload)

    if verdict == "PASS" and (state_dir / "pre-pr-review.json").is_file():
        with locked_state_file(state_dir, "pre-pr-review"):
            pre_data = read_json_file(state_dir / "pre-pr-review.json")
            if isinstance(pre_data, dict):
                pre_data["circuitBreakerTripped"] = False
                pre_data["consecutiveErrors"] = 0
                pre_data["latestVerdict"] = "PASS"
                pre_data["codeTreeSha"] = code_sha
                pre_data["timestamp"] = utc_now_iso()
                atomic_write_json(state_dir, "pre-pr-review.json", pre_data)

    return True, "", 0


def _resolve_pre_pr_merge_base(workspace: Path) -> str:
    """Return merge-base OID between base branch and HEAD, or empty string when unavailable."""
    if get_head_oid(workspace) == "UNBORN":
        return ""
    base_ref = _resolve_base_branch(workspace)
    if not base_ref:
        return ""
    mb_res = _run_git(workspace, ["merge-base", base_ref, "HEAD"])
    cand = mb_res.stdout.strip()
    if mb_res.returncode == 0 and HEX_OID_RE.fullmatch(cand):
        return cand
    return ""
