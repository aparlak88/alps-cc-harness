"""Post-merge lifecycle closer, automatic dimension ratchet, rule_hit AGENTS.md evolution, and rollback engine."""
from __future__ import annotations

import contextlib, copy, hashlib, json, math, os, re, shutil  # noqa: E401
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from harness_lib import (
    GateResult, HarnessContext, PR_AUDIT_DIMENSIONS, PROTECTED_BRANCHES,
    config as config_mod, doctor as doctor_mod, normalize_rel_path, stamps as stamps_mod, state as state_mod,
)

PROD_CODE_EXTS: tuple[str, ...] = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".cs", ".kt", ".kts", ".java", ".swift", ".go", ".rs")
UNTOUCHABLE_FLOOR_TARGETS: frozenset[str] = frozenset({
    "hooks.json", "command_guard.py", "shell_parser.py", "reference-transaction",
    "secrets.env", ".harness/secrets.env", "harness.py", "state.py", "config.py",
    "hooks.py", "plugin.json", ".claude-plugin/plugin.json", "settings.json", "settings.local.json",
})
# Claude Code has no PreInvocation event; JIT platform context is injected on PreToolUse (Read|Write|Edit).
JIT_LATENCY_EVENTS: frozenset[str] = frozenset({"PreToolUse", "pre-tool", "PreInvocation"})
DIMENSION_RULE_TEMPLATES: dict[str, str] = {
    "d1": "Document public contracts and domain invariants with concise boundary docstrings.",
    "d2": "Pair every production behavior branch with deterministic unit assertions before Pre-PR.",
    "d3": "Validate strict DTO/API type boundaries and reject malformed external inputs early.",
    "d4": "Enforce explicit runtime error handling and deterministic resource cleanup (with/finally).",
    "d5": "Preserve inward Clean Architecture dependencies; keep domain free of infrastructure imports.",
    "d6": "Respect track file/LOC budgets and YAGNI scope; avoid speculative abstractions.",
    "d7": "Align identifiers with Domain Canon terminology and eliminate forbidden aliases.",
}
AGR_LINE_RE = re.compile(
    r"^\s*[-*]\s*(?:\[(AGR-\d{3,})\]|\*\*(AGR-\d{3,})\*\*|`(AGR-\d{3,})`|(AGR-\d{3,}))"
    r"\s*(?:\[(?:detector:)?([a-z_|-]+)\]|\((?:detector:)?([a-z_|-]+)\))?\s*[:\-–]?\s*(.+)$",
    re.IGNORECASE,
)
BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)`")
PROPOSALS_FILE, EVOLUTION_LOG, LEDGER_CURSOR_FILE = "evolve-proposals.json", "evolution.jsonl", "ledger-cursor.json"
_MISSING_SENTINEL = "__HARNESS_KEY_ABSENT__"
def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    return round(ordered[max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))], 2)
def _is_safe_in_project_rel(root: Path, raw_rel: str) -> Optional[Path]:
    norm = (raw_rel or "").replace("\\", "/").strip()
    if not norm or os.path.isabs(norm) or ".." in norm.split("/"):
        return None
    cand = (root / norm).resolve()
    return cand if state_mod.is_path_within(root, cand) else None
def _read_evolution_log(main_project_root: Path) -> list[dict[str, Any]]:
    epath = main_project_root / ".harness" / EVOLUTION_LOG
    if not epath.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in epath.read_text(encoding="utf-8", errors="replace").splitlines():
        with contextlib.suppress(Exception):
            obj = json.loads(raw) if raw.strip() else None
            if isinstance(obj, dict):
                out.append(obj)
    return out
def _append_evolution_record(main_project_root: Path, record: Mapping[str, Any]) -> dict[str, Any]:
    rec = {**record, "ts": str(record.get("ts") or state_mod.utc_now_iso())}
    hdir = main_project_root / ".harness"
    hdir.mkdir(parents=True, exist_ok=True)
    with state_mod.locked_state_file(hdir, "evolution"):
        with open(hdir / EVOLUTION_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
    return rec
def _compute_inverse_patch(base: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    inv: dict[str, Any] = {}
    for key, val in patch.items():
        if key not in base:
            inv[key] = _MISSING_SENTINEL
        elif isinstance(val, Mapping) and isinstance(base.get(key), Mapping):
            inv[key] = _compute_inverse_patch(base[key], val)
        else:
            inv[key] = copy.deepcopy(base[key])
    return inv
def _apply_inverse_patch(target: dict[str, Any], inv_patch: Mapping[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(target)
    for key, val in inv_patch.items():
        if val == _MISSING_SENTINEL:
            out.pop(key, None)
        elif isinstance(val, Mapping) and isinstance(out.get(key), dict):
            out[key] = _apply_inverse_patch(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out
def _base_ref(ctx: HarnessContext) -> str:
    return state_mod.resolve_base_branch(ctx.workspace, str(ctx.config.get("baseBranch") or ""))
def _resolve_branch_diff_range(workspace: Path, branch: str, state_dir: Path, base_ref: str) -> tuple[str, str]:
    lc = state_mod.read_json_file(state_dir / "pr-lifecycle.json") or {}
    cand_ref = branch if state_mod.get_head_oid(workspace, branch) != "UNBORN" else (str(lc.get("headOid") or "") or "HEAD")
    target_oid = state_mod.get_head_oid(workspace, cand_ref)
    if not base_ref or target_oid == "UNBORN":
        return "", target_oid
    mb_res = state_mod.run_git(workspace, ["merge-base", base_ref, target_oid])
    mb_oid = mb_res.stdout.strip() if mb_res.returncode == 0 else ""
    if state_mod.HEX_OID_RE.fullmatch(mb_oid) and mb_oid != target_oid:
        return f"{mb_oid}..{target_oid}", target_oid
    prev_ref = state_mod.get_head_oid(workspace, f"{base_ref}@{{1}}")
    if prev_ref != "UNBORN" and prev_ref != target_oid and state_mod.run_git(workspace, ["merge-base", "--is-ancestor", prev_ref, target_oid]).returncode == 0:
        return f"{prev_ref}..{target_oid}", target_oid
    parent_oid = state_mod.get_head_oid(workspace, f"{target_oid}~1")
    return (f"{parent_oid}..{target_oid}", target_oid) if parent_oid != "UNBORN" else ("", target_oid)
def compute_code_footprint(ctx: HarnessContext, branch: str) -> dict[str, Any]:
    """Measure production-only nanoFileCount (<35 lines), created/deleted counts, and net LOC delta."""
    sdir = ctx.state_root / state_mod.slugify_branch(branch)
    diff_range, target_oid = _resolve_branch_diff_range(ctx.workspace, branch, sdir, _base_ref(ctx))
    nano_cap = int(ctx.config.get("budgets", {}).get("nanoFileThresholdLines", 35))
    if not diff_range or target_oid == "UNBORN":
        return {"branch": branch, "createdFiles": 0, "deletedFiles": 0, "netLocDelta": 0, "avgLinesPerNewFile": 0.0, "nanoFileCount": 0, "budgetBreached": False}
    a_res = state_mod.run_git(ctx.workspace, ["diff", "-z", "--name-only", "--diff-filter=A", diff_range, "--"])
    d_res = state_mod.run_git(ctx.workspace, ["diff", "-z", "--name-only", "--diff-filter=D", diff_range, "--"])
    n_res = state_mod.run_git(ctx.workspace, ["diff", "-z", "--numstat", "-M", diff_range, "--"])
    is_prod = lambda r: (not config_mod.is_budget_excluded(r, ctx.config)) and (not stamps_mod.is_test_file(r)) and r.lower().endswith(PROD_CODE_EXTS)  # noqa: E731
    prod_added = [normalize_rel_path(p) for p in (a_res.stdout.split("\0") if a_res.returncode == 0 else []) if normalize_rel_path(p) and is_prod(normalize_rel_path(p))]
    prod_deleted = [normalize_rel_path(p) for p in (d_res.stdout.split("\0") if d_res.returncode == 0 else []) if normalize_rel_path(p) and is_prod(normalize_rel_path(p))]
    net_delta = 0
    if n_res.returncode == 0:
        toks, idx = n_res.stdout.split("\0"), 0
        while idx < len(toks):
            parts = toks[idx].split("\t", 2) if toks[idx] else []
            idx += 1
            if len(parts) == 3:
                a_s, d_s, p_part = parts
                if p_part == "" and idx + 1 < len(toks):
                    p_part, idx = toks[idx + 1], idx + 2
                rel = normalize_rel_path(p_part)
                if not config_mod.is_budget_excluded(rel, ctx.config) and not stamps_mod.is_test_file(rel):
                    net_delta += (int(a_s) if a_s.isdigit() else 0) - (int(d_s) if d_s.isdigit() else 0)
    line_counts = [len(b.stdout.splitlines()) for rel in prod_added for b in (state_mod.run_git(ctx.workspace, ["show", f"{target_oid}:{rel}"]),) if b.returncode == 0]
    nano_count = sum(1 for lc in line_counts if lc < nano_cap)
    avg_new = round(sum(line_counts) / len(line_counts), 2) if line_counts else 0.0
    track = state_mod.read_json_file(sdir / "track.json") or {}
    breached = len(prod_added) > int(track.get("maxNewFiles", 9999)) or max(0, net_delta) > int(track.get("maxNetLoc", 999999))
    return {"branch": branch, "createdFiles": len(prod_added), "deletedFiles": len(prod_deleted), "netLocDelta": net_delta, "avgLinesPerNewFile": avg_new, "nanoFileCount": nano_count, "budgetBreached": breached}
def _aggregate_per_pr_token_ledger(ctx: HarnessContext, branch: str, net_loc_delta: int, pr_metrics: Sequence[dict[str, Any]], advance_cursor: bool = True) -> dict[str, Any]:
    cum_mc = cum_tc = cum_dc = cum_dr = cum_rb = 0
    budget_exc = False
    for cf in (sorted(ctx.state_root.glob("conv-*.json")) if ctx.state_root.is_dir() else []):
        cd = state_mod.read_json_file(cf) or {}
        cum_mc, cum_tc = cum_mc + int(cd.get("modelCalls", 0) or 0), cum_tc + int(cd.get("toolCalls", 0) or 0)
        cum_dc, cum_dr = cum_dc + int(cd.get("denyCount", 0) or 0), cum_dr + int(cd.get("denyRetryTurns", 0) or 0)
        cum_rb += int(cd.get("toolResultBytesEst", 0) or 0)
        budget_exc = budget_exc or cd.get("lastTerminationReason") in ("MAX_TOKEN_BUDGET_EXCEEDED", "MAX_INVOCATIONS")
    cur_file = ctx.state_root / LEDGER_CURSOR_FILE
    prev = state_mod.read_json_file(cur_file) or {}
    mc = max(0, cum_mc - int(prev.get("modelCalls", 0) or 0))
    tc = max(0, cum_tc - int(prev.get("toolCalls", 0) or 0))
    dc = max(0, cum_dc - int(prev.get("denyCount", 0) or 0))
    dr = max(0, cum_dr - int(prev.get("denyRetryTurns", 0) or 0))
    rb = max(0, cum_rb - int(prev.get("toolResultBytesEst", 0) or 0))
    if advance_cursor and (cum_mc or cum_tc or cum_rb):
        with state_mod.locked_state_file(ctx.state_root, "ledger-cursor"):
            state_mod.atomic_write_json(ctx.state_root, LEDGER_CURSOR_FILE, {"modelCalls": cum_mc, "toolCalls": cum_tc, "denyCount": cum_dc, "denyRetryTurns": cum_dr, "toolResultBytesEst": cum_rb, "updatedAt": state_mod.utc_now_iso()})
    fixed_est = doctor_mod.compute_fixed_context_budget(ctx)["estimatedTokens"]
    rp = sum(int((m.get("reviewTokens") or {}).get("prompt", 0) or 0) for m in pr_metrics if m.get("kind") in ("provider_attempt", "token_ledger"))
    rc = sum(int((m.get("reviewTokens") or {}).get("completion", 0) or 0) for m in pr_metrics if m.get("kind") in ("provider_attempt", "token_ledger"))
    tok_per_loc = round(((mc * fixed_est) + ((rb + 3) // 4) + rp + rc) / max(1, abs(net_loc_delta)), 2)
    return {"branch": branch, "modelCalls": mc, "toolCalls": tc, "denyCount": dc, "denyRetryTurns": dr, "fixedContextTokensEst": fixed_est, "toolResultBytesEst": rb, "reviewTokens": {"prompt": rp, "completion": rc}, "tokensPerNetLoc": tok_per_loc, "tokenBudgetExceeded": budget_exc}
def _apply_dimension_ratchet(ctx: HarnessContext, escaped_dims: Sequence[str], branch: str) -> list[int]:
    dim_nums = sorted({int(d[1:]) for d in escaped_dims if d in PR_AUDIT_DIMENSIONS and d[1:].isdigit()})
    if not dim_nums:
        return []
    cfg_path = ctx.harness_dir / "config.json"
    with state_mod.locked_state_file(ctx.harness_dir, "config"):
        existed = cfg_path.is_file()
        raw_cfg = state_mod.read_json_file(cfg_path) if existed else copy.deepcopy(config_mod.DEFAULT_CONFIG)
        if not isinstance(raw_cfg, dict):
            return []
        # A config edited outside the harness stays flagged: tightening is still applied, but never re-approved.
        recorded = doctor_mod.read_recorded_integrity(ctx.main_project_root).get("configSha256", "")
        tampered = bool(existed and recorded and recorded != config_mod.compute_config_sha256(cfg_path.read_bytes()))
        rev = raw_cfg.setdefault("review", {})
        cur = {int(x) for x in (rev.get("prAuditorFullDimensions") or ctx.config.get("review", {}).get("prAuditorFullDimensions") or [1, 3, 4]) if isinstance(x, int)}
        added = sorted(set(dim_nums) - cur)
        if not added:
            return []
        rev["prAuditorFullDimensions"] = sorted(cur | set(dim_nums))
        try:
            config_mod.validate_config_dict(config_mod._deep_merge(config_mod.DEFAULT_CONFIG, raw_cfg))
        except config_mod.ConfigValidationError:
            return []
        state_mod.atomic_write_json(ctx.harness_dir, "config.json", raw_cfg)
        new_sha = config_mod.compute_config_sha256(cfg_path.read_bytes())
        if not tampered:
            doctor_mod.record_integrity(ctx.main_project_root, config_sha256=new_sha)
    _append_evolution_record(ctx.main_project_root, {"evolutionId": f"ratchet-{hashlib.sha256(f'{branch}:{added}:{state_mod.utc_now_iso()}'.encode()).hexdigest()[:8]}", "action": "ratchet", "branch": branch, "addedDimensions": added, "prAuditorFullDimensions": rev["prAuditorFullDimensions"], "configSha256": "" if tampered else new_sha, "configTampered": tampered})
    return added
def _close_branch_lifecycle(ctx: HarnessContext, branch: str, mode: str, direct_cli: bool = False) -> GateResult:
    sdir = ctx.state_root / state_mod.slugify_branch(branch)
    lc = state_mod.read_json_file(sdir / "pr-lifecycle.json")
    _, target_oid = _resolve_branch_diff_range(ctx.workspace, branch, sdir, _base_ref(ctx))
    metrics = state_mod.read_metrics(ctx.main_project_root)
    if (isinstance(lc, dict) and lc.get("status") == "closed") or (target_oid != "UNBORN" and any(m.get("kind") == "lifecycle_closed" and m.get("branch") == branch and m.get("headOid") == target_oid for m in metrics)):
        return GateResult(ok=True, gate="evolve", summary=f"already-closed branch={branch}", data={"branch": branch, "alreadyClosed": True})

    last_close_idx = max((i for i, m in enumerate(metrics) if m.get("kind") == "lifecycle_closed"), default=-1)
    pr_metrics = metrics[last_close_idx + 1 :]
    esc_recs = [m for m in pr_metrics if m.get("kind") == "escapeCount" and m.get("branch") == branch] or [m for m in metrics if m.get("kind") == "escapeCount" and m.get("branch") == branch]
    crit = sum(int(m.get("postPrCritical", 0) or 0) for m in esc_recs)
    imp = sum(int(m.get("postPrImportant", 0) or 0) for m in esc_recs)
    fix_commits = max((int(m.get("postPrFixCommits", 0) or 0) for m in esc_recs), default=0)
    dims: list[str] = []
    for m in esc_recs:
        for d in (m.get("escapedDimensions") or []):
            if str(d) in PR_AUDIT_DIMENSIONS and str(d) not in dims:
                dims.append(str(d))
    escape_total = max(crit + imp, len(dims)) if (crit + imp or dims) else fix_commits
    ratcheted = _apply_dimension_ratchet(ctx, dims, branch)

    footprint = compute_code_footprint(ctx, branch)
    lat_vals = [float(m.get("durationMs", 0)) for m in pr_metrics if m.get("kind") == "hook_latency_ms"]
    pre_inv = [float(m.get("durationMs", 0)) for m in pr_metrics if m.get("kind") == "hook_latency_ms" and m.get("event") in JIT_LATENCY_EVENTS]
    hook_lat = {"count": len(lat_vals), "p50": _percentile(lat_vals, 50), "p95": _percentile(lat_vals, 95), "preToolUseP95": _percentile(pre_inv, 95)}
    ledger = _aggregate_per_pr_token_ledger(ctx, branch, footprint["netLocDelta"], pr_metrics, advance_cursor=True)
    rule_hits: dict[str, int] = {}
    for m in pr_metrics:
        if m.get("kind") == "rule_hit" and m.get("ruleId"):
            rid = str(m["ruleId"]).upper()
            rule_hits[rid] = rule_hits.get(rid, 0) + 1

    base_ref = _base_ref(ctx)
    is_merged = bool((base_ref and target_oid != "UNBORN" and state_mod.run_git(ctx.workspace, ["merge-base", "--is-ancestor", target_oid, base_ref]).returncode == 0) or mode == "remote" or (isinstance(lc, dict) and lc.get("merged") is True))
    if is_merged or direct_cli:
        state_mod.append_metric(ctx.main_project_root, "code_footprint", footprint)
        state_mod.append_metric(ctx.main_project_root, "token_ledger", ledger)

    scorecard = {
        "branch": branch, "mode": mode, "headOid": target_oid, "escapeCount": escape_total,
        "postPrCritical": crit, "postPrImportant": imp, "postPrFixCommits": fix_commits,
        "escapedDimensions": dims, "ratchetedDimensions": ratcheted, "ruleHits": rule_hits,
        "codeFootprint": footprint, **{k: footprint[k] for k in ("nanoFileCount", "createdFiles", "deletedFiles", "netLocDelta", "avgLinesPerNewFile", "budgetBreached")},
        "hookLatencyMs": hook_lat, "tokenLedger": ledger,
    }
    state_mod.append_metric(ctx.main_project_root, "lifecycle_closed", scorecard)
    if isinstance(lc, dict) and lc.get("status") != "closed":
        lc["status"], lc["closedAt"] = "closed", state_mod.utc_now_iso()
        with state_mod.locked_state_file(sdir, "pr-lifecycle"):
            state_mod.atomic_write_json(sdir, "pr-lifecycle.json", lc)
    return GateResult(ok=True, gate="evolve", summary=f"closed branch={branch} mode={mode} escapes={escape_total} nanoFiles={footprint['nanoFileCount']} ratcheted={ratcheted}", data=scorecard)
def _evaluate_triggers(ctx: HarnessContext) -> dict[str, Any]:
    evo_cfg = ctx.config.get("evolution", {})
    if evo_cfg.get("enabled") != "on":
        return {"triggered": False, "reasons": ["evolution-disabled"], "mergesSinceLast": 0, "recommendedRollbackId": None}
    metrics = state_mod.read_metrics(ctx.main_project_root)
    evo_log = _read_evolution_log(ctx.main_project_root)
    rolled_back = {str(r["targetEvolutionId"]) for r in evo_log if r.get("action") == "rollback" and r.get("targetEvolutionId")}
    active_applies = [r for r in evo_log if r.get("action") == "apply" and r.get("evolutionId") not in rolled_back]
    last_apply_merges = int(active_applies[-1]["closedMergesAtApply"]) if (active_applies and isinstance(active_applies[-1].get("closedMergesAtApply"), int)) else None
    last_ts = str(active_applies[-1].get("ts") or "") if active_applies else ""
    closed = [m for m in metrics if m.get("kind") == "lifecycle_closed"]
    recent_closed = closed[last_apply_merges:] if last_apply_merges is not None else ([m for m in closed if str(m.get("ts") or "") >= last_ts] if last_ts else closed)
    win_merges, warn_ms = int(evo_cfg.get("windowMerges", 3)), int(evo_cfg.get("hookLatencyWarnMs", 100))
    warn_tok = int(ctx.config.get("budgets", {}).get("fixedContextWarnTokens", 8000))

    reasons: list[str] = []
    rec_esc = sum(int(m.get("escapeCount", 0) or 0) for m in recent_closed)
    if rec_esc > 0:
        reasons.append(f"escapeCount={rec_esc}")
    if any(m.get("circuitBreakerTripped") is True for m in metrics):
        reasons.append("circuitBreakerTripped")
    if any(int(m.get("forceAskOverrides", 0) or 0) > 0 for m in metrics):
        reasons.append("forceAskOverrides")
    lat_p95 = _percentile([float(m.get("durationMs", 0)) for m in metrics if m.get("kind") == "hook_latency_ms"], 95)
    if lat_p95 > warn_ms:
        reasons.append(f"hookLatencyP95={lat_p95}ms>{warn_ms}ms")
    fixed_est = doctor_mod.compute_fixed_context_budget(ctx)["estimatedTokens"]
    if fixed_est > warn_tok:
        reasons.append(f"fixedContextTokens={fixed_est}>{warn_tok}")
    ledgers = [m.get("tokenLedger") for m in closed if isinstance(m.get("tokenLedger"), dict)]
    if ledgers:
        last_l = ledgers[-1]
        if int(last_l.get("toolCalls", 0)) > 0 and (int(last_l.get("denyRetryTurns", 0)) / int(last_l["toolCalls"])) > 0.20:
            reasons.append("denyRetryRate>0.20")
        if len(ledgers) >= 3:
            hist_p95 = _percentile([float(x.get("tokensPerNetLoc", 0)) for x in ledgers[:-1]], 95)
            if hist_p95 > 0 and float(last_l.get("tokensPerNetLoc", 0)) > 1.5 * hist_p95:
                reasons.append("tokensPerNetLoc>1.5x_p95")
    if len(recent_closed) >= win_merges:
        reasons.append(f"windowMerges={len(recent_closed)}>={win_merges}")
    recent_metrics = [m for m in metrics if str(m.get("ts") or "") >= last_ts] if last_ts else metrics
    leaks = [
        int(m.get("emittedBytes", 0) or 0)
        for m in recent_metrics
        if m.get("kind") == "context_shield"
        and (
            int(m.get("emittedBytes", 0) or 0) > 12_288
            or (int(m.get("rawBytes", 0) or 0) >= 4_096 and int(m.get("emittedBytes", 0) or 0) >= int(m.get("rawBytes", 0) or 0))
        )
    ]
    if leaks:
        reasons.append(f"contextShieldLeak={max(leaks)}B")
    bad_prov_count = sum(
        1 for m in recent_metrics
        if m.get("kind") == "provider_attempt" and m.get("status") in ("unavailable", "insufficient_evidence")
    )
    if bad_prov_count >= 2:
        reasons.append(f"providerDegraded={bad_prov_count}")
    big_branches = {str(m.get("branch") or "") for m in recent_closed if int(m.get("netLocDelta", 0) or 0) > 50 and m.get("branch")}
    needs_llm_cnt = 0
    skipped_big_cnt = 0
    for m in recent_metrics:
        if m.get("kind") == "mutation_efficiency":
            v = str(m.get("verdict") or "")
            if v == "needs_llm":
                needs_llm_cnt += 1
            elif v == "skipped" and str(m.get("branch") or "") in big_branches:
                skipped_big_cnt += 1
    if needs_llm_cnt >= 2 or skipped_big_cnt >= 1:
        reasons.append(f"mutationBlindSpot={needs_llm_cnt + skipped_big_cnt}")
    rec_rb = None
    for app in reversed(active_applies):
        if app.get("category") == "economy":
            m_at = int(app["closedMergesAtApply"]) if isinstance(app.get("closedMergesAtApply"), int) else 0
            post_merges = closed[m_at : m_at + win_merges]
            if any(int(m.get("escapeCount", 0) or 0) > 0 or int(m.get("postPrFixCommits", 0) or 0) > 0 for m in post_merges):
                rec_rb = str(app["evolutionId"])
                reasons.append(f"pairedQualityRegression:{rec_rb}")
                break
    return {"triggered": bool(reasons), "reasons": reasons, "mergesSinceLast": len(recent_closed), "recommendedRollbackId": rec_rb}
def _parse_evolved_rules(evolved_inner: str) -> list[dict[str, str]]:
    return [
        {"ruleId": next(g for g in m.groups()[:4] if g).upper(), "detector": (m.group(5) or m.group(6) or "review").lower(), "text": m.group(7).strip(), "raw": raw.strip()}
        for raw in evolved_inner.splitlines() for m in (AGR_LINE_RE.match(raw),) if m
    ]
def _next_agr_number(ctx: HarnessContext, current_rules: Sequence[dict[str, str]]) -> int:
    nums = [int(r["ruleId"].split("-")[1]) for r in current_rules if "-" in r["ruleId"] and r["ruleId"].split("-")[1].isdigit()]
    lessons = ctx.main_project_root / "docs" / "canon" / "lessons.md"
    if lessons.is_file():
        nums.extend(int(n) for n in re.findall(r"\bAGR-(\d{3,})\b", lessons.read_text(encoding="utf-8", errors="replace")))
    for rec in _read_evolution_log(ctx.main_project_root):
        nums.extend(int(n) for n in re.findall(r"\bAGR-(\d{3,})\b", json.dumps(rec)))
    return max(nums, default=0) + 1
def _rule_birth_merges_and_last_state(ctx: HarnessContext) -> tuple[dict[str, int], int, Optional[list[str]]]:
    evo_log = _read_evolution_log(ctx.main_project_root)
    rolled_back = {str(r["targetEvolutionId"]) for r in evo_log if r.get("action") == "rollback" and r.get("targetEvolutionId")}
    births: dict[str, int] = {}
    last_metric_idx = 0
    last_cmds: Optional[list[str]] = None
    for rec in evo_log:
        if rec.get("action") == "apply" and rec.get("evolutionId") not in rolled_back and rec.get("target") == "AGENTS.md":
            m_cnt = int(rec.get("closedMergesAtApply", 0) or 0)
            for rid in (rec.get("addedRuleIds") or []):
                births[str(rid).upper()] = m_cnt
            last_metric_idx = max(last_metric_idx, int(rec.get("metricsCountAtApply", 0) or 0))
            if isinstance(rec.get("detectedCommands"), list):
                last_cmds = [str(x) for x in rec["detectedCommands"]]
    return births, last_metric_idx, last_cmds
def _build_agents_md_proposal(ctx: HarnessContext, metrics: Sequence[dict[str, Any]]) -> dict[str, Any]:
    agents_path = ctx.main_project_root / "AGENTS.md"
    evo_max = int(ctx.config.get("budgets", {}).get("evolvedSectionMaxBytes", 3072))
    stale_win = int(ctx.config.get("evolution", {}).get("staleRuleWindowMerges", 6))
    existed = agents_path.is_file()
    base_txt = agents_path.read_text(encoding="utf-8", errors="replace") if existed else doctor_mod.build_initial_agents_md(ctx)
    sp = state_mod.split_agents_md(base_txt)
    user_sec = sp.user_section if sp.marker_valid else base_txt
    existing = _parse_evolved_rules(sp.evolved_inner if sp.marker_valid else "")
    births, last_agents_metric_idx, last_cmds = _rule_birth_merges_and_last_state(ctx)

    closed_idxs = [i for i, m in enumerate(metrics) if m.get("kind") == "lifecycle_closed"]
    win_start = (closed_idxs[len(closed_idxs) - stale_win - 1] + 1) if len(closed_idxs) > stale_win else 0
    win_hits: dict[str, set[str]] = {}
    friction_rules: set[str] = set()
    for m in metrics[win_start:]:
        if m.get("kind") == "rule_hit" and m.get("ruleId"):
            win_hits.setdefault(str(m["ruleId"]).upper(), set()).add(str(m.get("source") or "review").lower())
        if m.get("forceAskRuleId"):
            friction_rules.add(str(m["forceAskRuleId"]).upper())

    def _missing_backtick_paths(text: str) -> list[str]:
        miss: list[str] = []
        for p in BACKTICK_PATH_RE.findall(text):
            if "*" in p or "<" in p or p.startswith(("http", "git ", "python")):
                continue
            resolved = _is_safe_in_project_rel(ctx.main_project_root, p)
            if resolved is not None and not resolved.exists():
                miss.append(p)
        return miss

    kept: list[dict[str, str]] = []
    removed: list[dict[str, Any]] = []
    for item in existing:
        rid, sources = item["ruleId"], win_hits.get(item["ruleId"], set())
        missing_refs = _missing_backtick_paths(item["text"])
        rule_age_merges = len(closed_idxs) - births.get(rid, 0)
        if missing_refs:
            removed.append({**item, "reason": f"deleted_path_reference:{','.join(missing_refs)}", "archive": False})
        elif item["detector"] == "review" and bool(sources & {"hook", "fitness_test"}) and "review" not in sources:
            removed.append({**item, "reason": f"redundant_deterministic:{','.join(sorted(sources))}", "archive": True})
        elif rid in friction_rules:
            removed.append({**item, "reason": "friction_override", "archive": True})
        elif rule_age_merges >= stale_win and not sources:
            removed.append({**item, "reason": f"stale_zero_rule_hits:{stale_win}_merges", "archive": True})
        else:
            kept.append(item)

    recent_metrics = metrics[last_agents_metric_idx:]
    seen_low = {r["text"].lower() for r in kept} | {r["text"].lower() for r in removed}
    lessons_file = ctx.main_project_root / "docs" / "canon" / "lessons.md"
    lessons_low = lessons_file.read_text(encoding="utf-8", errors="replace").lower() if lessons_file.is_file() else ""
    escaped_dims: list[str] = []
    for m in recent_metrics:
        if m.get("kind") in ("escapeCount", "lifecycle_closed"):
            escaped_dims.extend(str(d) for d in (m.get("escapedDimensions") or []) if str(d) in DIMENSION_RULE_TEMPLATES and str(d) not in escaped_dims)
    candidates = [("review", DIMENSION_RULE_TEMPLATES[d]) for d in escaped_dims]
    if any(int(m.get("nanoFileCount", 0) or 0) > 0 for m in recent_metrics if m.get("kind") in ("code_footprint", "lifecycle_closed")):
        candidates.append(("review", "Co-locate vertical slice handlers and value objects; avoid <35-line production nano-files."))
    if sum(1 for m in recent_metrics if m.get("kind") == "pre_pr_catch" and (int(m.get("criticalCount", 0)) + int(m.get("importantCount", 0))) > 0) >= 2:
        candidates.append(("review", "Run pre-commit self-audit against recurring Pre-PR round-1 boundary findings before review."))
    _, _, det_cmds = doctor_mod.detect_project_profile(ctx.main_project_root, ctx.cli_path)
    if existed and last_cmds is not None and det_cmds != last_cmds:
        for dc in [c for c in det_cmds if c not in set(last_cmds)]:
            tail_cmd = dc.split(" -- ", 1)[-1].strip()
            cand_txt = f"Run verified suite `{tail_cmd}` via harness quiet before stamping Pre-PR."
            if "<" not in tail_cmd and tail_cmd not in user_sec and cand_txt.lower() not in lessons_low:
                candidates.append(("review", cand_txt))

    next_num = _next_agr_number(ctx, existing)
    added: list[dict[str, str]] = []
    for det, txt in candidates:
        if txt.lower() not in seen_low:
            entry = {"ruleId": f"AGR-{next_num:03d}", "detector": det, "text": txt}
            next_num += 1
            added.append(entry)
            kept.append(entry)
            seen_low.add(txt.lower())

    while kept:
        inner_cand = "\n".join(f"- [{r['ruleId']}] [{r['detector']}] {r['text']}" for r in kept)
        try:
            rendered = state_mod.render_agents_md(user_sec, inner_cand, max_evolved_bytes=evo_max)
            evolved_inner = inner_cand
            break
        except ValueError:
            evicted = kept.pop(0)
            added = [a for a in added if a["ruleId"] != evicted["ruleId"]]
            if any(x["ruleId"] == evicted["ruleId"] for x in existing):
                removed.append({**evicted, "reason": "evolved_section_byte_cap", "archive": True})
    else:
        evolved_inner = ""
        rendered = state_mod.render_agents_md(user_sec, "", max_evolved_bytes=evo_max)

    user_stale_refs = _missing_backtick_paths(user_sec) if existed else []
    changed = bool(added or removed or not existed or not sp.has_markers)
    return {
        "proposalId": f"prop-agents-{hashlib.sha256(rendered.encode('utf-8')).hexdigest()[:8]}", "target": "AGENTS.md",
        "kind": "agents_md", "category": "quality", "agentsMdStatus": "needs_update" if changed else "up_to_date",
        "addedRules": added, "removedRules": removed, "evolvedInner": evolved_inner, "renderedContent": rendered,
        "baseExisted": existed, "baseEvolvedSha256": sp.evolved_sha256 if (existed and sp.has_markers and sp.marker_valid) else "",
        "baseUserSectionSha256": state_mod.sha256_text(user_sec), "userSectionStaleRefs": user_stale_refs,
        "evolvedBytes": state_mod.split_agents_md(rendered).evolved_bytes,
    }
def validate_proposal_security_floor(proposal: Mapping[str, Any], current_config: Mapping[str, Any]) -> tuple[bool, str]:
    """Reject any proposal touching untouchable security guards or weakening threshold/round/ratchet floors."""
    target = normalize_rel_path(str(proposal.get("target") or ""))
    if target in UNTOUCHABLE_FLOOR_TARGETS or os.path.basename(target) in UNTOUCHABLE_FLOOR_TARGETS or target.startswith(".git/"):
        return False, f"untouchable-security-floor-target:{target}"
    if proposal.get("kind") == "config" or target == ".harness/config.json":
        patch = proposal.get("patch")
        if not isinstance(patch, dict):
            return False, "untouchable-security-floor-malformed-config-patch"
        if "mutationThreshold" in patch:
            thr = patch["mutationThreshold"]
            if isinstance(thr, bool) or not isinstance(thr, int) or thr < 70:
                return False, f"untouchable-security-floor-mutationThreshold:{thr}<70"
        rev_patch = patch.get("review")
        if isinstance(rev_patch, dict):
            if "maxReviewRounds" in rev_patch:
                mr = rev_patch["maxReviewRounds"]
                if isinstance(mr, bool) or not isinstance(mr, int) or mr < 1 or mr > 5:
                    return False, f"untouchable-security-floor-maxReviewRounds:{mr}"
            if "providers" in rev_patch and (not isinstance(rev_patch["providers"], list) or not rev_patch["providers"]):
                return False, "untouchable-security-floor-empty-providers"
            if "prAuditorFullDimensions" in rev_patch:
                if not set(current_config.get("review", {}).get("prAuditorFullDimensions") or [1, 3, 4]).issubset(set(rev_patch.get("prAuditorFullDimensions") or [])):
                    return False, "untouchable-security-floor-dimension-ratchet-relaxation"
            if current_config.get("review", {}).get("prAuditorMode") == "full" and rev_patch.get("prAuditorMode") == "hybrid":
                return False, "untouchable-security-floor-prAuditorMode-relaxation"
    return True, ""
def _write_agents_md_clean(ctx: HarnessContext, content: str, op_id: str, commit_msg: str) -> tuple[bool, str]:
    agents_path = ctx.main_project_root / "AGENTS.md"
    is_tracked = ctx.git_common_dir is not None and state_mod.run_git(ctx.main_project_root, ["ls-files", "--error-unmatch", "AGENTS.md"]).returncode == 0
    cur_branch = state_mod.get_branch_name(ctx.main_project_root) if ctx.git_common_dir is not None else "HEAD"
    if not (is_tracked and cur_branch in PROTECTED_BRANCHES):
        state_mod.atomic_write_text(agents_path, content)
        return True, "direct_atomic"
    st_res = state_mod.run_git(ctx.main_project_root, ["status", "--porcelain", "--", "AGENTS.md"])
    if st_res.returncode != 0 or st_res.stdout.strip():
        return False, "dirty-tracked-agents-md-on-protected-branch"
    evo_branch, wt_dir = f"harness/evolve-{op_id}", ctx.harness_dir / "cache" / f"evolve-wt-{op_id}"
    shutil.rmtree(wt_dir, ignore_errors=True)
    state_mod.run_git(ctx.main_project_root, ["branch", "-D", evo_branch])
    add_wt = state_mod.run_git(ctx.main_project_root, ["worktree", "add", "-b", evo_branch, str(wt_dir), cur_branch], timeout_sec=30)
    if add_wt.returncode != 0:
        return False, f"evolve-worktree-add-failed:{(add_wt.stderr or add_wt.stdout).strip()}"
    try:
        state_mod.atomic_write_text(wt_dir / "AGENTS.md", content)
        if state_mod.run_git(wt_dir, ["status", "--porcelain", "--", "AGENTS.md"]).stdout.strip():
            state_mod.run_git(wt_dir, ["add", "AGENTS.md"])
            c_res = state_mod.run_git(wt_dir, ["-c", "user.name=alps-cc-harness", "-c", "user.email=harness@local", "commit", "-m", commit_msg])
            if c_res.returncode != 0:
                return False, f"evolve-branch-commit-failed:{(c_res.stderr or c_res.stdout).strip()}"
            m_res = state_mod.run_git(ctx.main_project_root, ["merge", "--ff-only", evo_branch])
            if m_res.returncode != 0:
                return False, f"evolve-ff-merge-failed:{(m_res.stderr or m_res.stdout).strip()}"
        return True, f"ff_merged:{evo_branch}"
    finally:
        state_mod.run_git(ctx.main_project_root, ["worktree", "remove", "--force", str(wt_dir)])
        shutil.rmtree(wt_dir, ignore_errors=True)
        state_mod.run_git(ctx.main_project_root, ["branch", "-D", evo_branch])
def _archive_pruned_rules_to_lessons(ctx: HarnessContext, evo_id: str, removed_rules: Sequence[dict[str, Any]]) -> None:
    archivable = [r for r in removed_rules if r.get("archive")]
    if not archivable:
        return
    root = ctx.main_project_root
    if ctx.git_common_dir is not None:
        ig = state_mod.run_git(root, ["check-ignore", "-q", "--no-index", "docs/canon/lessons.md"]).returncode == 0
        tr = state_mod.run_git(root, ["ls-files", "--error-unmatch", "docs/canon/lessons.md"]).returncode == 0
        if not ig and not tr:
            excl = ctx.git_common_dir / "info" / "exclude"
            cur_ex = excl.read_text(encoding="utf-8", errors="replace") if excl.is_file() else ""
            if "docs/canon/" not in {ln.strip() for ln in cur_ex.splitlines()}:
                state_mod.atomic_write_text(excl, f"{cur_ex}{'' if (not cur_ex or cur_ex.endswith(chr(10))) else chr(10)}docs/canon/\n")
    lpath = root / "docs" / "canon" / "lessons.md"
    prev = lpath.read_text(encoding="utf-8", errors="replace") if lpath.is_file() else "# Lessons Learned (Archived Evolved Rules)\n\n"
    lines = [f"- [LSN-{evo_id}-{r['ruleId']}] ({r['reason']}) {r['text']}" for r in archivable if r["ruleId"] not in prev]
    if lines:
        state_mod.atomic_write_text(lpath, prev + ("" if prev.endswith("\n") else "\n") + "\n".join(lines) + "\n")
def cmd_evolve(args: Any, ctx: HarnessContext) -> GateResult:
    """CLI handler for post-merge lifecycle close, trigger check, AGENTS.md proposal, clean apply, and rollback."""
    if getattr(args, "close_branch", None):
        is_internal = hasattr(args, "lifecycle_mode")
        return _close_branch_lifecycle(ctx, str(args.close_branch).strip(), str(getattr(args, "lifecycle_mode", "local") or "local"), direct_cli=not is_internal)
    if getattr(args, "propose", False):
        if ctx.config.get("evolution", {}).get("enabled") != "on":
            return GateResult(ok=True, gate="evolve", summary="evolution-disabled", data={"triggered": False, "agentsMdStatus": "disabled", "proposals": []})
        trig = _evaluate_triggers(ctx)
        agents_prop = _build_agents_md_proposal(ctx, state_mod.read_metrics(ctx.main_project_root))
        proposals = [agents_prop]
        if trig["recommendedRollbackId"]:
            proposals.insert(0, {"proposalId": f"prop-rb-{trig['recommendedRollbackId']}", "target": ".harness/evolution.jsonl", "kind": "rollback_hint", "category": "quality", "rollbackId": trig["recommendedRollbackId"]})
        elif not any("escapeCount" in r for r in trig["reasons"]) and ctx.config.get("routingProfile") == "quality" and trig["mergesSinceLast"] >= int(ctx.config.get("evolution", {}).get("windowMerges", 3)):
            proposals.append({"proposalId": "prop-cfg-economy", "target": ".harness/config.json", "kind": "config", "category": "economy", "patch": {"routingProfile": "economy"}})
        state_mod.atomic_write_json(ctx.state_root, PROPOSALS_FILE, {"generatedAt": state_mod.utc_now_iso(), "trigger": trig, "proposals": proposals})
        return GateResult(ok=True, gate="evolve", summary=f"proposals={len(proposals)} agentsMd={agents_prop['agentsMdStatus']} added={len(agents_prop['addedRules'])} pruned={len(agents_prop['removedRules'])}", data={"trigger": trig, "agentsMdStatus": agents_prop["agentsMdStatus"], "proposals": proposals})

    apply_id = getattr(args, "apply", None)
    if apply_id:
        store = state_mod.read_json_file(ctx.state_root / PROPOSALS_FILE) or {}
        prop = next((p for p in (store.get("proposals") or []) if isinstance(p, dict) and p.get("proposalId") == apply_id), None)
        if prop is None:
            return GateResult(ok=False, gate="evolve", summary=f"proposal-not-found:{apply_id}")
        f_ok, f_err = validate_proposal_security_floor(prop, ctx.config)
        if not f_ok:
            return GateResult(ok=False, gate="evolve", summary=f_err)
        metrics_now = state_mod.read_metrics(ctx.main_project_root)
        closed_cnt = sum(1 for m in metrics_now if m.get("kind") == "lifecycle_closed")
        evo_id = hashlib.sha256(f"{apply_id}:{state_mod.utc_now_iso()}:{os.getpid()}".encode("utf-8")).hexdigest()[:10]
        rec_meta: dict[str, Any] = {"closedMergesAtApply": closed_cnt, "metricsCountAtApply": len(metrics_now)}
        evolved_sha, cfg_sha, apply_mode = "", "", "direct"

        if prop.get("kind") == "agents_md" or prop.get("target") == "AGENTS.md":
            ap = ctx.main_project_root / "AGENTS.md"
            evo_max = int(ctx.config.get("budgets", {}).get("evolvedSectionMaxBytes", 3072))
            cur_existed = ap.is_file()
            if "baseExisted" in prop and bool(prop["baseExisted"]) != cur_existed:
                return GateResult(ok=False, gate="evolve", summary="stale-agents-md-proposal:existence-changed")
            cur_txt = ap.read_text(encoding="utf-8", errors="replace") if cur_existed else doctor_mod.build_initial_agents_md(ctx)
            sp_cur = state_mod.split_agents_md(cur_txt)
            if not sp_cur.marker_valid:
                return GateResult(ok=False, gate="evolve", summary=f"corrupted-agents-md-markers:{sp_cur.error}")
            cur_evo_sha = sp_cur.evolved_sha256 if (cur_existed and sp_cur.has_markers) else ""
            if "baseEvolvedSha256" in prop and str(prop.get("baseEvolvedSha256") or "") != cur_evo_sha:
                return GateResult(ok=False, gate="evolve", summary="stale-agents-md-proposal:evolved-block-changed")
            if "evolvedInner" in prop:
                new_inner = str(prop["evolvedInner"])
            else:
                sp_prop = state_mod.split_agents_md(str(prop.get("renderedContent") or ""))
                if not sp_prop.has_markers or not sp_prop.marker_valid:
                    return GateResult(ok=False, gate="evolve", summary="invalid-or-oversized-evolved-block")
                if cur_existed and sp_prop.user_section.strip() != sp_cur.user_section.strip():
                    return GateResult(ok=False, gate="evolve", summary="forged-agents-md-user-section-overwrite-refused")
                new_inner = sp_prop.evolved_inner
            try:
                rendered = state_mod.render_agents_md(sp_cur.user_section, new_inner, max_evolved_bytes=evo_max)
            except ValueError:
                return GateResult(ok=False, gate="evolve", summary="invalid-or-oversized-evolved-block")
            sp_new = state_mod.split_agents_md(rendered)
            w_ok, apply_mode = _write_agents_md_clean(ctx, rendered, evo_id, f"chore(harness): evolve AGENTS.md ({evo_id})")
            if not w_ok:
                return GateResult(ok=False, gate="evolve", summary=apply_mode)
            _archive_pruned_rules_to_lessons(ctx, evo_id, prop.get("removedRules") or [])
            evolved_sha = sp_new.evolved_sha256
            doctor_mod.record_integrity(ctx.main_project_root, evolved_sha256=evolved_sha)
            rec_meta.update(
                prevExisted=cur_existed, prevHadMarkers=bool(cur_existed and sp_cur.has_markers),
                prevEvolvedInner=sp_cur.evolved_inner if (cur_existed and sp_cur.has_markers) else "",
                prevUserSha256=state_mod.sha256_text(sp_cur.user_section),
                addedRuleIds=[str(r["ruleId"]).upper() for r in (prop.get("addedRules") or []) if isinstance(r, dict) and r.get("ruleId")],
                detectedCommands=doctor_mod.detect_project_profile(ctx.main_project_root, ctx.cli_path)[2],
            )
        elif prop.get("kind") == "config" or prop.get("target") == ".harness/config.json":
            cp = ctx.harness_dir / "config.json"
            cur_raw = state_mod.read_json_file(cp) if cp.is_file() else {}
            cur_dict = cur_raw if isinstance(cur_raw, dict) else {}
            base_merged = config_mod._deep_merge(config_mod.DEFAULT_CONFIG, cur_dict)
            merged_cfg = config_mod._deep_merge(base_merged, prop["patch"])
            try:
                config_mod.validate_config_dict(merged_cfg)
            except config_mod.ConfigValidationError as exc:
                return GateResult(ok=False, gate="evolve", summary=f"invalid-config-patch:{exc}")
            rec_meta["inversePatch"] = _compute_inverse_patch(base_merged, prop["patch"])
            rec_meta["prevConfigExisted"] = cp.is_file()
            state_mod.atomic_write_json(ctx.harness_dir, "config.json", merged_cfg)
            cfg_sha = config_mod.compute_config_sha256(cp.read_bytes())
            doctor_mod.record_integrity(ctx.main_project_root, config_sha256=cfg_sha)
        else:
            return GateResult(ok=False, gate="evolve", summary=f"unsupported-proposal-kind:{prop.get('kind')}")
        rec = _append_evolution_record(ctx.main_project_root, {"evolutionId": evo_id, "action": "apply", "proposalId": apply_id, "target": prop.get("target"), "category": prop.get("category", "quality"), "applyMode": apply_mode, "evolvedBlockSha256": evolved_sha, "configSha256": cfg_sha, **rec_meta})
        return GateResult(ok=True, gate="evolve", summary=f"applied evolutionId={evo_id} target={prop.get('target')} mode={apply_mode}", data=rec)

    rb_id = getattr(args, "rollback", None)
    if rb_id:
        evo_log = _read_evolution_log(ctx.main_project_root)
        if rb_id in {str(r["targetEvolutionId"]) for r in evo_log if r.get("action") == "rollback" and r.get("targetEvolutionId")}:
            return GateResult(ok=False, gate="evolve", summary=f"already-rolled-back:{rb_id}")
        target_rec = next((r for r in reversed(evo_log) if r.get("action") == "apply" and r.get("evolutionId") == rb_id), None)
        if target_rec is None:
            return GateResult(ok=False, gate="evolve", summary=f"evolution-not-found:{rb_id}")
        evolved_sha, cfg_sha = "", ""
        if target_rec.get("target") == "AGENTS.md":
            ap = ctx.main_project_root / "AGENTS.md"
            if not ap.is_file():
                return GateResult(ok=False, gate="evolve", summary="agents-md-missing-for-rollback")
            sp_live = state_mod.split_agents_md(ap.read_text(encoding="utf-8", errors="replace"))
            if not sp_live.has_markers or not sp_live.marker_valid:
                return GateResult(ok=False, gate="evolve", summary="agents-md-markers-invalid-for-rollback")
            if target_rec.get("evolvedBlockSha256") and sp_live.evolved_sha256 != target_rec["evolvedBlockSha256"]:
                return GateResult(ok=False, gate="evolve", summary="cannot-rollback-superseded-agents-md-evolved-block")
            if not target_rec.get("prevExisted", True) and state_mod.sha256_text(sp_live.user_section) == target_rec.get("prevUserSha256"):
                ap.unlink()
                doctor_mod.record_integrity(ctx.main_project_root, evolved_sha256="")
            else:
                evo_max = int(ctx.config.get("budgets", {}).get("evolvedSectionMaxBytes", 3072))
                restored = (sp_live.user_section.rstrip() + "\n") if not target_rec.get("prevHadMarkers", True) else state_mod.render_agents_md(sp_live.user_section, str(target_rec.get("prevEvolvedInner") or ""), max_evolved_bytes=evo_max)
                w_ok, w_why = _write_agents_md_clean(ctx, restored, f"rb-{rb_id[:8]}", f"chore(harness): rollback AGENTS.md ({rb_id})")
                if not w_ok:
                    return GateResult(ok=False, gate="evolve", summary=w_why)
                sp_rb = state_mod.split_agents_md(restored)
                evolved_sha = sp_rb.evolved_sha256 if (sp_rb.has_markers and sp_rb.marker_valid) else ""
                doctor_mod.record_integrity(ctx.main_project_root, evolved_sha256=evolved_sha)
        elif target_rec.get("target") == ".harness/config.json":
            inv = target_rec.get("inversePatch")
            if not isinstance(inv, dict):
                return GateResult(ok=False, gate="evolve", summary="missing-config-inverse-patch")
            cp = ctx.harness_dir / "config.json"
            live_raw = state_mod.read_json_file(cp) if cp.is_file() else copy.deepcopy(config_mod.DEFAULT_CONFIG)
            live_cfg = config_mod._deep_merge(config_mod.DEFAULT_CONFIG, live_raw if isinstance(live_raw, dict) else {})
            live_dims = set(live_cfg.get("review", {}).get("prAuditorFullDimensions") or [1, 3, 4])
            restored_cfg = _apply_inverse_patch(live_cfg, inv)
            restored_dims = set(restored_cfg.get("review", {}).get("prAuditorFullDimensions") or [])
            restored_cfg.setdefault("review", {})["prAuditorFullDimensions"] = sorted(live_dims | restored_dims)
            if live_cfg.get("review", {}).get("prAuditorMode") == "full":
                restored_cfg["review"]["prAuditorMode"] = "full"
            f_ok, f_err = validate_proposal_security_floor({"target": ".harness/config.json", "kind": "config", "patch": restored_cfg}, live_cfg)
            if not f_ok:
                return GateResult(ok=False, gate="evolve", summary=f_err)
            try:
                config_mod.validate_config_dict(restored_cfg)
            except config_mod.ConfigValidationError as exc:
                return GateResult(ok=False, gate="evolve", summary=f"invalid-rollback-config:{exc}")
            state_mod.atomic_write_json(ctx.harness_dir, "config.json", restored_cfg)
            cfg_sha = config_mod.compute_config_sha256(cp.read_bytes())
            doctor_mod.record_integrity(ctx.main_project_root, config_sha256=cfg_sha)
        else:
            return GateResult(ok=False, gate="evolve", summary=f"unsupported-rollback-target:{target_rec.get('target')}")
        rb_rec = _append_evolution_record(ctx.main_project_root, {"evolutionId": f"rb-{rb_id[:8]}", "action": "rollback", "targetEvolutionId": rb_id, "evolvedBlockSha256": evolved_sha, "configSha256": cfg_sha})
        return GateResult(ok=True, gate="evolve", summary=f"rolled-back evolutionId={rb_id}", data=rb_rec)

    trig = _evaluate_triggers(ctx)
    if trig["triggered"]:
        preview = _build_agents_md_proposal(ctx, state_mod.read_metrics(ctx.main_project_root))
        trig["proposalPreview"] = {"agentsMdStatus": preview["agentsMdStatus"], "addedCount": len(preview["addedRules"]), "prunedCount": len(preview["removedRules"])}
    return GateResult(ok=True, gate="evolve", summary=f"triggered={trig['triggered']} merges={trig['mergesSinceLast']} reasons={','.join(trig['reasons']) or 'none'}", data=trig)
