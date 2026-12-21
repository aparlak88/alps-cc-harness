"""Language profile discovery, .NET project group planner, and schemaVersion-2 git drift classifier."""
from __future__ import annotations

import glob, hashlib, json, os, re  # noqa: E401
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Union

from harness_lib import normalize_rel_path, state as state_mod

PROFILES_PATH = Path(__file__).resolve().parent / "profiles.json"
SRC_EXT: tuple[str, ...] = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".cs", ".kt", ".kts", ".java", ".swift", ".py",
    ".go", ".rs", ".rb", ".php", ".dart", ".c", ".cc", ".cpp", ".h", ".hpp", ".scala", ".ex", ".exs", ".sh", ".bash", ".zsh",
)
DOC_EXT: tuple[str, ...] = (".md", ".txt", ".rst")
TEST_DIRS: tuple[str, ...] = ("/test/", "/tests/", "/__tests__/", "/androidtest/", "/uitests/")
TEST_NAME_MARKERS: tuple[str, ...] = (".test.", ".spec.", "_test.", "_spec.")
DEFAULT_TEST_PATTERNS: tuple[str, ...] = (
    "**/test/**", "**/tests/**", "**/__tests__/**", "**/androidTest/**", "**/uitests/**",
    "**/*.Tests/**", "**/*.Test/**", "**/*Tests.cs", "**/*Test.cs", "**/*Spec.cs",
    "**/*.test.*", "**/*.spec.*", "**/*_test.*", "**/*_spec.*", "**/test_*",
)
# Tool-generated sources never mutated, whatever the profile (EF/WinForms/resx designers, source generators, protobuf, Dart codegen).
GENERATED_PATTERNS: tuple[str, ...] = (
    "**/*.Designer.cs", "**/*.g.cs", "**/*.g.i.cs", "**/*.generated.cs", "**/*.AssemblyInfo.cs",
    "**/*.pb.go", "**/*_pb2.py", "**/*_pb2_grpc.py", "**/*.g.dart", "**/*.freezed.dart",
)
MAX_CONTENT_CANDIDATES = 8
SKIP_DIRS: frozenset[str] = frozenset({"bin", "obj", "node_modules", ".git", ".harness", ".worktrees", ".agents", ".claude"})
GROUP_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_GLOB_RX_CACHE: dict[str, re.Pattern[str]] = {}
def load_profiles() -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Load consolidated 7-language profile definitions and priority order from profiles.json."""
    raw = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
    profiles = {str(k): dict(v) for k, v in (raw.get("profiles") or {}).items() if isinstance(v, dict)}
    return profiles, [str(x) for x in (raw.get("order") or []) if str(x) in profiles]
def _matches_markers(directory: Path, patterns: Sequence[str]) -> bool:
    return any(not Path(p).is_symlink() for pat in patterns for p in glob.glob(str(directory / pat)))
def _subdirs(workspace: Path) -> list[Path]:
    try:
        return [p for p in sorted(workspace.iterdir(), key=lambda x: x.name) if not p.name.startswith(".") and p.name not in SKIP_DIRS and not p.is_symlink() and p.is_dir()]
    except OSError:
        return []
def _locate_root(workspace: Path, profile: dict[str, Any]) -> tuple[Optional[Path], Optional[dict[str, str]]]:
    pats = [str(x) for x in (profile.get("detect") or []) if isinstance(x, str)]
    if _matches_markers(workspace, pats):
        return workspace, None
    hits = [d for d in _subdirs(workspace) if _matches_markers(d, pats)]
    if len(hits) > 1:
        return None, {"_error": f"profile {profile.get('id', 'custom')} matches multiple directories ({', '.join(h.relative_to(workspace).as_posix() for h in hits)}); set 'root' in .harness/mutation.json"}
    return (hits[0] if hits else None), None
def _resolve_override_root(workspace: Path, merged: dict[str, Any]) -> tuple[Optional[Path], Optional[dict[str, str]]]:
    raw_root = merged.get("root")
    if raw_root is not None:
        if not isinstance(raw_root, str) or not raw_root.strip() or os.path.isabs(raw_root):
            return None, {"_error": ".harness/mutation.json 'root' must be a non-empty repo-relative string"}
        cand = workspace / raw_root
        if cand.is_symlink() or not state_mod.is_path_within(workspace, cand.resolve()) or not cand.resolve().is_dir():
            return None, {"_error": f".harness/mutation.json 'root' is invalid or escapes repo: {raw_root}"}
        return cand.resolve(), None
    if isinstance(merged.get("detect"), list) and merged["detect"]:
        found, err = _locate_root(workspace, merged)
        if err or found is not None:
            return found, err
    return workspace, None
def _load_override(workspace: Path, main_project_root: Optional[Path], profiles: dict[str, dict[str, Any]]) -> Optional[dict[str, Any]]:
    cands = [workspace / ".harness" / "mutation.json"] + ([main_project_root / ".harness" / "mutation.json"] if (main_project_root is not None and main_project_root.resolve() != workspace.resolve()) else [])
    ov_path = next((p for p in cands if p.is_file() and not p.is_symlink()), None)
    if ov_path is None:
        return None
    try:
        ov = json.loads(ov_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"_error": f"malformed .harness/mutation.json: {exc}"}
    if not isinstance(ov, dict) or any(ov.get(k) is not None and not isinstance(ov.get(k), str) for k in ("profile", "id")):
        return {"_error": ".harness/mutation.json must be an object with string profile/id"}
    merged = {**profiles.get(str(ov.get("profile") or ov.get("id") or ""), {}), **{k: v for k, v in ov.items() if k != "profile"}}
    for req in ("run", "parser", "report"):
        if not isinstance(merged.get(req), str) or not str(merged[req]).strip():
            return {"_error": f".harness/mutation.json missing or invalid required field '{req}'"}
    merged.setdefault("id", "custom")
    merged.setdefault("check", "true")
    root_dir, err = _resolve_override_root(workspace, merged)
    return err if err else {**merged, "_root": str(root_dir), "_source": "override"}
def detect_profile(workspace: Union[str, Path], main_project_root: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Resolve active mutation profile from .harness/mutation.json override or project markers."""
    ws = Path(workspace).resolve()
    profiles, order = load_profiles()
    ov = _load_override(ws, main_project_root, profiles)
    if ov is not None:
        return ov
    ordered = [profiles[i] for i in order if i in profiles] + [p for k, p in profiles.items() if k not in order]
    subs = _subdirs(ws)
    for d in [ws, *subs]:
        for prof in ordered:
            pats = [str(x) for x in (prof.get("detect") or []) if isinstance(x, str)]
            if _matches_markers(d, pats):
                if d != ws:
                    hits = [x for x in subs if _matches_markers(x, pats)]
                    if len(hits) > 1:
                        return {"_error": f"profile {prof['id']} matches multiple directories ({', '.join(h.relative_to(ws).as_posix() for h in hits)}); set 'root' in .harness/mutation.json"}
                return {**prof, "_root": str(d), "_source": "marker"}
    return None
def is_source_file(rel_path: str) -> bool:
    """Return True when rel_path is a non-test source file eligible for mutation."""
    norm = "/" + normalize_rel_path(rel_path)
    low, base_orig = norm.lower(), norm.rsplit("/", 1)[-1]
    if not low.endswith(SRC_EXT) or "/node_modules/" in low or any(d in low for d in TEST_DIRS):
        return False
    if base_orig.lower().startswith("test_") or any(m in base_orig.lower() for m in TEST_NAME_MARKERS):
        return False
    return not base_orig.rsplit(".", 1)[0].endswith(("Test", "Tests", "Spec"))
INLINE_SCRIPT_RE = re.compile(r"<script\b([^>]*)>([\s\S]*?)</script\s*>", re.IGNORECASE)
SCRIPT_SRC_ATTR_RE = re.compile(r"(?:^|\s)src\s*=", re.IGNORECASE)
def _has_inline_script(file_path: Path) -> bool:
    """Return True when an .html/.htm file contains an inline <script> block with at least 5 non-empty lines."""
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for m in INLINE_SCRIPT_RE.finditer(text):
        if SCRIPT_SRC_ATTR_RE.search(m.group(1)):
            continue
        if sum(1 for ln in m.group(2).splitlines() if ln.strip()) >= 5:
            return True
    return False
def _is_eligible_html_file(workspace: Path, norm: str) -> bool:
    low = "/" + norm.lower()
    if not low.endswith((".html", ".htm")) or "/node_modules/" in low or any(d in low for d in TEST_DIRS):
        return False
    return _has_inline_script(workspace / norm)
def changed_source_files(workspace: Path, base_ref: str) -> tuple[Optional[list[str]], str]:
    """List existing changed production source files in base_ref...HEAD."""
    if not base_ref:
        return None, "missing base branch"
    res = state_mod.run_git(workspace, ["-c", "core.quotePath=false", "diff", "--name-only", f"{base_ref}...HEAD"])
    if res.returncode != 0:
        return None, (res.stderr or "git diff failed").strip()
    return [
        norm for raw in res.stdout.splitlines()
        if (norm := normalize_rel_path(raw)) and (workspace / norm).is_file()
        and (is_source_file(norm) or _is_eligible_html_file(workspace, norm))
    ], ""
def filter_profile_files(workspace: Path, files: Sequence[str], prof: dict[str, Any]) -> list[str]:
    """Filter workspace-relative files to those under prof['_root'] matching prof['extensions']."""
    root_path, ws_path = Path(str(prof["_root"])).resolve(), workspace.resolve()
    in_root = [f for f in files if state_mod.is_path_within(root_path, (ws_path / f).resolve())]
    exts = tuple(str(e).lower() for e in (prof.get("extensions") or []) if isinstance(e, str) and e)
    return [f for f in in_root if f.lower().endswith(exts)] if exts else in_root
def workdir_relative(workspace: Path, root: Path, files: Sequence[str]) -> list[str]:
    root_abs, ws_abs = root.resolve(), workspace.resolve()
    return [os.path.relpath(str((ws_abs / f).resolve()), str(root_abs)).replace(os.sep, "/") for f in files if state_mod.is_path_within(root_abs, (ws_abs / f).resolve())]
def config_fingerprint(workspace: Path, prof: dict[str, Any]) -> str:
    """Compute 16-hex configuration fingerprint excluding threshold."""
    cfg = {**{k: v for k, v in prof.items() if not k.startswith("_")}, "_root": os.path.relpath(str(prof["_root"]), str(workspace)).replace(os.sep, "/")}
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
def grouping_enabled(prof: dict[str, Any]) -> bool:
    return bool(prof.get("groups")) or bool(prof.get("projects")) or bool(prof.get("excludeProjects")) or prof.get("skipTrivialProjects") is True
def all_csproj(root: Path) -> list[str]:
    res: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
        res.extend(os.path.relpath(os.path.join(dirpath, fn), str(root)).replace(os.sep, "/") for fn in sorted(filenames) if fn.endswith(".csproj") and not os.path.islink(os.path.join(dirpath, fn)))
    return res
def owner_projects(root: Path, rel_path: str) -> list[str]:
    by_dir: dict[str, list[str]] = {}
    for p in all_csproj(root):
        by_dir.setdefault(os.path.dirname(p), []).append(p)
    cur = os.path.dirname(rel_path.replace("\\", "/"))
    while True:
        if cur in by_dir:
            return by_dir[cur]
        if not cur:
            return []
        cur = os.path.dirname(cur)
def _expand_globs(root: Path, patterns: Sequence[str]) -> list[str]:
    out, real_root = set(), root.resolve()
    for pat in patterns:
        for p_str in glob.glob(str(real_root / pat), recursive=True):
            p = Path(p_str)
            if p.is_file() and not p.is_symlink():
                if not state_mod.is_path_within(real_root, p.resolve()):
                    raise ValueError(f"path resolves outside working directory: {pat}")
                out.add(os.path.relpath(str(p.resolve()), str(real_root)).replace(os.sep, "/"))
    return sorted(out)
def _str_list(value: Any, label: str) -> tuple[Optional[list[str]], Optional[str]]:
    if value is None:
        return [], None
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        return None, f"{label} must be a list of non-empty strings"
    cleaned: list[str] = []
    for x in value:
        norm = x.strip().replace("\\", "/")
        if os.path.isabs(x) or ".." in norm.split("/"):
            return None, f"{label} entry must be relative without '..': {x}"
        cleaned.append(norm[2:] if norm.startswith("./") else norm)
    return cleaned, None

_LIT = r'(?:"S"|\'C\'|-?\d[\w.]*|true|false|null|default|string\.Empty|(?:typeof|nameof)\([\w.<>,\s?]*\))'
_MODS = r"(?:(?:public|internal|private|protected|static|sealed|abstract|partial|readonly|unsafe|file|new|ref)\s+)*"
_TYPE_START = re.compile(r"^" + _MODS + r"(?:class|struct|interface|record(?:\s+(?:class|struct))?|enum|namespace)\b")
_ACC_BODY = re.compile(rf"(?:(?:(?:private|protected|internal)\s+)*(?:get|set|init)\s*(?:;|=>\s*{_LIT}\s*;|\{{\s*(?:return\s+{_LIT}\s*;)?\s*\}})\s*)+")
_EXPR_LIT = re.compile(rf"^[\w<>\[\],.?\s]+?\s*(?:\([^()]*\))?\s*=>\s*{_LIT}$")
_FIELD = re.compile(rf"^(?:[\w<>\[\],.?]+\s+)+\w+(?:\s*=\s*{_LIT})?$")
_SIGNATURE = re.compile(r"^(?:[\w<>\[\],.?]+\s+)+\w+(?:<[^>]*>)?\([^()]*\)(?:\s+where\s+.+)?$")
_INIT_LIT, _DIRECTIVE = re.compile(rf"^=\s*{_LIT}$"), re.compile(r"^(?:global\s+)?(?:using|extern)\b")
def _lex_csharp(src: str) -> Optional[str]:
    src = re.sub(r"(?m)^[ \t]*#.*$", "", src)
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        two = src[i : i + 2]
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
        elif src[i] in '@$"':
            j = i
            while j < n and src[j] in "@$" and j - i < 3:
                j += 1
            if j < n and src[j] == '"':
                verbatim, i = "@" in src[i:j], j + 1
                while i < n:
                    if verbatim and src[i : i + 2] == '""':
                        i += 2
                    elif not verbatim and src[i] == "\\":
                        i += 2
                    elif src[i] == '"':
                        i += 1
                        break
                    else:
                        i += 1
                out.append('"S"')
            else:
                out.append(src[i])
                i += 1
        elif src[i] == "'":
            i += 1
            while i < n and src[i] != "'":
                i += 2 if src[i] == "\\" else 1
            i += 1
            out.append("'C'")
        else:
            out.append(src[i])
            i += 1
    return "".join(out)
def file_triviality(src: str) -> tuple[bool, str]:
    """Return (True, '') when a C# file contains only declarations/DTOs/constant accessors."""
    lexed = _lex_csharp(src)
    if lexed is None:
        return False, "unsupported syntax"
    prev = None
    while prev != lexed:
        prev, lexed = lexed, re.sub(r"\[[^\[\]]*\]", " ", lexed)
    stack, buf, i, n = [], [], 0, len(lexed)
    _norm = lambda s: re.sub(r"\s+", " ", s).strip()  # noqa: E731

    def _match_brace(open_idx: int) -> int:
        depth = 0
        for k in range(open_idx, n):
            depth += (1 if lexed[k] == "{" else (-1 if lexed[k] == "}" else 0))
            if depth == 0:
                return k
        return -1

    while i < n:
        ch = lexed[i]
        if ch == ";":
            s, buf, top = _norm("".join(buf)), [], (stack[-1] if stack else None)
            if s and not (_DIRECTIVE.match(s) or _TYPE_START.match(s) or _INIT_LIT.match(s) or (top in ("type", "interface") and (_EXPR_LIT.match(s) or _FIELD.match(s) or _SIGNATURE.match(s)))):
                return False, f"statement: {s[:60]}"
        elif ch == "{":
            hdr, buf = _norm("".join(buf)), []
            m = _TYPE_START.match(re.split(r"\s*:\s*", re.sub(r"\([^()]*\)", "", hdr), maxsplit=1)[0].strip())
            if m:
                kw = m.group(0).split()[-1]
                if kw == "enum":
                    end = _match_brace(i)
                    if end < 0:
                        return False, "unbalanced braces"
                    i = end
                else:
                    stack.append("ns" if kw == "namespace" else ("interface" if kw == "interface" else "type"))
            else:
                if (stack[-1] if stack else None) not in ("type", "interface") or "=" in hdr:
                    return False, f"block outside type: {hdr[:60]}"
                end = _match_brace(i)
                if end < 0 or (_norm(lexed[i + 1 : end]) and not _ACC_BODY.fullmatch(_norm(lexed[i + 1 : end]))):
                    return False, f"member with logic: {hdr[:60]}"
                i = end
        elif ch == "}":
            if _norm("".join(buf)) or not stack:
                return False, "unbalanced braces"
            stack.pop()
            buf = []
        else:
            buf.append(ch)
        i += 1
    return (False, "unbalanced or trailing code") if (stack or _norm("".join(buf))) else (True, "")
def project_triviality(root: Path, csproj_rel: str) -> tuple[bool, str]:
    cs_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk((root / csproj_rel).parent, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d)))
        for fn in sorted(filenames):
            if fn.lower().endswith((".razor", ".cshtml", ".fs", ".vb")):
                return False, f"contains {os.path.splitext(fn)[1]} files"
            if fn.lower().endswith(".cs"):
                cs_files.append(Path(dirpath) / fn)
    for cpath in cs_files:
        try:
            ok, why = file_triviality(cpath.read_text(encoding="utf-8-sig"))
        except Exception:
            return False, f"unreadable file {cpath.name}"
        if not ok:
            return False, f"{cpath.name}: {why}"
    return True, ("no .cs files" if not cs_files else f"only declarations in {len(cs_files)} file(s)")
def plan_groups(root: Path, prof: dict[str, Any], rel_files: Sequence[str]) -> dict[str, Any]:
    """Build .NET project group execution plan with trivial-project skipping."""
    try:
        inc, err1 = _str_list(prof.get("projects"), "'projects'")
        exc, err2 = _str_list(prof.get("excludeProjects"), "'excludeProjects'")
        top_tests, err3 = _str_list(prof.get("testProjects"), "'testProjects'")
        if err1 or err2 or err3:
            return {"error": err1 or err2 or err3}
        assert inc is not None and exc is not None and top_tests is not None
        if prof.get("skipTrivialProjects") not in (None, True, False):
            return {"error": "'skipTrivialProjects' must be true or false"}
        skip_trivial, csprojs, raw_groups = prof.get("skipTrivialProjects") is True, all_csproj(root), prof.get("groups")
        if raw_groups is None:
            sel = _expand_globs(root, inc) if inc else [p for p in csprojs if not any(s.lower() in ("test", "tests") for s in p.split("/")[:-1])]
            if inc and not sel:
                return {"error": f"'projects' matched no .csproj under {root}"}
            raw_groups = [{"name": "default", "projects": None, "_resolved": sel, "testProjects": None}]
        elif not isinstance(raw_groups, list) or not raw_groups:
            return {"error": "'groups' must be a non-empty list"}
        inc_set, exc_set = (set(_expand_globs(root, inc)) if inc else None), (set(_expand_globs(root, exc)) if exc else set())
        triv_cache: dict[str, tuple[bool, str]] = {}
        groups, skipped, seen_names, claimed = [], [], set(), set()
        for g in raw_groups:
            if not isinstance(g, dict):
                return {"error": "each group must be an object"}
            name = g.get("name")
            if not isinstance(name, str) or not GROUP_NAME_RE.match(name) or name in seen_names:
                return {"error": f"invalid or duplicate group name: {name!r}"}
            seen_names.add(name)
            if "_resolved" in g:
                resolved = list(g["_resolved"])
            else:
                pats, g_err = _str_list(g.get("projects"), f"group {name} 'projects'")
                if g_err or not pats:
                    return {"error": g_err or f"group {name} needs a non-empty 'projects' list"}
                resolved = [p for p in _expand_globs(root, pats) if p.endswith(".csproj")]
                if not resolved:
                    return {"error": f"group {name}: 'projects' matched no .csproj"}
            t_pats, t_err = _str_list(g.get("testProjects"), f"group {name} 'testProjects'")
            if t_err or not (t_pats or top_tests):
                return {"error": t_err or f"group {name} has no 'testProjects'"}
            tests_resolved = [t for t in _expand_globs(root, t_pats or top_tests) if t.endswith(".csproj")]
            if not tests_resolved:
                return {"error": f"group {name}: 'testProjects' matched no .csproj"}
            kept: list[str] = []
            for p in resolved:
                if inc_set is not None and "_resolved" not in g and p not in inc_set:
                    skipped.append({"project": p, "group": name, "reason": "not in top-level 'projects'"})
                elif p in exc_set:
                    skipped.append({"project": p, "group": name, "reason": "matched 'excludeProjects'"})
                elif skip_trivial and triv_cache.setdefault(p, project_triviality(root, p))[0]:
                    skipped.append({"project": p, "group": name, "reason": f"trivial: {triv_cache[p][1]}"})
                else:
                    kept.append(p)
            units: list[dict[str, Any]] = []
            for p in kept:
                pdir, mine = os.path.dirname(p), [f for f in rel_files if p in owner_projects(root, f)]
                if mine:
                    claimed.update(mine)
                    prefix = f"{pdir}/" if pdir else ""
                    units.append({"project": p, "files": mine, "mutate": [f"**/{f[len(prefix):] if f.startswith(prefix) else f}" for f in mine]})
            groups.append({"name": name, "projects": kept, "testProjects": tests_resolved, "units": units, "reason": "all projects skipped" if not kept else ("no changed files in group" if not units else "")})
        skipped_map = {s["project"]: s["reason"] for s in skipped}
        unmapped = [{"file": f, "reason": next((skipped_map[p] for p in owner_projects(root, f) if p in skipped_map), None) or ("no project" if not owner_projects(root, f) else "project not in any group")} for f in rel_files if f not in claimed]
        return {"groups": groups, "skippedProjects": skipped, "unmappedFiles": unmapped}
    except ValueError as exc:
        return {"error": str(exc)}
def _glob_regex(pattern: str) -> re.Pattern[str]:
    if pattern in _GLOB_RX_CACHE:
        return _GLOB_RX_CACHE[pattern]
    pat, out, idx = pattern.replace("\\", "/"), [], 0
    while idx < len(pat):
        if pat.startswith("**/", idx):
            out.append("(?:.*/)?")
            idx += 3
        elif pat.startswith("**", idx):
            out.append(".*")
            idx += 2
        elif pat[idx] in "*?":
            out.append("[^/]*" if pat[idx] == "*" else "[^/]")
            idx += 1
        else:
            out.append(re.escape(pat[idx]))
            idx += 1
    _GLOB_RX_CACHE[pattern] = re.compile("^" + "".join(out) + "$", re.IGNORECASE)
    return _GLOB_RX_CACHE[pattern]
def is_test_path(rel_path: str, patterns: Optional[Sequence[str]] = None) -> bool:
    norm = normalize_rel_path(rel_path)
    return any(_glob_regex(p).match(norm) for p in (patterns or DEFAULT_TEST_PATTERNS))
def exclude_globs(prof: dict[str, Any]) -> tuple[list[str], Optional[str]]:
    """Normalize profile 'exclude' entries into path globs that match anywhere in a repo-relative path.

    Accepted forms: a bare name ("Migrations", "tests") matches that directory or file name at any depth;
    a glob or sub-path ("**/Migrations/**", "Persistence/*.cs") matches as a path suffix. A leading "!"
    (Stryker style, as the bundled dotnet profile writes it) is ignored, so both spellings mean "exclude".
    """
    raw = prof.get("exclude")
    if raw is None:
        return [], None
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        return [], "'exclude' must be a list of strings"
    out: list[str] = []
    for x in raw:
        s = x.strip().replace("\\", "/").lstrip("!").strip()
        while s.startswith("./"):
            s = s[2:]
        s = s.strip("/")
        if not s or os.path.isabs(x.strip().lstrip("!")) or ".." in s.split("/"):
            return [], f"'exclude' entry must be a non-empty relative pattern without '..': {x!r}"
        if any(ch in s for ch in "*?["):
            out.append(s if s.startswith("**/") else f"**/{s}")
        else:
            out.extend((f"**/{s}/**", f"**/{s}"))
    return list(dict.fromkeys(out)), None
def stryker_exclude_args(prof: dict[str, Any]) -> list[str]:
    """Render normalized exclude globs as Stryker negated --mutate patterns ("!**/Migrations/**")."""
    return [f"!{g}" for g in exclude_globs(prof)[0]]
def excluded_by(rel_path: str, globs: Sequence[str]) -> Optional[str]:
    """Return the first glob (generated defaults first) that excludes rel_path from mutation, else None."""
    norm = normalize_rel_path(rel_path)
    return next((g for g in (*GENERATED_PATTERNS, *globs) if _glob_regex(g).match(norm)), None)
def split_excluded(files: Sequence[str], globs: Sequence[str]) -> tuple[list[str], list[dict[str, str]]]:
    kept, dropped = [], []
    for f in files:
        hit = excluded_by(f, globs)
        (dropped.append({"file": f, "pattern": hit}) if hit else kept.append(f))
    return kept, dropped
def _config_in_scope(rel_path: str, root_rel: str) -> bool:
    """Build/config files count when under the profile root or directly in one of its ancestor directories.

    The ancestor rule keeps repo-level files such as Directory.Build.props, global.json or a root package.json
    (MSBuild/npm read them from parent directories) while sibling trees (frontend/, .github/, docker/) are ignored.
    """
    if not root_rel or root_rel == ".":
        return True
    d = os.path.dirname(rel_path)
    return rel_path.startswith(root_rel + "/") or d == "" or (root_rel + "/").startswith(d + "/")
def classify_drift(workspace: Path, base_head: str, patterns: Optional[Sequence[str]] = None, head: str = "HEAD", require_ancestor: bool = True, ignore: Optional[Callable[[str], bool]] = None, config_root: str = "") -> dict[str, Any]:
    """Classify git changes in base_head..head into unchanged/test-only/test-removed/production/unknown.

    With require_ancestor=False the two trees are compared directly (content comparison), so a rebased or
    foreign-branch base still classifies; changes coming from the base branch then show up as drift too.
    """
    res: dict[str, Any] = {"state": "unknown", "baseHeadOid": base_head, "reason": "", "prodAdded": [], "prodModified": [], "prodDeleted": [], "testAdded": [], "testModified": [], "testDeleted": [], "docChanged": [], "configChanged": []}
    if not isinstance(base_head, str) or not state_mod.HEX_OID_RE.fullmatch(base_head):
        return {**res, "reason": "stamp has no valid headOid (legacy stamp)"}
    if state_mod.run_git(workspace, ["cat-file", "-e", f"{base_head}^{{commit}}"]).returncode != 0:
        return {**res, "reason": f"stamp commit {base_head[:12]} is not in repository"}
    if require_ancestor and state_mod.run_git(workspace, ["merge-base", "--is-ancestor", base_head, head]).returncode != 0:
        return {**res, "reason": f"stamp commit {base_head[:12]} is not an ancestor of {head}"}
    diff_res = state_mod.run_git(workspace, ["-c", "core.quotePath=false", "diff", "--name-status", "--no-renames", "-z", base_head, head])
    if diff_res.returncode != 0:
        return {**res, "reason": (diff_res.stderr or "git diff failed").strip()[:200]}
    toks, idx = diff_res.stdout.split("\0"), 0
    while idx + 1 < len(toks):
        st, raw_p = toks[idx][:1], normalize_rel_path(toks[idx + 1])
        idx += 2
        if not raw_p or raw_p.startswith("docs/walkthroughs/") or raw_p == "docs/parking-lot.md":
            continue
        low = raw_p.lower()
        cat = "test" if is_test_path(raw_p, patterns) else ("prod" if low.endswith(SRC_EXT) else ("doc" if low.endswith(DOC_EXT) else "config"))
        # Excluded/generated production files are never mutation targets; test drift must still be seen.
        if (cat == "prod" and ignore is not None and ignore(raw_p)) or (cat == "config" and not _config_in_scope(raw_p, config_root)):
            continue
        if cat == "test":
            res["testDeleted" if st == "D" else ("testAdded" if st == "A" else "testModified")].append(raw_p)
        elif cat == "prod":
            res["prodDeleted" if st == "D" else ("prodAdded" if st == "A" else "prodModified")].append(raw_p)
        else:
            res["docChanged" if cat == "doc" else "configChanged"].append(raw_p)
    res["state"] = "production" if (res["prodAdded"] or res["prodModified"] or res["prodDeleted"] or res["configChanged"]) else ("test-removed" if res["testDeleted"] else ("test-only" if (res["testAdded"] or res["testModified"]) else "unchanged"))
    return res
def _test_patterns(prof: dict[str, Any]) -> list[str]:
    return prof.get("testPatterns") if isinstance(prof.get("testPatterns"), list) and prof.get("testPatterns") else list(DEFAULT_TEST_PATTERNS)
def _drift_options(workspace: Path, prof: dict[str, Any]) -> dict[str, Any]:
    root = Path(str(prof["_root"])).resolve()
    globs = exclude_globs(prof)[0]
    return {"patterns": _test_patterns(prof), "ignore": (lambda p: excluded_by(p, globs) is not None), "config_root": os.path.relpath(str(root), str(workspace.resolve())).replace(os.sep, "/")}
def _current_pairs(workspace: Path, prof: dict[str, Any], tool_files: Sequence[str]) -> dict[str, Any]:
    """Map current tool files to (group, file) pairs; group is None without project groups."""
    root, grouped = Path(str(prof["_root"])).resolve(), grouping_enabled(prof)
    if not grouped:
        return {"grouped": False, "root": root, "pairs": {(None, f) for f in tool_files}, "groups": {}}
    pl = plan_groups(root, prof, workdir_relative(workspace, root, tool_files))
    if "error" in pl:
        return {"error": "group plan error: " + pl["error"]}
    bad_unmapped = [u["file"] for u in (pl.get("unmappedFiles") or []) if str(u.get("reason") or "") in ("no project", "project not in any group")]
    if bad_unmapped:
        return {"error": "unmapped production files: " + ", ".join(bad_unmapped[:8])}
    pairs = {(g["name"], normalize_rel_path(os.path.relpath(str((root / f).resolve()), str(workspace)))) for g in pl["groups"] for u in g["units"] for f in u["files"]}
    return {"grouped": True, "root": root, "pairs": pairs, "groups": {g["name"]: g for g in pl["groups"]}}
def _removed_groups(workspace: Path, cp: dict[str, Any], cls: dict[str, Any], entries: Sequence[dict[str, Any]]) -> tuple[set[str], str]:
    """Groups that must re-run because production/test files were deleted since the base (or a full-run reason)."""
    removed = cls["prodDeleted"] + cls["testDeleted"]
    if not removed:
        return set(), ""
    if not cp["grouped"]:
        return set(), "production/test file deleted or renamed without groups: " + ", ".join(removed[:8])
    root, group_info, hit_all = cp["root"], cp["groups"], set()
    base_group_of = {f: e.get("group") for e in entries for f in e.get("files", [])}
    for path in removed:
        is_t = path in cls["testDeleted"]
        owners = owner_projects(root, os.path.relpath(str(workspace / path), str(root)).replace(os.sep, "/"))
        hit = {gn for gn, g in group_info.items() if any(o in (g["testProjects"] if is_t else g["projects"]) for o in owners)}
        if not is_t and base_group_of.get(path):
            hit.add(str(base_group_of[path]))
        if not hit and not is_t:
            return set(), f"deleted production file {path} cannot be mapped to a group"
        hit_all |= (hit or set(group_info.keys()))
    return hit_all, ""
def _based_on(stamp: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"codeTreeSha": stamp.get("codeTreeSha"), "headOid": stamp["headOid"], "runKind": stamp.get("runKind", "full"), "timestamp": stamp.get("timestamp"), **extra}
def incremental_decision(workspace: Path, prof: dict[str, Any], tool_files: Sequence[str], baseline: Optional[dict[str, Any]], baseline_rejected: str = "", force_full: bool = False) -> dict[str, Any]:
    """Determine full vs incremental vs carried mutation scope against a schemaVersion-2 baseline."""
    out: dict[str, Any] = {"runKind": "full", "fullReason": "", "carried": [], "rerunFiles": list(tool_files), "droppedFiles": [], "rerunGroups": [], "basedOn": None, "classification": None}
    if force_full or baseline is None:
        return {**out, "fullReason": "forced by --full" if force_full else (baseline_rejected or "no previous mutation approval (baseline)")}
    entries = baseline.get("fileResults")
    if not isinstance(entries, list) or not isinstance(baseline.get("headOid"), str) or not isinstance(baseline.get("configHash"), str):
        return {**out, "fullReason": "baseline lacks schemaVersion-2 per-file results"}
    if baseline["configHash"] != config_fingerprint(workspace, prof):
        return {**out, "fullReason": "mutation profile/group configuration changed since baseline"}
    cls = classify_drift(workspace, baseline["headOid"], **_drift_options(workspace, prof))
    out["classification"] = {k: cls[k] for k in ("state", "prodAdded", "prodModified", "prodDeleted", "testAdded", "testModified", "testDeleted", "docChanged", "configChanged")}
    if cls["state"] == "unknown" or cls["configChanged"]:
        return {**out, "fullReason": ("baseline cannot be related to HEAD: " + cls.get("reason", "unknown")) if cls["state"] == "unknown" else ("build/config files changed since baseline: " + ", ".join(cls["configChanged"][:8]))}
    cp = _current_pairs(workspace, prof, tool_files)
    if "error" in cp:
        return {**out, "fullReason": cp["error"]}
    cur, cur_pairs, changed_prod = set(tool_files), cp["pairs"], set(cls["prodAdded"]) | set(cls["prodModified"])
    rerun_groups, rm_err = _removed_groups(workspace, cp, cls, entries)
    if rm_err:
        return {**out, "fullReason": rm_err}
    _aff = lambda e: e.get("group") in rerun_groups or any(f in changed_prod or f not in cur for f in e.get("files", []))  # noqa: E731
    covered = {(e.get("group"), f) for e in entries for f in e.get("files", [])}
    need = set(cur_pairs - covered) | {p for p in cur_pairs if p[0] in rerun_groups}
    for e in entries:
        if _aff(e):
            need |= {(e.get("group"), f) for f in e.get("files", []) if (e.get("group"), f) in cur_pairs}
    rerun = {f for _, f in need}
    expanded = True
    while expanded:
        expanded = False
        for e in entries:
            efiles = e.get("files", [])
            if len(efiles) > 1 and any(f in rerun for f in efiles):
                extra = {f for f in efiles if f in cur and f not in rerun}
                if extra:
                    rerun, expanded = rerun | extra, True
    carried = [e for e in entries if not _aff(e) and not any(f in rerun for f in e.get("files", []))]
    return {**out, "runKind": "incremental" if rerun else "carried", "carried": carried, "rerunFiles": sorted(rerun), "droppedFiles": sorted({f for e in entries for f in e.get("files", [])} - cur), "rerunGroups": sorted({g for g, _ in need if g} | rerun_groups), "basedOn": _based_on(baseline)}
def content_carry_decision(workspace: Path, prof: dict[str, Any], tool_files: Sequence[str], candidates: Sequence[dict[str, Any]], fallback_reason: str) -> dict[str, Any]:
    """Reuse per-file results of any verified approval (any branch, any ancestry) whose files are byte-identical now.

    A candidate approval S contributes an entry when: same configHash; S..HEAD (direct tree comparison, no
    ancestry needed) shows no in-scope build/config change; none of the entry's files changed between S and
    HEAD (git blob equality = content hash); the entry's group lost no test/production files since S; and every
    file of the entry is still a current mutation target (multi-file entries are never split). Newest
    candidates win; files no candidate covers are re-run.
    """
    out: dict[str, Any] = {"runKind": "full", "fullReason": fallback_reason, "carried": [], "rerunFiles": list(tool_files), "droppedFiles": [], "rerunGroups": [], "basedOn": None, "classification": None}
    if not candidates or not tool_files:
        return out
    cp = _current_pairs(workspace, prof, tool_files)
    if "error" in cp:
        return out
    cfg_hash, cur, opts = config_fingerprint(workspace, prof), set(tool_files), _drift_options(workspace, prof)
    chosen: list[dict[str, Any]] = []
    covered: set[tuple[Optional[str], str]] = set()
    sources: list[dict[str, Any]] = []
    rejected: list[str] = []
    first_cls: Optional[dict[str, Any]] = None
    for cand in list(candidates)[:MAX_CONTENT_CANDIDATES]:
        label = f"{cand.get('branch')}@{str(cand.get('headOid'))[:12]}"
        entries = cand.get("fileResults")
        if cand.get("configHash") != cfg_hash or not isinstance(entries, list):
            rejected.append(f"{label}: configuration differs")
            continue
        cls = classify_drift(workspace, str(cand.get("headOid") or ""), require_ancestor=False, **opts)
        if cls["state"] == "unknown" or cls["configChanged"]:
            rejected.append(f"{label}: " + (cls.get("reason") or "unknown") if cls["state"] == "unknown" else f"{label}: build/config changed ({', '.join(cls['configChanged'][:3])})")
            continue
        bad_groups, rm_err = _removed_groups(workspace, cp, cls, entries)
        if rm_err:
            rejected.append(f"{label}: {rm_err}")
            continue
        changed, used = set(cls["prodAdded"]) | set(cls["prodModified"]), 0
        for e in entries:
            files, grp = [f for f in (e.get("files") or []) if isinstance(f, str)], e.get("group")
            pairs = {(grp if cp["grouped"] else None, f) for f in files}
            if not files or grp in bad_groups or any(f not in cur or f in changed for f in files) or not pairs <= cp["pairs"] or pairs & covered:
                continue
            chosen.append(e)
            covered |= pairs
            used += 1
        if used:
            sources.append(_based_on(cand, branch=cand.get("branch"), entries=used))
            first_cls = first_cls or cls
    if not chosen:
        return {**out, "fullReason": fallback_reason + "; no reusable per-file results by content" + (f" ({'; '.join(rejected[:4])})" if rejected else "")}
    rest = cp["pairs"] - covered
    rerun = sorted({f for _, f in rest})
    cls_view = {k: first_cls[k] for k in ("state", "prodAdded", "prodModified", "prodDeleted", "testAdded", "testModified", "testDeleted", "docChanged", "configChanged")} if first_cls else None
    return {**out, "runKind": "incremental" if rerun else "carried", "fullReason": "", "carried": chosen, "rerunFiles": rerun, "rerunGroups": sorted({g for g, _ in rest if g}), "basedOn": dict(sources[0], source="content"), "classification": cls_view, "source": "content", "contentSources": sources, "contentFallbackReason": fallback_reason}
