"""Git worktree resolution, cryptographic tree SHAs, AGENTS.md splitter, reference-transaction lock, and telemetry."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl, hashlib, json, os, re, subprocess, threading  # noqa: E401
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Union

from harness_lib import (
    HARNESS_EVOLVED_END, HARNESS_EVOLVED_START, HarnessContext,
    close_lifecycle, config as config_mod, normalize_rel_path, validate_metric_payload,
)

HEX_OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
SECURITY_TREE_EXCLUDED_PREFIXES: tuple[str, ...] = ("tests/", "docs/superpowers/", "docs/walkthroughs/", "docs/canon/")
SECURITY_TREE_EXCLUDED_FILES: frozenset[str] = frozenset(("docs/parking-lot.md", "README.md", "AGENTS.md"))

REF_TX_START_MARKER = "# >>> ALPS-CC-HARNESS-REF-TX-START"
REF_TX_END_MARKER = "# <<< ALPS-CC-HARNESS-REF-TX-END"
REF_TX_CHAIN_MARKER = "# ALPS-CC-HARNESS-USER-CHAIN"

@dataclass
class AgentsMdSplit:
    """Parsed structure and integrity digest of a project root AGENTS.md file."""
    user_section: str
    evolved_block: str
    evolved_inner: str
    evolved_sha256: str
    evolved_bytes: int
    has_markers: bool
    marker_valid: bool
    error: str = ""
def utc_now_iso() -> str: return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def sha256_bytes(data: bytes) -> str: return hashlib.sha256(data).hexdigest()
def sha256_text(text: str) -> str: return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()
def is_path_within(parent: Path, child: Path) -> bool:
    """Return True when child resolves inside or equal to parent."""
    try:
        return os.path.commonpath([str(parent.resolve()), str(child.resolve())]) == str(parent.resolve())
    except (OSError, ValueError):
        return False
def compute_rounds_state_sha256(rounds_data: Mapping[str, Any]) -> str:
    """Compute tamper-detection SHA-256 over review-rounds-<kind>.json excluding roundsStateSha256."""
    filtered = {k: v for k, v in rounds_data.items() if k != "roundsStateSha256"}
    return sha256_text(json.dumps(filtered, sort_keys=True, separators=(",", ":"), ensure_ascii=False))

@contextlib.contextmanager
def locked_state_file(state_dir: Path, lock_name: str) -> Iterator[None]:
    """Acquire an exclusive fcntl.flock advisory lock strictly inside project state_dir."""
    state_dir.mkdir(parents=True, exist_ok=True)
    fh = open(state_dir / f".{lock_name}.lock", "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()
def atomic_write_text(target_path: Path, content: str, mode: Optional[int] = None) -> Path:
    """Atomically write text using a sibling temp file in target_path.parent (never /tmp)."""
    parent = target_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp_path = parent / f".{target_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, target_path)
    except BaseException:
        with contextlib.suppress(OSError):
            if tmp_path.exists():
                tmp_path.unlink()
        raise
    return target_path
def atomic_write_json(target_dir: Path, filename: str, data: Any) -> Path:
    """Atomically serialize JSON into target_dir/filename without touching /tmp."""
    rendered = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
    return atomic_write_text(target_dir / filename, rendered if rendered.endswith("\n") else rendered + "\n")
def read_json_file(path: Path) -> Optional[dict[str, Any]]:
    """Safely parse a JSON object from path, returning None when missing or malformed."""
    try:
        if not path.is_file():
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
def iter_project_files_safe(root: Path) -> Iterator[Path]:
    """Walk root with followlinks=False so self-hosting plugin symlinks never recurse."""
    skip = {".git", ".harness", ".worktrees", "__pycache__", "node_modules"}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in sorted(dirnames) if d not in skip and not os.path.islink(os.path.join(dirpath, d))]
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if not fpath.is_symlink():
                yield fpath
def run_git(workspace: Path, args: list[str], stdin_data: Optional[str] = None, timeout_sec: int = 15) -> subprocess.CompletedProcess[str]:
    """Run a bounded git subprocess scoped to workspace."""
    cmd = ["git", "-C", str(workspace), *args]
    try:
        return subprocess.run(cmd, input=stdin_data, capture_output=True, text=True, timeout=max(1, timeout_sec))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args=cmd, returncode=124, stdout="", stderr="git timed out")
def _nearest_existing_dir(path: Path) -> Optional[Path]:
    cur = path
    while True:
        with contextlib.suppress(OSError):
            if cur.is_dir():
                return cur
        if cur.parent == cur:
            return None
        cur = cur.parent
def _has_git_marker_in_ancestors(start_dir: Path) -> bool:
    cur = start_dir.resolve()
    while True:
        with contextlib.suppress(OSError):
            if (cur / ".git").exists():
                return True
        if cur.parent == cur:
            return False
        cur = cur.parent
def resolve_git_roots(path: Union[str, Path]) -> tuple[Optional[Path], Optional[Path], Optional[Path]]:
    """Resolve (worktree_toplevel, main_project_root, git_common_dir) for path."""
    existing = _nearest_existing_dir(Path(path))
    if existing is None or not _has_git_marker_in_ancestors(existing):
        return None, None, None
    real_ex = existing.resolve()
    res = run_git(real_ex, ["rev-parse", "--show-toplevel", "--git-common-dir"])
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()] if res.returncode == 0 else []
    if len(lines) < 2:
        return None, None, None
    wt_top = Path(lines[0]).resolve() if os.path.isabs(lines[0]) else (real_ex / lines[0]).resolve()
    common_dir = Path(lines[1]).resolve() if os.path.isabs(lines[1]) else (real_ex / lines[1]).resolve()
    if common_dir.name == ".git":
        main_root = common_dir.parent.resolve()
    else:
        main_root = wt_top
        wt_list = run_git(real_ex, ["worktree", "list", "--porcelain"])
        if wt_list.returncode == 0:
            for ln in wt_list.stdout.splitlines():
                if ln.startswith("worktree "):
                    main_root = Path(ln[9:].strip()).resolve()
                    break
    return wt_top, main_root, common_dir
def slugify_branch(branch: str) -> str: return re.sub(r"[^A-Za-z0-9]+", "-", branch).strip("-") or "default"
def get_branch_name(workspace: Path) -> str:
    res = run_git(workspace, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    return (res.stdout.strip() if res.returncode == 0 else "") or "HEAD"
def get_branch_slug(workspace: Path, branch: Optional[str] = None) -> str:
    active = branch if branch is not None else get_branch_name(workspace)
    if active and active != "HEAD":
        return slugify_branch(active)
    gd_res = run_git(workspace, ["rev-parse", "--git-dir", "--git-common-dir"])
    lines = [ln.strip() for ln in gd_res.stdout.splitlines() if ln.strip()] if gd_res.returncode == 0 else []
    if len(lines) >= 2:
        gd = Path(lines[0]).resolve() if os.path.isabs(lines[0]) else (workspace / lines[0]).resolve()
        cd = Path(lines[1]).resolve() if os.path.isabs(lines[1]) else (workspace / lines[1]).resolve()
        if gd != cd and gd.parent.name == "worktrees" and gd.name:
            return f"detached-wt-{slugify_branch(gd.name)}"
    sha_res = run_git(workspace, ["rev-parse", "--short=7", "HEAD"])
    short = sha_res.stdout.strip() if sha_res.returncode == 0 else ""
    return f"detached-{short}" if short else "detached-unknown"
def get_head_oid(workspace: Path, ref: str = "HEAD") -> str:
    if not ref or ref.startswith("-"):
        return "UNBORN"
    res = run_git(workspace, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    oid = res.stdout.strip() if res.returncode == 0 else ""
    return oid if HEX_OID_RE.fullmatch(oid) else "UNBORN"
def resolve_base_branch(workspace: Path, preferred: str = "") -> str:
    """Resolve the integration base: configured baseBranch (local, then origin/) else main|master|trunk."""
    pref = (preferred or "").strip()
    if pref and not pref.startswith("-"):
        for cand in (f"refs/heads/{pref}", f"refs/remotes/origin/{pref}"):
            if run_git(workspace, ["rev-parse", "--verify", "--quiet", cand]).returncode == 0:
                return pref if cand.startswith("refs/heads/") else f"origin/{pref}"
    for cand in ("refs/heads/main", "refs/heads/master", "refs/heads/trunk", "origin/main", "origin/master", "origin/trunk"):
        if run_git(workspace, ["rev-parse", "--verify", "--quiet", cand]).returncode == 0:
            return cand[11:] if cand.startswith("refs/heads/") else cand
    return ""
def is_security_tree_excluded(rel_path: str) -> bool:
    norm = normalize_rel_path(rel_path)
    return norm.startswith(SECURITY_TREE_EXCLUDED_PREFIXES) or norm in SECURITY_TREE_EXCLUDED_FILES
def _filtered_tree_sha(workspace: Path, ref: str, exclude_fn: Callable[[str], bool]) -> str:
    if get_head_oid(workspace, ref) == "UNBORN":
        return "UNBORN"
    ls_res = run_git(workspace, ["-c", "core.quotePath=true", "ls-tree", "-r", ref])
    if ls_res.returncode != 0:
        return "UNBORN"
    kept = []
    for line in ls_res.stdout.splitlines(keepends=True):
        tab = line.find("\t")
        if tab != -1 and exclude_fn(line[tab + 1 :].rstrip("\r\n")):
            continue
        kept.append(line)
    h_res = run_git(workspace, ["hash-object", "--stdin"], stdin_data="".join(kept))
    return h_res.stdout.strip() if h_res.returncode == 0 else "UNBORN"
def compute_code_tree_sha(workspace: Path, ref: str = "HEAD") -> str:
    """Compute deterministic git tree SHA excluding docs/walkthroughs/* and docs/parking-lot.md."""
    return _filtered_tree_sha(workspace, ref, lambda p: p.startswith("docs/walkthroughs/") or p == "docs/parking-lot.md")
def compute_security_tree_sha(workspace: Path, ref: str = "HEAD") -> str:
    """Compute deterministic git tree SHA over security-sensitive production/runtime surfaces."""
    return _filtered_tree_sha(workspace, ref, is_security_tree_excluded)
def split_agents_md(text: str) -> AgentsMdSplit:
    """Parse root AGENTS.md into user section + HARNESS_EVOLVED block with strict marker integrity."""
    norm = text.replace("\r\n", "\n")
    s_cnt, e_cnt = norm.count(HARNESS_EVOLVED_START), norm.count(HARNESS_EVOLVED_END)
    if s_cnt == 0 and e_cnt == 0:
        return AgentsMdSplit(norm, "", "", "", 0, False, True)
    if s_cnt != 1 or e_cnt != 1:
        return AgentsMdSplit(norm, "", "", "", 0, True, False, f"Expected 1 HARNESS_EVOLVED pair, got start={s_cnt} end={e_cnt}")
    s_idx, e_idx = norm.find(HARNESS_EVOLVED_START), norm.find(HARNESS_EVOLVED_END)
    if e_idx < s_idx:
        return AgentsMdSplit(norm, "", "", "", 0, True, False, "HARNESS_EVOLVED_END precedes HARNESS_EVOLVED_START")
    b_end = e_idx + len(HARNESS_EVOLVED_END)
    block = norm[s_idx:b_end]
    inner = norm[s_idx + len(HARNESS_EVOLVED_START) : e_idx].strip()
    before, after = norm[:s_idx].rstrip("\n"), norm[b_end:].lstrip("\n")
    user_sec = f"{before}\n\n{after}".strip() if (before and after) else (before or after)
    return AgentsMdSplit(user_sec, block, inner, sha256_text(block), len(block.encode("utf-8")), True, True)
def render_agents_md(user_section: str, evolved_inner: str, max_evolved_bytes: int = 3072) -> str:
    """Combine user rules section (never truncated) with a capped HARNESS_EVOLVED block."""
    parsed = split_agents_md(user_section)
    clean_user = (parsed.user_section if parsed.marker_valid else user_section).rstrip()
    inner = evolved_inner.strip() or "<!-- Managed by harness evolve (AGR-NNN rules) -->"
    block = f"{HARNESS_EVOLVED_START}\n{inner}\n{HARNESS_EVOLVED_END}"
    b_len = len(block.encode("utf-8"))
    if b_len > max_evolved_bytes:
        raise ValueError(f"HARNESS_EVOLVED block ({b_len} bytes) exceeds cap ({max_evolved_bytes} bytes)")
    return f"{clean_user}\n\n{block}\n" if clean_user else f"{block}\n"
def sanitize_conv_id(conversation_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", (conversation_id or "").strip()).strip("-") or "default"
def load_conv_state(main_project_root: Path, conversation_id: str) -> dict[str, Any]:
    cid = sanitize_conv_id(conversation_id)
    existing = read_json_file(main_project_root / ".harness" / "state" / f"conv-{cid}.json")
    if existing is not None:
        return existing
    return {
        "conversationId": cid, "injectedPlatforms": [], "pendingPlatforms": [],
        "modelCalls": 0, "toolCalls": 0, "denyCount": 0, "denyRetryTurns": 0,
        "toolResultBytesEst": 0, "stopRetries": 0, "updatedAt": utc_now_iso(),
    }
def update_conv_state(main_project_root: Path, conversation_id: str, updater: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    cid = sanitize_conv_id(conversation_id)
    sdir = main_project_root / ".harness" / "state"
    with locked_state_file(sdir, f"conv-{cid}"):
        cur = load_conv_state(main_project_root, cid)
        updater(cur)
        cur["updatedAt"] = utc_now_iso()
        atomic_write_json(sdir, f"conv-{cid}.json", cur)
        return cur
def append_metric(main_project_root: Path, kind: str, payload: Mapping[str, Any]) -> Path:
    """Validate and atomically append a JSONL telemetry record to .harness/metrics.jsonl."""
    rec = dict(payload)
    ok, err = validate_metric_payload(kind, rec)
    if not ok:
        raise ValueError(err)
    rec["kind"] = kind
    rec.setdefault("ts", utc_now_iso())
    hdir = main_project_root / ".harness"
    mpath = hdir / "metrics.jsonl"
    with locked_state_file(hdir, "metrics"):
        with open(mpath, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
    return mpath
def read_metrics(main_project_root: Path) -> list[dict[str, Any]]:
    mpath = main_project_root / ".harness" / "metrics.jsonl"
    if not mpath.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in mpath.read_text(encoding="utf-8", errors="replace").splitlines():
        with contextlib.suppress(Exception):
            obj = json.loads(raw) if raw.strip() else None
            if isinstance(obj, dict):
                out.append(obj)
    return out
def _build_reference_transaction_block() -> str:
    """Build POSIX/Bash reference-transaction guard enforcing branch-tip fast-forward on main|master|trunk."""
    return "\n".join([
        REF_TX_START_MARKER,
        'if [ "${1:-}" = "prepared" ]; then',
        '  if [ "${_ACH_REF_TX_BUFFERED:-}" = "pid:$$" ]; then _ach_tx="${_ACH_REF_TX_INPUT:-}"; else _ach_tx="$(cat)"; fi',
        '  printf "%s\\n" "$_ach_tx" | {',
        '    while IFS=" " read -r _ach_old _ach_new _ach_ref || [ -n "${_ach_ref:-}" ]; do',
        '      [ -z "${_ach_ref:-}" ] && continue',
        '      case "$_ach_ref" in',
        '        refs/heads/main|refs/heads/master|refs/heads/trunk)',
        '          [ "$_ach_old" = "$_ach_new" ] && continue',
        '          _ach_short="${_ach_ref#refs/heads/}"',
        '          case "$_ach_new" in 0000000000000000000000000000000000000000|0000000000000000000000000000000000000000000000000000000000000000)',
        '            echo "[alps-cc-harness] Blocked deletion of protected branch \'$_ach_short\'." >&2; exit 1 ;; esac',
        '          case "$_ach_old" in 0000000000000000000000000000000000000000|0000000000000000000000000000000000000000000000000000000000000000)',
        '            [ -z "$(git for-each-ref --format=\'%(refname)\' refs/heads refs/remotes 2>/dev/null || true)" ] && continue ;;',
        '            *) if ! git merge-base --is-ancestor "$_ach_old" "$_ach_new" >/dev/null 2>&1; then',
        '              echo "[alps-cc-harness] Blocked non-fast-forward update to protected branch \'$_ach_short\'." >&2; exit 1; fi ;; esac',
        '          _ach_ok=0',
        '          for _ach_p in $(git for-each-ref --format="%(refname):%(objectname)" refs/heads refs/remotes 2>/dev/null || true); do',
        '            _ach_cr="${_ach_p%%:*}"; _ach_co="${_ach_p#*:}"',
        '            [ "$_ach_co" != "$_ach_new" ] && continue',
        '            case "$_ach_cr" in',
        '              refs/heads/*) [ "$_ach_cr" != "$_ach_ref" ] && { _ach_ok=1; break; } ;;',
        '              refs/remotes/*/"$_ach_short") _ach_ok=1; break ;;',
        '            esac',
        '          done',
        '          if [ "$_ach_ok" -ne 1 ]; then',
        '            echo "[alps-cc-harness] Blocked direct commit or unmerged ref update on protected branch \'$_ach_short\' (use git merge --ff-only <branch>)." >&2',
        '            exit 1',
        '          fi ;;',
        '      esac',
        '    done',
        '  } || exit 1',
        'fi',
        REF_TX_END_MARKER,
    ])
def _resolve_git_hooks_dir(workspace: Path) -> tuple[Optional[Path], str]:
    wt_top, main_root, common_dir = resolve_git_roots(workspace)
    if main_root is None or common_dir is None:
        return None, "not_git"
    res = run_git(workspace, ["rev-parse", "--git-path", "hooks"])
    if res.returncode != 0 or not res.stdout.strip():
        return None, "not_git"
    raw = res.stdout.strip()
    hdir = Path(raw) if os.path.isabs(raw) else (workspace / raw)
    # Zero external write guarantee: refuse global/external core.hooksPath outside project & git common dir
    allowed_roots = [r for r in (main_root, common_dir, wt_top) if r is not None]
    cand_check = hdir.parent.resolve() if not hdir.exists() else hdir.resolve()
    if hdir.is_symlink() or not any(is_path_within(root, cand_check) for root in allowed_roots):
        return None, "external_hooks_path"
    return hdir, "ok"
def is_reference_transaction_installed(workspace: Union[str, Path]) -> bool:
    """Return True if an active in-project executable reference-transaction hook contains the harness block."""
    hdir, status = _resolve_git_hooks_dir(Path(workspace).resolve())
    hpath = (hdir / "reference-transaction") if (status == "ok" and hdir is not None) else None
    if hpath is None or not hpath.is_file() or hpath.is_symlink():
        return False
    try:
        return bool(hpath.stat().st_mode & 0o100) and (_build_reference_transaction_block() in hpath.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return False
def install_reference_transaction(workspace: Union[str, Path], strict: bool = True) -> str:
    """Idempotently install or chain the branch-tip-verified reference-transaction hook inside project scope."""
    hdir, status = _resolve_git_hooks_dir(Path(workspace).resolve())
    if status != "ok" or hdir is None:
        if strict:
            raise RuntimeError(f"Cannot install reference-transaction hook: {status}")
        return status
    if hdir.exists() and not hdir.is_dir():
        if strict:
            raise RuntimeError("Hooks path is not a directory")
        return "user_hook_preserved"
    hdir.mkdir(parents=True, exist_ok=True)
    hpath = hdir / "reference-transaction"
    if hpath.is_symlink() or hpath.is_dir():
        if strict:
            raise RuntimeError("Existing reference-transaction is a symlink or directory")
        return "user_hook_preserved"

    block, env_reset = _build_reference_transaction_block(), "unset _ACH_REF_TX_BUFFERED _ACH_REF_TX_INPUT"
    if not hpath.exists():
        atomic_write_text(hpath, f"#!/bin/sh\n{env_reset}\n{block}\n", mode=0o755)
        return "installed"

    try:
        raw_bytes, st_mode = hpath.read_bytes(), hpath.stat().st_mode
    except OSError as exc:
        if strict:
            raise RuntimeError(f"Failed reading existing hook: {exc}") from exc
        return "user_hook_preserved"
    if b"\x00" in raw_bytes:
        if strict:
            raise RuntimeError("Binary user reference-transaction hook cannot be chained")
        return "user_hook_preserved"
    existing = raw_bytes.decode("utf-8", errors="replace")
    s_idx, e_idx = existing.find(REF_TX_START_MARKER), existing.find(REF_TX_END_MARKER)
    if s_idx >= 0 and e_idx > s_idx:
        e_pos = e_idx + len(REF_TX_END_MARKER)
        if existing[s_idx:e_pos] == block and env_reset in existing[:s_idx]:
            if not (st_mode & 0o100):
                os.chmod(hpath, (st_mode & 0o777) | 0o100)
            return "unchanged"
        updated = existing[:s_idx] + block + existing[e_pos:]
        atomic_write_text(hpath, updated if updated.endswith("\n") else updated + "\n", mode=0o755)
        return "updated"

    lines = existing.splitlines(keepends=True)
    first = lines[0].strip() if lines else ""
    body_lines, shebang = lines, "#!/bin/sh"
    if first.startswith("#!"):
        toks = first[2:].strip().split()
        interp = os.path.basename(toks[-1] if (toks and os.path.basename(toks[0]) == "env" and len(toks) >= 2) else (toks[0] if toks else ""))
        if interp not in ("sh", "bash"):
            if strict:
                raise RuntimeError(f"Unsupported non-shell hook interpreter: {interp}")
            return "user_hook_preserved"
        shebang = "#!/usr/bin/env bash" if interp == "bash" else "#!/bin/sh"
        body_lines = lines[1:]
    if not (st_mode & 0o111):
        if strict:
            raise RuntimeError("Existing reference-transaction hook is non-executable")
        return "user_hook_preserved"
    user_body = "".join(body_lines).rstrip("\n") or ":"
    chained = (
        f"{shebang}\n{REF_TX_CHAIN_MARKER}\n{env_reset}\n_ACH_REF_TX_BUFFERED=\"pid:$$\"\n_ACH_REF_TX_INPUT=\"$(cat)\"\n"
        f"printf \"%s\\n\" \"$_ACH_REF_TX_INPUT\" | (\n{user_body}\n)\n_rc=$?\n[ \"$_rc\" -ne 0 ] && exit \"$_rc\"\n{block}\n"
    )
    atomic_write_text(hpath, chained, mode=0o755)
    return "chained"
def detect_merged_lifecycles(ctx: HarnessContext) -> list[str]:
    """Detect remote PR branches merged via GitHub Web UI without pending pr-audit-pending.json."""
    base_ref = resolve_base_branch(ctx.workspace, str(ctx.config.get("baseBranch") or ""))
    if not ctx.state_root.is_dir() or not base_ref or get_head_oid(ctx.workspace, base_ref) == "UNBORN":
        return []
    closed: list[str] = []
    for entry in sorted(ctx.state_root.iterdir()):
        if not entry.is_dir() or entry.is_symlink() or (entry / "pr-audit-pending.json").is_file():
            continue
        lc = read_json_file(entry / "pr-lifecycle.json")
        if not isinstance(lc, dict) or lc.get("mode") != "remote" or lc.get("status") == "closed":
            continue
        head_oid = str(lc.get("headOid") or "").strip()
        branch = str(lc.get("branch") or entry.name).strip()
        if HEX_OID_RE.fullmatch(head_oid) and run_git(ctx.workspace, ["merge-base", "--is-ancestor", head_oid, base_ref]).returncode == 0:
            res = close_lifecycle(ctx, branch=branch, mode="remote")
            if res.ok or res.summary == "module-not-loaded":
                if res.summary == "module-not-loaded":
                    append_metric(ctx.main_project_root, "lifecycle_closed", {"branch": branch, "mode": "remote", "escapeCount": 0})
                lc["status"], lc["closedAt"] = "closed", utc_now_iso()
                with locked_state_file(entry, "pr-lifecycle"):
                    atomic_write_json(entry, "pr-lifecycle.json", lc)
                closed.append(branch)
    return closed
def build_context(plugin_root: Path, cwd: Optional[Path] = None, cli_overrides: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> HarnessContext:
    """Build a complete HarnessContext resolving linked worktrees, config inheritance, and install scope."""
    real_plug = plugin_root.resolve()
    env_map = os.environ if env is None else env
    proj_env = str(env_map.get("CLAUDE_PROJECT_DIR") or "").strip()
    if cwd is not None:
        raw_cwd = cwd.resolve()
    elif proj_env and os.path.isabs(proj_env) and Path(proj_env).is_dir():
        raw_cwd = Path(proj_env).resolve()
    else:
        raw_cwd = Path.cwd().resolve()
    wt_top, main_root, common_dir = resolve_git_roots(raw_cwd)
    eff_ws = wt_top or raw_cwd
    eff_main = main_root or eff_ws
    plug_wt, _, plug_common = resolve_git_roots(real_plug)
    _, scope_mode, scope_reason = config_mod.validate_install_scope(real_plug, eff_ws, eff_main, common_dir, plug_common, plug_wt)
    cfg, cfg_sha = config_mod.load_config(eff_main, cli_overrides=cli_overrides, env=env)
    branch = get_branch_name(eff_ws) if common_dir is not None else "HEAD"
    slug = get_branch_slug(eff_ws, branch) if common_dir is not None else "default"
    return HarnessContext(
        plugin_root=real_plug, workspace=eff_ws, main_project_root=eff_main,
        git_common_dir=common_dir, scope_mode=scope_mode, scope_reason=scope_reason,
        config=cfg, config_sha256=cfg_sha, branch=branch, branch_slug=slug,
        cli_path=(real_plug / "scripts" / "harness.py"),
    )
