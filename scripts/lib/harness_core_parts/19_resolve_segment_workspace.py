# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _resolve_segment_workspace(
    base_workspace: Path,
    base_common_dir: Optional[Path],
    target_dir: Path,
    memo: dict[str, Path],
) -> Path:
    """Resolve the active git worktree root for ``target_dir``, falling back to ``base_workspace``."""
    key = str(target_dir)
    if key in memo:
        return memo[key]
    linked = resolve_linked_worktree(base_workspace, target_dir, base_common_dir=base_common_dir)
    if linked is not None:
        resolved = linked
    else:
        target_top, _ = get_git_repo_identity(target_dir)
        resolved = target_top if target_top is not None else base_workspace
    memo[key] = resolved
    return resolved


def _find_valid_gitignored_walkthrough(
    check_ws: Path,
    search_roots: list[Path],
    scope_diff: list[str],
    cached_docs: Optional[dict[str, Any]] = None,
    diff_key: str = "",
) -> tuple[bool, bool, str]:
    """Check local ``docs/walkthroughs/*.md`` newest-first when ``docs/walkthroughs/*`` is gitignored.

    Returns ``(found_valid, has_any_local, first_error)``.
    """
    ig_res = _run_git(check_ws, ["check-ignore", "-q", "docs/walkthroughs/_probe.md"])
    if ig_res.returncode != 0:
        return False, False, ""

    candidates: list[tuple[int, str, Path]] = []
    seen_real: set[str] = set()
    for root in search_roots:
        wt_dir = root / "docs" / "walkthroughs"
        if not wt_dir.is_dir():
            continue
        for p in wt_dir.glob("*.md"):
            if p.name == "_probe.md" or not p.is_file():
                continue
            try:
                rp = os.path.realpath(str(p))
            except OSError:
                rp = str(p)
            if rp in seen_real:
                continue
            seen_real.add(rp)
            try:
                st = p.stat()
                candidates.append((st.st_mtime_ns, p.name, p))
            except OSError:
                continue

    if not candidates:
        return False, False, ""

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    c_docs = cached_docs if isinstance(cached_docs, dict) else {}
    first_err = ""

    for mtime_ns, fname, wt_path in candidates:
        rel = f"docs/walkthroughs/{fname}"
        c_entry = c_docs.get(rel)
        wt_ok: Optional[bool] = None
        wt_err = ""
        gloss_ok: Optional[bool] = None

        try:
            st = wt_path.stat()
            if (
                isinstance(c_entry, dict)
                and c_entry.get("mtimeNs") == st.st_mtime_ns
                and c_entry.get("size") == st.st_size
                and diff_key
                and c_entry.get("diffKey") == diff_key
                and "hasGlossary" in c_entry
            ):
                wt_ok = bool(c_entry.get("walkthroughValid"))
                wt_err = str(c_entry.get("walkthroughError") or "")
                gloss_ok = bool(c_entry["hasGlossary"])
        except OSError:
            pass

        if wt_ok is None or gloss_ok is None:
            try:
                content = wt_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                if not first_err:
                    first_err = "Unable to read local walkthrough file."
                continue
            wt_ok, wt_err = validate_walkthrough(content, scope_diff)
            gloss_ok = has_glossary_section(content)

        if not wt_ok:
            if not first_err and wt_err:
                first_err = wt_err
            continue
        if not gloss_ok:
            if not first_err:
                first_err = (
                    f"documentation file '{rel}' is missing a valid Technical Glossary / Teknik Terimler Sözlüğü section."
                )
            continue
        return True, True, ""

    return False, True, first_err


def _check_pkg_in_specs_with_index(workspace: Path, pkg: str, spec_index: Optional[dict[str, Any]] = None) -> bool:
    """Verify package declaration in spec ``## Global Constraints`` checking mtime before trusting cache."""
    specs_dir = workspace / "docs" / "superpowers" / "specs"
    if not specs_dir.is_dir():
        return False

    pat = re.compile(r"(?:^|[^A-Za-z0-9_./@-])" + re.escape(pkg) + r"(?:$|@[0-9^~>=<]|[^A-Za-z0-9_./@-])")
    cached_specs = spec_index.get("specs", {}) if isinstance(spec_index, dict) else {}

    for spec_path in sorted(specs_dir.glob("*.md")):
        if not spec_path.is_file():
            continue
        rel = f"docs/superpowers/specs/{spec_path.name}"
        cached = cached_specs.get(rel)
        section = ""
        try:
            st = spec_path.stat()
            if isinstance(cached, dict) and cached.get("mtimeNs") == st.st_mtime_ns and cached.get("size") == st.st_size:
                section = str(cached.get("sectionText") or "")
            else:
                section = extract_global_constraints_section(spec_path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
        if section and pat.search(section):
            return True
    return False


def _matches_harness_glob_segment(target_name: str, seg_tok: str) -> bool:
    """Return True when ``seg_tok`` equals or statically globs/brace-expands to ``target_name`` (case-insensitively)."""
    t_low = target_name.lower()
    s_low = seg_tok.lower()
    if s_low == t_low:
        return True
    if any(ch in seg_tok for ch in ("*", "?", "[")) and (
        fnmatch.fnmatchcase(target_name, seg_tok) or fnmatch.fnmatchcase(t_low, s_low)
    ):
        return True
    if "{" in seg_tok and "}" in seg_tok:
        expanded, too_complex = _expand_word_braces(seg_tok, [True] * len(seg_tok))
        if too_complex:
            return True
        for alt in expanded:
            alt_low = alt.lower()
            if alt_low == t_low or (
                any(ch in alt for ch in ("*", "?", "["))
                and (fnmatch.fnmatchcase(target_name, alt) or fnmatch.fnmatchcase(t_low, alt_low))
            ):
                return True
    return False


def _is_protected_state_shell_target(
    raw_target: str,
    base_dirs: list[Path],
    include_harness_root: bool = False,
) -> bool:
    """Return True if ``raw_target`` resolves into ``.harness/state``, a glob hitting it, or a protected state file."""
    if not raw_target or raw_target == "*":
        return False
    exp = os.path.expanduser(raw_target)
    candidates = [exp] if os.path.isabs(exp) else [str(d / exp) for d in base_dirs]
    for cand in candidates:
        norm_p = os.path.normpath(cand).replace("\\", "/")
        try:
            real_p = os.path.realpath(cand).replace("\\", "/")
        except OSError:
            real_p = norm_p
        for p_str in (norm_p, real_p):
            if len(p_str) > 1:
                p_str = p_str.rstrip("/")
            p_low = p_str.lower()
            if (
                p_low == ".harness/state"
                or p_low.endswith("/.harness/state")
                or "/.harness/state/" in p_low
                or p_low.startswith(".harness/state/")
            ):
                return True
            parts = [pt for pt in p_str.split("/") if pt]
            for h_idx, part in enumerate(parts):
                part_low = part.lower()
                if part_low == ".harness" or (
                    (part_low.startswith(".") or part_low.startswith("[.]"))
                    and part_low not in (".", "..")
                    and _matches_harness_glob_segment(".harness", part)
                ):
                    tail = parts[h_idx + 1 :]
                    if not tail:
                        if include_harness_root:
                            return True
                    else:
                        if _matches_harness_glob_segment("state", tail[0]):
                            return True
                        if len(tail) == 1 and any(
                            _matches_harness_glob_segment(pfile, tail[0]) for pfile in PROTECTED_HARNESS_STATE_FILES
                        ):
                            return True
    return False


def _extract_stamp_gate_or_core_invocation(seg: list[str]) -> Optional[tuple[str, list[str]]]:
    """Return ``('stamp-gate'|'harness-core', args)`` when ``seg`` invokes stamp-gate.sh or harness_core.py."""
    if not seg:
        return None
    exe_base = os.path.basename(seg[0])
    if exe_base == "stamp-gate.sh":
        return "stamp-gate", seg[1:]
    if exe_base == "harness_core.py":
        return "harness-core", seg[1:]

    if exe_base in _SHELL_C_EXES:
        c_payload, script_op, _, _, _ = _inspect_shell_invocation_detailed(seg)
        if c_payload is None and script_op and os.path.basename(script_op) == "stamp-gate.sh":
            i = 1
            n = len(seg)
            while i < n:
                tok = seg[i]
                if tok == "--":
                    if i + 1 < n and os.path.basename(seg[i + 1]) == "stamp-gate.sh":
                        return "stamp-gate", seg[i + 2 :]
                    break
                if tok in ("--rcfile", "--init-file"):
                    i += 2
                    continue
                if tok.startswith(("+", "-")) and len(tok) > 1:
                    if not tok.startswith("--") and any(ch in ("o", "O") for ch in tok[1:]) and tok[-1] in ("o", "O"):
                        i += 2
                        continue
                    i += 1
                    continue
                if os.path.basename(tok) == "stamp-gate.sh":
                    return "stamp-gate", seg[i + 1 :]
                break
        return None

    if re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", exe_base):
        _py_bool_opts = frozenset("bBdEhiIOPqsStuvVx?")
        i = 1
        n = len(seg)
        while i < n:
            tok = seg[i]
            if tok == "--":
                if i + 1 < n and os.path.basename(seg[i + 1]) == "harness_core.py":
                    return "harness-core", seg[i + 2 :]
                break
            if tok == "-":
                break
            if tok == "--check-hash-based-pycs":
                i += 2
                continue
            if tok.startswith("--"):
                i += 1
                continue
            if tok.startswith("-"):
                opts = tok[1:]
                step = 1
                stop_scan = False
                for k, ch in enumerate(opts):
                    if ch == "c":
                        stop_scan = True
                        break
                    if ch == "m":
                        rest = opts[k + 1 :]
                        if rest:
                            mod, mod_args = rest, seg[i + 1 :]
                        elif i + 1 < n:
                            mod, mod_args = seg[i + 1], seg[i + 2 :]
                        else:
                            mod, mod_args = "", []
                        if mod in ("harness_core", "scripts.lib.harness_core", "lib.harness_core"):
                            return "harness-core", mod_args
                        stop_scan = True
                        break
                    if ch in ("W", "X"):
                        rest = opts[k + 1 :]
                        step = 1 if rest else 2
                        break
                    if ch in _py_bool_opts:
                        continue
                    stop_scan = True
                    break
                if stop_scan:
                    break
                i += step
                continue
            if os.path.basename(tok) == "harness_core.py":
                return "harness-core", seg[i + 1 :]
            break
    return None


def _match_long_flag(tok: str, full_flag: str, min_prefix: str) -> tuple[bool, Optional[str]]:
    """Match ``tok`` as an exact or abbreviated prefix (>= ``min_prefix``) of ``full_flag``, returning optional ``=value``."""
    if "=" in tok:
        flag_part, val_part = tok.split("=", 1)
        if flag_part.startswith(min_prefix) and full_flag.startswith(flag_part):
            return True, val_part
        return False, None
    if tok.startswith(min_prefix) and full_flag.startswith(tok):
        return True, None
    return False, None


def _check_quick_fix_late_registration(target_ws: Path) -> Optional[str]:
    """Return a human-readable ``force_ask`` reason if ``quick_fix`` registration conflicts with branch state."""
    existing_track = get_branch_track(target_ws)
    if existing_track and existing_track != "quick_fix":
        return f"Track is already registered as '{existing_track}'; switching to 'quick_fix' requires explicit approval."

    state_dir = _existing_state_dir(target_ws)
    if state_dir is not None and (state_dir / "pre-pr-review.json").is_file():
        return (
            "Unified pre-pr review state (pre-pr-review.json) already exists on this branch; "
            "switching to 'quick_fix' requires explicit approval."
        )

    st_res = _run_git(target_ws, ["-c", "core.quotePath=false", "status", "--porcelain", "--untracked-files=all"])
    if st_res.returncode != 0:
        return "Unable to verify git status before quick_fix track registration; explicit confirmation required."
    for line in st_res.stdout.splitlines():
        if len(line) <= 3:
            continue
        raw_p = line[3:].strip()
        cands = [p.strip().strip('"') for p in raw_p.split(" -> ")] if " -> " in raw_p else [raw_p.strip('"')]
        for cand in cands:
            norm_c = _normalize_rel_path(cand)
            if norm_c.startswith(("docs/superpowers/specs/", "docs/superpowers/plans/")) or norm_c in (
                "docs/superpowers/specs",
                "docs/superpowers/plans",
            ):
                return (
                    f"Spec/Plan artifact '{norm_c}' exists in working tree; "
                    "using 'quick_fix' exemption requires explicit approval."
                )

    if get_head_oid(target_ws) != "UNBORN":
        base_ref = _resolve_base_branch(target_ws)
        if base_ref:
            mb_res = _run_git(target_ws, ["merge-base", base_ref, "HEAD"])
            cand_mb = mb_res.stdout.strip()
            diff_base = cand_mb if (mb_res.returncode == 0 and HEX_OID_RE.fullmatch(cand_mb)) else base_ref
            diff_res = _run_git(target_ws, ["-c", "core.quotePath=false", "diff", "--name-only", f"{diff_base}..HEAD"])
            if diff_res.returncode != 0:
                return "Unable to inspect branch diff before quick_fix track registration; explicit confirmation required."
            for dline in diff_res.stdout.splitlines():
                norm_d = _normalize_rel_path(dline)
                if norm_d.startswith(("docs/superpowers/specs/", "docs/superpowers/plans/")):
                    return (
                        f"Spec/Plan artifact '{norm_d}' exists in branch diff; "
                        "using 'quick_fix' exemption requires explicit approval."
                    )
    return None
