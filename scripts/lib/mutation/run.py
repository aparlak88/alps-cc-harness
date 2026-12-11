#!/usr/bin/env python3
"""Language-agnostic mutation gate runner. See --help."""
import argparse
import datetime
import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detect as detect_mod  # noqa: E402
import groups as groups_mod  # noqa: E402
import parsers  # noqa: E402

SRC_EXT = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".cs", ".kt", ".kts", ".java",
    ".swift", ".py", ".go", ".rs",
    ".rb", ".php", ".dart", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".scala", ".ex", ".exs", ".sh", ".bash", ".zsh",
)
TEST_DIRS = ("/test/", "/tests/", "/__tests__/", "/androidtest/", "/uitests/")
TEST_NAME_MARKERS = (".test.", ".spec.", "_test.", "_spec.")


def is_source(path):
    norm = "/" + path.replace("\\", "/")
    low = norm.lower()
    if not low.endswith(SRC_EXT):
        return False
    if "/node_modules/" in low or any(d in low for d in TEST_DIRS):
        return False
    base_orig = norm.rsplit("/", 1)[-1]
    base_low = base_orig.lower()
    if base_low.startswith("test_") or any(m in base_low for m in TEST_NAME_MARKERS):
        return False
    stem_orig = base_orig.rsplit(".", 1)[0]
    return not stem_orig.endswith(("Test", "Tests", "Spec"))


def changed_files(ws, base):
    r = subprocess.run(["git", "-c", "core.quotePath=false", "diff", "--name-only", "%s...HEAD" % base], cwd=ws,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, (r.stderr or "git diff failed").strip()
    files = [f for f in r.stdout.splitlines() if f and is_source(f)
             and os.path.isfile(os.path.join(ws, f))]
    return files, ""


def filter_profile_files(ws, files, prof):
    root_abs = os.path.abspath(prof["_root"])
    ws_abs = os.path.abspath(ws)
    in_root = []
    for f in files:
        f_abs = os.path.abspath(os.path.join(ws_abs, f))
        if f_abs == root_abs or f_abs.startswith(root_abs + os.sep):
            in_root.append(f)
    exts = prof.get("extensions")
    if not isinstance(exts, list) or not exts:
        return in_root
    ext_tuple = tuple(str(e).lower() for e in exts if isinstance(e, str) and e)
    if not ext_tuple:
        return in_root
    return [f for f in in_root if f.lower().endswith(ext_tuple)]


def finish(res, args, code):
    res.setdefault("generatedAt", datetime.datetime.now(datetime.timezone.utc)
                   .strftime("%Y-%m-%dT%H:%M:%SZ"))
    out = json.dumps(res, indent=2)
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w") as f:
            f.write(out + "\n")
    print(out)
    return code


def base_result(args, **kw):
    r = {"status": "skipped", "score": None, "threshold": args.threshold, "tool": None,
         "mode": "skipped", "survived": [], "reason": ""}
    r.update(kw)
    return r


def judge(res, parsed, args):
    if "error" in parsed:
        res.update(status="error", reason=parsed["error"], tool=parsed.get("tool"))
        return 2
    if parsed.get("no_mutants"):
        res.update(status="skipped", mode="skipped", score=None, tool=parsed.get("tool"),
                   survived=[], killed=0, timeout=0,
                   reason="no mutatable code in changed files (0 mutants)")
        return 0
    res.update(score=parsed["score"], tool=parsed["tool"], mode=parsed["mode"],
               survived=parsed["survived"], killed=parsed["killed"], timeout=parsed["timeout"])
    ok = parsed["score"] >= args.threshold
    res["status"] = "pass" if ok else "fail"
    res["reason"] = "score %.2f %s threshold %s" % (parsed["score"], ">=" if ok else "<",
                                                    args.threshold)
    return 0 if ok else 1


_PLACEHOLDER_RE = re.compile(
    r"\{changed_files_space\}|\{changed_files\}|\{repeat:([^}]+)\}"
    r"|\{solution(?::([^}]+))?\}|\{exclude:([^}]+)\}"
    r"|\{project:([^}]+)\}|\{test_project:([^}]+)\}|\{output\}")
DEFAULT_EXCLUDE = ()


def workdir_relative(ws, root, files):
    """Repo-relative paths -> paths relative to the tool working directory `root`;
    files outside `root` are dropped."""
    root_abs = os.path.abspath(root)
    out = []
    for f in files:
        f_abs = os.path.abspath(os.path.join(ws, f))
        if f_abs == root_abs or f_abs.startswith(root_abs + os.sep):
            out.append(os.path.relpath(f_abs, root_abs))
    return out


def find_solution(root, prof):
    """Solution file (.slnx/.sln) of the working directory: override `solution` field,
    else the single match. Returns (name|None, error|None)."""
    explicit = prof.get("solution")
    if isinstance(explicit, str) and explicit.strip():
        return explicit, None
    names = sorted(os.path.basename(p) for pat in ("*.slnx", "*.sln")
                   for p in glob.glob(os.path.join(root, pat)))
    if len(names) > 1:
        return None, ("multiple solution files in %s (%s); set \"solution\" in .harness/mutation.json"
                      % (root, ", ".join(names)))
    return (names[0] if names else None), None


def render_command(template, rel_files, solution=None, exclude=None, project=None,
                   test_projects=None, output=None):
    quoted = [shlex.quote(f) for f in rel_files]
    exclude = list(exclude or DEFAULT_EXCLUDE)
    joined_comma = shlex.quote(",".join(rel_files))
    joined_space = " ".join(quoted)

    def _replace(match):
        tok = match.group(0)
        if tok == "{changed_files}":
            return joined_comma
        if tok == "{changed_files_space}":
            return joined_space
        if tok.startswith("{solution"):
            if not solution:
                return ""
            flag = (match.group(2) or "").strip()
            return ("%s %s" % (flag, shlex.quote(solution))) if flag else shlex.quote(solution)
        if tok.startswith("{project:"):
            return "%s %s" % (match.group(4).strip(), shlex.quote(project)) if project else ""
        if tok.startswith("{test_project:"):
            flag = match.group(5).strip()
            return " ".join("%s %s" % (flag, shlex.quote(t)) for t in (test_projects or []))
        if tok == "{output}":
            return shlex.quote(output or "")
        if tok.startswith("{exclude:"):
            flag = match.group(3).strip()
            return " ".join("%s %s" % (flag, shlex.quote(str(x))) for x in exclude)
        flag = match.group(1).strip()
        return " ".join("%s %s" % (flag, q) for q in quoted)

    return _PLACEHOLDER_RE.sub(_replace, template)


def run_proc(cmd, cwd, timeout):
    """Run one shell command; on timeout kill its whole process group (no stray Stryker).
    Returns (returncode|None, timed_out)."""
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True)
    try:
        p.communicate(timeout=max(1, timeout))
        return p.returncode, False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        return None, True


def _int_field(prof, key, default):
    v = prof.get(key, default)
    if v is None:
        return None, None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None, "'%s' must be a positive number of seconds" % key
    return int(v), None


def run_groups(args, prof, ws, root, files, tool_files):
    """Sequential group runs (one Stryker process at a time), weighted report merge."""
    res = base_result(args, mode="tool", tool=prof["id"], changedFiles=tool_files)
    rel_files = workdir_relative(ws, root, tool_files)
    total_timeout, err = _int_field(prof, "timeout", 1800)
    group_timeout, err2 = _int_field(prof, "groupTimeout", None)
    err = err or err2
    template, out_dir = prof.get("groupRun"), prof.get("outputDir")
    if not err and not (isinstance(template, str) and template.strip() and isinstance(out_dir, str)
                        and out_dir.strip() and prof["report"].startswith(out_dir + "/")):
        err = ("groups need profile fields 'groupRun' and 'outputDir' (report must live under outputDir); "
               "use \"profile\": \"dotnet-stryker\"")
    if err:
        res.update(status="error", mode="error", reason=err)
        return finish(res, args, 2)
    pl = groups_mod.plan(root, prof, rel_files)
    if "error" in pl:
        res.update(status="error", mode="error", reason=pl["error"])
        return finish(res, args, 2)
    res["skippedProjects"] = pl["skippedProjects"]
    res["unmappedFiles"] = pl["unmappedFiles"]
    cleanup_candidates = [p for p in (prof.get("cleanupPaths") or [])
                          if isinstance(p, str) and p and not os.path.exists(os.path.join(root, p))]
    clean_stale_reports(root, prof["report"])
    exclude = prof.get("exclude") if isinstance(prof.get("exclude"), list) else []
    allowed = prof.get("allowedExitCodes", [0, 1])
    started = time.monotonic()
    summaries, results = [], []
    try:
        for g in pl["groups"]:
            summ = {"name": g["name"], "status": "skipped", "reason": g["reason"], "durationSec": 0,
                    "projects": g["projects"], "testProjects": g["testProjects"],
                    "killed": 0, "survived": 0, "timeout": 0, "score": None}
            summaries.append(summ)
            if not g["units"]:
                continue
            g_start = time.monotonic()
            gr = {"name": g["name"], "status": "ok", "killed": 0, "timeout": 0, "survived": []}
            for idx, u in enumerate(g["units"], 1):
                remaining_total = total_timeout - (time.monotonic() - started)
                remaining_group = (group_timeout - (time.monotonic() - g_start)) if group_timeout else remaining_total
                if remaining_total <= 0:
                    gr.update(status="error", reason="total timeout (%ds) exhausted before this group ran"
                              % total_timeout)
                    break
                unit_out = "%s/%s/%d-%s" % (out_dir, g["name"], idx, re.sub(
                    r"[^A-Za-z0-9._-]", "_", os.path.splitext(os.path.basename(u["project"]))[0]))
                cmd = render_command(template, u["mutate"], exclude=exclude, project=u["project"],
                                     test_projects=g["testProjects"], output=unit_out)
                code, timed_out = run_proc(cmd, root, min(remaining_total, remaining_group))
                if timed_out:
                    which = "group timeout (%ss)" % group_timeout if (
                        group_timeout and remaining_group <= remaining_total) else "total timeout (%ss)" % total_timeout
                    gr.update(status="error", reason="%s exceeded while mutating %s" % (which, u["project"]))
                    break
                if code not in allowed:
                    gr.update(status="error", reason="mutation tool crashed with exit code %s on %s (allowed: %s)"
                              % (code, u["project"], allowed))
                    break
                rep = resolve_report_path(root, unit_out + prof["report"][len(out_dir):])
                if not rep:
                    gr.update(status="error", reason="report not produced for %s: %s/**"
                              % (u["project"], unit_out))
                    break
                try:
                    with open(rep) as fh:
                        parsed = parsers.parse(prof["parser"], fh.read())
                except OSError as e:
                    parsed = {"error": "report not readable: %s" % e}
                if "error" in parsed:
                    gr.update(status="error", reason="%s: %s" % (u["project"], parsed["error"]))
                    break
                if parsed.get("no_mutants"):
                    continue
                gr["killed"] += parsed["killed"]
                gr["timeout"] += parsed["timeout"]
                gr["survived"].extend(parsed["survived"])
            summ["durationSec"] = round(time.monotonic() - g_start, 2)
            summ["status"] = gr["status"]
            summ["reason"] = gr.get("reason", "")
            if gr["status"] == "ok":
                m = groups_mod.merge([gr])
                summ.update(killed=m["killed"], timeout=m["timeout"], survived=len(m["survived"]),
                            score=m["score"])
                if not m["total"]:
                    summ["reason"] = "no mutants (0) in changed files"
            results.append(gr)
    finally:
        clean_stale_reports(root, prof["report"])
        clean_artifact_paths(root, cleanup_candidates)
    res["groups"] = summaries
    failed = [s for s in summaries if s["status"] == "error"]
    m = groups_mod.merge(results)
    res.update(killed=m["killed"], timeout=m["timeout"], survived=m["survived"])
    if failed:
        res.update(status="error", mode="error", score=None, partialScore=m["score"],
                   reason="group(s) failed: " + "; ".join("%s: %s" % (s["name"], s["reason"]) for s in failed))
        return finish(res, args, 2)
    if not m["total"]:
        why = "; ".join("%s: %s" % (s["name"], s["reason"]) for s in summaries if s["reason"])
        res.update(status="skipped", mode="skipped", score=None, killed=0, timeout=0, survived=[],
                   reason="no mutatable code in changed files (0 mutants)" + (" - " + why if why else ""))
        return finish(res, args, 0)
    ok = m["score"] >= args.threshold
    res.update(score=m["score"], status="pass" if ok else "fail",
               reason="weighted score %.2f %s threshold %s (%d/%d mutants over %d group(s))"
               % (m["score"], ">=" if ok else "<", args.threshold, m["killed"] + m["timeout"], m["total"],
                  len([s for s in summaries if s["status"] == "ok"])))
    return finish(res, args, 0 if ok else 1)


def resolve_report_path(root, report_pattern):
    full = os.path.join(root, report_pattern)
    if any(ch in report_pattern for ch in ("*", "?", "[")):
        matches = [p for p in glob.glob(full, recursive=True) if os.path.isfile(p)]
        if not matches:
            return None
        return max(matches, key=os.path.getmtime)
    return full if os.path.isfile(full) else None


def clean_stale_reports(root, report_pattern):
    full = os.path.join(root, report_pattern)
    if any(ch in report_pattern for ch in ("*", "?", "[")):
        for p in glob.glob(full, recursive=True):
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    elif os.path.exists(full):
        try:
            os.remove(full)
        except OSError:
            pass


def clean_artifact_paths(root, paths):
    root_abs = os.path.abspath(root)
    for rel in paths or []:
        if not isinstance(rel, str) or not rel or os.path.isabs(rel):
            continue
        target = os.path.abspath(os.path.join(root_abs, rel))
        if not (target == root_abs or target.startswith(root_abs + os.sep)) or target == root_abs:
            continue
        try:
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target)
            elif os.path.exists(target) or os.path.islink(target):
                os.remove(target)
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mutation gate runner")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--base", default="main")
    ap.add_argument("--threshold", type=float, default=70)
    ap.add_argument("--json-out")
    ap.add_argument("--llm-fallback", action="store_true")
    ap.add_argument("--llm-report")
    args = ap.parse_args(argv)
    if not (1 <= args.threshold <= 100):
        return finish(
            base_result(args, status="error", mode="error",
                        reason="threshold must be between 1 and 100 (got %s)" % args.threshold),
            args,
            2,
        )
    if args.threshold == int(args.threshold):
        args.threshold = int(args.threshold)
    ws = os.path.abspath(args.workspace)

    if args.llm_report:
        res = base_result(args, mode="llm", tool="llm")
        files, err = changed_files(ws, args.base)
        if files is None:
            res.update(status="error", mode="error", reason="cannot compute changed files: " + err)
            return finish(res, args, 2)
        res["changedFiles"] = files
        prof = detect_mod.detect(ws)
        if isinstance(prof, dict) and "_error" in prof:
            res.update(status="error", mode="error", reason=prof["_error"])
            return finish(res, args, 2)
        if prof is not None:
            tool_files_llm = filter_profile_files(ws, files, prof)
            uncovered_llm = [f for f in files if f not in tool_files_llm]
            if tool_files_llm and not uncovered_llm:
                try:
                    chk = subprocess.run(prof.get("check", "true"), shell=True, cwd=prof["_root"],
                                         capture_output=True, text=True, timeout=30)
                    chk_ok = chk.returncode == 0
                except subprocess.TimeoutExpired:
                    chk_ok = False
                if chk_ok:
                    res.update(
                        status="error",
                        reason="real mutation tool is available (%s); --llm-report is only allowed when no tool is installed"
                        % prof["id"],
                    )
                    return finish(res, args, 2)
        try:
            with open(args.llm_report) as f:
                parsed = parsers.parse_llm(f.read())
        except OSError as e:
            parsed = {"error": "cannot read llm report: %s" % e, "tool": "llm"}
        return finish(res, args, judge(res, parsed, args))

    files, err = changed_files(ws, args.base)
    if files is None:
        return finish(
            base_result(args, status="error", mode="error", reason="cannot compute changed files: " + err),
            args,
            2,
        )
    if not files:
        return finish(base_result(args, reason="no changed source files", changedFiles=[]), args, 0)

    prof = detect_mod.detect(ws)
    if isinstance(prof, dict) and "_error" in prof:
        return finish(
            base_result(args, status="error", mode="error", reason=prof["_error"], changedFiles=files),
            args,
            2,
        )
    reason = None
    tool_files = files
    uncovered = []
    if prof is None:
        reason = "no mutation profile matched"
    else:
        tool_files = filter_profile_files(ws, files, prof)
        if not tool_files:
            reason = "no changed files match profile %s extensions" % prof["id"]
        else:
            uncovered = [f for f in files if f not in tool_files]
            if uncovered:
                mixed_reason = "mixed-language branch has files uncovered by profile %s: %s" % (
                    prof["id"], ", ".join(uncovered)
                )
                if args.llm_fallback:
                    res = base_result(args, status="needs_llm", mode="llm", reason=mixed_reason,
                                      changedFiles=files, uncoveredFiles=uncovered, instructions={
                                          "task": "Generate 5-10 targeted mutants (e.g. flip conditionals, "
                                                  "change boundaries, remove calls) in the changed files, "
                                                  "run the relevant tests against each, then write a report.",
                                          "changedFiles": files, "mutantCount": "5-10",
                                          "reportFormat": {"killed": "int", "survived": [
                                              {"file": "path", "line": 1, "mutator": "name"}]},
                                          "ingest": "run.py --workspace DIR --llm-report FILE"})
                    return finish(res, args, 0)
                return finish(
                    base_result(args, status="error", mode="error", reason=mixed_reason,
                                changedFiles=files, uncoveredFiles=uncovered),
                    args,
                    2,
                )
            try:
                chk = subprocess.run(prof.get("check", "true"), shell=True, cwd=prof["_root"],
                                     capture_output=True, text=True, timeout=30)
                chk_ok = chk.returncode == 0
            except subprocess.TimeoutExpired:
                chk_ok = False
            if not chk_ok:
                reason = "tool not available for profile %s (check failed); not installing" % prof["id"]
    if reason:
        if args.llm_fallback:
            res = base_result(args, status="needs_llm", mode="llm", reason=reason,
                              changedFiles=files, instructions={
                                  "task": "Generate 5-10 targeted mutants (e.g. flip conditionals, "
                                          "change boundaries, remove calls) in the changed files, "
                                          "run the relevant tests against each, then write a report.",
                                  "changedFiles": files, "mutantCount": "5-10",
                                  "reportFormat": {"killed": "int", "survived": [
                                      {"file": "path", "line": 1, "mutator": "name"}]},
                                  "ingest": "run.py --workspace DIR --llm-report FILE"})
            return finish(res, args, 0)
        return finish(base_result(args, reason=reason, changedFiles=files), args, 0)

    root = prof["_root"]
    if groups_mod.grouping_enabled(prof):
        return run_groups(args, prof, ws, root, files, tool_files)
    report_pattern = prof["report"]
    cleanup_candidates = [
        p for p in (prof.get("cleanupPaths") or [])
        if isinstance(p, str) and p and not os.path.exists(os.path.join(root, p))
    ]
    clean_stale_reports(root, report_pattern)
    rel_files = workdir_relative(ws, root, tool_files)
    solution, sol_err = find_solution(root, prof)
    if sol_err and "{solution" in prof["run"]:
        return finish(base_result(args, status="error", mode="error", reason=sol_err,
                                  changedFiles=tool_files), args, 2)
    exclude = prof.get("exclude")
    if not isinstance(exclude, list):
        exclude = []
    cmd = render_command(prof["run"], rel_files, solution=solution, exclude=exclude)
    res = base_result(args, mode="tool", tool=prof["id"], changedFiles=tool_files)
    try:
        try:
            proc = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True,
                                  timeout=int(prof.get("timeout", 1800)))
        except subprocess.TimeoutExpired:
            res.update(status="error", reason="mutation tool timed out")
            return finish(res, args, 2)
        allowed_codes = prof.get("allowedExitCodes", [0, 1])
        if proc.returncode not in allowed_codes:
            res.update(
                status="error",
                mode="error",
                reason="mutation tool crashed with unexpected exit code %d (allowed: %s)"
                % (proc.returncode, allowed_codes),
            )
            return finish(res, args, 2)
        report = resolve_report_path(root, report_pattern)
        if not report:
            parsed = {"error": "report not produced: %s" % report_pattern, "tool": prof["id"]}
        else:
            try:
                with open(report) as f:
                    parsed = parsers.parse(
                        prof["parser"],
                        f.read(),
                        changed_files=rel_files if prof.get("filterReportToChanged") else None,
                    )
            except OSError as e:
                parsed = {"error": "report not produced: %s" % e, "tool": prof["id"]}
    finally:
        clean_stale_reports(root, report_pattern)
        clean_artifact_paths(root, cleanup_candidates)
    code = judge(res, parsed, args)
    res["tool"] = prof["id"]
    return finish(res, args, code)


if __name__ == "__main__":
    sys.exit(main())
