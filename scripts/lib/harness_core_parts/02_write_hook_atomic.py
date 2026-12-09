# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _write_hook_atomic(hook_path: Path, content: str) -> None:
    """Atomically write ``hook_path`` with mode ``0755`` using thread-safe ``mkstemp``."""
    fd, tmp_name = tempfile.mkstemp(prefix=f".{hook_path.name}.tmp.", dir=str(hook_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
        os.chmod(tmp_name, 0o755)
        os.replace(tmp_name, hook_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def ensure_reference_transaction_hook(workspace: Path) -> str:
    """Idempotently install or update the Git ``reference-transaction`` hook in the common hooks dir."""
    if is_harness_ignored(workspace):
        return "ignored"
    res = _run_git(workspace, ["rev-parse", "--git-common-dir"])
    if res.returncode != 0 or not res.stdout.strip():
        return "not_git"
    raw_common = res.stdout.strip()
    common_dir = Path(raw_common) if os.path.isabs(raw_common) else (workspace / raw_common)
    try:
        common_dir = Path(os.path.realpath(str(common_dir)))
    except OSError:
        pass
    if not common_dir.is_dir():
        return "not_git"

    hooks_dir = common_dir / "hooks"
    if hooks_dir.is_symlink() or (hooks_dir.exists() and not hooks_dir.is_dir()):
        return "user_hook_preserved"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "reference-transaction"
    block = _build_reference_transaction_harness_block()

    if hook_path.is_symlink() or hook_path.is_dir():
        return "user_hook_preserved"

    if not hook_path.exists():
        _write_hook_atomic(
            hook_path,
            f"#!/usr/bin/env bash\nunset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT\n{block}\n",
        )
        return "installed"

    try:
        fd = os.open(str(hook_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return "user_hook_preserved"
    try:
        hook_st_mode = os.fstat(fd).st_mode
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    except OSError:
        return "user_hook_preserved"
    finally:
        os.close(fd)
    if b"\x00" in raw_bytes:
        return "user_hook_preserved"
    try:
        existing = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        if not raw_bytes.lstrip().startswith(b"#!"):
            return "user_hook_preserved"
        existing = raw_bytes.decode("utf-8", errors="replace")
    is_current, start_idx, end_idx, is_chained, has_env_reset = _inspect_reference_transaction_block(existing)
    if start_idx >= 0 and end_idx >= 0:
        expected_prefix = "unset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT"
        if is_current:
            try:
                if not hook_path.is_symlink():
                    fd = os.open(str(hook_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    try:
                        st_mode = os.fstat(fd).st_mode
                        if not (st_mode & 0o100):
                            os.fchmod(fd, (st_mode & 0o777) | 0o100)
                    finally:
                        os.close(fd)
            except OSError:
                pass
            return "unchanged"
        prefix = existing[:start_idx]
        if is_chained:
            prefix = re.sub(r'_HARNESS_REF_TX_BUFFERED=(?:1|"1"|\'1\')', '_HARNESS_REF_TX_BUFFERED="pid:$$"', prefix)
            if expected_prefix not in prefix:
                if '_HARNESS_REF_TX_BUFFERED="pid:$$"' in prefix:
                    prefix = prefix.replace(
                        '_HARNESS_REF_TX_BUFFERED="pid:$$"',
                        f'{expected_prefix}\n_HARNESS_REF_TX_BUFFERED="pid:$$"',
                        1,
                    )
                else:
                    prefix = f"{prefix}{expected_prefix}\n"
        elif not has_env_reset:
            if prefix.startswith("#!"):
                nl = prefix.find("\n")
                if nl >= 0:
                    prefix = prefix[: nl + 1] + expected_prefix + "\n" + prefix[nl + 1 :]
                else:
                    prefix = prefix + "\n" + expected_prefix + "\n"
            else:
                prefix = expected_prefix + "\n" + prefix
        updated = prefix + block + existing[end_idx:]
        if not updated.endswith("\n"):
            updated += "\n"
        _write_hook_atomic(hook_path, updated)
        return "updated"

    lines = existing.splitlines(keepends=True)
    first_line = lines[0].strip() if lines else ""
    is_posix_shell = True
    body_lines = lines
    if first_line.startswith("#!"):
        shebang_parts = first_line[2:].strip().split()
        if not shebang_parts:
            is_posix_shell = False
        else:
            interp = os.path.basename(shebang_parts[0])
            if interp == "env":
                arg_idx = 1
                while arg_idx < len(shebang_parts) and shebang_parts[arg_idx].startswith("-"):
                    arg_idx += 1
                interp = os.path.basename(shebang_parts[arg_idx]) if arg_idx < len(shebang_parts) else ""
            is_posix_shell = interp in ("sh", "bash")
        if is_posix_shell:
            body_lines = lines[1:]

    if not is_posix_shell:
        return "user_hook_preserved"

    if not (hook_st_mode & 0o111):
        return "user_hook_preserved"

    user_body = "".join(body_lines).rstrip("\n")
    has_code_line = any(ln.strip() and not ln.lstrip().startswith("#") for ln in user_body.splitlines())
    if not has_code_line:
        user_body = f"{user_body}\n:" if user_body.strip() else ":"
    chained_content = (
        "#!/usr/bin/env bash\n"
        f"{_REFERENCE_TRANSACTION_USER_CHAIN_MARKER}\n"
        "unset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT\n"
        '_HARNESS_REF_TX_BUFFERED="pid:$$"\n'
        '_HARNESS_REF_TX_INPUT="$(cat)"\n'
        "(\n"
        f"{user_body}\n"
        ') <<< "$_HARNESS_REF_TX_INPUT"\n'
        "_harness_user_rc=$?\n"
        'if [ "$_harness_user_rc" -ne 0 ]; then\n'
        '  exit "$_harness_user_rc"\n'
        "fi\n"
        f"{block}\n"
    )
    _write_hook_atomic(hook_path, chained_content)
    return "chained"


def get_branch_name(workspace: Path) -> str:
    """Return active symbolic branch name or ``HEAD`` when detached."""
    res = _run_git(workspace, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    branch = res.stdout.strip() if res.returncode == 0 else ""
    return branch or "HEAD"


def slugify_branch(branch: str) -> str:
    """Convert a branch name into the canonical filesystem-safe slug."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", branch).strip("-")
    return slug or "default"


def get_branch_slug(workspace: Path) -> str:
    """Return canonical branch slug, ``detached-wt-<name>`` for linked worktrees, or ``detached-<7-char-sha>``."""
    res = _run_git(workspace, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    branch = res.stdout.strip() if res.returncode == 0 else ""
    if branch:
        return slugify_branch(branch)

    gd_res = _run_git(workspace, ["rev-parse", "--git-dir", "--git-common-dir"])
    if gd_res.returncode == 0:
        lines = [line.rstrip("\r\n") for line in gd_res.stdout.splitlines() if line.strip()]
        if len(lines) >= 2:
            raw_gd, raw_cd = lines[0], lines[1]
            gd_abs = raw_gd if os.path.isabs(raw_gd) else os.path.join(str(workspace), raw_gd)
            cd_abs = raw_cd if os.path.isabs(raw_cd) else os.path.join(str(workspace), raw_cd)
            try:
                real_gd = Path(os.path.realpath(gd_abs))
                real_cd = Path(os.path.realpath(cd_abs))
                if real_gd != real_cd and real_gd.parent.name == "worktrees" and real_gd.name:
                    return f"detached-wt-{slugify_branch(real_gd.name)}"
            except OSError:
                pass

    sha_res = _run_git(workspace, ["rev-parse", "--short=7", "HEAD"])
    short_sha = sha_res.stdout.strip() if sha_res.returncode == 0 else ""
    return f"detached-{short_sha}" if short_sha else "detached-unknown"


def get_head_oid(workspace: Path) -> str:
    """Return full HEAD commit SHA or ``UNBORN`` when repository has no commits."""
    res = _run_git(workspace, ["rev-parse", "--verify", "--quiet", "HEAD"])
    if res.returncode != 0:
        return "UNBORN"
    oid = res.stdout.strip()
    return oid or "UNBORN"


def get_state_dir(workspace: Path) -> Path:
    """Ensure ``.harness/state/<slug>`` exists and is excluded from git tracking."""
    slug = get_branch_slug(workspace)
    state_dir = workspace / ".harness" / "state" / slug
    state_dir.mkdir(parents=True, exist_ok=True)
    ensure_harness_git_exclude(workspace)
    return state_dir


def get_cache_dir(workspace: Path) -> Path:
    """Ensure ``.harness/cache`` exists and is excluded from git tracking."""
    cache_dir = workspace / ".harness" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    ensure_harness_git_exclude(workspace)
    return cache_dir


def compute_code_tree_sha(workspace: Path, ref: str = "HEAD") -> str:
    """Compute deterministic git tree SHA excluding walkthroughs and parking-lot docs.

    Matches ``harness_code_tree_sha`` in ``common.sh`` byte-for-byte. Returns
    ``UNBORN`` when the target ref does not resolve.
    """
    verify = _run_git(workspace, ["rev-parse", "--verify", "--quiet", ref])
    if verify.returncode != 0:
        return "UNBORN"

    ls_res = _run_git(workspace, ["-c", "core.quotePath=true", "ls-tree", "-r", ref])
    if ls_res.returncode != 0:
        return "UNBORN"

    kept_lines: list[str] = []
    for line in ls_res.stdout.splitlines(keepends=True):
        tab_idx = line.find("\t")
        if tab_idx != -1:
            rel_path = line[tab_idx + 1 :].rstrip("\r\n")
            if rel_path.startswith("docs/walkthroughs/") or rel_path == "docs/parking-lot.md":
                continue
        kept_lines.append(line)

    hash_res = _run_git(workspace, ["hash-object", "--stdin"], stdin_data="".join(kept_lines))
    return hash_res.stdout.strip() if hash_res.returncode == 0 else "UNBORN"


SECURITY_TREE_EXCLUDED_PREFIXES = (
    "tests/",
    "docs/superpowers/",
    "docs/walkthroughs/",
    "docs/canon/",
)
SECURITY_TREE_EXCLUDED_FILES = frozenset(("docs/parking-lot.md", "README.md"))
HEX_OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


def _is_security_tree_excluded(rel_path: str) -> bool:
    """Return True when ``rel_path`` is a test or documentation surface excluded from ``securityTreeSha``."""
    norm = _normalize_rel_path(rel_path) if "./" in rel_path else rel_path
    return norm.startswith(SECURITY_TREE_EXCLUDED_PREFIXES) or norm in SECURITY_TREE_EXCLUDED_FILES


def compute_security_tree_sha(workspace: Path, ref: str = "HEAD") -> str:
    """Compute deterministic git tree SHA over runtime/enforcement/rule/agent/hook/plugin surfaces.

    Excludes ``tests/*``, ``docs/superpowers/*``, ``docs/walkthroughs/*``,
    ``docs/canon/*``, ``docs/parking-lot.md``, and ``README.md``. Returns
    ``UNBORN`` when the target ref does not resolve.
    """
    if not ref or ref.startswith("-"):
        return "UNBORN"
    verify = _run_git(workspace, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    if verify.returncode != 0:
        return "UNBORN"

    ls_res = _run_git(workspace, ["-c", "core.quotePath=true", "ls-tree", "-r", ref])
    if ls_res.returncode != 0:
        return "UNBORN"

    kept_lines: list[str] = []
    for line in ls_res.stdout.splitlines(keepends=True):
        tab_idx = line.find("\t")
        if tab_idx != -1:
            rel_path = line[tab_idx + 1 :].rstrip("\r\n")
            if _is_security_tree_excluded(rel_path):
                continue
        kept_lines.append(line)

    hash_res = _run_git(workspace, ["hash-object", "--stdin"], stdin_data="".join(kept_lines))
    return hash_res.stdout.strip() if hash_res.returncode == 0 else "UNBORN"


def _count_redirect_lt(s: str, i: int) -> tuple[int, int]:
    """Count consecutive ``<`` chars starting at ``s[i]``, skipping ``\\<newline>`` continuations."""
    n = len(s)
    count = 0
    j = i
    while j < n:
        if s[j] == "<":
            count += 1
            j += 1
        elif j + 1 < n and s[j] == "\\" and s[j + 1] == "\n":
            j += 2
        else:
            break
    return count, j


def _parse_heredoc_spec(s: str, i: int) -> tuple[int, str, Optional[tuple[str, bool, bool]], bool]:
    """Parse ``<<[-]DELIM`` at ``s[i:]``, returning ``(next_i, matched_text, pending_entry, malformed)``."""
    n = len(s)
    _, after_lt = _count_redirect_lt(s, i)
    j = after_lt
    while j + 1 < n and s[j] == "\\" and s[j + 1] == "\n":
        j += 2
    strip_tabs = j < n and s[j] == "-"
    op = "<<-" if strip_tabs else "<<"
    chunks = [op]
    if strip_tabs:
        j += 1
    while j < n and s[j] in (" ", "\t"):
        chunks.append(s[j])
        j += 1
    d_chars: list[str] = []
    d_quoted = False
    d_single = False
    d_double = False
    d_esc = False
    while j < n:
        dc = s[j]
        if d_esc:
            d_chars.append(dc)
            d_esc = False
            chunks.append(dc)
            j += 1
            continue
        if dc == "\\" and not d_single:
            if j + 1 < n and s[j + 1] == "\n":
                chunks.append("\\\n")
                j += 2
                continue
            d_quoted = True
            d_esc = True
            chunks.append(dc)
            j += 1
            continue
        if dc == "'" and not d_double:
            d_quoted = True
            d_single = not d_single
            chunks.append(dc)
            j += 1
            continue
        if dc == '"' and not d_single:
            d_quoted = True
            d_double = not d_double
            chunks.append(dc)
            j += 1
            continue
        if not d_single and not d_double and dc in (" ", "\t", "\r", "\n", ";", "&", "|", "(", ")", "<", ">"):
            break
        d_chars.append(dc)
        chunks.append(dc)
        j += 1
    delim_str = "".join(d_chars)
    malformed = d_single or d_double or d_esc or (
        not d_quoted and (not delim_str or any(ch in delim_str for ch in ("}", "{", "(", ")", "$", "`")))
    )
    entry = (delim_str, strip_tabs, d_quoted) if (not malformed and (d_chars or d_quoted)) else None
    return j, "".join(chunks), entry, malformed


def _ends_with_unescaped_backslash(line: str) -> bool:
    """Return True if ``line`` ends with an odd number of backslashes."""
    cnt = 0
    idx = len(line) - 1
    while idx >= 0 and line[idx] == "\\":
        cnt += 1
        idx -= 1
    return (cnt % 2) == 1


def _consume_heredoc_bodies(
    cmd_line: str,
    start_pos: int,
    pending_heredocs: list[tuple[int, str, bool, bool]],
    capture_raw_spans: bool = False,
) -> tuple[int, list[tuple[int, str]], bool]:
    """Consume heredoc bodies starting at ``start_pos``; return ``(next_pos, bodies, unterminated)``."""
    pos = start_pos
    n = len(cmd_line)
    bodies: list[tuple[int, str]] = []
    unterminated = False
    for seg_idx, d_word, strip_tabs, d_quoted in pending_heredocs:
        body_chunks: list[str] = []
        closed = False
        line_continued = False
        while pos < n:
            nl = cmd_line.find("\n", pos)
            if nl < 0:
                raw_line = cmd_line[pos:]
                pos = n
            else:
                raw_line = cmd_line[pos:nl]
                pos = nl + 1
            chk = raw_line.lstrip("\t") if strip_tabs else raw_line
            line_with_nl = raw_line + ("\n" if nl >= 0 else "")
            if not line_continued and chk.rstrip("\r") == d_word:
                closed = True
                if capture_raw_spans:
                    body_chunks.append(line_with_nl)
                break
            if capture_raw_spans or not d_quoted:
                if capture_raw_spans and not d_quoted and nl >= 0 and _ends_with_unescaped_backslash(raw_line):
                    body_chunks.append(raw_line[:-1])
                else:
                    body_chunks.append(line_with_nl)
            line_continued = (not d_quoted) and (nl >= 0) and _ends_with_unescaped_backslash(raw_line)
            if nl < 0:
                break
        if not closed:
            unterminated = True
        if body_chunks and (capture_raw_spans or not d_quoted):
            bodies.append((seg_idx, "".join(body_chunks)))
    pending_heredocs.clear()
    return pos, bodies, unterminated
