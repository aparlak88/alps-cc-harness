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
    Returns (returncode|None, timed_out, combined stdout+stderr)."""
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, errors="replace", start_new_session=True)
    try:
        out, _ = p.communicate(timeout=max(1, timeout))
        return p.returncode, False, out or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        out, _ = p.communicate()
        return None, True, out or ""


def tail_lines(text, n=25):
    lines = [ln[:300] for ln in (text or "").strip().splitlines()]
    return lines[-n:]


def solution_files(directory):
    return sorted(os.path.basename(p) for pat in ("*.slnx", "*.sln")
                  for p in glob.glob(os.path.join(directory, pat)))


def _int_field(prof, key, default):
    v = prof.get(key, default)
    if v is None:
        return None, None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None, "'%s' must be a positive number of seconds" % key
    return int(v), None


def config_error(res, args, reason, **kw):
    """Validation problem found before any tool process started: does not count towards the
    stamp-gate consecutive-error circuit breaker (errorKind=config)."""
    res.update(status="error", mode="error", reason=reason, errorKind="config", **kw)
    return finish(res, args, 2)


def _rel(path, start):
    return os.path.relpath(path, start).replace(os.sep, "/")


def unit_spec(root, prof, g, idx, u, exclude):
    """Command, working directory and log path of one run unit. cwd is the project directory
    ("project", default) or the root ("root"); every path is made relative to that cwd (the
    harness-generated paths may contain '..')."""
    cwd = root if prof.get("unitCwd", "project") == "root" else os.path.join(root, os.path.dirname(u["project"]))
    unit_out = "%s/%s/%d-%s" % (prof["outputDir"], g["name"], idx, re.sub(
        r"[^A-Za-z0-9._-]", "_", os.path.splitext(os.path.basename(u["project"]))[0]))
    cmd = render_command(prof["groupRun"], u["mutate"], exclude=exclude,
                         project=_rel(os.path.join(root, u["project"]), cwd),
                         test_projects=[_rel(os.path.join(root, t), cwd) for t in g["testProjects"]],
                         output=_rel(os.path.join(root, unit_out), cwd))
    return {"cwd": cwd, "command": cmd, "outputDir": unit_out, "log": unit_out + "/stryker.log"}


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
    if not err and prof.get("unitCwd", "project") not in ("project", "root"):
        err = "'unitCwd' must be \"project\" or \"root\""
    if err:
        return config_error(res, args, err)
    pl = groups_mod.plan(root, prof, rel_files)
    if "error" in pl:
        return config_error(res, args, pl["error"])
    res["skippedProjects"] = pl["skippedProjects"]
    res["unmappedFiles"] = pl["unmappedFiles"]
    exclude = prof.get("exclude") if isinstance(prof.get("exclude"), list) else []
    allowed = prof.get("allowedExitCodes", [0, 1])

    # Plan every unit and check the solution context BEFORE any process starts.
    specs = {}
    for g in pl["groups"]:
        for idx, u in enumerate(g["units"], 1):
            sp = unit_spec(root, prof, g, idx, u, exclude)
            sols = solution_files(sp["cwd"])
            if sols:
                where = _rel(sp["cwd"], ws) or "."
                return config_error(
                    res, args,
                    "group %s, project %s: working directory '%s' contains solution file %s, so Stryker switches "
                    "to solution mode and rejects --project/--test-project. Fix: move the solution file out of "
                    "that directory, or set \"unitCwd\" (\"project\" = project directory, \"root\" = override "
                    "root) / \"root\" so the run directory has no .sln/.slnx."
                    % (g["name"], u["project"], where, ", ".join(sols)))
            specs[(g["name"], idx)] = sp

    if getattr(args, "dry_run", False):
        res.update(status="dry_run", mode="dry_run", reason="dry run: nothing was executed",
                   timeout=None, groups=[
                       {"name": g["name"], "projects": g["projects"], "testProjects": g["testProjects"],
                        "reason": g["reason"], "status": "run" if g["units"] else "skipped",
                        "units": [dict(project=u["project"], files=u["files"],
                                       cwd=_rel(specs[(g["name"], i)]["cwd"], ws) or ".",
                                       command=specs[(g["name"], i)]["command"],
                                       log=_rel(os.path.join(root, specs[(g["name"], i)]["log"]), ws))
                                  for i, u in enumerate(g["units"], 1)]}
                       for g in pl["groups"]],
                   totalTimeout=total_timeout, groupTimeout=group_timeout)
        return finish(res, args, 0)

    cleanup_candidates = [p for p in (prof.get("cleanupPaths") or [])
                          if isinstance(p, str) and p and not os.path.exists(os.path.join(root, p))]
    clean_stale_reports(root, prof["report"])
    started = time.monotonic()
    summaries, results = [], []
    res["toolRan"] = False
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
                sp = specs[(g["name"], idx)]
                res["toolRan"] = True
                code, timed_out, output = run_proc(sp["command"], sp["cwd"],
                                                   min(remaining_total, remaining_group))
                log_abs = os.path.join(root, sp["log"])
                try:
                    os.makedirs(os.path.dirname(log_abs), exist_ok=True)
                    with open(log_abs, "w") as fh:
                        fh.write("$ (cwd: %s)\n$ %s\n\n%s" % (sp["cwd"], sp["command"], output))
                except OSError:
                    pass
                fail = None
                if timed_out:
                    which = "group timeout (%ss)" % group_timeout if (
                        group_timeout and remaining_group <= remaining_total) else "total timeout (%ss)" % total_timeout
                    fail = "%s exceeded while mutating %s" % (which, u["project"])
                elif code not in allowed:
                    fail = "mutation tool crashed with exit code %s on %s (allowed: %s)" % (
                        code, u["project"], allowed)
                else:
                    rep = resolve_report_path(root, sp["outputDir"] + prof["report"][len(out_dir):])
                    if not rep:
                        fail = "report not produced for %s: %s/**" % (u["project"], sp["outputDir"])
                    else:
                        try:
                            with open(rep) as fh:
                                parsed = parsers.parse(prof["parser"], fh.read())
                        except OSError as e:
                            parsed = {"error": "report not readable: %s" % e}
                        if "error" in parsed:
                            fail = "%s: %s" % (u["project"], parsed["error"])
                if fail:
                    # Keep the log for diagnosis outside the work tree: leftover files under
                    # StrykerOutput would make the next gate run refuse a "dirty" tree.
                    kept = os.path.join(ws, ".harness", "mutation-logs", g["name"],
                                        os.path.basename(sp["outputDir"]) + ".log")
                    try:
                        os.makedirs(os.path.dirname(kept), exist_ok=True)
                        shutil.copyfile(log_abs, kept)
                    except OSError:
                        kept = log_abs
                    gr.update(status="error", reason=fail, logFile=_rel(kept, ws), logTail=tail_lines(output))
                    break
                if parsed.get("no_mutants"):
                    continue
                gr["killed"] += parsed["killed"]
                gr["timeout"] += parsed["timeout"]
                gr["survived"].extend(parsed["survived"])
            summ["durationSec"] = round(time.monotonic() - g_start, 2)
            summ["status"] = gr["status"]
            summ["reason"] = gr.get("reason", "")
            if gr["status"] == "error":
                summ["logFile"], summ["logTail"] = gr.get("logFile"), gr.get("logTail", [])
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
        parts = []
        for s in failed:
            parts.append("%s: %s" % (s["name"], s["reason"]))
            if s.get("logTail"):
                parts.append("[last %d lines of %s]\n%s" % (len(s["logTail"]), s["logFile"],
                                                            "\n".join(s["logTail"])))
        res.update(status="error", mode="error", score=None, partialScore=m["score"],
                   reason="group(s) failed: " + "; ".join(parts))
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
    ap.add_argument("--dry-run", action="store_true",
                    help="validate config and print groups/units/commands/cwd; run nothing")
    args = ap.parse_args(argv)
    if not (1 <= args.threshold <= 100):
        return finish(
            base_result(args, status="error", mode="error", errorKind="config",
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
            res.update(status="error", mode="error", reason=prof["_error"], errorKind="config")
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
            base_result(args, status="error", mode="error", reason=prof["_error"], changedFiles=files,
                        errorKind="config"),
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
                                changedFiles=files, uncoveredFiles=uncovered, errorKind="config"),
                    args,
                    2,
                )
            try:
                chk_ok = True if args.dry_run else subprocess.run(
                    prof.get("check", "true"), shell=True, cwd=prof["_root"],
                    capture_output=True, text=True, timeout=30).returncode == 0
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
    rel_files = workdir_relative(ws, root, tool_files)
    if args.dry_run:
        sol_d, sol_err_d = find_solution(root, prof)
        if sol_err_d and "{solution" in prof["run"]:
            return finish(base_result(args, status="error", mode="error", reason=sol_err_d,
                                      changedFiles=tool_files, errorKind="config"), args, 2)
        excl = prof.get("exclude") if isinstance(prof.get("exclude"), list) else []
        return finish(base_result(
            args, status="dry_run", mode="dry_run", tool=prof["id"], changedFiles=tool_files,
            reason="dry run: nothing was executed",
            units=[{"cwd": os.path.relpath(root, ws).replace(os.sep, "/"),
                    "command": render_command(prof["run"], rel_files, solution=sol_d, exclude=excl)}]), args, 0)
    cleanup_candidates = [
        p for p in (prof.get("cleanupPaths") or [])
        if isinstance(p, str) and p and not os.path.exists(os.path.join(root, p))
    ]
    clean_stale_reports(root, report_pattern)
    solution, sol_err = find_solution(root, prof)
    if sol_err and "{solution" in prof["run"]:
        return finish(base_result(args, status="error", mode="error", reason=sol_err,
                                  changedFiles=tool_files, errorKind="config"), args, 2)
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
