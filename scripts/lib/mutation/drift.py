#!/usr/bin/env python3
"""Stamp drift classification (v1.0.6).

Given the commit a gate stamp (mutation.json / pr-review-pass.json) was issued for and the current
HEAD, classify what changed in between so callers can decide whether the stamp is still valid
(test-only change), needs an incremental re-run (production files changed) or must be redone.

Pure logic + read-only git calls; shared by run.py (incremental mutation), the stamp-gate core
(verify-pr-stamps, mutation gate, Pre-PR engine). Never raises on git problems: returns
``{"state": "unknown", "reason": ...}`` instead (callers treat that as "stale", the safe side).
"""
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))

# Generic defaults (mirror run.py is_source test heuristics + .NET conventions). A profile or
# .harness/mutation.json may replace them with its own "testPatterns" list.
DEFAULT_TEST_PATTERNS = (
    "**/test/**", "**/tests/**", "**/__tests__/**", "**/androidTest/**", "**/uitests/**",
    "**/*.Tests/**", "**/*.Test/**",
    "**/*Tests.cs", "**/*Test.cs", "**/*Spec.cs",
    "**/*.test.*", "**/*.spec.*", "**/*_test.*", "**/*_spec.*", "**/test_*",
)
DOC_EXT = (".md", ".txt", ".rst")
# Paths excluded from codeTreeSha (see compute_code_tree_sha): never part of a drift.
SHA_EXCLUDED_PREFIXES = ("docs/walkthroughs/",)
SHA_EXCLUDED_FILES = ("docs/parking-lot.md",)
SRC_EXT = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".cs", ".kt", ".kts", ".java",
    ".swift", ".py", ".go", ".rs",
    ".rb", ".php", ".dart", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".scala", ".ex", ".exs", ".sh", ".bash", ".zsh",
)

_regex_cache = {}


def _glob_regex(pattern):
    rx = _regex_cache.get(pattern)
    if rx is not None:
        return rx
    pat = pattern.replace("\\", "/")
    out, i = [], 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    rx = re.compile("^" + "".join(out) + "$", re.IGNORECASE)
    _regex_cache[pattern] = rx
    return rx


def is_test_path(path, patterns=None):
    """True when the repo-relative ``path`` matches one of the test glob patterns."""
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return any(_glob_regex(p).match(norm) for p in (patterns or DEFAULT_TEST_PATTERNS))


def is_sha_excluded(path):
    return path in SHA_EXCLUDED_FILES or any(path.startswith(p) for p in SHA_EXCLUDED_PREFIXES)


def category(path, patterns=None):
    """test | prod | doc | config. Anything that is neither test, source nor documentation is
    'config' (csproj, props, json, yaml, build scripts...) and is never treated as harmless."""
    if is_test_path(path, patterns):
        return "test"
    low = path.lower()
    if low.endswith(SRC_EXT):
        return "prod"
    if low.endswith(DOC_EXT):
        return "doc"
    return "config"


def test_patterns_for(workspace):
    """Effective test patterns: profile / .harness/mutation.json ``testPatterns`` else defaults."""
    try:
        import sys
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import detect as detect_mod
        prof = detect_mod.detect(os.path.abspath(workspace))
        pats = prof.get("testPatterns") if isinstance(prof, dict) else None
        if isinstance(pats, list) and pats and all(isinstance(p, str) and p.strip() for p in pats):
            return list(pats)
    except Exception:  # noqa: BLE001 - classification must never crash a gate
        pass
    return list(DEFAULT_TEST_PATTERNS)


def _git(ws, *args):
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=ws,
                          capture_output=True, text=True)


def classify(workspace, base_head, patterns=None, head="HEAD"):
    """Classify ``base_head..head``.

    Returns a dict:
      state: "unchanged" | "test-only" | "test-removed" | "production" | "unknown"
        unchanged     - nothing that enters codeTreeSha changed (or docs only)
        test-only     - only test files were ADDED or MODIFIED (docs may also have changed)
        test-removed  - a test file was deleted/renamed, no production/config change
        production    - production source and/or build/config files changed
        unknown       - baseline is not an ancestor / not resolvable (callers: stale)
      lists: prodAdded, prodModified, prodDeleted, testAdded, testModified, testDeleted,
             docChanged, configChanged
    """
    res = {"state": "unknown", "baseHeadOid": base_head, "reason": "",
           "prodAdded": [], "prodModified": [], "prodDeleted": [],
           "testAdded": [], "testModified": [], "testDeleted": [],
           "docChanged": [], "configChanged": []}
    if not isinstance(base_head, str) or not re.fullmatch(r"[0-9a-f]{40,64}", base_head or ""):
        res["reason"] = "stamp has no valid headOid (legacy stamp)"
        return res
    if _git(workspace, "cat-file", "-e", base_head + "^{commit}").returncode != 0:
        res["reason"] = "stamp commit %s is not in this repository" % base_head[:12]
        return res
    if _git(workspace, "merge-base", "--is-ancestor", base_head, head).returncode != 0:
        res["reason"] = "stamp commit %s is not an ancestor of %s (rebase/amend?)" % (base_head[:12], head)
        return res
    r = _git(workspace, "diff", "--name-status", "--no-renames", "-z", base_head, head)
    if r.returncode != 0:
        res["reason"] = (r.stderr or "git diff failed").strip()[:200]
        return res
    toks = r.stdout.split("\0")
    i = 0
    while i + 1 < len(toks):
        status, path = toks[i][:1], toks[i + 1]
        i += 2
        if not path or is_sha_excluded(path):
            continue
        cat = category(path, patterns)
        deleted = status == "D"
        added = status == "A"
        if cat == "test":
            res["testDeleted" if deleted else "testAdded" if added else "testModified"].append(path)
        elif cat == "prod":
            res["prodDeleted" if deleted else "prodAdded" if added else "prodModified"].append(path)
        elif cat == "doc":
            res["docChanged"].append(path)
        else:
            res["configChanged"].append(path)
    prod = res["prodAdded"] + res["prodModified"] + res["prodDeleted"] + res["configChanged"]
    if prod:
        res["state"] = "production"
    elif res["testDeleted"]:
        res["state"] = "test-removed"
    elif res["testAdded"] or res["testModified"]:
        res["state"] = "test-only"
    else:
        res["state"] = "unchanged"
    return res


def production_files(cls):
    """Production + config paths of a classification (for messages)."""
    return cls["prodAdded"] + cls["prodModified"] + cls["prodDeleted"] + cls["configChanged"]


def summarize(cls, limit=8):
    """Short, action-oriented text for a classification."""
    def _fmt(files):
        shown = ", ".join(files[:limit])
        return shown + (" (+%d more)" % (len(files) - limit) if len(files) > limit else "")
    state = cls.get("state")
    if state == "test-only":
        return "test-only change (added: %d, modified: %d)" % (len(cls["testAdded"]), len(cls["testModified"]))
    if state == "unchanged":
        return "no code change"
    if state == "test-removed":
        return "test files deleted: %s" % _fmt(cls["testDeleted"])
    if state == "production":
        return "production files changed: %s" % _fmt(production_files(cls))
    return "cannot classify change: %s" % cls.get("reason", "unknown")
