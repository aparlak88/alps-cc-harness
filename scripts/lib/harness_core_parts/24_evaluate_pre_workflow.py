# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def evaluate_pre_workflow(workspace: Path, hook_input: dict[str, Any]) -> dict[str, Any]:
    """Evaluate ``Workflow`` PreToolUse model lock by scanning ``model:`` literals in the script text."""
    args = hook_tool_input(hook_input)
    script = str(args.get("script") or "")
    script_path = str(args.get("scriptPath") or "").strip()
    if script_path:
        sp = Path(script_path)
        if not sp.is_absolute():
            sp = Path(str(hook_input.get("cwd") or workspace)) / sp
        # Fail closed (as agy did): a script the guard cannot read cannot be checked.
        try:
            if sp.stat().st_size > MAX_WORKFLOW_SCRIPT_BYTES:
                return {"decision": "deny", "reason": f"Workflow scriptPath '{script_path}' exceeds the {MAX_WORKFLOW_SCRIPT_BYTES}-byte limit."}
            script += "\n" + sp.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {"decision": "deny", "reason": f"Unable to read Workflow scriptPath '{script_path}': {exc}"}
    for _quote, m_val in WORKFLOW_MODEL_RE.findall(script):
        if m_val.strip() not in VALID_SUBAGENT_MODELS:
            return {
                "decision": "deny",
                "reason": (
                    f"Invalid workflow agent model '{m_val}'. "
                    "Workflow agent model: only accepts 'inherit', 'haiku', 'sonnet', or 'opus'."
                ),
            }
    return {"decision": "allow"}


def evaluate_pre_subagent(workspace: Path, hook_input: dict[str, Any]) -> dict[str, Any]:
    """Evaluate ``Agent`` and ``Workflow`` PreToolUse model/effort guards."""
    if is_harness_ignored(workspace):
        return {"decision": "allow"}
    if not isinstance(hook_input, dict):
        return {"decision": "allow"}

    tool_name = hook_tool_name(hook_input)
    if tool_name == "Workflow":
        return evaluate_pre_workflow(workspace, hook_input)
    if tool_name != "Agent":
        return {"decision": "allow"}
    args = hook_tool_input(hook_input)

    cur_conv = hook_session_id(hook_input)
    # Resumed sessions or entries evicted from parent-session.json fall back to the hook/env/settings model.
    parent_model = read_parent_session(workspace, cur_conv) or read_parent_model(hook_input, workspace)
    parent_effort = detect_parent_effort_hint(read_effort_level(hook_input, workspace))
    profile, _profile_source, profile_error = read_routing_profile(workspace, hook_input)
    profile_note = f"routing profile: {profile}" + (f"; WARNING: {profile_error}" if profile_error else "")
    type_name = str(args.get("subagent_type") or "") or "general-purpose"  # Claude Code's Agent default
    # Claude Code exposes plugin agents as ``<plugin>:<agent>`` (e.g. ``alps-cc-harness:pr-auditor``).
    agent_name = subagent_base_name(type_name)
    role = str(args.get("description") or "")
    caller_model = str(args.get("model") or "")
    orig_prompt = str(args.get("prompt") or "")

    if "fable" in caller_model.lower():
        return {"decision": "deny", "reason": "Fable modeli bu harness'ta kullanılmaz."}

    if agent_name == "security-reviewer":
        candidates = _ordered_candidate_worktrees(workspace, orig_prompt) if role else []
        _try_consume_optional_dispatch(candidates, role, cur_conv=cur_conv)
        sec_model = resolve_subagent_model(parent_model, "critical_architecture_or_audit", parent_effort)
        return _build_subagent_updated_input(args, sec_model, "MAX", orig_prompt, profile_note)

    if agent_name == "pr-auditor":
        pr_effort = parent_effort if parent_effort in ("XHIGH", "MAX") else "HIGH"
        matched_ws: Optional[Path] = None
        if role:
            candidates = _ordered_candidate_worktrees(workspace, orig_prompt)
            entry, matched_ws = _try_consume_optional_dispatch(candidates, role, cur_conv=cur_conv)
            if entry is not None:
                reg_effort = str(entry.get("effortProfile") or "")
                if reg_effort in ("MAX", "XHIGH"):
                    pr_effort = reg_effort
        pr_model = resolve_subagent_model(parent_model, "critical_architecture_or_audit", parent_effort)
        mark_pr_audit_dispatched(workspace, hook_input, preferred_ws=matched_ws)
        return _build_subagent_updated_input(args, pr_model, pr_effort, orig_prompt, profile_note)

    if not role:
        return {
            "decision": "deny",
            "reason": (
                f"Alt ajan çağrısı reddedildi ('{type_name}'): description (Role) alanı boş olamaz. "
                f"Önce görev karmaşıklığını jev_classify / jev_score ile sınıflandırın ve "
                f"`\"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" dispatch --role <Role> --type \"{type_name}\" --tier <katman>` komutunu çalıştırın."
            ),
        }

    candidates = _ordered_candidate_worktrees(workspace, orig_prompt)
    matched_entry, matched_ws, diagnostics = _consume_dispatch_entry(
        candidates,
        role,
        expected_type=type_name,
        cur_conv=cur_conv,
        require_valid_model_effort=True,
    )
    mismatch_type = str(diagnostics["mismatch_type"])
    invalid_entry = bool(diagnostics["invalid_entry"])
    saw_consumed = bool(diagnostics["saw_consumed"])

    if matched_entry is None:
        if mismatch_type:
            return {
                "decision": "deny",
                "reason": (
                    f"Alt ajan çağrısı reddedildi: '{role}' kaydı '{mismatch_type}' tipi için oluşturulmuş, "
                    f"ancak '{type_name}' çağrıldı. jev_classify / jev_score sonrası "
                    f"`\"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>` komutunu çalıştırın."
                ),
            }
        if invalid_entry:
            return {
                "decision": "deny",
                "reason": (
                    f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                    "subagent-dispatch.json kaydı geçersiz model veya effortProfile içeriyor. "
                    f"`\"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>` ile kaydı yenileyin."
                ),
            }
        if saw_consumed:
            return {
                "decision": "deny",
                "reason": (
                    f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                    f"subagent-dispatch.json içindeki '{role}' kaydı zaten tüketildi (consumed == true). "
                    f"Yeni çağrı için jev_classify / jev_score sonrası "
                    f"`\"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>` komutunu çalıştırın."
                ),
            }
        return {
            "decision": "deny",
            "reason": (
                f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                "subagent-dispatch.json içinde kayıt bulunamadı. Önce görev karmaşıklığını jev_classify / jev_score "
                f"ile sınıflandırın ve `\"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>` komutunu çalıştırın."
            ),
        }

    if type_name == "general-purpose" and SELF_PR_AUDIT_RE.search(role.lower()):
        mark_pr_audit_dispatched(workspace, hook_input, preferred_ws=matched_ws)

    entry_tier = str(matched_entry.get("tier") or "")
    model = str(matched_entry.get("model") or "")
    effort = str(matched_entry.get("effortProfile") or "")

    effective_tier = entry_tier
    if agent_name == "canon-auditor":
        if entry_tier in ("trivial_lookup", "bounded_execution"):
            effective_tier = "multi_module_integration"
        if effort in ("LOW", "MEDIUM"):
            effort = "HIGH"

    if effective_tier and effective_tier not in ROUTING_TABLE:
        return {
            "decision": "deny",
            "reason": (
                f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                f"subagent-dispatch.json kaydı geçersiz tier ('{entry_tier}') içeriyor. "
                f"`\"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>` ile kaydı yenileyin."
            ),
        }

    if effective_tier and (classify_parent_model(parent_model) != "unset" or effective_tier != entry_tier):
        model = resolve_subagent_model(parent_model, effective_tier, parent_effort, profile)

    return _build_subagent_updated_input(args, model, effort, orig_prompt, profile_note)


def evaluate_stop_gate(
    workspace: Path,
    hook_input: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate Stop hook gate scoped by worktree and the ``session_id`` that opened the PR."""
    if is_harness_ignored(workspace):
        return {}
    if not isinstance(hook_input, dict):
        return {}

    cur_conv = hook_session_id(hook_input)

    candidates = _ordered_candidate_worktrees(workspace)
    passes = (True, False) if cur_conv else (False,)
    saw_exact_match = False

    for require_exact in passes:
        if not require_exact and saw_exact_match:
            break
        for wt in candidates:
            state_dir = _existing_state_dir(wt)
            if state_dir is None:
                continue
            pending_file = state_dir / "pr-audit-pending.json"
            if not pending_file.is_file():
                continue
            with locked_state_file(state_dir, "pr-audit-pending"):
                data = read_json_file(pending_file)
                if not isinstance(data, dict):
                    continue
                rec_conv = str(data.get("sessionId") or "").strip()
                exact = bool(rec_conv and cur_conv)
                if exact and rec_conv != cur_conv:
                    continue
                if exact:
                    saw_exact_match = True
                if require_exact and not exact:
                    continue
                if bool(data.get("auditDispatched", False)) is True:
                    continue
                raw_retries = data.get("stopRetries", 0)
                if type(raw_retries) is not int or raw_retries < 0 or raw_retries >= 2:
                    continue
                data["stopRetries"] = raw_retries + 1
                atomic_write_json(state_dir, "pr-audit-pending.json", data)
                return {
                    "decision": "block",
                    "reason": "PR açıldı; oturumu kapatmadan önce review-pr skill'ini kullanarak pr-auditor değerlendirmesini çalıştır.",
                }
    return {}


def clear_pr_audit(workspace: Path) -> None:
    """Clear ``pr-audit-pending.json`` in ``workspace`` or a dispatched sibling worktree."""
    state_dir = get_state_dir(workspace)
    pending_file = state_dir / "pr-audit-pending.json"
    if pending_file.is_file():
        with locked_state_file(state_dir, "pr-audit-pending"):
            if pending_file.is_file():
                pending_file.unlink()
        return

    for wt in _ordered_candidate_worktrees(workspace)[1:]:
        wt_state_dir = _existing_state_dir(wt)
        if wt_state_dir is None:
            continue
        wt_pending = wt_state_dir / "pr-audit-pending.json"
        if not wt_pending.is_file():
            continue
        with locked_state_file(wt_state_dir, "pr-audit-pending"):
            data = read_json_file(wt_pending)
            if isinstance(data, dict) and bool(data.get("auditDispatched", False)) is True:
                wt_pending.unlink()
                return


def detect_mobile_workspace(workspace: Path) -> tuple[bool, bool]:
    """Single-pass pruned walk detecting iOS and Android project files in ``workspace``."""
    has_ios = False
    has_android = False
    skip_dirs = {".git", ".harness", "node_modules", ".worktrees", "__pycache__"}

    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for d in dirs:
            if d.endswith(".xcodeproj") or d.endswith(".xcworkspace"):
                has_ios = True
        for f in files:
            if f in ("Podfile", "Package.swift"):
                has_ios = True
            elif f in ("build.gradle", "build.gradle.kts", "AndroidManifest.xml"):
                has_android = True
        if has_ios and has_android:
            break
    return has_ios, has_android


def detect_ui_workspace(workspace: Path) -> dict[str, bool]:
    """Detect whether ``workspace`` contains Web or Native UI/Frontend surfaces."""
    has_web = False
    has_xaml = False
    has_ios, has_android = detect_mobile_workspace(workspace)
    impeccable_marker = (workspace / ".impeccable").is_dir() or (workspace / "DESIGN.md").is_file()

    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in UI_SKIP_WALK_DIRS]
        for fname in files:
            lower = fname.lower()
            if fname in WEB_CONFIG_FILENAMES or any(lower.endswith(ext) for ext in WEB_UI_EXTENSIONS):
                has_web = True
            elif fname == "package.json":
                pkg_data = read_json_file(Path(root) / fname)
                if isinstance(pkg_data, dict):
                    for dep_key in ("dependencies", "devDependencies"):
                        deps = pkg_data.get(dep_key)
                        if isinstance(deps, dict) and any(k in WEB_PACKAGE_DEPS for k in deps):
                            has_web = True
                            break
            elif lower.endswith(".xaml"):
                has_xaml = True
        if has_web and (has_ios or has_android or has_xaml):
            break

    has_native = bool(has_ios or has_android or has_xaml)
    return {
        "hasWebUi": has_web,
        "hasNativeUi": has_native,
        "hasAnyUi": bool(has_web or has_native or impeccable_marker),
    }
