#!/usr/bin/env python3
"""Mutation groups for .NET (dotnet-stryker): project selection, trivial-project heuristic,
group planning and report merging. Pure logic; process execution lives in run.py."""
import glob
import os
import re

SKIP_DIRS = {"bin", "obj", "node_modules", ".git"}
NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
GROUP_KEYS = ("groups", "projects", "excludeProjects", "skipTrivialProjects")


def grouping_enabled(prof):
    """Groups mode is opt-in; without any of these fields the 1.0.3 behaviour is unchanged."""
    return bool(prof.get("groups")) or bool(prof.get("projects")) \
        or bool(prof.get("excludeProjects")) or prof.get("skipTrivialProjects") is True


def _posix(p):
    return p.replace(os.sep, "/")


def _str_list(value, label):
    if value is None:
        return [], None
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        return None, "%s must be a list of non-empty strings" % label
    for x in value:
        if os.path.isabs(x) or ".." in x.replace("\\", "/").split("/"):
            return None, "%s entry must be relative to the working directory without '..': %s" % (label, x)
    return [x.strip().replace("\\", "/").lstrip("./") if x.startswith("./") else x.strip().replace("\\", "/")
            for x in value], None


def expand(root, patterns):
    """Glob patterns (relative to root, `**` supported) -> sorted unique root-relative files."""
    out = set()
    real_root = os.path.realpath(root)
    for pat in patterns:
        for p in glob.glob(os.path.join(root, pat), recursive=True):
            if os.path.isfile(p):
                real = os.path.realpath(p)
                if real != real_root and not real.startswith(real_root + os.sep):
                    raise ValueError("path resolves outside the working directory (symlink?): %s" % pat)
                out.add(_posix(os.path.relpath(p, root)))
    return sorted(out)


def all_csproj(root):
    res = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith("."))
        for f in sorted(files):
            if f.endswith(".csproj"):
                res.append(_posix(os.path.relpath(os.path.join(d, f), root)))
    return res


def owner_projects(root, rel):
    """.csproj file(s) (root-relative) of the nearest project directory above ``rel`` (a file that
    may no longer exist). Empty when no project owns it."""
    by_dir = {}
    for p in all_csproj(root):
        by_dir.setdefault(os.path.dirname(p), []).append(p)
    d = os.path.dirname(rel)
    while True:
        if d in by_dir:
            return by_dir[d]
        if not d:
            return []
        d = os.path.dirname(d)


def _is_test_path(rel):
    return any(seg.lower() in ("test", "tests") for seg in rel.split("/")[:-1])


# ---------------------------------------------------------------- trivial-project heuristic
_LIT = (r"(?:\"S\"|'C'|-?\d[\w.]*|true|false|null|default|string\.Empty"
        r"|(?:typeof|nameof)\([\w.<>,\s?]*\))")
_MODS = r"(?:(?:public|internal|private|protected|static|sealed|abstract|partial|readonly|unsafe|file|new|ref)\s+)*"
_TYPE_START = re.compile(r"^" + _MODS + r"(?:class|struct|interface|record(?:\s+(?:class|struct))?|enum|namespace)\b")
_ACC = r"(?:(?:private|protected|internal)\s+)*(?:get|set|init)\s*(?:;|=>\s*%s\s*;|\{\s*(?:return\s+%s\s*;)?\s*\})" % (_LIT, _LIT)
_ACC_BODY = re.compile(r"(?:%s\s*)+" % _ACC)
_EXPR_LIT = re.compile(r"^[\w<>\[\],.?\s]+?\s*(?:\([^()]*\))?\s*=>\s*%s$" % _LIT)
_FIELD = re.compile(r"^(?:[\w<>\[\],.?]+\s+)+\w+(?:\s*=\s*%s)?$" % _LIT)
_SIGNATURE = re.compile(r"^(?:[\w<>\[\],.?]+\s+)+\w+(?:<[^>]*>)?\([^()]*\)(?:\s+where\s+.+)?$")
_INITIALISER_LIT = re.compile(r"^=\s*%s$" % _LIT)
_DIRECTIVE = re.compile(r"^(?:global\s+)?(?:using|extern)\b")


def _string_start(src, i):
    """Index of the opening quote if a (prefixed) string literal starts at i, else -1."""
    j = i
    while j < len(src) and src[j] in "@$" and j - i < 3:
        j += 1
    return j if j < len(src) and src[j] == '"' else -1


def _lex(src):
    """Remove comments/preprocessor lines, replace string/char literals by "S"/'C'.
    Returns None for constructs it does not understand (raw strings)."""
    src = re.sub(r"(?m)^[ \t]*#.*$", "", src)
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        two = src[i:i + 2]
        if two == "//":
            while i < n and src[i] != "\n":
                i += 1
        elif two == "/*":
            j = src.find("*/", i + 2)
            if j < 0:
                return None
            i = j + 2
        elif src.startswith('"""', i):
            return None
        elif c in '@$"' and _string_start(src, i) >= 0:
            j = _string_start(src, i)
            verbatim = "@" in src[i:j]
            i = j + 1  # past opening quote
            while i < n:
                if verbatim and src[i] == '"' and src[i + 1:i + 2] == '"':
                    i += 2
                elif not verbatim and src[i] == "\\":
                    i += 2
                elif src[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            out.append('"S"')
        elif c == "'":
            i += 1
            while i < n and src[i] != "'":
                i += 2 if src[i] == "\\" else 1
            i += 1
            out.append("'C'")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _strip_attrs(text):
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\[[^\[\]]*\]", " ", text)
    return text


def _norm(s):
    return re.sub(r"\s+", " ", s).strip()


def _matching(text, open_idx):
    depth = 0
    for k in range(open_idx, len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def file_triviality(src):
    """(True, '') when the file only declares things; else (False, reason). Conservative:
    anything not recognised counts as real code."""
    text = _lex(src)
    if text is None:
        return False, "unsupported syntax"
    text = _strip_attrs(text)
    stack = []  # 'type' | 'interface' | 'ns'
    buf = []
    i, n = 0, len(text)

    def top():
        return stack[-1] if stack else None

    def flush_statement(stmt):
        s = _norm(stmt)
        if not s or _DIRECTIVE.match(s) or _TYPE_START.match(s):
            return None
        if _INITIALISER_LIT.match(s):
            return None
        if top() in ("type", "interface"):
            if _EXPR_LIT.match(s) or _FIELD.match(s) or _SIGNATURE.match(s):
                return None
        return "statement: %s" % s[:60]

    while i < n:
        c = text[i]
        if c == ";":
            why = flush_statement("".join(buf))
            if why:
                return False, why
            buf = []
        elif c == "{":
            hdr = _norm("".join(buf))
            buf = []
            m = _TYPE_START.match(hdr)
            if m:
                kw = m.group(0).split()[-1]
                if kw == "enum":
                    end = _matching(text, i)
                    if end < 0:
                        return False, "unbalanced braces"
                    i = end
                elif kw == "namespace":
                    stack.append("ns")
                else:
                    stack.append("interface" if kw == "interface" else "type")
            else:
                if top() not in ("type", "interface") or "=" in hdr:
                    return False, "block outside type body or initialiser: %s" % hdr[:60]
                end = _matching(text, i)
                if end < 0:
                    return False, "unbalanced braces"
                body = _norm(text[i + 1:end])
                if body and not _ACC_BODY.fullmatch(body):
                    return False, "member with logic: %s" % hdr[:60]
                i = end
                # an initialiser may follow the accessor block ("{ get; } = 1;"): keep buffer clean
        elif c == "}":
            if _norm("".join(buf)):
                return False, "statement without terminator"
            if not stack:
                return False, "unbalanced braces"
            stack.pop()
            buf = []
        else:
            buf.append(c)
        i += 1
    if stack or _norm("".join(buf)):
        return False, "unbalanced or trailing code"
    return True, ""


def project_triviality(root, csproj_rel):
    """(trivial?, reason). Trivial = no .cs at all, or only declarations / constant members."""
    pdir = os.path.dirname(os.path.join(root, csproj_rel))
    cs = []
    for d, dirs, files in os.walk(pdir):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            low = f.lower()
            if low.endswith((".razor", ".cshtml", ".fs", ".vb")):
                return False, "contains %s files" % os.path.splitext(f)[1]
            if low.endswith(".cs"):
                cs.append(os.path.join(d, f))
    if not cs:
        return True, "no .cs files"
    for path in cs:
        try:
            with open(path, encoding="utf-8-sig") as fh:
                ok, why = file_triviality(fh.read())
        except (OSError, UnicodeDecodeError):
            return False, "unreadable file %s" % os.path.basename(path)
        if not ok:
            return False, "%s: %s" % (os.path.basename(path), why)
    return True, "only declarations / constant members in %d file(s)" % len(cs)


# ---------------------------------------------------------------------------- planning
def plan(root, prof, rel_files):
    try:
        return _plan(root, prof, rel_files)
    except ValueError as exc:
        return {"error": str(exc)}


def _plan(root, prof, rel_files):
    """Build the run plan. Returns {"error": str} on invalid config, else
    {groups:[{name,projects,testProjects,units,reason}], skippedProjects, unmappedFiles}."""
    inc, err = _str_list(prof.get("projects"), "'projects'")
    if err:
        return {"error": err}
    exc, err = _str_list(prof.get("excludeProjects"), "'excludeProjects'")
    if err:
        return {"error": err}
    top_tests, err = _str_list(prof.get("testProjects"), "'testProjects'")
    if err:
        return {"error": err}
    skip_trivial = prof.get("skipTrivialProjects") is True
    if prof.get("skipTrivialProjects") not in (None, True, False):
        return {"error": "'skipTrivialProjects' must be true or false"}

    raw_groups = prof.get("groups")
    csprojs = all_csproj(root)
    if raw_groups is None:
        sel = expand(root, inc) if inc else [p for p in csprojs if not _is_test_path(p)]
        if inc and not sel:
            return {"error": "'projects' matched no .csproj under %s" % root}
        raw_groups = [{"name": "default", "projects": None, "_resolved": sel, "testProjects": None}]
    elif not isinstance(raw_groups, list) or not raw_groups:
        return {"error": "'groups' must be a non-empty list"}

    inc_set = set(expand(root, inc)) if inc else None
    exc_set = set(expand(root, exc)) if exc else set()
    dirs_to_projects = {}
    for p in csprojs:
        dirs_to_projects.setdefault(os.path.dirname(p), []).append(p)

    def owner(rel):
        d = os.path.dirname(rel)
        while True:
            if d in dirs_to_projects:
                return dirs_to_projects[d]
            if not d:
                return []
            d = os.path.dirname(d)

    triv_cache = {}

    def trivial(p):
        if p not in triv_cache:
            triv_cache[p] = project_triviality(root, p)
        return triv_cache[p]

    groups, skipped, seen_names = [], [], set()
    claimed = set()  # files covered by at least one group project
    for g in raw_groups:
        if not isinstance(g, dict):
            return {"error": "each group must be an object"}
        name = g.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            return {"error": "group 'name' must match [A-Za-z0-9._-]+ (got %r)" % (name,)}
        if name in seen_names:
            return {"error": "duplicate group name: %s" % name}
        seen_names.add(name)
        if "_resolved" in g:
            resolved = list(g["_resolved"])
        else:
            pats, err = _str_list(g.get("projects"), "group %s 'projects'" % name)
            if err or not pats:
                return {"error": err or "group %s needs a non-empty 'projects' list" % name}
            resolved = [p for p in expand(root, pats) if p.endswith(".csproj")]
            if not resolved:
                return {"error": "group %s: 'projects' matched no .csproj" % name}
        tests, err = _str_list(g.get("testProjects"), "group %s 'testProjects'" % name)
        if err:
            return {"error": err}
        tests = tests or top_tests
        if not tests:
            return {"error": "group %s has no 'testProjects' (set it on the group or at top level)" % name}
        tests_resolved = [t for t in expand(root, tests) if t.endswith(".csproj")]
        if not tests_resolved:
            return {"error": "group %s: 'testProjects' matched no .csproj" % name}
        kept = []
        for p in resolved:
            if inc_set is not None and "_resolved" not in g and p not in inc_set:
                skipped.append({"project": p, "group": name, "reason": "not in top-level 'projects'"})
            elif p in exc_set:
                skipped.append({"project": p, "group": name, "reason": "matched 'excludeProjects'"})
            elif skip_trivial and trivial(p)[0]:
                skipped.append({"project": p, "group": name, "reason": "trivial: " + trivial(p)[1]})
            else:
                kept.append(p)
        units = []
        for p in kept:
            pdir = os.path.dirname(p)
            mine = []
            for f in rel_files:
                if p in owner(f):
                    mine.append(f)
                    claimed.add(f)
            if mine:
                prefix = pdir + "/" if pdir else ""
                units.append({"project": p, "files": mine,
                              "mutate": ["**/" + (f[len(prefix):] if f.startswith(prefix) else f) for f in mine]})
        entry = {"name": name, "projects": kept, "testProjects": tests_resolved, "units": units, "reason": ""}
        if not kept:
            entry["reason"] = "all projects skipped (trivial/excluded)"
        elif not units:
            entry["reason"] = "no changed files in group projects"
        groups.append(entry)

    unmapped = []
    skipped_by_project = {s["project"]: s["reason"] for s in skipped}
    for f in rel_files:
        if f in claimed:
            continue
        owners = owner(f)
        why = next((skipped_by_project[p] for p in owners if p in skipped_by_project), None)
        unmapped.append({"file": f, "reason": why or ("no project" if not owners else "project not in any group")})
    return {"groups": groups, "skippedProjects": skipped, "unmappedFiles": unmapped}


# ------------------------------------------------------------------------------- merging
def merge(group_results):
    """Weighted merge: score = (sum killed + sum timeout) / sum relevant mutants.
    group_results: [{name, status, killed, timeout, survived:[...]}]; only status ok counts."""
    killed = timeout = 0
    survived = []
    for g in group_results:
        if g.get("status") != "ok":
            continue
        killed += g["killed"]
        timeout += g["timeout"]
        for s in g["survived"]:
            survived.append(dict(s, group=g["name"]))
    total = killed + timeout + len(survived)
    score = None
    if total:
        score = round(100.0 * (killed + timeout) / total, 2)
        if score == int(score):
            score = int(score)
    return {"killed": killed, "timeout": timeout, "survived": survived, "total": total, "score": score}
