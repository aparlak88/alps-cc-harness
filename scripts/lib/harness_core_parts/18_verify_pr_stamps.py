# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def verify_pr_stamps(
    workspace: Path,
    diff_files: Optional[list[str]] = None,
    config_dir: Optional[Path] = None,
) -> tuple[bool, str]:
    """Verify quick_fix track exemption or pr-review-pass.json, mutation.json, and conditional ui-pass.json."""
    live_head = get_head_oid(workspace)
    if live_head == "UNBORN":
        return False, "Error: verify-pr-stamps failed: repository HEAD is UNBORN (no commits found)"

    if get_branch_track(workspace) == "quick_fix":
        return True, ""

    current_sha = compute_code_tree_sha(workspace)
    if current_sha == "UNBORN":
        return False, "Error: verify-pr-stamps failed: repository HEAD is UNBORN (no commits found)"

    state_dir = get_state_dir(workspace)
    pr_review_file = state_dir / "pr-review-pass.json"
    ui_file = state_dir / "ui-pass.json"

    pr_ok, pr_err, _ = _validate_pr_review_stamp_data(pr_review_file, current_sha, "Error: verify-pr-stamps failed")
    if not pr_ok:
        return False, pr_err

    mut_ok, mut_err = _validate_mutation_stamp_data(
        state_dir / MUTATION_STAMP_FILE, current_sha, "Error: verify-pr-stamps failed"
    )
    if not mut_ok:
        return False, mut_err

    need_ui, ui_info_chk, _ = requires_ui_stamp(workspace, diff_files=diff_files, config_dir=config_dir)
    if need_ui or ui_file.is_file():
        req_web = [f for f in ui_info_chk["webFiles"] if (workspace / f).is_file()]
        ui_ok, ui_err = _validate_ui_stamp_data(ui_file, current_sha, req_web, "Error: verify-pr-stamps failed")
        if not ui_ok:
            return False, ui_err

    return True, ""


def _is_low_model_variant(norm: str) -> bool:
    """Return True when normalized model name indicates a low-effort tier variant."""
    return norm.endswith("-low") or "(low)" in norm or " low" in norm


def is_extra_effort_model(norm: str) -> bool:
    """Return True when normalized model name indicates an Extra / XHigh reasoning tier."""
    return (
        norm.endswith("-xhigh")
        or norm.endswith("-extra")
        or "(xhigh)" in norm
        or " xhigh" in norm
        or "(extra)" in norm
        or " extra" in norm
    )


def detect_parent_effort_hint(raw: str) -> str:
    """Extract parent reasoning effort hint (LOW|MEDIUM|HIGH|XHIGH|'') from ``modelName``."""
    norm = (raw or "").strip().lower()
    if not norm:
        return ""
    if is_extra_effort_model(norm):
        return "XHIGH"
    if norm.endswith("-high") or "(high)" in norm or " high" in norm:
        return "HIGH"
    if norm.endswith("-medium") or "(medium)" in norm or " medium" in norm:
        return "MEDIUM"
    if _is_low_model_variant(norm):
        return "LOW"
    return ""


def is_deprecated_parent_model(raw: str) -> bool:
    """Return True when ``raw`` identifies a model retiring on 2026-11-30."""
    norm = (raw or "").strip().lower()
    if not norm:
        return False
    if "argon" in norm or "3.8-flash" in norm or "3.8 flash" in norm or "gpt-oss" in norm:
        return True
    if ("claude" in norm or "sonnet" in norm or "opus" in norm) and ("4-6" in norm or "4.6" in norm):
        return True
    return False


def classify_parent_model(raw: str) -> str:
    """Classify parent modelName into canonical routing family."""
    trimmed = re.sub(r"\s+", "", raw or "")
    if not trimmed:
        return "unset"
    norm = (raw or "").lower()
    if "orchestrator" in norm or norm.strip() == "auto":
        if "neon" in norm:
            return "orchestrator_neon"
        if "argon" in norm:
            return "orchestrator_argon"
        if "carbon" in norm:
            return "orchestrator_carbon"
        return "orchestrator"
    if "neon" in norm:
        return "frontier_low" if _is_low_model_variant(norm) else "neon"
    if "carbon" in norm:
        return "frontier_low" if _is_low_model_variant(norm) else "carbon"
    if "argon" in norm:
        return "frontier_low" if _is_low_model_variant(norm) else "argon"
    if "hydrogen" in norm:
        return "hydrogen"
    if "sonnet" in norm:
        return "claude_sonnet"
    if "opus" in norm or "claude" in norm:
        return "frontier_low" if _is_low_model_variant(norm) else "claude_opus"
    if "flash" in norm or "gpt-oss" in norm:
        return "flash"
    if "gemini-4" in norm or "gemini 4" in norm:
        return "frontier_low" if _is_low_model_variant(norm) else "neon"
    return "custom"


def _resolve_base_branch(workspace: Path) -> str:
    """Resolve base integration branch matching pre-command-guard Gate 4 order."""
    for candidate in ("origin/main", "origin/master", "refs/heads/main", "refs/heads/master"):
        res = _run_git(workspace, ["rev-parse", "--verify", "--quiet", candidate])
        if res.returncode == 0:
            if candidate == "refs/heads/main":
                return "main"
            if candidate == "refs/heads/master":
                return "master"
            return candidate
    return ""


def _resolve_rel_path(workspace: Path, raw_path: str) -> tuple[str, bool]:
    """Resolve hook target path relative to ``workspace`` with symlink-first realpath resolution.

    Returns ``(rel_path, is_external)``. Paths outside ``workspace`` or escaping
    via symlinks/``..`` return ``("", True)``.
    """
    expanded = os.path.expanduser(raw_path)
    try:
        real_ws = os.path.realpath(str(workspace))
    except OSError:
        real_ws = os.path.normpath(str(workspace))
    real_ws = real_ws.rstrip("/") or "/"

    candidate = expanded if os.path.isabs(expanded) else os.path.join(real_ws, expanded)
    try:
        real_target = os.path.realpath(candidate)
    except OSError:
        return "", True

    if real_ws == "/":
        rel_path = real_target.lstrip("/")
    elif real_target == real_ws:
        rel_path = ""
    elif real_target.startswith(real_ws + "/"):
        rel_path = real_target[len(real_ws) + 1 :]
    else:
        ws_parts = [p for p in real_ws.split("/") if p]
        tgt_parts = [p for p in real_target.split("/") if p]
        matched_samefile = False
        if len(tgt_parts) >= len(ws_parts) and ws_parts:
            prefix_path = "/" + "/".join(tgt_parts[: len(ws_parts)])
            try:
                if os.path.exists(real_ws) and os.path.exists(prefix_path) and os.path.samefile(real_ws, prefix_path):
                    rel_path = "/".join(tgt_parts[len(ws_parts) :])
                    matched_samefile = True
            except OSError:
                matched_samefile = False
        if not matched_samefile:
            return "", True

    while rel_path.startswith("./"):
        rel_path = rel_path[2:]
    return rel_path, False


def _resolve_initial_cwd(workspace: Path, hook_input: dict[str, Any]) -> Path:
    """Resolve valid existing ``hook_input['cwd']`` realpath, falling back to ``workspace``."""
    raw_cwd = hook_input.get("cwd") if isinstance(hook_input, dict) else None
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        expanded = os.path.expanduser(raw_cwd.strip())
        if not os.path.isabs(expanded):
            expanded = os.path.join(str(workspace), expanded)
        try:
            cand = Path(os.path.realpath(expanded))
            if cand.is_dir():
                return cand
        except OSError:
            pass
    return workspace


def evaluate_pre_edit(
    workspace: Path,
    hook_input: dict[str, Any],
    on_worktree_resolved: Optional[Callable[[Path], None]] = None,
) -> dict[str, Any]:
    """Evaluate write_file / edit_file PreToolUse rules deterministically across linked worktrees."""
    if is_harness_ignored(workspace):
        return {"decision": "allow"}

    tool_call = hook_input.get("toolCall") if isinstance(hook_input.get("toolCall"), dict) else {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
    file_path = str(args.get("Path") or "")

    if tool_name not in ("write_file", "edit_file") or not file_path:
        return {"decision": "allow"}

    initial_cwd = _resolve_initial_cwd(workspace, hook_input)
    try:
        real_cwd_str = os.path.realpath(str(initial_cwd))
    except OSError:
        real_cwd_str = os.path.normpath(str(initial_cwd))

    expanded = os.path.expanduser(file_path)
    candidate = expanded if os.path.isabs(expanded) else os.path.join(real_cwd_str, expanded)

    effective_ws = workspace
    rel_path, is_external = _resolve_rel_path(workspace, candidate)
    linked_wt: Optional[Path] = None
    if is_external:
        try:
            real_candidate = Path(os.path.realpath(candidate))
        except OSError:
            return {"decision": "allow"}

        linked_wt = resolve_linked_worktree(workspace, real_candidate)
        if linked_wt is None:
            return {"decision": "allow"}
    else:
        try:
            real_ws = Path(os.path.realpath(str(workspace)))
        except OSError:
            real_ws = Path(os.path.normpath(str(workspace)))
        try:
            real_candidate = Path(os.path.realpath(candidate))
        except OSError:
            real_candidate = Path(os.path.normpath(candidate))

        cur = _nearest_existing_dir(real_candidate)
        while cur is not None and cur != real_ws and cur != cur.parent:
            try:
                has_git = (cur / ".git").exists()
            except OSError:
                has_git = False
            if has_git:
                cand_wt = resolve_linked_worktree(workspace, real_candidate)
                if cand_wt is not None and cand_wt != real_ws:
                    linked_wt = cand_wt
                    break
                cand_sub = resolve_registered_submodule(workspace, real_candidate)
                if cand_sub is not None and cand_sub != real_ws:
                    linked_wt = cand_sub
                    break
            cur = cur.parent

    if linked_wt is not None:
        if is_harness_ignored(linked_wt):
            return {"decision": "allow"}
        rel_path, wt_ext = _resolve_rel_path(linked_wt, str(real_candidate))
        if wt_ext or not rel_path:
            return {"decision": "allow"}
        effective_ws = linked_wt
        if on_worktree_resolved is not None:
            on_worktree_resolved(effective_ws)

    rel_lower = rel_path.lower()
    if rel_lower == ".harness" or rel_lower.startswith(".harness/"):
        if rel_lower.startswith(".harness/state/") and posixpath.basename(rel_lower) in PROTECTED_HARNESS_STATE_FILES:
            return {
                "decision": "deny",
                "reason": (
                    f"Direct write/edit to protected harness state file '{rel_path}' is blocked. "
                    "Use scripts/stamp-gate.sh to manage gate stamps and track state."
                ),
            }
        if rel_lower == ".harness/mutation.json":
            return {
                "decision": "deny",
                "reason": (
                    f"Direct write/edit to protected harness config file '{rel_path}' is blocked. "
                    "Ask the user to review and apply any .harness/mutation.json changes."
                ),
            }
        return {"decision": "allow"}

    if rel_path == ".superpowers" or rel_path.startswith(".superpowers/"):
        return {"decision": "allow"}

    append_val = args.get("Append", False)
    is_append = str(append_val).lower() == "true" if not isinstance(append_val, bool) else append_val
    content = str(args.get("Content") or "")
    replacement = str(args.get("Replacement") or "")
    text_to_check = content if tool_name == "write_file" else replacement

    if rel_path == ".impeccable" or rel_path.startswith(".impeccable/"):
        if PRIVATE_KEY_RE.search(text_to_check):
            return {"decision": "deny", "reason": "Plain private key detected in code; secrets must never be committed."}
        return {"decision": "allow"}

    # Rule 1: main/master lock when HEAD exists
    branch = get_branch_name(effective_ws)
    if branch in ("main", "master") and get_head_oid(effective_ws) != "UNBORN":
        if not (
            rel_path.startswith("docs/superpowers/specs/")
            or rel_path.startswith("docs/canon/")
            or rel_path in ("PRODUCT.md", "DESIGN.md")
        ):
            return {
                "decision": "deny",
                "reason": (
                    f"Direct writes to workspace file '{rel_path}' are locked on branch '{branch}'. "
                    "Feature development must occur in a feature branch or worktree "
                    "(only docs/superpowers/specs/*, docs/canon/*, PRODUCT.md, and DESIGN.md may be drafted on main/master)."
                ),
            }

    # Rule 2: Technical Glossary gate on documentation creation
    if tool_name == "write_file" and not is_append:
        is_doc = (rel_path == "README.md") or (rel_path.startswith("docs/") and rel_path.endswith(".md"))
        if rel_path in ("docs/canon/glossary.md", "docs/parking-lot.md"):
            is_doc = False
        if is_doc and not has_glossary_section(content):
            return {
                "decision": "deny",
                "reason": f"Documentation file '{rel_path}' must end with a non-empty '## Teknik Terimler Sözlüğü' or '## Technical Glossary' table or section.",
            }

    # Rule 3: Dangerous patterns in production code
    if rel_path.startswith("docs/") or rel_path.startswith("tests/") or rel_path in ("README.md", "PRODUCT.md", "DESIGN.md"):
        if rel_path in ("PRODUCT.md", "DESIGN.md") and PRIVATE_KEY_RE.search(text_to_check):
            return {"decision": "deny", "reason": "Plain private key detected in code; secrets must never be committed."}
        return {"decision": "allow"}

    if PRIVATE_KEY_RE.search(text_to_check):
        return {"decision": "deny", "reason": "Plain private key detected in code; secrets must never be committed."}
    if EVAL_CALL_RE.search(text_to_check):
        return {"decision": "deny", "reason": "Dangerous eval() function call detected in production code."}
    if "dangerouslySetInnerHTML" in text_to_check:
        return {"decision": "deny", "reason": "dangerouslySetInnerHTML detected; potential XSS vulnerability."}
    if SQL_CONCAT_RE.search(text_to_check):
        return {"decision": "deny", "reason": "Raw SQL string concatenation detected; use parameterized queries."}
    if "bypassSecurityTrust" in text_to_check:
        return {
            "decision": "force_ask",
            "reason": "Angular bypassSecurityTrust pattern detected; requires explicit confirmation.",
        }

    return {"decision": "allow"}


def _parse_git_invocation(seg: list[str], seg_cwd: Path) -> tuple[str, Path, int]:
    """Return ``(git_subcommand, effective_target_dir, subcommand_index)`` honoring ``-C``, ``--git-dir``, and consuming ``--work-tree``."""
    cwd_target = seg_cwd
    git_dir_val = ""
    i = 1
    n = len(seg)

    def _finalize_target() -> Path:
        if git_dir_val and "$" not in git_dir_val:
            gd_path = _resolve_dir_arg(cwd_target, git_dir_val, physical=True)
            if gd_path.name == ".git":
                return gd_path.parent
            gitdir_file = gd_path / "gitdir"
            try:
                if gitdir_file.is_file():
                    first_line = gitdir_file.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
                    if first_line:
                        wt_git = _resolve_dir_arg(gd_path, first_line, physical=True)
                        return wt_git.parent if wt_git.name == ".git" else wt_git
            except (OSError, IndexError):
                pass
            return gd_path
        return cwd_target

    while i < n:
        tok = seg[i]
        if tok == "-C":
            if i + 1 < n:
                cwd_target = _resolve_dir_arg(cwd_target, seg[i + 1], physical=True)
                i += 2
                continue
            break
        if tok.startswith("-C") and len(tok) > 2:
            cwd_target = _resolve_dir_arg(cwd_target, tok[2:], physical=True)
            i += 1
            continue
        if tok == "--work-tree":
            if i + 1 < n:
                i += 2
                continue
            break
        if tok.startswith("--work-tree="):
            i += 1
            continue
        if tok == "--git-dir":
            if i + 1 < n:
                git_dir_val = seg[i + 1]
                i += 2
                continue
            break
        if tok.startswith("--git-dir="):
            git_dir_val = tok[len("--git-dir=") :]
            i += 1
            continue
        if tok in ("-c", "--namespace", "--super-prefix", "--config-env", "--attr-source"):
            i += 2
            continue
        if tok.startswith(("--namespace=", "--super-prefix=", "--config-env=", "--attr-source=")):
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok, _finalize_target(), i
    return "", _finalize_target(), -1


def _extract_git_subcommand(seg: list[str]) -> str:
    """Extract the git subcommand skipping global options taking arguments."""
    return _parse_git_invocation(seg, Path.cwd())[0]


def _extract_pkg_target_dir(seg: list[str], seg_cwd: Path) -> Path:
    """Resolve explicit package-manager directory flags (e.g. ``npm --prefix``) against ``seg_cwd``."""
    if not seg:
        return seg_cwd
    exe = os.path.basename(seg[0])
    i = 1
    n = len(seg)
    while i < n:
        tok = seg[i]
        if exe == "npm":
            if tok == "--prefix" and i + 1 < n:
                return _resolve_dir_arg(seg_cwd, seg[i + 1], physical=True)
            if tok.startswith("--prefix="):
                return _resolve_dir_arg(seg_cwd, tok[len("--prefix=") :], physical=True)
        elif exe == "pnpm":
            if tok in ("--dir", "-C") and i + 1 < n:
                return _resolve_dir_arg(seg_cwd, seg[i + 1], physical=True)
            if tok.startswith("--dir="):
                return _resolve_dir_arg(seg_cwd, tok[len("--dir=") :], physical=True)
        elif exe == "yarn":
            if tok == "--cwd" and i + 1 < n:
                return _resolve_dir_arg(seg_cwd, seg[i + 1], physical=True)
            if tok.startswith("--cwd="):
                return _resolve_dir_arg(seg_cwd, tok[len("--cwd=") :], physical=True)
        elif exe == "uv":
            if tok in ("--directory", "--project") and i + 1 < n:
                return _resolve_dir_arg(seg_cwd, seg[i + 1], physical=True)
            if tok.startswith("--directory="):
                return _resolve_dir_arg(seg_cwd, tok[len("--directory=") :], physical=True)
            if tok.startswith("--project="):
                return _resolve_dir_arg(seg_cwd, tok[len("--project=") :], physical=True)
        elif exe == "cargo":
            if tok == "--manifest-path" and i + 1 < n:
                return _resolve_dir_arg(seg_cwd, seg[i + 1], physical=True).parent
            if tok.startswith("--manifest-path="):
                return _resolve_dir_arg(seg_cwd, tok[len("--manifest-path=") :], physical=True).parent
        i += 1
    return seg_cwd
