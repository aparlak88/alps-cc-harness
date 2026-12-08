# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _parse_git_branch_switch(
    seg: list[str], subcmd: str, subcmd_idx: int, seg_ws: Optional[Path] = None
) -> tuple[Optional[str], bool]:
    """Return ``(branch_name, proven_branch_switch)`` for ``git checkout`` / ``git switch`` / ``git symbolic-ref HEAD``."""
    if subcmd_idx < 0:
        return None, False
    if subcmd == "symbolic-ref":
        args = seg[subcmd_idx + 1 :]
        pos_args: list[str] = []
        i = 0
        saw_dd = False
        while i < len(args):
            tok = args[i]
            if not saw_dd and tok == "--":
                saw_dd = True
                i += 1
                continue
            if not saw_dd and _short_flag_needs_next_arg(tok, "m"):
                i += 2
                continue
            if not saw_dd and tok.startswith("-"):
                i += 1
                continue
            pos_args.append(tok)
            i += 1
        if len(pos_args) >= 2 and pos_args[0] == "HEAD":
            ref = pos_args[1]
            if ref.startswith("refs/heads/"):
                return ref[len("refs/heads/") :], True
        return None, False
    if subcmd not in ("checkout", "switch"):
        return None, False
    args = seg[subcmd_idx + 1 :]
    if not args:
        return None, False

    create_long = ("--orphan",) if subcmd == "checkout" else ("--create", "--force-create", "--orphan")
    val_flags = ("--conflict", "--pathspec-from-file", "--unified", "--inter-hunk-context")
    create_chars = ("b", "B") if subcmd == "checkout" else ("c", "C")

    i = 0
    n = len(args)
    created_branch: Optional[str] = None
    pos_args = []
    saw_checkout_dd = False
    saw_end_opts = False
    is_detach = False
    is_file_restore = False
    has_track = False

    while i < n:
        tok = args[i]
        if not saw_end_opts and tok == "--":
            if subcmd == "checkout":
                if i + 1 < n:
                    saw_checkout_dd = True
                break
            saw_end_opts = True
            i += 1
            continue
        if not saw_end_opts and tok in create_long:
            if i + 1 < n:
                created_branch = args[i + 1]
            i += 2
            continue
        if not saw_end_opts and tok.startswith(("--create=", "--force-create=", "--orphan=")):
            created_branch = tok.split("=", 1)[1]
            i += 1
            continue
        if not saw_end_opts and (tok == "--track" or tok.startswith("--track=")):
            has_track = True
            i += 1
            continue
        if not saw_end_opts and tok == "--detach":
            is_detach = True
            i += 1
            continue
        if not saw_end_opts and subcmd == "checkout" and tok in ("--ours", "--theirs", "--patch"):
            is_file_restore = True
            i += 1
            continue
        if not saw_end_opts and tok in val_flags:
            i += 2
            continue
        if not saw_end_opts and tok.startswith(("--conflict=", "--pathspec-from-file=", "--unified=", "--inter-hunk-context=")):
            i += 1
            continue
        if not saw_end_opts and tok.startswith("--"):
            i += 1
            continue
        if not saw_end_opts and tok.startswith("-") and tok != "-":
            flags = tok[1:]
            consumed = False
            for pos, ch in enumerate(flags):
                if ch in create_chars:
                    rem = flags[pos + 1 :]
                    if rem:
                        created_branch = rem
                    elif i + 1 < n:
                        created_branch = args[i + 1]
                        i += 2
                        consumed = True
                    break
                if ch == "t":
                    has_track = True
                elif ch == "d":
                    is_detach = True
                elif subcmd == "checkout" and ch == "p":
                    is_file_restore = True
                elif ch == "U":
                    i += 2 if pos == len(flags) - 1 else 1
                    consumed = True
                    break
            if not consumed:
                i += 1
            continue
        pos_args.append(tok)
        i += 1

    if created_branch is not None:
        return created_branch, True
    if saw_checkout_dd or is_detach or is_file_restore:
        return None, False
    if len(pos_args) == 1:
        target = pos_args[0]
        if target == "-" or re.match(r"^@\{-\d+\}$", target):
            return "-", False
        if has_track:
            if target.startswith("refs/remotes/"):
                parts = target[len("refs/remotes/") :].split("/", 1)
                if len(parts) == 2 and parts[1]:
                    return parts[1], True
            elif target.startswith("remotes/"):
                parts = target[len("remotes/") :].split("/", 1)
                if len(parts) == 2 and parts[1]:
                    return parts[1], True
            elif "/" in target:
                _, tracked = target.split("/", 1)
                if tracked:
                    return tracked, True
        if subcmd == "switch":
            return target, True
        if target in (".", "..", "HEAD", "@") or target.startswith(("./", "../", "/", "HEAD~", "HEAD^", "@~", "@^", "@{")) or ":" in target:
            return None, False
        if seg_ws is not None and seg_ws.is_dir():
            if (seg_ws / target).exists():
                return None, False
            fmt_res = _run_git(seg_ws, ["check-ref-format", "--branch", target])
            ref_res = _run_git(seg_ws, ["show-ref", "--verify", "--quiet", f"refs/heads/{target}"])
            return target, (fmt_res.returncode == 0 and ref_res.returncode == 0)
        return target, False
    return None, False


def extract_install_packages(tokens: list[str]) -> list[str]:
    """Extract normalized package names from npm, pnpm, yarn, dotnet, uv, or cargo install segments."""
    if not tokens:
        return []

    exe = os.path.basename(tokens[0])
    pkgs: list[str] = []

    def _scan_subcmd(verbs: tuple[str, ...], val_flags: tuple[str, ...]) -> Optional[int]:
        i = 1
        while i < len(tokens):
            t = tokens[i]
            if t in verbs:
                return i + 1
            if t in val_flags:
                i += 2
            elif t.startswith("-"):
                i += 1
            else:
                return None
        return None

    def _collect_pkgs(start_idx: Optional[int], val_flags: tuple[str, ...]) -> None:
        if start_idx is None:
            return
        i = start_idx
        while i < len(tokens):
            t = tokens[i]
            if t in val_flags:
                i += 2
            elif t.startswith("-"):
                i += 1
            else:
                pkgs.append(t)
                i += 1

    pkg_specs: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
        "npm": (
            ("install", "i", "add"),
            ("--prefix", "-w", "--workspace", "--registry", "--cache", "--tag"),
        ),
        "pnpm": (
            ("add", "install", "i"),
            ("--dir", "-C", "--filter"),
        ),
        "yarn": (
            ("add",),
            ("--cwd", "--modules-folder", "--cache-folder", "--registry"),
        ),
        "uv": (
            ("add",),
            ("--features", "-F", "-p", "--package", "--target", "--optional", "--python", "--directory", "--project", "--manifest-path"),
        ),
        "cargo": (
            ("add",),
            ("--features", "-F", "-p", "--package", "--target", "--optional", "--python", "--directory", "--project", "--manifest-path"),
        ),
    }

    if exe in pkg_specs:
        verbs, val_flags = pkg_specs[exe]
        _collect_pkgs(_scan_subcmd(verbs, val_flags), val_flags)
    elif exe == "dotnet":
        start_idx: Optional[int] = None
        if len(tokens) > 2 and tokens[1] == "add" and "package" in tokens[2:]:
            start_idx = tokens.index("package", 2) + 1
        elif len(tokens) > 2 and tokens[1] == "package" and tokens[2] == "add":
            start_idx = 3
        if start_idx is not None:
            i = start_idx
            while i < len(tokens):
                t = tokens[i]
                if t in DOTNET_VAL_FLAGS:
                    i += 2
                elif t.startswith("-"):
                    i += 1
                else:
                    pkgs.append(t)
                    break

    cleaned: list[str] = []
    for raw_pkg in pkgs:
        pkg = raw_pkg.strip().strip("'\"")
        if not pkg or pkg.startswith((".", "/", "~", "http:", "https:", "git:", "git+")):
            continue
        if pkg.startswith("@"):
            cleaned.append("@" + pkg[1:].split("@", 1)[0])
        else:
            cleaned.append(pkg.split("@", 1)[0])
    return cleaned


def extract_global_constraints_section(text: str) -> str:
    """Return the concatenated body of all ``## Global Constraints`` sections in a spec."""
    in_sec = False
    sec_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if GLOBAL_CONSTRAINTS_RE.match(line):
            in_sec = True
            continue
        if in_sec and line.startswith("## "):
            in_sec = False
        if in_sec:
            sec_lines.append(line)
    return "".join(sec_lines)


def build_spec_package_index(workspace: Path, existing_index: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Build or refresh the mtime-keyed cache of ``## Global Constraints`` sections in spec files."""
    specs_dir = workspace / "docs" / "superpowers" / "specs"
    prev_specs = existing_index.get("specs", {}) if isinstance(existing_index, dict) else {}
    specs: dict[str, Any] = {}

    if specs_dir.is_dir():
        for spec_path in sorted(specs_dir.glob("*.md")):
            if not spec_path.is_file():
                continue
            rel = f"docs/superpowers/specs/{spec_path.name}"
            try:
                st = spec_path.stat()
            except OSError:
                continue
            mtime_ns = st.st_mtime_ns
            size = st.st_size
            prev = prev_specs.get(rel)
            if isinstance(prev, dict) and prev.get("mtimeNs") == mtime_ns and prev.get("size") == size:
                specs[rel] = prev
            else:
                raw_text = spec_path.read_text(encoding="utf-8", errors="ignore")
                section = extract_global_constraints_section(raw_text)
                specs[rel] = {
                    "mtimeNs": mtime_ns,
                    "size": size,
                    "sectionText": section,
                }

    return {
        "schemaVersion": CACHE_SCHEMA_VERSION,
        "updatedAt": utc_now_iso(),
        "specs": specs,
    }


def has_glossary_section(text: str) -> bool:
    """Return True if Markdown ends with a non-empty Technical Glossary / Teknik Terimler Sözlüğü H2 section."""
    if not text:
        return False

    in_fence = False
    fence_len = 0
    has_h2 = False
    last_h2_is_glossary = False
    seen_sep = False
    data_after_sep = False
    has_bullet_or_row = False

    for raw_line in text.split("\n"):
        line = raw_line.rstrip("\r")
        if in_fence:
            m_close = re.match(r"^[ \t]*(`{3,})[ \t]*$", line)
            if m_close and len(m_close.group(1)) >= fence_len:
                in_fence = False
                fence_len = 0
            continue

        m_open = re.match(r"^[ \t]*(`{3,})", line)
        if m_open:
            in_fence = True
            fence_len = len(m_open.group(1))
            continue

        if line.startswith("## "):
            has_h2 = True
            seen_sep = False
            data_after_sep = False
            has_bullet_or_row = False
            last_h2_is_glossary = bool(GLOSSARY_H2_RE.match(line))
        elif last_h2_is_glossary:
            if re.match(r"^\|[ \t:|-]+\|[ \t]*$", line):
                seen_sep = True
            elif seen_sep:
                if line.startswith("|") and not re.match(r"^\|[ \t]*$", line):
                    data_after_sep = True
            else:
                if re.match(r"^[ \t]*[-*][ \t]+\*\*[^*]+\*\*", line) or re.match(r"^\|[^-]", line):
                    has_bullet_or_row = True

    if not (has_h2 and last_h2_is_glossary):
        return False
    return data_after_sep if seen_sep else has_bullet_or_row
