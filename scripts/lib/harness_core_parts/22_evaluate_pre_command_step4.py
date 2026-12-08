# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _evaluate_pre_command_step4(base_common_dir, exe_base, get_ws_ctx, seg, seg_cwd, virtual_branches, workspace, ws_resolve_memo):
    # Gate 4: 5-point hard PR gate (gh pr create)
    if exe_base == "gh":
        if _is_gh_pr_create(seg):
            seg_ws = _resolve_segment_workspace(workspace, base_common_dir, seg_cwd, ws_resolve_memo)
            ctx = get_ws_ctx(seg_ws)
            if ctx["ignored"]:
                return ("C", None, {})
            ws_key = str(seg_ws)
            effective_branches = virtual_branches.get(ws_key, {ctx["branch"]})
            is_protected_branch = any(b in ("main", "master") for b in effective_branches)
            state_dir = ctx["stateDir"]
            seg_doc_cache = ctx["docCache"]

            base = _resolve_base_branch(seg_ws)
            if not base:
                return ("R", ({
                    "decision": "deny",
                    "reason": "PR creation blocked: cannot resolve base branch (origin/main, origin/master, main, master)",
                }), None)
            if is_protected_branch:
                return ("R", ({
                    "decision": "deny",
                    "reason": "PR creation blocked: pull requests cannot be opened from main/master branch",
                }), None)
            st_res = _run_git(seg_ws, ["status", "--porcelain"])
            if st_res.returncode != 0:
                return ("R", ({
                    "decision": "deny",
                    "reason": "PR creation blocked: unable to verify working tree status (git status failed or timed out).",
                }), None)
            if st_res.stdout.strip():
                return ("R", ({
                    "decision": "deny",
                    "reason": "PR creation blocked: working tree is dirty. Commit or stash all changes before creating PR.",
                }), None)

            mb_res = _run_git(seg_ws, ["merge-base", base, "HEAD"])
            merge_base = mb_res.stdout.strip() if mb_res.returncode == 0 else base
            diff_key = f"{merge_base}..{get_head_oid(seg_ws)}"
            diff_res = _run_git(seg_ws, ["diff", "--name-only", "--diff-filter=ACMR", f"{merge_base}..HEAD"])
            all_res = _run_git(seg_ws, ["diff", "--name-only", f"{merge_base}..HEAD"])
            if diff_res.returncode != 0 or all_res.returncode != 0:
                return ("R", ({
                    "decision": "deny",
                    "reason": "PR creation blocked: unable to inspect PR diff (git diff failed or timed out).",
                }), None)
            diff_files = [l for l in diff_res.stdout.splitlines() if l.strip()]
            all_diff = [l for l in all_res.stdout.splitlines() if l.strip()]

            branch_track = get_branch_track(seg_ws, state_dir=state_dir)
            cached_docs = seg_doc_cache.get("docs", {}) if isinstance(seg_doc_cache, dict) else {}

            if branch_track != "quick_fix":
                walkthrough_found = False
                has_any_wt = False
                wt_err = ""

                for f in diff_files:
                    if f.startswith("docs/walkthroughs/") and f.endswith(".md"):
                        has_any_wt = True
                        wt_path = seg_ws / f
                        if wt_path.is_file():
                            try:
                                fst = wt_path.stat()
                                c_entry = cached_docs.get(f)
                                if (
                                    isinstance(c_entry, dict)
                                    and c_entry.get("mtimeNs") == fst.st_mtime_ns
                                    and c_entry.get("size") == fst.st_size
                                    and c_entry.get("diffKey") == diff_key
                                ):
                                    ok = bool(c_entry.get("walkthroughValid"))
                                    err = str(c_entry.get("walkthroughError") or "")
                                else:
                                    ok, err = validate_walkthrough(
                                        wt_path.read_text(encoding="utf-8", errors="ignore"), all_diff
                                    )
                            except OSError:
                                ok, err = False, "Unable to read walkthrough file."
                            if ok:
                                walkthrough_found = True
                                break
                            wt_err = err

                if not walkthrough_found:
                    local_ok, local_has_any, local_err = _find_valid_gitignored_walkthrough(
                        seg_ws, [seg_ws], all_diff, cached_docs=cached_docs, diff_key=diff_key
                    )
                    if local_ok:
                        walkthrough_found = True
                    elif local_has_any:
                        has_any_wt = True
                        if local_err:
                            wt_err = local_err

                if not walkthrough_found:
                    if not has_any_wt:
                        return ("R", ({
                            "decision": "deny",
                            "reason": "PR creation blocked: missing walkthrough. PR diff must include at least one docs/walkthroughs/*.md file.",
                        }), None)
                    return ("R", ({"decision": "deny", "reason": f"PR creation blocked: {wt_err}"}), None)

            for f in diff_files:
                if f in ("docs/canon/glossary.md", "docs/parking-lot.md"):
                    continue
                if f == "README.md" or (f.startswith("docs/") and f.endswith(".md")):
                    doc_path = seg_ws / f
                    if doc_path.is_file():
                        try:
                            fst = doc_path.stat()
                            c_entry = cached_docs.get(f)
                            if (
                                isinstance(c_entry, dict)
                                and c_entry.get("mtimeNs") == fst.st_mtime_ns
                                and c_entry.get("size") == fst.st_size
                                and "hasGlossary" in c_entry
                            ):
                                ok_glossary = bool(c_entry["hasGlossary"])
                            else:
                                ok_glossary = has_glossary_section(
                                    doc_path.read_text(encoding="utf-8", errors="ignore")
                                )
                        except OSError:
                            ok_glossary = False
                        if not ok_glossary:
                            return ("R", ({
                                "decision": "deny",
                                "reason": f"PR creation blocked: documentation file '{f}' is missing a valid Technical Glossary / Teknik Terimler Sözlüğü section.",
                            }), None)

            if branch_track != "quick_fix":
                stamps_ok, verify_err = verify_pr_stamps(seg_ws, diff_files=diff_files)
                if not stamps_ok:
                    return ("R", ({
                        "decision": "deny",
                        "reason": f"PR creation blocked: PR stamps verification failed: {verify_err}",
                    }), None)

                pr_data = read_json_file(state_dir / "pr-review-pass.json") or {}
                allowed_files = pr_data.get("allowedFiles")
                if isinstance(allowed_files, list) and len(allowed_files) > 0:
                    base_diff_res = _run_git(seg_ws, ["diff", "--name-only", f"{base}..HEAD"])
                    if base_diff_res.returncode != 0:
                        return ("R", ({
                            "decision": "deny",
                            "reason": "PR creation blocked: unable to verify allowedFiles scope (git diff failed or timed out).",
                        }), None)
                    scope_err = _check_allowed_files_scope(
                        [l for l in base_diff_res.stdout.splitlines() if l.strip()],
                        pr_data,
                        "PR creation blocked",
                    )
                    if scope_err is not None:
                        return ("R", (scope_err), None)
    return (None, None, {})


def evaluate_pre_command(
    workspace: Path,
    hook_input: dict[str, Any],
    spec_index: Optional[dict[str, Any]] = None,
    doc_cache: Optional[dict[str, Any]] = None,
    worktree_cache_getter: Optional[Callable[[Path], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Evaluate all 5 PreToolUse command gates deterministically across worktree contexts."""
    if is_harness_ignored(workspace):
        return {"decision": "allow"}

    tool_call = hook_input.get("toolCall") if isinstance(hook_input.get("toolCall"), dict) else {}
    if str(tool_call.get("name") or "") != "run_command":
        return {"decision": "allow"}

    args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
    cmd_line = str(args.get("CommandLine") or "")
    if not cmd_line:
        return {"decision": "allow"}

    initial_cwd = _resolve_initial_cwd(workspace, hook_input)

    written_targets: set[str] = set()
    expanded_segments, expand_deny = _expand_shell_c_segments(cmd_line, initial_cwd, written_targets=written_targets)
    if expand_deny:
        return {"decision": "deny", "reason": expand_deny}

    segments_with_cwd = [(seg, seg_cwd) for seg, cwds, _, _, _ in expanded_segments for seg_cwd in cwds]
    if not segments_with_cwd:
        return {"decision": "allow"}

    try:
        real_base_ws = Path(os.path.realpath(str(workspace)))
    except OSError:
        real_base_ws = workspace
    _, base_common_dir = get_git_repo_identity(workspace)
    ws_resolve_memo: dict[str, Path] = {}
    ws_ctx_memo: dict[str, dict[str, Any]] = {}

    pending_force_ask: Optional[dict[str, Any]] = None
    for redir_target in sorted(written_targets):
        if _is_protected_state_shell_target(redir_target, [initial_cwd, workspace], include_harness_root=False):
            near_dir = _nearest_existing_dir(Path(redir_target))
            redir_ws = _resolve_segment_workspace(workspace, base_common_dir, near_dir, ws_resolve_memo) if near_dir else workspace
            if not is_harness_ignored(redir_ws):
                pending_force_ask = {
                    "decision": "force_ask",
                    "reason": "Shell output redirection targeting protected harness state file/directory requires explicit user confirmation.",
                }
                break

    def get_ws_ctx(seg_ws: Path) -> dict[str, Any]:
        key = str(seg_ws)
        if key in ws_ctx_memo:
            return ws_ctx_memo[key]
        try:
            is_base = Path(os.path.realpath(str(seg_ws))) == real_base_ws
        except OSError:
            is_base = seg_ws == workspace

        if is_base:
            s_idx = spec_index
            d_cache = doc_cache
        elif worktree_cache_getter is not None:
            wt_caches = worktree_cache_getter(seg_ws) or {}
            s_idx = wt_caches.get("specPackages")
            d_cache = wt_caches.get("docValidation")
        else:
            s_idx = None
            d_cache = None

        rem_res = _run_git(seg_ws, ["remote"])
        ctx = {
            "ignored": (not is_base) and is_harness_ignored(seg_ws),
            "branch": get_branch_name(seg_ws),
            "remRes": rem_res,
            "remotes": rem_res.stdout.strip() if rem_res.returncode == 0 else "",
            "stateDir": get_state_dir(seg_ws),
            "specIndex": s_idx,
            "docCache": d_cache,
        }
        ws_ctx_memo[key] = ctx
        return ctx

    virtual_branches: dict[str, set[str]] = {}
    branch_pipeline_entry: dict[str, set[str]] = {}
    branch_pipeline_uncertain: set[str] = set()
    prev_delim = ""

    for seg, cwds, seg_delim, in_cond_block, from_cond_shell in expanded_segments:
        if prev_delim not in ("&&", "||"):
            branch_pipeline_entry = {k: set(v) for k, v in virtual_branches.items()}
            branch_pipeline_uncertain.clear()
        if not seg:
            if seg_delim != "&&":
                for k in list(branch_pipeline_uncertain):
                    if k in branch_pipeline_entry:
                        virtual_branches[k] = virtual_branches.get(k, set()) | branch_pipeline_entry[k]
                branch_pipeline_uncertain.clear()
            prev_delim = seg_delim
            continue
        for seg_cwd in cwds:
            _sig, _val, _out = _evaluate_pre_command_step1(base_common_dir, pending_force_ask, seg, seg_cwd, workspace, ws_resolve_memo)
            if _sig == "R":
                return _val
            exe_base = _out["exe_base"]
            if "pending_force_ask" in _out:
                pending_force_ask = _out["pending_force_ask"]

            _sig, _val, _out = _evaluate_pre_command_step2(base_common_dir, branch_pipeline_entry, branch_pipeline_uncertain, cwds, exe_base, from_cond_shell, get_ws_ctx, in_cond_block, prev_delim, seg, seg_cwd, seg_delim, virtual_branches, workspace, ws_resolve_memo)
            if _sig == "R":
                return _val
            if _sig == "C":
                continue

            _sig, _val, _out = _evaluate_pre_command_step3(base_common_dir, get_ws_ctx, seg, seg_cwd, workspace, ws_resolve_memo)
            if _sig == "R":
                return _val

            _sig, _val, _out = _evaluate_pre_command_step4(base_common_dir, exe_base, get_ws_ctx, seg, seg_cwd, virtual_branches, workspace, ws_resolve_memo)
            if _sig == "R":
                return _val
            if _sig == "C":
                continue

        if seg_delim != "&&":
            for k in list(branch_pipeline_uncertain):
                if k in branch_pipeline_entry:
                    virtual_branches[k] = virtual_branches.get(k, set()) | branch_pipeline_entry[k]
            branch_pipeline_uncertain.clear()
        prev_delim = seg_delim

    live_block = _check_impeccable_live_guard(cmd_line)
    if live_block is not None:
        return live_block

    if pending_force_ask is not None:
        return pending_force_ask

    return {"decision": "allow"}


def run_sync_graphify(workspace: Path) -> int:
    """Run incremental graphify update synchronously and log to ``.harness/logs/graphify-hook.log``."""
    graphify_out = workspace / "graphify-out"
    if not graphify_out.is_dir():
        return 0
    log_dir = workspace / ".harness" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "graphify-hook.log"

    local_py = graphify_out / ".graphify_python"
    if local_py.is_file() and os.access(local_py, os.X_OK):
        cmd = [str(local_py), "-m", "graphify", "--update", "--no-viz"]
    else:
        graphify_bin = os.environ.get("HARNESS_GRAPHIFY_BIN", "graphify")
        cmd = [graphify_bin, "--update", "--no-viz"]

    timeout_sec = max(1, int(os.environ.get("HARNESS_GRAPHIFY_TIMEOUT_SEC", "120")))
    try:
        with open(log_file, "a", encoding="utf-8") as lf:
            proc = subprocess.run(cmd, cwd=str(workspace), stdout=lf, stderr=subprocess.STDOUT, timeout=timeout_sec)
        return proc.returncode
    except Exception as exc:
        try:
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"graphify invocation failed: {exc}\n")
        except OSError:
            pass
        return 1


def evaluate_post_command(
    workspace: Path,
    hook_input: dict[str, Any],
    on_graphify_trigger: Optional[Callable[[Path, str], None]] = None,
    on_worktree_touched: Optional[Callable[[Path], None]] = None,
) -> dict[str, Any]:
    """Handle PostToolUse automation: set pr-audit-pending and trigger/queue graphify updates."""
    if is_harness_ignored(workspace):
        return {}

    tool_call = hook_input.get("toolCall") if isinstance(hook_input.get("toolCall"), dict) else {}
    if str(tool_call.get("name") or "") != "run_command":
        return {}

    has_error = hook_input.get("error")
    if not has_error and isinstance(hook_input.get("toolOutput"), dict):
        has_error = hook_input["toolOutput"].get("error")
    if not has_error:
        has_error = hook_input.get("toolError")
    if has_error:
        return {}

    args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
    cmd_line = str(args.get("CommandLine") or "")
    if not cmd_line:
        return {}

    initial_cwd = _resolve_initial_cwd(workspace, hook_input)
    expanded_segments, expand_deny = _expand_shell_c_segments(cmd_line, initial_cwd)
    if not expand_deny and expanded_segments:
        segments_with_cwd = [(seg, seg_cwd) for seg, cwds, _, _, _ in expanded_segments for seg_cwd in cwds]
    else:
        segments_with_cwds = iter_command_segments_with_possible_cwds(cmd_line, initial_cwd)
        segments_with_cwd = [(seg, seg_cwd) for seg, cwds in segments_with_cwds for seg_cwd in cwds]
    if not segments_with_cwd:
        return {}

    _, base_common_dir = get_git_repo_identity(workspace)
    ws_resolve_memo: dict[str, Path] = {}
    conv_id = str(hook_input.get("conversationId") or "").strip()
    trigger_fn = on_graphify_trigger or (lambda ws, _reason: run_sync_graphify(ws))

    for seg, seg_cwd in segments_with_cwd:
        if not seg:
            continue
        exe_base = os.path.basename(seg[0])

        if exe_base == "gh":
            if _is_gh_pr_create(seg):
                seg_ws = _resolve_segment_workspace(workspace, base_common_dir, seg_cwd, ws_resolve_memo)
                if not (seg_ws != workspace and is_harness_ignored(seg_ws)):
                    tool_output = hook_input.get("toolOutput")
                    if isinstance(tool_output, dict):
                        if "output" in tool_output and tool_output["output"] is not None:
                            raw_out = str(tool_output["output"])
                        else:
                            raw_out = json.dumps(tool_output)
                    elif tool_output is not None:
                        raw_out = str(tool_output)
                    else:
                        raw_out = str(hook_input.get("output") or "")
                    m_url = re.search(r"https?://[^ ]+/pull/[0-9]+", raw_out)
                    pr_url = m_url.group(0) if m_url else raw_out.replace("\n", "").rstrip()
                    state_dir = get_state_dir(seg_ws)
                    pending_payload: dict[str, Any] = {
                        "prUrl": pr_url,
                        "stopRetries": 0,
                        "auditDispatched": False,
                    }
                    if conv_id:
                        pending_payload["conversationId"] = conv_id
                    with locked_state_file(state_dir, "pr-audit-pending"):
                        atomic_write_json(state_dir, "pr-audit-pending.json", pending_payload)
                    if on_worktree_touched is not None:
                        on_worktree_touched(seg_ws)

            if _is_gh_pr_subcommand(seg, "merge"):
                seg_ws = _resolve_segment_workspace(workspace, base_common_dir, seg_cwd, ws_resolve_memo)
                if not (seg_ws != workspace and is_harness_ignored(seg_ws)):
                    trigger_fn(seg_ws, "gh_pr_merge")

        elif exe_base == "git":
            git_subcmd, git_target_dir, _ = _parse_git_invocation(seg, seg_cwd)
            if git_subcmd in ("merge", "pull"):
                seg_ws = _resolve_segment_workspace(workspace, base_common_dir, git_target_dir, ws_resolve_memo)
                if not (seg_ws != workspace and is_harness_ignored(seg_ws)):
                    if get_branch_name(seg_ws) in ("main", "master"):
                        trigger_fn(seg_ws, f"git_{git_subcmd}")

    return {}


EFFORT_PROFILE_HEADERS = {
    "LOW": "[EFFORT_PROFILE: LOW — Hedef odaklı çalış; en fazla 3 okuma turu yap, spekülatif dallanma yapma, yanıtı kısa tut.]",
    "MEDIUM": "[EFFORT_PROFILE: MEDIUM — Standart TDD döngüsü uygula; yalnız görev kapsamındaki dosyaları ve doğrudan bağımlılıklarını incele.]",
    "HIGH": "[EFFORT_PROFILE: HIGH — Katman sınırlarını, LSP tanılamalarını ve kenar durumları çapraz doğrula; her iddiayı dosya/satır kanıtına bağla.]",
    "XHIGH": "[EFFORT_PROFILE: XHIGH — Derin çok adımlı muhakeme uygula; katman sözleşmelerini, tip güvenliğini ve tüm hata/kenar yollarını uçtan uca doğrula.]",
    "MAX": "[EFFORT_PROFILE: MAX — Sıfır varsayım; tüm bağımlılık zincirini, karşı-örnekleri ve güvenlik/kanon değişmezlerini satır satır kanıtla.]",
}
SWARM_UNSUPPORTED_REASON = "Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."
SWARM_SLASH_CMD_RE = re.compile(r"(?:^|\s)/swarm(?:\s|$)", re.IGNORECASE)
TIER_DEFAULT_EFFORT = {
    "trivial_lookup": "LOW",
    "bounded_execution": "MEDIUM",
    "multi_module_integration": "HIGH",
    "critical_architecture_or_audit": "MAX",
}
SELF_PR_AUDIT_RE = re.compile(
    r"(pr[-_\s]*audit|post[-_\s]*pr|review[-_\s]*pr|pr[-_\s]*review|pr[-_\s]*denet|pull[-_\s]*request[-_\s]*(?:audit|review))"
)
PROMPT_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-])(/[^\s\"'`<>()\[\],;]+)")


def is_valid_effort_profile(effort: str) -> bool:
    """Return True if ``effort`` is one of LOW|MEDIUM|HIGH|XHIGH|MAX."""
    return effort in EFFORT_PROFILE_HEADERS


def default_effort_for_tier(tier: str) -> Optional[str]:
    """Return default EFFORT_PROFILE for a dispatch complexity tier."""
    return TIER_DEFAULT_EFFORT.get(tier)


ORCHESTRATOR_FAMILIES = frozenset(
    ("orchestrator", "orchestrator_neon", "orchestrator_carbon", "orchestrator_argon")
)
VALID_SUBAGENT_MODEL_TIERS = frozenset(("inherit", "flash_lite", "flash", "pro"))
FORBIDDEN_WORKFLOW_MODULES = frozenset(
    ("subprocess", "pty", "shutil", "commands", "ctypes", "importlib", "popen2", "builtins", "posix", "nt", "_posixsubprocess")
)
FORBIDDEN_WORKFLOW_OS_ATTRS = frozenset(("system", "popen", "fork", "forkpty"))
FORBIDDEN_WORKFLOW_OS_PREFIXES = ("exec", "spawn", "posix_spawn")
FORBIDDEN_WORKFLOW_BUILTINS = frozenset(("eval", "exec", "compile", "__import__", "getattr"))
MAX_WORKFLOW_SCRIPT_BYTES = 1_048_576
