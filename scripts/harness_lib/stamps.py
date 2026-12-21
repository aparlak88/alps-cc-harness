"""Vertical slice for track, quick-fix, context7, ui, security(-scope), verify-pr-stamps, and clear-pr-audit."""
from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any, Optional

from harness_lib import (
    GateResult, HarnessContext, PR_AUDIT_DIMENSIONS, TRACK_CLASSES,
    VERIFY_STATUS_BUDGET_EXCEEDED, VERIFY_STATUS_OK, VERIFY_STATUS_STAMP_MISSING,
    close_lifecycle, config as config_mod, normalize_rel_path, state as state_mod, validate_stamp_payload,
)

GLOSSARY_H2_RE = re.compile(r"^##\s+(?:\d+\.\s+)?(?:Teknik Terimler Sözlüğü|Technical Glossary)\s*$", re.IGNORECASE)
WALKTHROUGH_H2_FILE_RE = re.compile(r"^##\s+(?:\d+\.\s+)?(?:Dosya Bazlı(?: Tam)? Değişiklik Analizi|File-by-File Change Analysis)\s*$", re.IGNORECASE)
UI_TEST_FILE_RE = re.compile(r"(?:^tests?/|/tests?/|\.(?:spec|test)\.[A-Za-z0-9]+$|(?:^|/)test_[^/]+\.py$|_test\.(?:py|go)$|(?:Tests?|Specs?)\.(?:cs|kt|swift)$)", re.IGNORECASE)
WEB_UI_SUFFIXES: tuple[str, ...] = (".html", ".htm", ".tsx", ".jsx", ".vue", ".svelte", ".astro", ".css", ".scss", ".sass", ".less", ".component.ts")
ANDROID_LAYOUT_RE = re.compile(r"(?:^|/)res/layout/[^/]+\.xml$", re.IGNORECASE)
def is_test_file(rel_path: str) -> bool: return bool(UI_TEST_FILE_RE.search(normalize_rel_path(rel_path)))
def is_ui_file(rel_path: str) -> bool:
    norm = normalize_rel_path(rel_path)
    if not norm or is_test_file(norm) or norm.startswith(("docs/", ".harness/", ".claude/")):
        return False
    lower = norm.lower()
    return bool(ANDROID_LAYOUT_RE.search(lower) or any(lower.endswith(sfx) for sfx in WEB_UI_SUFFIXES))
def is_glossary_exempt_doc(rel_path: str) -> bool:
    return normalize_rel_path(rel_path) in ("AGENTS.md", "CLAUDE.md", "rules/AGENTS.md", "docs/canon/glossary.md", "docs/parking-lot.md")
def is_glossary_scoped_doc(rel_path: str) -> bool:
    norm = normalize_rel_path(rel_path)
    return (not is_glossary_exempt_doc(norm)) and (norm == "README.md" or (norm.startswith("docs/") and norm.endswith(".md")))
def has_glossary_section(markdown_text: str) -> bool:
    """Verify trailing non-empty '## Teknik Terimler Sözlüğü' or '## Technical Glossary' section."""
    lines = [ln.rstrip("\r") for ln in (markdown_text or "").split("\n")]
    in_fence, last_idx, last_ok = False, -1, False
    for idx, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and line.startswith("## "):
            last_idx, last_ok = idx, bool(GLOSSARY_H2_RE.match(line.strip()))
    if last_idx < 0 or not last_ok:
        return False
    tail = [ln.strip() for ln in lines[last_idx + 1 :] if ln.strip() and not ln.strip().startswith("<!--")]
    table_rows = [ln for ln in tail if "|" in ln and not re.fullmatch(r"[\s|:-]+", ln)]
    return len(table_rows) >= 2 or any(ln.startswith(("-", "*", "1.")) and len(ln) >= 10 for ln in tail)
def validate_walkthrough(wt_text: str, diff_files: list[str]) -> tuple[bool, str]:
    """Validate >=2 Mermaid diagrams and 100% per-file Ne/Neden coverage in walkthrough markdown."""
    if not wt_text or not wt_text.strip():
        return False, "walkthrough markdown is empty"
    lines = [ln.rstrip("\r") for ln in wt_text.split("\n")]
    in_fence, ticks, mermaids, has_h2, in_h2 = False, 0, 0, False, False
    file_sec: list[tuple[bool, str]] = []
    for line in lines:
        stripped = line.lstrip(" \t")
        if in_fence:
            m_close = re.match(r"^(`{3,})[ \t]*$", stripped)
            if m_close and len(m_close.group(1)) >= ticks:
                in_fence, ticks = False, 0
            if in_h2:
                file_sec.append((True, line))
            continue
        m_open = re.match(r"^(`{3,})(.*)$", stripped)
        if m_open:
            in_fence, ticks = True, len(m_open.group(1))
            lang = m_open.group(2).strip().lower()
            if lang == "mermaid" or lang.startswith("mermaid "):
                mermaids += 1
            if in_h2:
                file_sec.append((True, line))
            continue
        if line.startswith("## "):
            if WALKTHROUGH_H2_FILE_RE.match(line.strip()):
                has_h2 = in_h2 = True
                continue
            in_h2 = False
        if in_h2:
            file_sec.append((False, line))

    if mermaids < 2:
        return False, f"walkthrough requires >= 2 Mermaid diagrams (found {mermaids})"
    if not has_h2:
        return False, "walkthrough missing '## Dosya Bazlı Değişiklik Analizi' / '## File-by-File Change Analysis'"

    required: list[str] = []
    for raw in diff_files:
        norm = normalize_rel_path(raw)
        if norm and not norm.startswith("docs/walkthroughs/") and norm != "docs/parking-lot.md" and norm not in required:
            required.append(norm)
    if not required:
        return True, ""

    h3_blocks: list[tuple[str, list[str]]] = []
    cur_hdr: Optional[str] = None
    cur_body: list[str] = []
    for is_f, ln in file_sec:
        if not is_f and re.match(r"^###[ \t]+", ln):
            if cur_hdr is not None:
                h3_blocks.append((cur_hdr, cur_body))
            cur_hdr, cur_body = ln, []
        elif cur_hdr is not None and not is_f:
            cur_body.append(ln)
    if cur_hdr is not None:
        h3_blocks.append((cur_hdr, cur_body))

    what_re = re.compile(r"(?:Ne\s+(?:Değişti|Üretildi|Silindi|Eklendi)|What\s+(?:Changed|Was\s+(?:Added|Created|Updated|Removed|Deleted)))", re.IGNORECASE)
    why_re = re.compile(r"(?:Neden(?:\s+(?:Değişti|Üretildi|Silindi|Eklendi))?|Why(?:\s+(?:It\s+)?(?:Changed|Added|Created|Removed|Deleted))?)", re.IGNORECASE)
    missing, shallow = [], []
    for req in required:
        pat = re.compile(r"(?<![A-Za-z0-9_./-])" + re.escape(req) + r"(?![A-Za-z0-9_./-])")
        matched = [body for hdr, body in h3_blocks if pat.search(hdr)]
        if not matched:
            missing.append(req)
        else:
            btxt = "\n".join(matched[0])
            if not what_re.search(btxt) or not why_re.search(btxt) or len(btxt.strip()) < 50:
                shallow.append(req)
    if missing:
        return False, f"walkthrough missing H3 per-file section for: {', '.join(missing)}"
    if shallow:
        return False, f"walkthrough has shallow Ne/Neden explanation for: {', '.join(shallow)}"
    return True, ""
def _write_stamp(state_dir: Path, stamp_name: str, payload: dict[str, Any]) -> None:
    ok, err = validate_stamp_payload(stamp_name, payload)
    if not ok:
        raise ValueError(err)
    with state_mod.locked_state_file(state_dir, stamp_name):
        state_mod.atomic_write_json(state_dir, f"{stamp_name}.json", payload)
def _track_budget_defaults(track_class: str, config: dict[str, Any]) -> tuple[int, int, Optional[int]]:
    if track_class == "full_project":
        return 20, 3500, None
    spec = (config.get("budgets", {}) or {}).get(track_class, {})
    mt = spec.get("maxTouchedFiles")
    return int(spec.get("maxNewProdFiles", 2)), int(spec.get("maxNetProdLoc", 250)), (int(mt) if mt is not None else None)
def cmd_track(args: Any, ctx: HarnessContext) -> GateResult:
    track_class = str(getattr(args, "track_class", "") or "").strip()
    if track_class not in TRACK_CLASSES:
        return GateResult(ok=False, gate="track", summary=f"invalid-class:{track_class}")
    conf = 1.0 if getattr(args, "confidence", None) is None else float(args.confidence)
    if not math.isfinite(conf) or conf < 0.0 or conf > 1.0:
        return GateResult(ok=False, gate="track", summary="confidence-out-of-range:0..1")
    max_new, max_loc, max_touched = _track_budget_defaults(track_class, ctx.config)
    payload: dict[str, Any] = {"class": track_class, "confidence": round(conf, 4), "maxNewFiles": max_new, "maxNetLoc": max_loc, "timestamp": state_mod.utc_now_iso()}
    if max_touched is not None:
        payload["maxTouchedFiles"] = max_touched
    _write_stamp(ctx.branch_state_dir, "track", payload)
    return GateResult(ok=True, gate="track", summary=f"class={track_class} maxNewFiles={max_new} maxNetLoc={max_loc}", data=payload)
def cmd_quick_fix(args: Any, ctx: HarnessContext) -> GateResult:
    res = cmd_track(type("_QF", (), {"track_class": "quick_fix", "confidence": getattr(args, "confidence", 1.0)})(), ctx)
    res.gate = "quick-fix"
    return res
def cmd_context7(args: Any, ctx: HarnessContext) -> GateResult:
    pkg = str(getattr(args, "package", "") or "").strip()
    ver = str(getattr(args, "version", "") or "").strip()
    src = str(getattr(args, "source", "") or "").strip()
    if not pkg or pkg.startswith("-") or not ver or ver.startswith("-"):
        return GateResult(ok=False, gate="context7", summary="invalid-package-or-version")
    if src not in ("locked", "greenfield-latest"):
        return GateResult(ok=False, gate="context7", summary=f"invalid-source:{src}")
    existing = state_mod.read_json_file(ctx.branch_state_dir / "context7-verified.json") or {}
    pkgs = dict(existing.get("packages")) if isinstance(existing.get("packages"), dict) else {}
    now = state_mod.utc_now_iso()
    pkgs[pkg] = {"version": ver, "source": src, "verifiedAt": now}
    payload = {"packages": pkgs, "updatedAt": now}
    _write_stamp(ctx.branch_state_dir, "context7-verified", payload)
    return GateResult(ok=True, gate="context7", summary=f"verified={pkg}@{ver} source={src}", data=payload)
def cmd_ui(args: Any, ctx: HarnessContext) -> GateResult:
    verdict = str(getattr(args, "verdict", "") or "").strip()
    p0, p1 = getattr(args, "p0", None), getattr(args, "p1", None)
    targets = [normalize_rel_path(t) for t in (getattr(args, "target", None) or []) if normalize_rel_path(t)]
    if verdict not in ("PASS", "FAIL"):
        return GateResult(ok=False, gate="ui", summary=f"invalid-verdict:{verdict}")
    if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in (p0, p1)):
        return GateResult(ok=False, gate="ui", summary="invalid-p0-p1-counts")
    if verdict == "PASS" and (p0 != 0 or p1 != 0):
        return GateResult(ok=False, gate="ui", summary=f"pass-requires-zero-p0-p1:p0={p0},p1={p1}")
    head_oid, code_sha = state_mod.get_head_oid(ctx.workspace), state_mod.compute_code_tree_sha(ctx.workspace)
    if verdict == "PASS" and ("UNBORN" in (head_oid, code_sha)):
        return GateResult(ok=False, gate="ui", summary="unborn-head")
    payload = {"verdict": verdict, "codeTreeSha": code_sha, "headOid": head_oid, "p0Count": p0, "p1Count": p1, "targets": targets, "timestamp": state_mod.utc_now_iso()}
    _write_stamp(ctx.branch_state_dir, "ui-pass", payload)
    return GateResult(ok=(verdict == "PASS"), gate="ui", summary=f"verdict={verdict} p0={p0} p1={p1}", data=payload)
def compute_security_scope(workspace: Path, state_dir: Path, preferred_base: str = "") -> dict[str, Any]:
    """Compute full vs incremental security audit scope from security-pass.json."""
    base_ref, head_oid = state_mod.resolve_base_branch(workspace, preferred_base), state_mod.get_head_oid(workspace)
    cur_sec_sha = state_mod.compute_security_tree_sha(workspace)
    sec = state_mod.read_json_file(state_dir / "security-pass.json") or {}
    rec_sha = str(sec.get("securityTreeSha") or "")
    aud_raw, mb_raw = str(sec.get("auditedHeadOid") or "").strip(), str(sec.get("mergeBaseOid") or "").strip()
    audited_head = aud_raw if state_mod.HEX_OID_RE.fullmatch(aud_raw) else ""
    recorded_mb = mb_raw if state_mod.HEX_OID_RE.fullmatch(mb_raw) else ""

    current_mb = ""
    if head_oid == "UNBORN" or not base_ref:
        mode, reason, diff_range = "full", "unborn_or_missing_base", (f"{base_ref}..HEAD" if base_ref else "HEAD")
    else:
        mb_res = state_mod.run_git(workspace, ["merge-base", base_ref, "HEAD"])
        cand_mb = mb_res.stdout.strip() if mb_res.returncode == 0 else ""
        if not state_mod.HEX_OID_RE.fullmatch(cand_mb):
            mode, reason, diff_range = "full", "merge_base_unavailable", f"{base_ref}..HEAD"
        else:
            current_mb = cand_mb
            if not audited_head or not recorded_mb:
                mode, reason, diff_range = "full", "initial_audit", f"{base_ref}..HEAD"
            elif recorded_mb != current_mb:
                mode, reason, diff_range = "full", "merge_base_changed", f"{base_ref}..HEAD"
            elif state_mod.run_git(workspace, ["merge-base", "--is-ancestor", audited_head, "HEAD"]).returncode != 0:
                mode, reason, diff_range = "full", "non_ancestor_head", f"{base_ref}..HEAD"
            elif state_mod.compute_security_tree_sha(workspace, audited_head) != rec_sha:
                mode, reason, diff_range = "full", "baseline_tree_mismatch", f"{base_ref}..HEAD"
            else:
                mode, reason, diff_range = "incremental", "ancestor_same_merge_base", f"{audited_head}..HEAD"

    changed: list[str] = []
    frange = f"{current_mb}..HEAD" if (mode == "full" and current_mb) else diff_range
    if head_oid != "UNBORN":
        # Without a usable base range a full audit covers every tracked file rather than none.
        git_args = ["diff", "--name-only", frange, "--"] if ".." in frange else ["ls-tree", "-r", "--name-only", "HEAD"]
        dres = state_mod.run_git(workspace, ["-c", "core.quotePath=true", *git_args])
        if dres.returncode == 0:
            changed = [ln.strip() for ln in dres.stdout.splitlines() if ln.strip()]
    changed_sec = [f for f in changed if not state_mod.is_security_tree_excluded(f)]
    fresh = bool(sec.get("verdict") == "PASS" and sec.get("criticalCount") == 0 and sec.get("importantCount") == 0 and rec_sha == cur_sec_sha and cur_sec_sha != "UNBORN")
    return {
        "mode": mode, "reason": reason, "baseRef": base_ref, "headOid": head_oid,
        "auditedHeadOid": audited_head, "mergeBaseOid": current_mb, "diffRange": diff_range,
        "securityTreeSha": cur_sec_sha, "stampFresh": fresh, "changedFiles": changed, "changedSecurityFiles": changed_sec,
    }
def cmd_security_scope(args: Any, ctx: HarnessContext) -> GateResult:
    sc = compute_security_scope(ctx.workspace, ctx.branch_state_dir, str(ctx.config.get("baseBranch") or ""))
    return GateResult(ok=True, gate="security-scope", summary=f"mode={sc['mode']} range={sc['diffRange']} files={len(sc['changedSecurityFiles'])} fresh={sc['stampFresh']}", data=sc)
def cmd_security(args: Any, ctx: HarnessContext) -> GateResult:
    verdict = str(getattr(args, "verdict", "") or "").strip()
    crit, imp = getattr(args, "critical", None), getattr(args, "important", None)
    aud_arg = str(getattr(args, "audited_head", "") or "").strip()
    if verdict not in ("PASS", "FAIL"):
        return GateResult(ok=False, gate="security", summary=f"invalid-verdict:{verdict}")
    if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in (crit, imp)):
        return GateResult(ok=False, gate="security", summary="invalid-finding-counts")
    if verdict == "PASS" and (crit != 0 or imp != 0):
        return GateResult(ok=False, gate="security", summary="pass-requires-zero-findings")

    live_head = state_mod.get_head_oid(ctx.workspace)
    if aud_arg:
        target_oid = state_mod.get_head_oid(ctx.workspace, aud_arg)
        if target_oid == "UNBORN":
            return GateResult(ok=False, gate="security", summary=f"unresolved-audited-head:{aud_arg}")
        if state_mod.run_git(ctx.workspace, ["merge-base", "--is-ancestor", target_oid, "HEAD"]).returncode != 0:
            return GateResult(ok=False, gate="security", summary="audited-head-not-ancestor")
        if verdict == "PASS" and target_oid != live_head:
            return GateResult(ok=False, gate="security", summary="pass-requires-current-head")
    else:
        target_oid = "" if live_head == "UNBORN" else live_head

    sec_sha = state_mod.compute_security_tree_sha(ctx.workspace, target_oid or "HEAD")
    if verdict == "PASS" and ("UNBORN" in (live_head, sec_sha)):
        return GateResult(ok=False, gate="security", summary="unborn-head")
    base_ref = state_mod.resolve_base_branch(ctx.workspace, str(ctx.config.get("baseBranch") or ""))
    mb_oid = ""
    if base_ref and target_oid:
        mb_res = state_mod.run_git(ctx.workspace, ["merge-base", base_ref, target_oid])
        if mb_res.returncode == 0 and state_mod.HEX_OID_RE.fullmatch(mb_res.stdout.strip()):
            mb_oid = mb_res.stdout.strip()
    payload = {"verdict": verdict, "securityTreeSha": sec_sha, "auditedHeadOid": target_oid, "mergeBaseOid": mb_oid, "baseRef": base_ref, "criticalCount": crit, "importantCount": imp, "timestamp": state_mod.utc_now_iso()}
    _write_stamp(ctx.branch_state_dir, "security-pass", payload)
    return GateResult(ok=(verdict == "PASS"), gate="security", summary=f"verdict={verdict} critical={crit} important={imp}", data=payload)
def _read_git_blob_text(workspace: Path, ref: str, rel_path: str) -> Optional[str]:
    res = state_mod.run_git(workspace, ["show", f"{ref}:{rel_path}"])
    return res.stdout if res.returncode == 0 else None
def _compute_branch_diff_stats(workspace: Path, base_ref: str, target_ref: str) -> tuple[bool, list[str], list[str], dict[str, tuple[int, int]]]:
    mb_res = state_mod.run_git(workspace, ["merge-base", base_ref, target_ref])
    if mb_res.returncode != 0 or not state_mod.HEX_OID_RE.fullmatch(mb_res.stdout.strip()):
        return False, [], [], {}
    dr = f"{mb_res.stdout.strip()}..{target_ref}"
    n_res = state_mod.run_git(workspace, ["diff", "-z", "--name-only", "-M", dr, "--"])
    a_res = state_mod.run_git(workspace, ["diff", "-z", "--name-only", "--diff-filter=A", dr, "--"])
    s_res = state_mod.run_git(workspace, ["diff", "-z", "--numstat", "-M", dr, "--"])
    if any(r.returncode != 0 for r in (n_res, a_res, s_res)):
        return False, [], [], {}
    diffs = [normalize_rel_path(p) for p in n_res.stdout.split("\0") if normalize_rel_path(p)]
    added = [normalize_rel_path(p) for p in a_res.stdout.split("\0") if normalize_rel_path(p)]
    locs: dict[str, tuple[int, int]] = {}
    tokens, idx = s_res.stdout.split("\0"), 0
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        parts = tok.split("\t", 2) if tok else []
        if len(parts) == 3:
            add_s, del_s, p_part = parts
            if p_part == "" and idx + 1 < len(tokens):
                p_part, idx = tokens[idx + 1], idx + 2
            locs[normalize_rel_path(p_part)] = (int(add_s) if add_s.isdigit() else 0, int(del_s) if del_s.isdigit() else 0)
    return True, diffs, added, locs
def verify_pr_stamps(ctx: HarnessContext, target_branch: Optional[str] = None) -> GateResult:
    """Verify PR/merge stamps, rounds integrity, parametric glossary/walkthrough, and numstat budgets."""
    branch = (target_branch or ctx.branch or "HEAD").strip()
    target_ref = branch if branch != "HEAD" else "HEAD"
    slug = state_mod.slugify_branch(branch) if target_branch else ctx.branch_slug
    state_dir = ctx.state_root / slug
    cli = f"python3 {ctx.cli_path}"

    head_oid, code_sha = state_mod.get_head_oid(ctx.workspace, target_ref), state_mod.compute_code_tree_sha(ctx.workspace, target_ref)
    if "UNBORN" in (head_oid, code_sha):
        return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="unborn-head")

    if ctx.state_root.is_dir():
        for entry in sorted(ctx.state_root.iterdir()):
            if entry.is_dir() and not entry.is_symlink() and (entry / "pr-audit-pending.json").is_file():
                return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary=f"pending-post-pr-audit:{entry.name}", next_cmd=f"{cli} clear-pr-audit --verdict PASS --critical 0 --important 0")

    if state_dir.is_dir():
        for rf in sorted(state_dir.glob("review-rounds-*.json")):
            rdata = state_mod.read_json_file(rf)
            if not isinstance(rdata, dict) or rdata.get("roundsStateSha256") != state_mod.compute_rounds_state_sha256(rdata):
                return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary=f"tampered-rounds-state:{rf.name}")

    track = state_mod.read_json_file(state_dir / "track.json")
    if not isinstance(track, dict) or track.get("class") not in TRACK_CLASSES:
        return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="missing-track-stamp", next_cmd=f"{cli} track --class small_change")
    t_class = str(track["class"])

    base_ref = state_mod.resolve_base_branch(ctx.workspace, str(ctx.config.get("baseBranch") or ""))
    if not base_ref:
        return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="missing-base-branch")
    diff_ok, diffs, added, locs = _compute_branch_diff_stats(ctx.workspace, base_ref, target_ref)
    if not diff_ok:
        return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="git-diff-failed")

    if t_class != "quick_fix":
        pr = state_mod.read_json_file(state_dir / "pr-review-pass.json") or {}
        ovr_ok = bool(pr.get("circuitBreakerOverride") is True and str(pr.get("overrideReason") or "").strip() and pr.get("codeTreeSha") == code_sha)
        pr_ok = bool(pr.get("verdict") == "PASS" and pr.get("criticalCount") == 0 and pr.get("importantCount") == 0 and pr.get("codeTreeSha") == code_sha)
        if not (pr_ok or ovr_ok):
            return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="missing-or-stale-pr-review-stamp", next_cmd=f"{cli} pre-pr-run")

        mut = state_mod.read_json_file(state_dir / "mutation.json") or {}
        cfg_thr = float(ctx.config.get("mutationThreshold", 70))
        eff_thr = max(cfg_thr, float(mut.get("threshold", cfg_thr) or cfg_thr))
        if not (mut.get("verdict") == "PASS" and mut.get("codeTreeSha") == code_sha and float(mut.get("score", 0)) >= eff_thr):
            return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="missing-or-stale-mutation-stamp", next_cmd=f"{cli} mutation --auto-stamp", details=["mutation --auto-stamp reuses per-file results whose content is unchanged (same branch, rebase/amend or an earlier split-phase branch); a rebase that changed no mutated file re-stamps without running the tool"])

        ui_file = state_dir / "ui-pass.json"
        if any(is_ui_file(f) for f in diffs) or ui_file.is_file():
            uip = state_mod.read_json_file(ui_file) or {}
            if not (uip.get("verdict") == "PASS" and uip.get("p0Count") == 0 and uip.get("p1Count") == 0 and uip.get("codeTreeSha") == code_sha):
                return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="missing-or-stale-ui-stamp", next_cmd=f"{cli} ui --verdict PASS --p0 0 --p1 0")

    if ctx.config.get("glossary") == "on":
        for d_rel in diffs:
            if is_glossary_scoped_doc(d_rel):
                d_txt = _read_git_blob_text(ctx.workspace, target_ref, d_rel)
                if d_txt is not None and not has_glossary_section(d_txt):
                    return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary=f"missing-glossary:{d_rel}")

    if ctx.config.get("walkthrough") == "on":
        wt_blobs = [d for d in diffs if d.startswith("docs/walkthroughs/") and d.endswith(".md")]
        wt_text = _read_git_blob_text(ctx.workspace, target_ref, wt_blobs[0]) if wt_blobs else None
        if wt_text is None:
            wt_dir = ctx.workspace / "docs" / "walkthroughs"
            wts = sorted(wt_dir.glob(f"*{slug}*.md") if wt_dir.is_dir() else []) or (sorted(wt_dir.glob("*.md")) if wt_dir.is_dir() else [])
            if len(wts) != 1:
                return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary="missing-or-ambiguous-walkthrough-file")
            wt_text = wts[0].read_text(encoding="utf-8", errors="replace")
        w_ok, w_err = validate_walkthrough(wt_text, diffs)
        if not w_ok:
            return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary=f"invalid-walkthrough:{w_err}")

    b_diffs = [f for f in diffs if not config_mod.is_budget_excluded(f, ctx.config)]
    b_added = [f for f in added if not config_mod.is_budget_excluded(f, ctx.config)]
    c_added = b_added if t_class == "full_project" else [f for f in b_added if not is_test_file(f)]
    c_locs = b_diffs if t_class == "full_project" else [f for f in b_diffs if not is_test_file(f)]
    net_loc = sum(max(0, locs.get(f, (0, 0))[0] - locs.get(f, (0, 0))[1]) for f in c_locs)

    def_new, def_loc, def_touched = _track_budget_defaults(t_class, ctx.config)
    raw_new, raw_loc = int(track.get("maxNewFiles", def_new)), int(track.get("maxNetLoc", def_loc))
    max_new = min(raw_new, def_new) if t_class != "full_project" else raw_new
    max_loc = min(raw_loc, def_loc) if t_class != "full_project" else raw_loc
    raw_touched = track.get("maxTouchedFiles")
    if t_class != "full_project" and def_touched is not None:
        max_touched: Optional[int] = def_touched if raw_touched is None else min(int(raw_touched), def_touched)
    else:
        max_touched = int(raw_touched) if raw_touched is not None else def_touched
    breaches = [
        *([f"newFiles={len(c_added)}>{max_new}"] if len(c_added) > max_new else []),
        *([f"netLoc={net_loc}>{max_loc}"] if net_loc > max_loc else []),
        *([f"touchedFiles={len(b_diffs)}>{int(max_touched)}"] if max_touched is not None and len(b_diffs) > int(max_touched) else []),
    ]

    stats = {"branch": branch, "track": t_class, "codeTreeSha": code_sha, "newFilesCount": len(c_added), "maxNewFiles": max_new, "netLoc": net_loc, "maxNetLoc": max_loc, "touchedFilesCount": len(b_diffs)}
    if breaches:
        # quick_fix skips Pre-PR review/mutation ONLY while within quick_fix budget; over-budget quick_fix is hard-denied!
        if t_class == "quick_fix":
            return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_STAMP_MISSING, summary=f"quick-fix-over-budget-requires-reviewed-track:{','.join(breaches)}", next_cmd=f"{cli} track --class small_change", data=stats)
        return GateResult(ok=False, gate="verify-pr-stamps", status=VERIFY_STATUS_BUDGET_EXCEEDED, summary=f"budget-exceeded:{','.join(breaches)}", data=stats)
    return GateResult(ok=True, gate="verify-pr-stamps", status=VERIFY_STATUS_OK, summary=f"branch={branch} track={t_class} newFiles={len(c_added)}/{max_new} netLoc={net_loc}/{max_loc}", data=stats)
def cmd_verify_pr_stamps(args: Any, ctx: HarnessContext) -> GateResult:
    return verify_pr_stamps(ctx, target_branch=getattr(args, "branch", None))
def cmd_clear_pr_audit(args: Any, ctx: HarnessContext) -> GateResult:
    verdict = str(getattr(args, "verdict", "PASS") or "PASS").strip()
    if verdict not in ("PASS", "CHANGES_REQUESTED"):
        return GateResult(ok=False, gate="clear-pr-audit", summary=f"invalid-verdict:{verdict}")
    crit, imp = int(getattr(args, "critical", 0) or 0), int(getattr(args, "important", 0) or 0)
    if crit < 0 or imp < 0 or (verdict == "PASS" and (crit != 0 or imp != 0)):
        return GateResult(ok=False, gate="clear-pr-audit", summary="invalid-or-nonzero-findings")

    dims: list[str] = []
    for item in str(getattr(args, "dimensions", "") or "").split(","):
        d = item.strip().lower()
        if d:
            if d not in PR_AUDIT_DIMENSIONS:
                return GateResult(ok=False, gate="clear-pr-audit", summary=f"invalid-dimension:{d}")
            if d not in dims:
                dims.append(d)

    exp_branch = str(getattr(args, "branch", "") or "").strip()
    if exp_branch:
        t_dir = ctx.state_root / state_mod.slugify_branch(exp_branch)
        if not (t_dir / "pr-audit-pending.json").is_file():
            return GateResult(ok=False, gate="clear-pr-audit", summary=f"no-pending-audit-for-branch:{exp_branch}")
    elif (ctx.branch_state_dir / "pr-audit-pending.json").is_file():
        t_dir = ctx.branch_state_dir
    else:
        candidates = [e for e in sorted(ctx.state_root.iterdir()) if e.is_dir() and not e.is_symlink() and (e / "pr-audit-pending.json").is_file()] if ctx.state_root.is_dir() else []
        if not candidates:
            return GateResult(ok=False, gate="clear-pr-audit", summary="no-pending-audit")
        if len(candidates) > 1:
            return GateResult(ok=False, gate="clear-pr-audit", summary="multiple-pending-audits-specify-branch")
        t_dir = candidates[0]

    pending = state_mod.read_json_file(t_dir / "pr-audit-pending.json") or {}
    b_name = str(pending.get("branch") or exp_branch or ctx.branch)
    fix_commits, rec_head = 0, str(pending.get("headOid") or "").strip()
    if state_mod.HEX_OID_RE.fullmatch(rec_head):
        cnt = state_mod.run_git(ctx.workspace, ["rev-list", "--count", f"{rec_head}..HEAD"])
        if cnt.returncode == 0 and cnt.stdout.strip().isdigit():
            fix_commits = int(cnt.stdout.strip())

    mpayload = {"branch": b_name, "verdict": verdict, "postPrCritical": crit, "postPrImportant": imp, "escapedDimensions": dims, "postPrFixCommits": fix_commits}
    state_mod.append_metric(ctx.main_project_root, "escapeCount", mpayload)
    if verdict != "PASS":
        return GateResult(ok=False, gate="clear-pr-audit", summary=f"changes-requested:critical={crit},important={imp}", data=mpayload)

    p_path = t_dir / "pr-audit-pending.json"
    with state_mod.locked_state_file(t_dir, "pr-audit-pending"):
        if p_path.is_file():
            p_path.unlink()

    lc = state_mod.read_json_file(t_dir / "pr-lifecycle.json")
    if isinstance(lc, dict) and lc.get("mode") == "local" and lc.get("status") != "closed":
        cres = close_lifecycle(ctx, branch=b_name, mode="local")
        if cres.ok or cres.summary == "module-not-loaded":
            if cres.summary == "module-not-loaded":
                state_mod.append_metric(ctx.main_project_root, "lifecycle_closed", {"branch": b_name, "mode": "local", "escapeCount": crit + imp})
            lc["status"], lc["closedAt"] = "closed", state_mod.utc_now_iso()
            with state_mod.locked_state_file(t_dir, "pr-lifecycle"):
                state_mod.atomic_write_json(t_dir, "pr-lifecycle.json", lc)
    return GateResult(ok=True, gate="clear-pr-audit", summary=f"cleared branch={b_name} escapedDims={','.join(dims) or 'none'}", data=mpayload)
