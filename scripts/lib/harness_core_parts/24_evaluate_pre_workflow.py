# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def evaluate_pre_workflow(workspace: Path, hook_input: dict[str, Any]) -> dict[str, Any]:
    """Evaluate ``run_workflow`` PreToolUse guard for secrets, shell bypasses, and invalid model tiers."""
    if is_harness_ignored(workspace):
        return {"decision": "allow"}
    if not isinstance(hook_input, dict):
        return {"decision": "allow"}
    tool_call = hook_input.get("toolCall")
    if not isinstance(tool_call, dict):
        return {"decision": "allow"}
    if str(tool_call.get("name") or "") != "run_workflow":
        return {"decision": "allow"}
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}

    initial_cwd = _resolve_initial_cwd(workspace, hook_input)
    raw_cwd = args.get("Cwd")
    wf_cwd = _resolve_dir_arg(initial_cwd, raw_cwd.strip(), physical=True) if isinstance(raw_cwd, str) and raw_cwd.strip() else initial_cwd
    linked_wt = resolve_linked_worktree(workspace, wf_cwd)
    if linked_wt is not None and is_harness_ignored(linked_wt):
        return {"decision": "allow"}

    script_parts: list[str] = []
    inline_script = args.get("Script")
    if isinstance(inline_script, str) and inline_script:
        script_parts.append(inline_script)

    script_path_raw = str(args.get("ScriptPath") or "").strip()
    if script_path_raw:
        sp = _resolve_dir_arg(wf_cwd, script_path_raw, physical=True)
        _, is_ext = _resolve_rel_path(workspace, str(sp))
        if is_ext:
            wt_root = resolve_linked_worktree(workspace, sp)
            if wt_root is None or _resolve_rel_path(wt_root, str(sp))[1]:
                return {
                    "decision": "deny",
                    "reason": f"Workflow ScriptPath '{script_path_raw}' must reside inside the active workspace or linked worktree.",
                }
        if not sp.is_file():
            return {
                "decision": "deny",
                "reason": f"Workflow ScriptPath '{script_path_raw}' does not exist or is not a file.",
            }
        try:
            if sp.stat().st_size > MAX_WORKFLOW_SCRIPT_BYTES:
                return {
                    "decision": "deny",
                    "reason": f"Workflow ScriptPath '{script_path_raw}' exceeds {MAX_WORKFLOW_SCRIPT_BYTES} bytes limit.",
                }
            script_parts.append(sp.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            return {
                "decision": "deny",
                "reason": f"Unable to read workflow ScriptPath '{script_path_raw}': {exc}",
            }

    full_script = "\n".join(script_parts)
    if PRIVATE_KEY_RE.search(full_script):
        return {
            "decision": "deny",
            "reason": "Plain private key detected in workflow script; secrets must never be embedded.",
        }

    try:
        tree = ast.parse(full_script)
    except SyntaxError as exc:
        return {
            "decision": "deny",
            "reason": f"Invalid Python syntax in workflow script (fail-closed): {exc.msg}.",
        }

    os_aliases: set[str] = {"os"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in FORBIDDEN_WORKFLOW_MODULES:
                    return {
                        "decision": "deny",
                        "reason": (
                            f"Importing forbidden module '{alias.name}' inside run_workflow scripts is blocked "
                            "because direct shell/process execution bypasses pre-command-guard.sh."
                        ),
                    }
                if root == "os":
                    os_aliases.add(alias.asname or root)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".", 1)[0]
            if root in FORBIDDEN_WORKFLOW_MODULES:
                return {
                    "decision": "deny",
                    "reason": (
                        f"Importing from forbidden module '{mod}' inside run_workflow scripts is blocked "
                        "because direct shell/process execution bypasses pre-command-guard.sh."
                    ),
                }
            if root == "os":
                for alias in node.names:
                    nm = alias.name
                    if nm == "*" or nm in FORBIDDEN_WORKFLOW_OS_ATTRS or nm.startswith(FORBIDDEN_WORKFLOW_OS_PREFIXES):
                        return {
                            "decision": "deny",
                            "reason": (
                                f"Direct os process execution ('from {mod} import {nm}') inside run_workflow "
                                "bypasses pre-command-guard.sh and is denied."
                            ),
                        }
            elif root == "asyncio":
                for alias in node.names:
                    nm = alias.name
                    if nm == "*" or nm.startswith("create_subprocess"):
                        return {
                            "decision": "deny",
                            "reason": (
                                f"Direct asyncio subprocess execution ('from {mod} import {nm}') inside run_workflow "
                                "bypasses pre-command-guard.sh and is denied."
                            ),
                        }

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id in FORBIDDEN_WORKFLOW_BUILTINS:
                return {
                    "decision": "deny",
                    "reason": (
                        f"Dynamic execution primitive '{node.id}' is blocked inside run_workflow scripts "
                        "to prevent pre-command-guard.sh evasion."
                    ),
                }
        elif isinstance(node, ast.Attribute):
            attr = node.attr
            if attr in FORBIDDEN_WORKFLOW_BUILTINS or attr == "__dict__" or (attr == "modules" and isinstance(node.value, ast.Name) and node.value.id == "sys"):
                return {
                    "decision": "deny",
                    "reason": (
                        f"Dynamic lookup/execution attribute '.{attr}' is blocked inside run_workflow scripts "
                        "to prevent pre-command-guard.sh evasion."
                    ),
                }
            if attr.startswith("create_subprocess"):
                return {
                    "decision": "deny",
                    "reason": "Direct asyncio.create_subprocess_* calls inside run_workflow scripts are blocked.",
                }
            if isinstance(node.value, ast.Name) and node.value.id in os_aliases:
                if attr in FORBIDDEN_WORKFLOW_OS_ATTRS or attr.startswith(FORBIDDEN_WORKFLOW_OS_PREFIXES):
                    return {
                        "decision": "deny",
                        "reason": (
                            f"Direct process execution ('{node.value.id}.{attr}') inside run_workflow scripts "
                            "is blocked because it bypasses pre-command-guard.sh."
                        ),
                    }
        elif isinstance(node, ast.Call):
            is_agent_call = (
                (isinstance(node.func, ast.Name) and node.func.id == "agent")
                or (isinstance(node.func, ast.Attribute) and node.func.attr == "agent")
            )
            if is_agent_call:
                for kw in node.keywords:
                    if kw.arg is None:
                        return {
                            "decision": "deny",
                            "reason": (
                                "run_workflow agent(**kwargs) unpacking is blocked; "
                                "pass explicit static string literals for agent(model=...)."
                            ),
                        }
                    if kw.arg == "model":
                        if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, str):
                            return {
                                "decision": "deny",
                                "reason": (
                                    "run_workflow agent(model=...) must be a static string literal in "
                                    "{'inherit', 'flash_lite', 'flash', 'pro'}."
                                ),
                            }
                        m_val = kw.value.value.strip()
                        if not m_val or m_val not in VALID_SUBAGENT_MODEL_TIERS:
                            return {
                                "decision": "deny",
                                "reason": (
                                    f"Invalid workflow agent model tier '{m_val}'. "
                                    "run_workflow agent(model=...) only accepts 'inherit', 'flash_lite', 'flash', or 'pro'."
                                ),
                            }

    return {"decision": "allow"}


def evaluate_pre_subagent(workspace: Path, hook_input: dict[str, Any]) -> dict[str, Any]:
    """Evaluate ``invoke_subagent``, ``swarm``, and ``run_workflow`` PreToolUse guards."""
    if is_harness_ignored(workspace):
        return {"decision": "allow"}
    if not isinstance(hook_input, dict):
        return {"decision": "allow"}

    tool_call = hook_input.get("toolCall")
    if not isinstance(tool_call, dict):
        return {"decision": "allow"}
    tool_name = str(tool_call.get("name") or "")
    if tool_name == "swarm":
        return {"decision": "deny", "reason": SWARM_UNSUPPORTED_REASON}
    if tool_name == "run_workflow":
        return evaluate_pre_workflow(workspace, hook_input)
    if tool_name and tool_name != "invoke_subagent":
        return {"decision": "allow"}
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}

    parent_model = str(hook_input.get("modelName") or "")
    type_name = str(args.get("TypeName") or "")
    role = str(args.get("Role") or "")
    caller_model = str(args.get("Model") or "")
    orig_prompt = str(args.get("Prompt") or "")
    cur_conv = str(hook_input.get("conversationId") or "").strip()

    if type_name == "image-generator":
        return {"decision": "allow"}

    if type_name == "browser":
        if not caller_model.strip():
            return {"decision": "allow", "updatedInput": {"Model": "flash"}}
        return {"decision": "allow"}

    if type_name == "security-reviewer":
        candidates = _ordered_candidate_worktrees(workspace, orig_prompt) if role else []
        _try_consume_optional_dispatch(candidates, role, cur_conv=cur_conv)
        sec_model = resolve_subagent_model(parent_model, "critical_architecture_or_audit", caller_model, False)
        return _build_subagent_updated_input(sec_model, "MAX", orig_prompt)

    if type_name == "pr-auditor":
        pr_effort = "XHIGH" if detect_parent_effort_hint(parent_model) == "XHIGH" else "HIGH"
        matched_ws: Optional[Path] = None
        if role:
            candidates = _ordered_candidate_worktrees(workspace, orig_prompt)
            entry, matched_ws = _try_consume_optional_dispatch(candidates, role, cur_conv=cur_conv)
            if entry is not None:
                reg_effort = str(entry.get("effortProfile") or "")
                if reg_effort in ("MAX", "XHIGH"):
                    pr_effort = reg_effort
        pr_model = resolve_subagent_model(parent_model, "critical_architecture_or_audit", caller_model, False)
        mark_pr_audit_dispatched(workspace, hook_input, preferred_ws=matched_ws)
        return _build_subagent_updated_input(pr_model, pr_effort, orig_prompt)

    if not role:
        return {
            "decision": "deny",
            "reason": (
                f"Alt ajan çağrısı reddedildi ('{type_name}'): Role alanı boş olamaz. "
                f"Önce görev karmaşıklığını jev_classify / jev_score ile sınıflandırın ve "
                f"'scripts/stamp-gate.sh dispatch --role <Role> --type \"{type_name}\" --tier <katman>' komutunu çalıştırın."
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
                    f"'scripts/stamp-gate.sh dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>' komutunu çalıştırın."
                ),
            }
        if invalid_entry:
            return {
                "decision": "deny",
                "reason": (
                    f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                    "subagent-dispatch.json kaydı geçersiz model veya effortProfile içeriyor. "
                    f"'scripts/stamp-gate.sh dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>' ile kaydı yenileyin."
                ),
            }
        if saw_consumed:
            return {
                "decision": "deny",
                "reason": (
                    f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                    f"subagent-dispatch.json içindeki '{role}' kaydı zaten tüketildi (consumed == true). "
                    f"Yeni çağrı için jev_classify / jev_score sonrası "
                    f"'scripts/stamp-gate.sh dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>' komutunu çalıştırın."
                ),
            }
        return {
            "decision": "deny",
            "reason": (
                f"Alt ajan çağrısı reddedildi ('{type_name}' / Role: '{role}'): "
                "subagent-dispatch.json içinde kayıt bulunamadı. Önce görev karmaşıklığını jev_classify / jev_score "
                f"ile sınıflandırın ve 'scripts/stamp-gate.sh dispatch --role \"{role}\" --type \"{type_name}\" --tier <katman>' komutunu çalıştırın."
            ),
        }

    if type_name == "self" and SELF_PR_AUDIT_RE.search(role.lower()):
        mark_pr_audit_dispatched(workspace, hook_input, preferred_ws=matched_ws)

    entry_tier = str(matched_entry.get("tier") or "")
    model = str(matched_entry.get("model") or "")
    effort = str(matched_entry.get("effortProfile") or "")

    effective_tier = entry_tier
    tier_floor_upgraded = False
    if type_name == "canon-auditor":
        if entry_tier in ("trivial_lookup", "bounded_execution"):
            effective_tier = "multi_module_integration"
            tier_floor_upgraded = True
        if effort in ("LOW", "MEDIUM"):
            effort = "HIGH"

    parent_family = classify_parent_model(parent_model)
    if parent_family != "unset" and effective_tier:
        model = resolve_subagent_model(parent_model, effective_tier, caller_model, tier_floor_upgraded)
    elif tier_floor_upgraded:
        model = "pro"

    return _build_subagent_updated_input(model, effort, orig_prompt)


def evaluate_stop_gate(
    workspace: Path,
    hook_input: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate Stop hook gate scoped by worktree and ``conversationId``."""
    if is_harness_ignored(workspace):
        return {}
    if not isinstance(hook_input, dict):
        return {}

    term_reason = str(hook_input.get("terminationReason") or "")
    cur_conv = str(hook_input.get("conversationId") or "").strip()

    if term_reason != "NO_TOOL_CALL":
        return {}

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
                matches, exact = _conversation_matches(data, cur_conv)
                if not matches:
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
