# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

CACHE_SCHEMA_VERSION = 1
DEFAULT_DAEMON_TIMEOUT_SEC = 0.35
DEFAULT_HEALTH_READ_MAX_AGE_SEC = 600
DEFAULT_MOBILE_CRASH_MAX_AGE_SEC = 86400


def _pick(local_vars: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    """Return the subset of ``local_vars`` named in ``names`` (skips unbound names)."""
    return {k: local_vars[k] for k in names if k in local_vars}

SQL_CONCAT_RE = re.compile(
    r"(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s.*(['\"]\s*\+\s*[A-Za-z0-9_$(]|\+\s*['\"])",
    re.IGNORECASE,
)
PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
EVAL_CALL_RE = re.compile(r"(?:^|[^a-zA-Z0-9_])eval\s*\(")
GLOBAL_CONSTRAINTS_RE = re.compile(r"^## Global Constraints(?:\s|$)")
WALKTHROUGH_H2_FILE_RE = re.compile(
    r"^##\s+(?:\d+\.\s+)?(?:Dosya Bazlı(?: Tam)? Değişiklik Analizi|File-by-File Change Analysis)\s*$",
    re.IGNORECASE,
)
GLOSSARY_H2_RE = re.compile(r"^## ([0-9]+\. )?(Teknik Terimler Sözlüğü|Technical Glossary)\s*$")
DOTNET_VAL_FLAGS = frozenset(
    ("--version", "-v", "--framework", "-f", "--source", "-s", "--package-directory", "--project", "--file")
)
AUDITOR_BASENAMES = frozenset(("canon-auditor.md", "security-reviewer.md", "pr-auditor.md"))
PBXPROJ_BUNDLE_RE = re.compile(r"PRODUCT_BUNDLE_IDENTIFIER\s*=\s*\"?([^;\n\"]+)\"?\s*;")

WEB_UI_EXTENSIONS = frozenset(
    (".html", ".htm", ".tsx", ".jsx", ".vue", ".svelte", ".astro", ".css", ".scss", ".sass", ".less", ".component.ts")
)
WEB_CONFIG_FILENAMES = frozenset(
    (
        "angular.json",
        "next.config.js",
        "next.config.mjs",
        "next.config.ts",
        "vite.config.js",
        "vite.config.mjs",
        "vite.config.ts",
        "svelte.config.js",
        "astro.config.mjs",
        "nuxt.config.ts",
    )
)
WEB_PACKAGE_DEPS = frozenset(
    ("@angular/core", "react", "react-dom", "vue", "svelte", "next", "nuxt", "astro", "tailwindcss", "solid-js")
)
IMPECCABLE_SAFE_ENV = {
    "DO_NOT_TRACK": "1",
    "IMPECCABLE_LIVE_COPY_AGENT": "off",
    "IMPECCABLE_TELEMETRY_CHANNEL": "disabled",
}
UI_TEST_FILE_RE = re.compile(
    r"(?:\.(?:spec|test)\.(?:[jt]sx?|mjs|cjs)|(?:Tests?|Specs?)\.(?:swift|kt|cs))$",
    re.IGNORECASE,
)
ANDROID_RES_LAYOUT_RE = re.compile(r"(?:^|/)res/layout/[^/]+\.xml$")
UI_SKIP_WALK_DIRS = frozenset(
    (
        ".git",
        ".harness",
        ".impeccable",
        ".superpowers",
        "node_modules",
        ".worktrees",
        "Pods",
        "DerivedData",
        "__pycache__",
        "dist",
        "build",
        "target",
        "bin",
        "obj",
        "medium-kit",
        "tests",
        "test",
        "docs",
        "assets",
        ".agents",
        ".agent",
    )
)


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601 seconds with Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_socket_path() -> Path:
    """Resolve the secure per-user AF_UNIX socket path under /tmp."""
    override = os.environ.get("HARNESS_DAEMON_SOCK", "").strip()
    if override:
        return Path(override)
    return Path(f"/tmp/agy-hd-{os.getuid()}") / "d.sock"


def default_data_dir() -> Path:
    """Resolve the persistent daemon state and log directory."""
    override = os.environ.get("HARNESS_DAEMON_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".gemini" / "antigravity" / "sidecar_data" / "alps-cc-harness-daemon"


def atomic_write_json(target_dir: Path, filename: str, data: Any) -> Path:
    """Atomically write JSON data into ``target_dir/filename`` via temp file and replace."""
    target_dir.mkdir(parents=True, exist_ok=True)
    content = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
    if not content.endswith("\n"):
        content += "\n"
    tmp_path = target_dir / f".{filename}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, target_dir / filename)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return target_dir / filename


def read_json_file(path: Path) -> Optional[dict[str, Any]]:
    """Safely read a JSON object from ``path``, returning None on missing or invalid input."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            parsed = json.load(fh)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


@contextlib.contextmanager
def locked_state_file(state_dir: Path, lock_name: str) -> Iterator[None]:
    """Acquire an exclusive ``fcntl.flock`` advisory lock on ``state_dir/.<lock_name>.lock``."""
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / f".{lock_name}.lock"
    fh = open(lock_path, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()


def _nearest_existing_dir(path: Path) -> Optional[Path]:
    """Walk upward from ``path`` until an existing directory is located."""
    try:
        cur = Path(os.path.expanduser(str(path)))
    except Exception:
        return None
    while True:
        try:
            if cur.is_dir():
                return cur
        except OSError:
            pass
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def _has_git_marker_in_ancestors(start_dir: Path) -> bool:
    """Return True if ``start_dir`` or an ancestor contains a ``.git`` file or directory."""
    try:
        cur = Path(os.path.realpath(str(start_dir)))
    except OSError:
        cur = start_dir
    while True:
        try:
            if (cur / ".git").exists():
                return True
        except OSError:
            pass
        parent = cur.parent
        if parent == cur:
            return False
        cur = parent


def get_git_repo_identity(path: Path) -> tuple[Optional[Path], Optional[Path]]:
    """Resolve ``(worktree_toplevel, git_common_dir)`` for ``path``, or ``(None, None)`` outside git."""
    existing = _nearest_existing_dir(path)
    if existing is None or not _has_git_marker_in_ancestors(existing):
        return None, None
    try:
        real_existing = Path(os.path.realpath(str(existing)))
    except OSError:
        real_existing = existing
    res = _run_git(real_existing, ["rev-parse", "--show-toplevel", "--git-common-dir"])
    if res.returncode != 0:
        return None, None
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        return None, None
    raw_top, raw_common = lines[0], lines[1]
    top_abs = raw_top if os.path.isabs(raw_top) else os.path.join(str(real_existing), raw_top)
    common_abs = raw_common if os.path.isabs(raw_common) else os.path.join(str(real_existing), raw_common)
    try:
        return Path(os.path.realpath(top_abs)), Path(os.path.realpath(common_abs))
    except OSError:
        return Path(os.path.normpath(top_abs)), Path(os.path.normpath(common_abs))


def resolve_linked_worktree(
    base_workspace: Path,
    target_path: Path,
    base_common_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Return the worktree root if ``target_path`` shares ``base_workspace``'s ``git-common-dir``."""
    if base_common_dir is None:
        _, base_common_dir = get_git_repo_identity(base_workspace)
    if base_common_dir is None:
        return None
    target_top, target_common = get_git_repo_identity(target_path)
    if target_top is not None and target_common == base_common_dir:
        return target_top
    return None


def _is_path_within(parent: Path, child: Path) -> bool:
    """Return True if ``child`` is equal to or nested inside ``parent``."""
    try:
        return os.path.commonpath([str(parent), str(child)]) == str(parent)
    except ValueError:
        return False


def resolve_registered_submodule(
    base_workspace: Path,
    target_path: Path,
    base_common_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Return the submodule root if ``target_path`` lies inside a registered Git submodule of ``base_workspace``."""
    base_top, resolved_base_common = get_git_repo_identity(base_workspace)
    if base_common_dir is None:
        base_common_dir = resolved_base_common
    if base_top is None or base_common_dir is None:
        return None

    target_top, target_common = get_git_repo_identity(target_path)
    if target_top is None or target_common is None:
        return None
    if target_top == base_top or target_common == base_common_dir:
        return None
    if not _is_path_within(base_top, target_top):
        return None

    if _is_path_within(base_common_dir, target_common):
        return target_top

    rel_sub = os.path.relpath(str(target_top), str(base_top)).replace(os.sep, "/")
    ls_res = _run_git(base_top, ["ls-files", "--stage", "--", rel_sub])
    if ls_res.returncode == 0:
        for line in ls_res.stdout.splitlines():
            if line.startswith("160000 "):
                return target_top
    return None


def list_linked_worktrees(workspace: Path) -> list[dict[str, str]]:
    """Return active non-bare git worktrees sharing ``workspace``'s repository."""
    res = _run_git(workspace, ["worktree", "list", "--porcelain"])
    if res.returncode != 0:
        return []

    worktrees: list[dict[str, str]] = []
    cur_raw = ""
    cur_branch = "HEAD"
    cur_bare = False

    def flush_entry() -> None:
        if not cur_raw or cur_bare:
            return
        wt_dir = Path(cur_raw)
        if not wt_dir.is_dir():
            return
        try:
            real_wt = os.path.realpath(cur_raw)
        except OSError:
            real_wt = cur_raw
        worktrees.append({"path": real_wt, "rawPath": cur_raw, "branch": cur_branch})

    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            flush_entry()
            cur_raw = ""
            cur_branch = "HEAD"
            cur_bare = False
            continue
        if line.startswith("worktree "):
            cur_raw = line[len("worktree ") :].strip()
        elif line.startswith("branch "):
            b_ref = line[len("branch ") :].strip()
            cur_branch = b_ref[len("refs/heads/") :] if b_ref.startswith("refs/heads/") else (b_ref or "HEAD")
        elif line == "detached":
            cur_branch = "HEAD"
        elif line == "bare":
            cur_bare = True

    flush_entry()
    return worktrees


def is_harness_ignored(workspace: Path) -> bool:
    """Return True when the workspace opts out of harness enforcement via ``.harness-ignore``."""
    return (workspace / ".harness-ignore").is_file()


def _run_git(workspace: Path, args: list[str], stdin_data: Optional[str] = None) -> subprocess.CompletedProcess[str]:
    """Run a bounded git command scoped to ``workspace`` with text output."""
    cmd = ["git", "-C", str(workspace), *args]
    timeout_sec = max(1, int(os.environ.get("HARNESS_GIT_TIMEOUT_SEC", "15")))
    try:
        return subprocess.run(
            cmd,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args=cmd, returncode=124, stdout="", stderr="git timed out")


def ensure_harness_git_exclude(workspace: Path) -> None:
    """Idempotently add ``.harness/`` to the git repository's local info/exclude file."""
    res = _run_git(workspace, ["rev-parse", "--is-inside-work-tree"])
    if res.returncode != 0:
        return
    excl_res = _run_git(workspace, ["rev-parse", "--git-path", "info/exclude"])
    if excl_res.returncode != 0:
        return
    exclude_rel = excl_res.stdout.strip()
    if not exclude_rel:
        return
    exclude_path = Path(exclude_rel) if os.path.isabs(exclude_rel) else (workspace / exclude_rel)
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = ""
    if exclude_path.is_file():
        existing = exclude_path.read_text(encoding="utf-8", errors="replace")
    lines = existing.splitlines()
    if ".harness/" not in lines:
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        with open(exclude_path, "a", encoding="utf-8") as fh:
            fh.write(f"{prefix}.harness/\n")


REFERENCE_TRANSACTION_START_MARKER = "# >>> ALPS-CC-HARNESS-REF-TX-START"
REFERENCE_TRANSACTION_END_MARKER = "# <<< ALPS-CC-HARNESS-REF-TX-END"
_REFERENCE_TRANSACTION_USER_CHAIN_MARKER = "# ALPS-CC-HARNESS-USER-CHAIN"


def _build_reference_transaction_harness_block() -> str:
    """Return the Bash 3.2-compatible harness block for Git's ``reference-transaction`` hook."""
    return "\n".join(
        [
            REFERENCE_TRANSACTION_START_MARKER,
            'if [ "${1:-}" = "prepared" ]; then',
            '  if [ "${_HARNESS_REF_TX_BUFFERED:-}" = "pid:$$" ]; then',
            '    _harness_tx_lines="${_HARNESS_REF_TX_INPUT:-}"',
            "  else",
            '    _harness_tx_lines="$(cat)"',
            "  fi",
            '  _harness_remote_rc=0',
            '  _harness_remotes="$(git remote 2>/dev/null)" || _harness_remote_rc=$?',
            '  if [ "$_harness_remote_rc" -ne 0 ] || [ -n "$_harness_remotes" ]; then',
            '    while IFS=\' \' read -r _harness_old_oid _harness_new_oid _harness_ref_name || [ -n "${_harness_ref_name:-}" ]; do',
            '      [ -z "$_harness_ref_name" ] && continue',
            '      case "$_harness_ref_name" in',
            "        refs/heads/main|refs/heads/master)",
            '          case "$_harness_new_oid" in',
            "            0000000000000000000000000000000000000000|0000000000000000000000000000000000000000000000000000000000000000)",
            "              ;;",
            "            *)",
            '              if [ "$_harness_remote_rc" -ne 0 ]; then',
            '                echo "[alps-cc-harness] Blocked local update to protected branch \'${_harness_ref_name#refs/heads/}\' (failed to inspect git remotes)." >&2',
            "                exit 1",
            "              fi",
            '              _harness_short="${_harness_ref_name#refs/heads/}"',
            '              _harness_remote_oid="$(git rev-parse --verify --quiet "refs/remotes/origin/${_harness_short}" 2>/dev/null || git rev-parse --verify --quiet "${_harness_short}@{upstream}" 2>/dev/null || true)"',
            '              if [ -z "$_harness_remote_oid" ]; then',
            '                for _harness_cand_oid in $(git for-each-ref --format=\'%(objectname)\' "refs/remotes/*/${_harness_short}" 2>/dev/null || true); do',
            '                  _harness_remote_oid="$_harness_cand_oid"',
            '                  [ "$_harness_new_oid" = "$_harness_cand_oid" ] && break',
            "                done",
            "              fi",
            '              if [ -n "$_harness_remote_oid" ] && [ "$_harness_new_oid" != "$_harness_remote_oid" ]; then',
            '                echo "[alps-cc-harness] Blocked local update to protected branch \'$_harness_short\' (use a feature branch and Pull Request; fast-forward from origin/$_harness_short is allowed)." >&2',
            "                exit 1",
            "              fi",
            '              if [ -z "$_harness_remote_oid" ]; then',
            '                _harness_head_born=0',
            '                git rev-parse --verify --quiet HEAD >/dev/null 2>&1 && _harness_head_born=1',
            '                case "$_harness_old_oid:$_harness_head_born" in',
            '                  0000000000000000000000000000000000000000:0|0000000000000000000000000000000000000000000000000000000000000000:0)',
            "                    ;;",
            "                  *)",
            '                    echo "[alps-cc-harness] Blocked local update to protected branch \'$_harness_short\' (remote configured but remote tracking ref is missing)." >&2',
            "                    exit 1",
            "                    ;;",
            "                esac",
            "              fi",
            "              ;;",
            "          esac",
            "          ;;",
            "      esac",
            '    done <<< "$_harness_tx_lines"',
            "  fi",
            "fi",
            REFERENCE_TRANSACTION_END_MARKER,
        ]
    )


def _inspect_reference_transaction_block(hook_text: str) -> tuple[bool, int, int, bool, bool]:
    """Return ``(is_current, start_idx, end_idx, is_chained, has_env_reset)`` for a reference-transaction hook."""
    chain_boundary = ') <<< "$_HARNESS_REF_TX_INPUT"\n'
    is_chained = _REFERENCE_TRANSACTION_USER_CHAIN_MARKER in hook_text
    search_from = 0
    if is_chained:
        cb_idx = hook_text.rfind(chain_boundary)
        if cb_idx >= 0:
            search_from = cb_idx + len(chain_boundary)
    start_idx = hook_text.find(REFERENCE_TRANSACTION_START_MARKER, search_from)
    end_pos = (
        hook_text.find(REFERENCE_TRANSACTION_END_MARKER, start_idx + len(REFERENCE_TRANSACTION_START_MARKER))
        if start_idx >= 0
        else -1
    )
    if start_idx < 0 or end_pos < 0:
        return False, start_idx, -1, is_chained, False
    end_idx = end_pos + len(REFERENCE_TRANSACTION_END_MARKER)
    expected_prefix = "unset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT"
    has_env_reset = expected_prefix in hook_text[:start_idx]
    has_pid_marker = (not is_chained) or ('_HARNESS_REF_TX_BUFFERED="pid:$$"' in hook_text[:start_idx])
    is_current = (
        hook_text[start_idx:end_idx] == _build_reference_transaction_harness_block()
        and has_env_reset
        and has_pid_marker
    )
    return is_current, start_idx, end_idx, is_chained, has_env_reset


def _is_reference_transaction_block_current(hook_text: str) -> bool:
    """Return True if ``hook_text`` holds an up-to-date harness ``reference-transaction`` sentinel block."""
    return _inspect_reference_transaction_block(hook_text)[0]
