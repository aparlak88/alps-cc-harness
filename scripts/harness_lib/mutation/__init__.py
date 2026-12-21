"""7-language incremental mutation gate orchestrator, Stryker unitCwd guard, and stamp writer."""
from __future__ import annotations

import contextlib, glob, os, re, shlex, shutil, signal, subprocess, time  # noqa: E401
from pathlib import Path
from typing import Any, Optional, Sequence

from harness_lib import (
    EXIT_CIRCUIT_BREAKER, EXIT_FAIL, EXIT_OK, GateResult, HarnessContext,
    normalize_rel_path, state as state_mod, validate_stamp_payload,
)
from harness_lib.mutation import discover, parsers

MAX_MUTATION_ROUNDS, MAX_CONSECUTIVE_ERRORS, MUTATION_SCHEMA_VERSION, MAX_MUTATION_CHAIN = 2, 3, 2, 25
MUTATION_STAMP_FILE, MUTATION_ROUNDS_FILE = "mutation.json", "mutation-rounds.json"
_PLACEHOLDER_RE = re.compile(
    r"\{changed_files_space\}|\{changed_files\}|\{repeat:([^}]+)\}"
    r"|\{solution(?::([^}]+))?\}|\{exclude:([^}]+)\}"
    r"|\{project:([^}]+)\}|\{test_project:([^}]+)\}|\{output\}"
)
def _rel_posix(path: Path, start: Path) -> str:
    return os.path.relpath(str(path), str(start)).replace(os.sep, "/")
def solution_files(directory: Path) -> list[str]:
    return sorted(Path(p).name for pat in ("*.slnx", "*.sln") for p in glob.glob(str(directory / pat)) if Path(p).is_file())
def find_solution(root: Path, prof: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    explicit = prof.get("solution")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip(), None
    names = solution_files(root)
    return (None, f"multiple solution files in {root} ({', '.join(names)})") if len(names) > 1 else ((names[0] if names else None), None)
def render_command(template: str, rel_files: Sequence[str], solution: Optional[str] = None, exclude: Optional[Sequence[str]] = None, project: Optional[str] = None, test_projects: Optional[Sequence[str]] = None, output: Optional[str] = None) -> str:
    """Substitute declarative profile placeholders with shell-quoted relative paths."""
    quoted = [shlex.quote(f) for f in rel_files]
    excl, j_comma, j_space = list(exclude or ()), shlex.quote(",".join(rel_files)), " ".join(quoted)

    def _sub(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok == "{changed_files}":
            return j_comma
        if tok == "{changed_files_space}":
            return j_space
        if tok.startswith("{solution"):
            return "" if not solution else (f"{match.group(2).strip()} {shlex.quote(solution)}" if (match.group(2) or "").strip() else shlex.quote(solution))
        if tok.startswith("{project:"):
            return f"{match.group(4).strip()} {shlex.quote(project)}" if project else ""
        if tok.startswith("{test_project:"):
            return " ".join(f"{match.group(5).strip()} {shlex.quote(t)}" for t in (test_projects or ()))
        if tok == "{output}":
            return shlex.quote(output or "")
        if tok.startswith("{exclude:"):
            return " ".join(f"{match.group(3).strip()} {shlex.quote(str(x))}" for x in excl)
        return " ".join(f"{match.group(1).strip()} {q}" for q in quoted)

    return _PLACEHOLDER_RE.sub(_sub, template)
def _run_proc(cmd: str, cwd: Path, timeout_sec: float) -> tuple[Optional[int], bool, str]:
    proc = subprocess.Popen(cmd, shell=True, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=max(1.0, float(timeout_sec)))
        return proc.returncode, False, out or ""
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        out, _ = proc.communicate()
        return None, True, out or ""
def _is_safe_rel_pattern(pattern: str) -> bool:
    norm = (pattern or "").replace("\\", "/").strip()
    return bool(norm) and not os.path.isabs(norm) and ".." not in norm.split("/")
def _resolve_report_path(root: Path, report_pattern: str) -> Optional[Path]:
    if not _is_safe_rel_pattern(report_pattern):
        return None
    real_root = root.resolve()
    full = str(real_root / report_pattern)
    if any(ch in report_pattern for ch in ("*", "?", "[")):
        hits = [Path(p) for p in glob.glob(full, recursive=True) if Path(p).is_file() and not Path(p).is_symlink() and state_mod.is_path_within(real_root, Path(p).resolve())]
        return max(hits, key=lambda p: p.stat().st_mtime) if hits else None
    cand = Path(full)
    return cand if (cand.is_file() and not cand.is_symlink() and state_mod.is_path_within(real_root, cand.resolve())) else None
def _clean_stale_reports(root: Path, report_pattern: str) -> None:
    if not _is_safe_rel_pattern(report_pattern):
        return
    real_root = root.resolve()
    full = str(real_root / report_pattern)
    for p in ([Path(x) for x in glob.glob(full, recursive=True)] if any(ch in report_pattern for ch in ("*", "?", "[")) else [Path(full)]):
        if p.is_file() and not p.is_symlink() and state_mod.is_path_within(real_root, p.resolve()):
            with contextlib.suppress(OSError):
                p.unlink()
def _clean_artifact_paths(root: Path, rel_paths: Sequence[str]) -> None:
    real_root = root.resolve()
    for rel in rel_paths:
        if _is_safe_rel_pattern(rel):
            cand = real_root / rel
            if cand != real_root and state_mod.is_path_within(real_root, cand.parent.resolve()):
                with contextlib.suppress(OSError):
                    if cand.is_symlink() or (cand.is_file() and state_mod.is_path_within(real_root, cand.resolve())):
                        cand.unlink()
                    elif cand.is_dir() and not cand.is_symlink() and state_mod.is_path_within(real_root, cand.resolve()):
                        shutil.rmtree(cand)
def _save_failure_log(ctx: HarnessContext, sub_group: str, unit_label: str, cwd: Path, cmd: str, output: str) -> str:
    safe_g, safe_u = re.sub(r"[^A-Za-z0-9._-]+", "_", sub_group) or "default", re.sub(r"[^A-Za-z0-9._-]+", "_", unit_label) or "run"
    dest = ctx.harness_dir / "mutation-logs" / ctx.branch_slug / safe_g / f"{safe_u}.log"
    state_mod.atomic_write_text(dest, f"$ (cwd: {cwd})\n$ {cmd}\n\n{output}")
    return _rel_posix(dest, ctx.main_project_root)
def _has_dirty_code_tree(workspace: Path) -> bool:
    res = state_mod.run_git(workspace, ["status", "--porcelain", "-z", "--untracked-files=normal"])
    if res.returncode != 0:
        return True
    toks, idx = res.stdout.split("\0"), 0
    while idx < len(toks):
        entry = toks[idx]
        idx += 1
        if len(entry) >= 4:
            xy, path_part = entry[:2], normalize_rel_path(entry[3:])
            if "R" in xy or "C" in xy:
                idx += 1
            if path_part and not path_part.startswith("docs/walkthroughs/") and path_part != "docs/parking-lot.md":
                return True
    return False
def _load_rounds_state(state_dir: Path) -> dict[str, Any]:
    rpath = state_dir / MUTATION_ROUNDS_FILE
    raw = state_mod.read_json_file(rpath)
    if (rpath.exists() or rpath.is_symlink()) and not isinstance(raw, dict):
        return {"completedRounds": MAX_MUTATION_ROUNDS, "consecutiveErrors": MAX_CONSECUTIVE_ERRORS, "circuitBreakerTripped": True}
    raw = raw or {}
    c, e = raw.get("completedRounds"), raw.get("consecutiveErrors")
    return {"completedRounds": c if type(c) is int and c >= 0 else 0, "consecutiveErrors": e if type(e) is int and e >= 0 else 0, "circuitBreakerTripped": raw.get("circuitBreakerTripped") is True}
def _write_rounds_state(state_dir: Path, branch: str, st: dict[str, Any], latest_status: str) -> None:
    state_mod.atomic_write_json(state_dir, MUTATION_ROUNDS_FILE, {"branch": branch, "maxRounds": MAX_MUTATION_ROUNDS, **st, "latestStatus": latest_status, "timestamp": state_mod.utc_now_iso()})
def _resolve_baseline(workspace: Path, state_dir: Path, branch: str) -> tuple[Optional[dict[str, Any]], str]:
    spath = state_dir / MUTATION_STAMP_FILE
    if not spath.is_file():
        return None, "no previous mutation approval (baseline)"
    data = state_mod.read_json_file(spath)
    if not isinstance(data, dict):
        return None, "previous mutation approval is unreadable/corrupt"
    if data.get("verdict") != "PASS" or data.get("status") != "pass" or data.get("mode") != "tool":
        return None, f"previous approval is not a tool-mode pass stamp (status={data.get('status')}, mode={data.get('mode')})"
    if type(data.get("schemaVersion")) is not int or data["schemaVersion"] < MUTATION_SCHEMA_VERSION:
        return None, "previous approval is a legacy (<2) stamp without per-file results"
    if data.get("branch") != branch:
        return None, f"previous approval belongs to another branch ({data.get('branch')})"
    head_oid, rec_sha = str(data.get("headOid") or ""), str(data.get("codeTreeSha") or "")
    if not state_mod.HEX_OID_RE.fullmatch(head_oid) or state_mod.compute_code_tree_sha(workspace, head_oid) != rec_sha:
        return None, "previous approval is not bound to its recorded commit (chain broken)"
    return data, ""
def _verified_pass_stamp(workspace: Path, data: Any) -> bool:
    if not isinstance(data, dict) or data.get("verdict") != "PASS" or data.get("status") != "pass" or data.get("mode") != "tool":
        return False
    if type(data.get("schemaVersion")) is not int or data["schemaVersion"] < MUTATION_SCHEMA_VERSION or not isinstance(data.get("fileResults"), list):
        return False
    head_oid = str(data.get("headOid") or "")
    return bool(state_mod.HEX_OID_RE.fullmatch(head_oid)) and state_mod.compute_code_tree_sha(workspace, head_oid) == str(data.get("codeTreeSha") or "")
def _content_candidates(ctx: HarnessContext, config_hash: str) -> list[dict[str, Any]]:
    """Verified tool-mode PASS approvals of every branch (this one included), newest first, for content carry-over."""
    if not ctx.state_root.is_dir():
        return []
    raw = []
    for entry in sorted(ctx.state_root.iterdir()):
        if entry.is_dir() and not entry.is_symlink():
            data = state_mod.read_json_file(entry / MUTATION_STAMP_FILE)
            if isinstance(data, dict) and data.get("verdict") == "PASS" and data.get("configHash") == config_hash and isinstance(data.get("fileResults"), list):
                raw.append(data)
    raw.sort(key=lambda d: (d.get("branch") == ctx.branch, str(d.get("timestamp") or "")), reverse=True)
    out: list[dict[str, Any]] = []
    for data in raw:
        if len(out) >= discover.MAX_CONTENT_CANDIDATES:
            break
        if _verified_pass_stamp(ctx.workspace, data):
            out.append(data)
    return out
def _inc_meta(inc: dict[str, Any], carried_files: list[str], rerun_groups: Optional[list[str]] = None, carried_groups: Optional[list[str]] = None) -> dict[str, Any]:
    meta = {"basedOn": inc["basedOn"], "classification": inc["classification"], "rerunFiles": inc["rerunFiles"], "carriedFiles": carried_files, "droppedFiles": inc["droppedFiles"], "rerunGroups": inc["rerunGroups"] if rerun_groups is None else rerun_groups, "carriedGroups": carried_groups or []}
    if inc.get("source") == "content":
        meta.update(source="content", contentSources=inc.get("contentSources") or [], contentFallbackReason=inc.get("contentFallbackReason") or "")
    return meta
def _unit_spec(root: Path, prof: dict[str, Any], group: dict[str, Any], idx: int, unit: dict[str, Any], exclude: Sequence[str]) -> dict[str, Any]:
    cwd = root if prof.get("unitCwd", "project") == "root" else (root / os.path.dirname(unit["project"]))
    unit_out = f"{prof['outputDir']}/{group['name']}/{idx}-{re.sub(r'[^A-Za-z0-9._-]', '_', os.path.splitext(os.path.basename(unit['project']))[0])}"
    cmd = render_command(prof["groupRun"], unit["mutate"], exclude=exclude, project=_rel_posix(root / unit["project"], cwd), test_projects=[_rel_posix(root / t, cwd) for t in group["testProjects"]], output=_rel_posix(root / unit_out, cwd))
    return {"cwd": cwd, "command": cmd, "outputDir": unit_out}
def _execute_grouped(ctx: HarnessContext, prof: dict[str, Any], root: Path, tool_files: list[str], inc: dict[str, Any], threshold: float, dry_run: bool) -> dict[str, Any]:
    run_files = inc["rerunFiles"] if inc["runKind"] == "incremental" else tool_files
    total_timeout, group_timeout = int(prof.get("timeout", 1800)), (int(prof["groupTimeout"]) if prof.get("groupTimeout") else None)
    template, out_dir = prof.get("groupRun"), prof.get("outputDir")
    if not (isinstance(template, str) and template.strip() and isinstance(out_dir, str) and out_dir.strip() and str(prof.get("report", "")).startswith(out_dir + "/")) or prof.get("unitCwd", "project") not in ("project", "root"):
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": "invalid groupRun/outputDir/unitCwd"}
    pl = discover.plan_groups(root, prof, discover.workdir_relative(ctx.workspace, root, run_files))
    if "error" in pl:
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": pl["error"]}
    bad_unmapped = [u for u in (pl.get("unmappedFiles") or []) if str(u.get("reason") or "") in ("no project", "project not in any group")]
    if bad_unmapped:
        desc = ", ".join(f"{u['file']} ({u['reason']})" for u in bad_unmapped[:8])
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": f"changed production file(s) unmapped by mutation groups: {desc}"}
    exclude = discover.stryker_exclude_args(prof)
    allowed = prof.get("allowedExitCodes") if isinstance(prof.get("allowedExitCodes"), list) else [0, 1]
    specs: dict[tuple[str, int], dict[str, Any]] = {}
    for g in pl["groups"]:
        for idx, u in enumerate(g["units"], 1):
            sp = _unit_spec(root, prof, g, idx, u, exclude)
            sols = solution_files(sp["cwd"])
            if sols:
                return {"status": "error", "mode": "error", "errorKind": "config", "reason": f"group {g['name']}, project {u['project']}: unitCwd '{_rel_posix(sp['cwd'], ctx.workspace) or '.'}' contains solution file {', '.join(sols)}"}
            specs[(g["name"], idx)] = sp
    total_units = sum(len(g["units"]) for g in pl["groups"]) + len(inc["carried"])
    if dry_run:
        units = [{"group": g["name"], "project": u["project"], "files": [normalize_rel_path(_rel_posix(root / f, ctx.workspace)) for f in u["files"]], "cwd": _rel_posix(specs[(g["name"], i)]["cwd"], ctx.workspace) or ".", "command": specs[(g["name"], i)]["command"]} for g in pl["groups"] for i, u in enumerate(g["units"], 1)]
        return {"status": "dry_run", "mode": "dry_run", "tool": prof["id"], "threshold": threshold, "runKind": inc["runKind"], "fullReason": inc["fullReason"], "incremental": inc if inc["runKind"] != "full" else None, "configHash": discover.config_fingerprint(ctx.workspace, prof), "changedFiles": tool_files, "units": units, "totalUnits": total_units, "executedUnits": 0}

    cleanup_cands = [str(p) for p in (prof.get("cleanupPaths") or []) if isinstance(p, str) and p and not (root / p).exists()]
    _clean_stale_reports(root, prof["report"])
    started, summaries, results, new_entries, entries_complete, executed_units = time.monotonic(), [], [], [], True, 0
    try:
        for g in pl["groups"]:
            summ: dict[str, Any] = {"name": g["name"], "status": "skipped", "reason": g["reason"], "killed": 0, "survived": 0, "timeout": 0, "score": None}
            summaries.append(summ)
            if not g["units"]:
                continue
            g_start, gr = time.monotonic(), {"name": g["name"], "status": "ok", "killed": 0, "timeout": 0, "survived": []}
            for idx, u in enumerate(g["units"], 1):
                rem_tot = total_timeout - (time.monotonic() - started)
                rem_grp = (group_timeout - (time.monotonic() - g_start)) if group_timeout else rem_tot
                if rem_tot <= 0 or rem_grp <= 0:
                    gr.update(status="error", reason=f"total timeout ({total_timeout}s) exhausted" if rem_tot <= 0 else f"group timeout ({group_timeout}s) exhausted before {u['project']}")
                    break
                sp = specs[(g["name"], idx)]
                executed_units += 1
                rc, timed_out, out_txt = _run_proc(sp["command"], sp["cwd"], min(rem_tot, rem_grp))
                fail_msg, parsed = None, {}
                if timed_out or rc not in allowed:
                    fail_msg = f"timeout on {u['project']}" if timed_out else f"exit code {rc} on {u['project']} (allowed: {allowed})"
                else:
                    rep = _resolve_report_path(root, sp["outputDir"] + prof["report"][len(out_dir) :])
                    parsed = {"error": f"report not produced for {u['project']}"} if rep is None else parsers.parse_report(prof["parser"], rep.read_text(encoding="utf-8", errors="replace"))
                    if "error" in parsed:
                        fail_msg = f"{u['project']}: {parsed['error']}"
                if fail_msg:
                    gr.update(status="error", reason=fail_msg, logFile=_save_failure_log(ctx, g["name"], os.path.basename(sp["outputDir"]), sp["cwd"], sp["command"], out_txt))
                    break
                ents = parsers.build_entries(parsed, [normalize_rel_path(_rel_posix(root / f, ctx.workspace)) for f in u["files"]], group=g["name"], project=u["project"])
                if ents is None:
                    entries_complete = False
                else:
                    new_entries.extend(ents)
                if not parsed.get("no_mutants"):
                    gr["killed"], gr["timeout"] = gr["killed"] + parsed["killed"], gr["timeout"] + parsed["timeout"]
                    gr["survived"].extend(parsed["survived"])
            summ["status"], summ["reason"] = gr["status"], gr.get("reason", "")
            if gr["status"] == "ok":
                mg = parsers.merge_groups([gr])
                summ.update(killed=mg["killed"], timeout=mg["timeout"], survived=len(mg["survived"]), score=mg["score"])
            results.append(gr)
    finally:
        _clean_stale_reports(root, prof["report"])
        _clean_artifact_paths(root, cleanup_cands)

    carried_res = parsers.entries_as_group_results(inc["carried"]) if inc["runKind"] == "incremental" else []
    if carried_res:
        ran = {s["name"] for s in summaries}
        for s_item in summaries:
            own = [e for e in inc["carried"] if e.get("group") == s_item["name"]] if s_item["status"] in ("ok", "skipped") else []
            if own:
                mm = parsers.merge_groups([r for r in results if r["name"] == s_item["name"]] + parsers.entries_as_group_results(own))
                s_item.update(killed=mm["killed"], timeout=mm["timeout"], survived=len(mm["survived"]), score=mm["score"], **({"status": "carried", "reason": "carried from previous approval"} if s_item["status"] == "skipped" else {}))
        summaries.extend(parsers.carried_group_summaries(inc["carried"], skip=list(ran)))

    failed, merged = [s for s in summaries if s["status"] == "error"], parsers.merge_groups(results + carried_res)
    carried_files = sorted({f for e in inc["carried"] for f in e.get("files", [])})
    inc_meta = None if inc["runKind"] == "full" else _inc_meta(inc, carried_files, carried_groups=sorted({str(e["group"]) for e in inc["carried"] if e.get("group")} - set(inc["rerunGroups"])))
    base_out: dict[str, Any] = {"tool": prof["id"], "mode": "tool", "threshold": threshold, "changedFiles": tool_files, "groups": summaries, "killed": merged["killed"], "timeout": merged["timeout"], "survived": merged["survived"], "score": merged["score"], "runKind": inc["runKind"], "fullReason": inc["fullReason"], "configHash": discover.config_fingerprint(ctx.workspace, prof), "mutatedFiles": inc["rerunFiles"] if inc["runKind"] != "carried" else [], "incremental": inc_meta, "fileResults": (inc["carried"] + new_entries) if (entries_complete and not failed) else None, "totalUnits": max(1, total_units), "executedUnits": executed_units}
    if failed:
        return {**base_out, "status": "error", "mode": "error", "score": None, "reason": "group(s) failed: " + "; ".join(f"{s['name']}: {s['reason']}" for s in failed)}
    if not merged["total"]:
        return {**base_out, "status": "skipped", "mode": "skipped", "score": None, "reason": "no mutatable code in changed files (0 mutants)"}
    ok = float(merged["score"]) >= threshold
    return {**base_out, "status": "pass" if ok else "fail", "reason": f"weighted score {merged['score']:.2f} {'>=' if ok else '<'} threshold {threshold}" + (f"; incremental: {len(inc['rerunFiles'])} file(s) re-run, {len(carried_files)} carried" if inc["runKind"] == "incremental" else "")}
def _execute_mutation_plan(args: Any, ctx: HarnessContext, threshold: float, baseline: Optional[dict[str, Any]], baseline_why: str) -> dict[str, Any]:
    ws = ctx.workspace
    files, diff_err = discover.changed_source_files(ws, state_mod.resolve_base_branch(ws, str(ctx.config.get("baseBranch") or "")))
    if files is None:
        return {"status": "error", "mode": "error", "reason": f"cannot compute changed files: {diff_err}", "totalUnits": 0, "executedUnits": 0}
    files, excluded = discover.split_excluded(files, ())
    dry_run, llm_report = bool(getattr(args, "dry_run", False)), str(getattr(args, "llm_report", "") or "").strip()
    if llm_report:
        lpath = Path(llm_report).resolve() if os.path.isabs(llm_report) else (ws / llm_report).resolve()
        if not (state_mod.is_path_within(ctx.main_project_root, lpath) or state_mod.is_path_within(ws, lpath)):
            return {"status": "error", "mode": "error", "errorKind": "config", "reason": "--llm-report must reside inside project root", "totalUnits": 0, "executedUnits": 0}
        prof = discover.detect_profile(ws, ctx.main_project_root)
        if isinstance(prof, dict) and "_error" in prof:
            return {"status": "error", "mode": "error", "errorKind": "config", "reason": prof["_error"], "totalUnits": 0, "executedUnits": 0}
        if prof is not None:
            files = discover.split_excluded(files, discover.exclude_globs(prof)[0])[0]
        if prof is not None and files and len(discover.filter_profile_files(ws, files, prof)) == len(files) and _run_proc(str(prof.get("check", "true")), Path(str(prof["_root"])), 30)[0] == 0:
            return {"status": "error", "mode": "error", "reason": f"real mutation tool is available ({prof['id']}); --llm-report forbidden", "totalUnits": len(files), "executedUnits": 0}
        try:
            parsed = parsers.parse_llm(lpath.read_text(encoding="utf-8"))
        except OSError as exc:
            return {"status": "error", "mode": "error", "reason": f"cannot read llm report: {exc}", "totalUnits": len(files), "executedUnits": 0}
        if "error" in parsed:
            return {"status": "error", "mode": "error", "reason": parsed["error"], "tool": "llm", "totalUnits": len(files), "executedUnits": 0}
        ok = float(parsed["score"]) >= threshold
        return {"status": "pass" if ok else "fail", "mode": "llm", "tool": "llm", "score": parsed["score"], "threshold": threshold, "killed": parsed["killed"], "timeout": 0, "survived": parsed["survived"], "changedFiles": files, "runKind": "full", "fullReason": "llm-report", "totalUnits": max(1, len(files)), "executedUnits": max(1, len(files)), "reason": f"llm score {parsed['score']:.2f} {'>=' if ok else '<'} threshold {threshold}"}

    res = _plan_with_profile(args, ctx, threshold, baseline, baseline_why, files, excluded, dry_run)
    if excluded:
        res["excludedFiles"] = excluded
    return res
def _plan_with_profile(args: Any, ctx: HarnessContext, threshold: float, baseline: Optional[dict[str, Any]], baseline_why: str, files: list[str], excluded: list[dict[str, str]], dry_run: bool) -> dict[str, Any]:
    ws = ctx.workspace
    if not files:
        return {"status": "skipped", "mode": "skipped", "tool": None, "score": None, "threshold": threshold, "survived": [], "changedFiles": [], "runKind": "full", "reason": "no changed source files", "totalUnits": 0, "executedUnits": 0}
    prof = discover.detect_profile(ws, ctx.main_project_root)
    if isinstance(prof, dict) and "_error" in prof:
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": prof["_error"], "changedFiles": files, "totalUnits": len(files), "executedUnits": 0}
    if prof is None:
        return {"status": "needs_llm", "mode": "llm", "tool": None, "score": None, "threshold": threshold, "survived": [], "changedFiles": files, "reason": "no mutation profile matched", "totalUnits": len(files), "executedUnits": 0}
    ex_globs, ex_err = discover.exclude_globs(prof)
    if ex_err:
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": f".harness/mutation.json {ex_err}", "changedFiles": files, "totalUnits": len(files), "executedUnits": 0}
    files, user_excluded = discover.split_excluded(files, ex_globs)
    excluded.extend(user_excluded)
    if not files:
        return {"status": "skipped", "mode": "skipped", "tool": prof["id"], "score": None, "threshold": threshold, "survived": [], "changedFiles": [], "runKind": "full", "reason": "all changed source files are excluded", "totalUnits": 0, "executedUnits": 0}
    tool_files = discover.filter_profile_files(ws, files, prof)
    if not tool_files or len(tool_files) < len(files):
        return {"status": "needs_llm", "mode": "llm", "tool": prof["id"], "score": None, "threshold": threshold, "survived": [], "changedFiles": files, "reason": f"uncovered files for {prof['id']}", "totalUnits": len(files), "executedUnits": 0}

    force_full = bool(getattr(args, "full", False))
    inc = discover.incremental_decision(ws, prof, tool_files, baseline, baseline_rejected=baseline_why, force_full=force_full)
    if inc["runKind"] == "full" and not force_full:
        # Same-branch ancestry failed (first run of a split phase, rebase/amend, ...): fall back to content equality.
        inc = discover.content_carry_decision(ws, prof, tool_files, _content_candidates(ctx, discover.config_fingerprint(ws, prof)), inc["fullReason"])
    if getattr(args, "incremental", False) and inc["runKind"] == "full":
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": "--incremental requested but full run would be needed: " + inc["fullReason"], "changedFiles": tool_files, "totalUnits": len(tool_files), "executedUnits": 0}
    if inc["runKind"] == "carried" and not dry_run:
        m, carried_files = parsers.merge_entries(inc["carried"]), sorted({f for e in inc["carried"] for f in e.get("files", [])})
        inc_meta = _inc_meta(inc, carried_files, rerun_groups=[], carried_groups=sorted({str(e["group"]) for e in inc["carried"] if e.get("group")}))
        if not m["total"]:
            return {"status": "skipped", "mode": "skipped", "tool": prof["id"], "score": None, "threshold": threshold, "survived": [], "changedFiles": tool_files, "runKind": "carried", "configHash": discover.config_fingerprint(ws, prof), "incremental": inc_meta, "fileResults": inc["carried"], "mutatedFiles": [], "reason": "no mutatable code (carried)", "totalUnits": len(tool_files), "executedUnits": 0}
        ok = float(m["score"]) >= threshold
        return {"status": "pass" if ok else "fail", "mode": "tool", "tool": prof["id"], "score": m["score"], "threshold": threshold, "killed": m["killed"], "timeout": m["timeout"], "survived": m["survived"], "changedFiles": tool_files, "groups": parsers.carried_group_summaries(inc["carried"]), "runKind": "carried", "configHash": discover.config_fingerprint(ws, prof), "mutatedFiles": [], "incremental": inc_meta, "fileResults": inc["carried"], "totalUnits": len(tool_files), "executedUnits": 0, "reason": f"weighted score {m['score']:.2f} {'>=' if ok else '<'} threshold {threshold} (carried)"}

    root = Path(str(prof["_root"])).resolve()
    if not dry_run:
        chk_rc, chk_to, _ = _run_proc(str(prof.get("check", "true")), root, 30)
        if chk_to or chk_rc != 0:
            return {"status": "needs_llm", "mode": "llm", "tool": prof["id"], "score": None, "threshold": threshold, "survived": [], "changedFiles": files, "reason": f"tool not available for profile {prof['id']}", "totalUnits": len(tool_files), "executedUnits": 0}
    if discover.grouping_enabled(prof):
        return _execute_grouped(ctx, prof, root, tool_files, inc, threshold, dry_run)

    run_files = inc["rerunFiles"] if inc["runKind"] == "incremental" else tool_files
    rel_files = discover.workdir_relative(ws, root, run_files)
    sol, sol_err = find_solution(root, prof)
    if sol_err and "{solution" in str(prof["run"]):
        return {"status": "error", "mode": "error", "errorKind": "config", "reason": sol_err, "changedFiles": tool_files, "totalUnits": len(tool_files), "executedUnits": 0}
    cmd = render_command(str(prof["run"]), rel_files, solution=sol, exclude=discover.stryker_exclude_args(prof))
    if dry_run:
        return {"status": "dry_run", "mode": "dry_run", "tool": prof["id"], "threshold": threshold, "runKind": inc["runKind"], "fullReason": inc["fullReason"], "incremental": inc if inc["runKind"] != "full" else None, "changedFiles": tool_files, "units": [{"cwd": _rel_posix(root, ws), "command": cmd}], "totalUnits": len(tool_files), "executedUnits": 0}

    cleanup_cands = [str(p) for p in (prof.get("cleanupPaths") or []) if isinstance(p, str) and p and not (root / p).exists()]
    _clean_stale_reports(root, str(prof["report"]))
    try:
        rc, timed_out, out_txt = _run_proc(cmd, root, float(prof.get("timeout", 1800)))
        allowed = prof.get("allowedExitCodes") if isinstance(prof.get("allowedExitCodes"), list) else [0, 1]
        if timed_out or rc not in allowed:
            log_rel = _save_failure_log(ctx, prof["id"], "single", root, cmd, out_txt)
            return {"status": "error", "mode": "error", "tool": prof["id"], "reason": f"{'timed out' if timed_out else f'exit code {rc}'} (log: {log_rel})", "logFile": log_rel, "totalUnits": len(tool_files), "executedUnits": len(run_files)}
        rep = _resolve_report_path(root, str(prof["report"]))
        if rep is None:
            log_rel = _save_failure_log(ctx, prof["id"], "missing-report", root, cmd, out_txt)
            return {"status": "error", "mode": "error", "tool": prof["id"], "reason": f"report not produced: {prof['report']} (log: {log_rel})", "logFile": log_rel, "totalUnits": len(tool_files), "executedUnits": len(run_files)}
        parsed = parsers.parse_report(str(prof["parser"]), rep.read_text(encoding="utf-8", errors="replace"), changed_files=rel_files if prof.get("filterReportToChanged") else None)
    finally:
        _clean_stale_reports(root, str(prof["report"]))
        _clean_artifact_paths(root, cleanup_cands)

    if "error" in parsed:
        return {"status": "error", "mode": "error", "tool": prof["id"], "reason": parsed["error"], "totalUnits": len(tool_files), "executedUnits": len(run_files)}
    new_ents = parsers.build_entries(parsed, run_files)
    all_entries, carried_files = new_ents, sorted({f for e in inc["carried"] for f in e.get("files", [])})
    if inc["runKind"] == "incremental":
        if new_ents is None:
            return {"status": "error", "mode": "error", "tool": prof["id"], "reason": "incremental run: parser returned no per-file results", "totalUnits": len(tool_files), "executedUnits": len(run_files)}
        all_entries = inc["carried"] + new_ents
        m = parsers.merge_entries(all_entries)
        parsed = {"no_mutants": True, "tool": prof["id"]} if not m["total"] else {"score": m["score"], "tool": prof["id"], "mode": "tool", "survived": m["survived"], "killed": m["killed"], "timeout": m["timeout"]}
    inc_meta = None if inc["runKind"] == "full" else _inc_meta(inc, carried_files, rerun_groups=[])
    if parsed.get("no_mutants"):
        return {"status": "skipped", "mode": "skipped", "tool": prof["id"], "score": None, "threshold": threshold, "survived": [], "changedFiles": tool_files, "runKind": inc["runKind"], "configHash": discover.config_fingerprint(ws, prof), "mutatedFiles": run_files, "incremental": inc_meta, "fileResults": all_entries, "reason": "no mutatable code in changed files (0 mutants)", "totalUnits": len(tool_files), "executedUnits": len(run_files)}
    ok = float(parsed["score"]) >= threshold
    return {"status": "pass" if ok else "fail", "mode": "tool", "tool": prof["id"], "score": parsed["score"], "threshold": threshold, "killed": parsed["killed"], "timeout": parsed["timeout"], "survived": parsed["survived"], "changedFiles": tool_files, "runKind": inc["runKind"], "fullReason": inc["fullReason"], "configHash": discover.config_fingerprint(ws, prof), "mutatedFiles": run_files, "incremental": inc_meta, "fileResults": all_entries, "reason": f"score {parsed['score']:.2f} {'>=' if ok else '<'} threshold {threshold}" + (f"; incremental: {len(inc['rerunFiles'])} file(s) re-run, {len(carried_files)} carried" if inc["runKind"] == "incremental" else ""), "totalUnits": len(tool_files), "executedUnits": len(run_files)}
def cmd_mutation(args: Any, ctx: HarnessContext) -> GateResult:
    """Execute 7-language incremental mutation gate, circuit breaker, and schemaVersion-2 stamping."""
    if getattr(args, "full", False) and getattr(args, "incremental", False):
        return GateResult(ok=False, gate="mutation", summary="mutually-exclusive-flags:full,incremental")
    raw_thr = getattr(args, "threshold", None)
    try:
        threshold = int(raw_thr) if raw_thr is not None else int(ctx.config.get("mutationThreshold", 70))
    except (TypeError, ValueError):
        return GateResult(ok=False, gate="mutation", summary=f"invalid-threshold:{raw_thr}")
    if threshold < 1 or threshold > 100:
        return GateResult(ok=False, gate="mutation", summary=f"invalid-threshold:{threshold}")
    if getattr(args, "auto_stamp", False) and threshold < 70:
        return GateResult(ok=False, gate="mutation", summary=f"threshold-below-security-floor:{threshold}<70")
    state_dir = ctx.branch_state_dir
    if getattr(args, "reset_rounds", False):
        with state_mod.locked_state_file(state_dir, "mutation"):
            _write_rounds_state(state_dir, ctx.branch, {"completedRounds": 0, "consecutiveErrors": 0, "circuitBreakerTripped": False}, "reset")
        return GateResult(ok=True, gate="mutation", summary="rounds-reset")
    if getattr(args, "dry_run", False):
        base_data, base_why = _resolve_baseline(ctx.workspace, state_dir, ctx.branch)
        res = _execute_mutation_plan(args, ctx, float(threshold), base_data, base_why)
        res.pop("fileResults", None)
        # Nothing to mutate (or an LLM-only plan) is not a failed dry run; mirrors the non-dry-run gate outcome.
        ok_dry = res.get("status") in ("dry_run", "skipped", "needs_llm")
        return GateResult(ok=ok_dry, gate="mutation", summary=f"dry-run status={res.get('status')} runKind={res.get('runKind', 'n/a')}", details=[str(res.get("reason") or "")] if not ok_dry else [], data=res)
    if state_mod.get_head_oid(ctx.workspace) == "UNBORN":
        return GateResult(ok=False, gate="mutation", summary="unborn-head")
    if (state_mod.read_json_file(state_dir / "track.json") or {}).get("class") == "quick_fix":
        return GateResult(ok=True, gate="mutation", summary="exempt track=quick_fix", data={"status": "exempt", "track": "quick_fix"})
    if _has_dirty_code_tree(ctx.workspace):
        return GateResult(ok=False, gate="mutation", summary="dirty-working-tree:commit-before-mutation")

    with state_mod.locked_state_file(state_dir, "mutation"):
        st = _load_rounds_state(state_dir)
        if st["circuitBreakerTripped"]:
            return GateResult(ok=False, gate="mutation", exit_code=EXIT_CIRCUIT_BREAKER, summary=f"circuit-breaker-tripped rounds={st['completedRounds']}/{MAX_MUTATION_ROUNDS} errors={st['consecutiveErrors']}/{MAX_CONSECUTIVE_ERRORS}")
        head_before, prior_stamp = state_mod.get_head_oid(ctx.workspace), state_mod.read_json_file(state_dir / MUTATION_STAMP_FILE)
        b_data, b_why = (None, "llm-report runs are full") if getattr(args, "llm_report", None) else _resolve_baseline(ctx.workspace, state_dir, ctx.branch)
        t0 = time.monotonic()
        res = _execute_mutation_plan(args, ctx, float(threshold), b_data, b_why)
        duration_sec, file_results, status = round(time.monotonic() - t0, 2), res.pop("fileResults", None), str(res.get("status") or "error")
        if status in ("pass", "skipped") and (_has_dirty_code_tree(ctx.workspace) or state_mod.get_head_oid(ctx.workspace) != head_before):
            status, res["status"], res["reason"] = "error", "error", "working tree dirtied or HEAD moved during mutation run"
        survived, tree_sha, stamped, exit_code = (res.get("survived") if isinstance(res.get("survived"), list) else []), state_mod.compute_code_tree_sha(ctx.workspace), False, EXIT_OK
        if status in ("pass", "skipped"):
            st.update(completedRounds=0, consecutiveErrors=0)
            if getattr(args, "auto_stamp", False):
                inc_info = res.get("incremental") if isinstance(res.get("incremental"), dict) else None
                based_on = inc_info.get("basedOn") if inc_info else None
                prev_chain = (prior_stamp.get("chain") if isinstance(prior_stamp, dict) and isinstance(prior_stamp.get("chain"), list) else []) if based_on else []
                stamp: dict[str, Any] = {
                    "schemaVersion": MUTATION_SCHEMA_VERSION, "verdict": "PASS", "status": status, "codeTreeSha": tree_sha, "headOid": head_before,
                    "score": 100.0 if status == "skipped" else res.get("score"), "rawScore": res.get("score"), "threshold": threshold,
                    "tool": res.get("tool"), "mode": res.get("mode"), "reason": str(res.get("reason") or ""), "survivedCount": len(survived),
                    "branch": ctx.branch, "runKind": res.get("runKind") or "full", "basedOn": based_on, "chain": (prev_chain + [based_on])[-MAX_MUTATION_CHAIN:] if based_on else [],
                    "fullReason": str(res.get("fullReason") or ""), "configHash": str(res.get("configHash") or ""), "mutatedFiles": list(res.get("mutatedFiles") or []),
                    "carriedFiles": list((inc_info or {}).get("carriedFiles") or []), "incremental": inc_info, "durationSec": duration_sec, "timestamp": state_mod.utc_now_iso(),
                    **({"fileResults": file_results} if isinstance(file_results, list) else {}),
                }
                v_ok, v_err = validate_stamp_payload("mutation", stamp)
                if not v_ok:
                    raise ValueError(v_err)
                state_mod.atomic_write_json(state_dir, MUTATION_STAMP_FILE, stamp)
                stamped = True
        elif status == "fail":
            st["completedRounds"], st["consecutiveErrors"] = st["completedRounds"] + 1, 0
            st["circuitBreakerTripped"] = st["completedRounds"] >= MAX_MUTATION_ROUNDS
            exit_code = EXIT_CIRCUIT_BREAKER if st["circuitBreakerTripped"] else EXIT_FAIL
        elif status == "error" and res.get("errorKind") != "config":
            st["consecutiveErrors"] += 1
            st["circuitBreakerTripped"] = st["consecutiveErrors"] >= MAX_CONSECUTIVE_ERRORS
            exit_code = EXIT_CIRCUIT_BREAKER if st["circuitBreakerTripped"] else EXIT_FAIL
        elif status == "error":
            exit_code = EXIT_FAIL
        _write_rounds_state(state_dir, ctx.branch, st, status)

    with contextlib.suppress(Exception):
        state_mod.append_metric(ctx.main_project_root, "mutation_efficiency", {
            "mode": str(res.get("runKind") or res.get("mode") or status), "totalUnits": int(res.get("totalUnits", 0)),
            "executedUnits": int(res.get("executedUnits", 0)), "score": 100.0 if status == "skipped" else (res.get("score") if res.get("score") is not None else 0.0),
            "verdict": status, "branch": ctx.branch, "tool": res.get("tool"), "survivedCount": len(survived),
            "survived": [{k: s.get(k) for k in ("file", "line", "mutator")} for s in survived[:20] if isinstance(s, dict)],
            "circuitBreakerTripped": st["circuitBreakerTripped"], "durationSec": duration_sec,
        })
    ok_gate = status in ("pass", "skipped", "needs_llm")
    details = ([] if ok_gate else ([str(res["reason"])] if res.get("reason") else []) + parsers.format_survivor_table(survived, limit=15))
    return GateResult(ok=ok_gate, gate="mutation", summary=f"status={status} score={res.get('score')} threshold={threshold} runKind={res.get('runKind', 'n/a')} stamped={stamped}", exit_code=exit_code, details=details, data=dict(res, stamped=stamped, circuitBreakerTripped=st["circuitBreakerTripped"], durationSec=duration_sec))
