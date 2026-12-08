# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _run_doctor_checks_section6(add_check, cfg_dir, h_root, probe_daemon, workspace):
    canon_docs = [
        workspace / "docs" / "canon" / "glossary.md",
        workspace / "docs" / "canon" / "flows.md",
        workspace / "docs" / "canon" / "lessons.md",
    ]
    if all(p.is_file() for p in canon_docs):
        add_check("canon_docs", "workspace", "OK", "docs/canon/{glossary,flows,lessons}.md present")
    else:
        add_check("canon_docs", "workspace", "WARN", "Target project canon uninitialized", "Fix: Create docs/canon/{glossary,flows,lessons}.md")

    if (workspace / "graphify-out" / "graph.json").is_file():
        add_check("graphify_graph", "workspace", "OK", "graphify-out/graph.json present")
    else:
        add_check("graphify_graph", "workspace", "WARN", "graphify-out/graph.json uninitialized", "Fix: run graphify on project root")

    if not is_harness_ignored(workspace):
        ui_ws = detect_ui_workspace(workspace)
        imp = detect_impeccable(workspace, config_dir=cfg_dir)
        surface_parts: list[str] = []
        if ui_ws["hasWebUi"]:
            surface_parts.append("Web")
        if ui_ws["hasNativeUi"]:
            surface_parts.append("Native")
        surface_label = "+".join(surface_parts) or "UI"
        if ui_ws["hasAnyUi"] and imp["installed"]:
            add_check(
                "impeccable_ui",
                "workspace",
                "OK",
                f"Impeccable UI gate active for {surface_label} surface",
            )
        elif ui_ws["hasAnyUi"] and not imp["installed"]:
            add_check(
                "impeccable_ui",
                "workspace",
                "WARN",
                "UI/Frontend surface detected without Impeccable installed (hard UI gate inactive until installed)",
                "Fix: npx impeccable install --scope=global",
            )
        elif imp["installed"]:
            add_check(
                "impeccable_ui",
                "workspace",
                "INFO",
                "Impeccable installed (dormant: no UI/Frontend surface detected in workspace)",
            )
        else:
            add_check(
                "impeccable_ui",
                "workspace",
                "INFO",
                "No UI/Frontend surface detected (Impeccable optional module dormant)",
            )

    # Sidecar daemon manifest & live socket check
    sidecar_dir = h_root / "sidecars" / "harness-daemon"
    sidecar_manifest = sidecar_dir / "sidecar.json"
    sidecar_script = sidecar_dir / "daemon.py"
    manifest_data = read_json_file(sidecar_manifest)
    if (
        isinstance(manifest_data, dict)
        and manifest_data.get("command") == "python3"
        and manifest_data.get("args") == ["daemon.py"]
        and manifest_data.get("restart_policy") == "always"
        and sidecar_script.is_file()
    ):
        if probe_daemon:
            alive, health = probe_daemon_health()
            if alive and health:
                add_check(
                    "harness_daemon",
                    "workspace",
                    "OK",
                    f"harness-daemon sidecar running (pid: {health.get('pid')}, activeWorkspaces: {health.get('activeWorkspaces')})",
                )
            else:
                add_check(
                    "harness_daemon",
                    "workspace",
                    "INFO",
                    "harness-daemon manifest valid (not running; cold fallback active)",
                )
        else:
            add_check("harness_daemon", "workspace", "OK", "harness-daemon sidecar active")
    else:
        add_check(
            "harness_daemon",
            "workspace",
            "FAIL",
            f"harness-daemon sidecar manifest or script invalid/missing at {sidecar_dir}",
            f"Fix: restore {sidecar_manifest} and {sidecar_script}",
        )
    return (None, None, {})


def run_doctor_checks(
    workspace: Path,
    config_dir: Optional[Path] = None,
    typesafe_key_file: Optional[Path] = None,
    gh_bin: Optional[str] = None,
    xcrun_bin: Optional[str] = None,
    adb_bin: Optional[str] = None,
    agy_bin: Optional[str] = None,
    harness_root: Optional[Path] = None,
    env_key_present: Optional[bool] = None,
    scrub_env: bool = True,
    probe_daemon: bool = True,
) -> dict[str, Any]:
    """Run all environment, plugin, MCP, zero-secret-leakage key, LSP, mobile, and daemon checks."""
    cfg_dir = config_dir or Path(os.environ.get("HARNESS_CONFIG_DIR") or (Path.home() / ".gemini" / "config"))
    key_file = typesafe_key_file or Path(os.environ.get("HARNESS_TYPESAFE_KEY_FILE") or (Path.home() / ".config" / "typesafe" / "key"))
    gh_cmd = gh_bin or os.environ.get("HARNESS_GH_BIN") or "gh"
    xcrun_cmd = xcrun_bin or os.environ.get("HARNESS_XCRUN_BIN") or "xcrun"
    adb_cmd = adb_bin or os.environ.get("HARNESS_ADB_BIN") or "adb"
    agy_cmd = agy_bin or os.environ.get("HARNESS_AGY_BIN") or "agy"
    h_root = harness_root or PLUGIN_ROOT

    raw_env_key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    has_env_key = bool(raw_env_key) and not (raw_env_key.startswith("<") and raw_env_key.endswith(">"))
    if env_key_present is not None:
        has_env_key = has_env_key or bool(env_key_present)
    del raw_env_key
    if scrub_env and "TYPESAFE_API_KEY" in os.environ:
        os.environ["TYPESAFE_API_KEY"] = ""

    checks: list[dict[str, Any]] = []

    def add_check(
        name: str,
        group: str,
        status: str,
        message: str,
        fix: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        if fix:
            fix_clean = fix.strip()
            fix = fix_clean if fix_clean.startswith("Fix:") else f"Fix: {fix_clean}"
        c: dict[str, Any] = {
            "name": name,
            "group": group,
            "status": status,
            "message": message,
            "fix": fix,
        }
        if extra:
            c.update(extra)
        checks.append(c)

    def _safe_cmd_run(cmd: list[str], timeout_sec: float = 10.0) -> Optional[subprocess.CompletedProcess[str]]:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
        except Exception:
            return None

    _sig, _val, _out = _run_doctor_checks_section1(_safe_cmd_run, add_check, gh_cmd)

    _sig, _val, _out = _run_doctor_checks_section2(
        add_check, cfg_dir, h_root, workspace, _safe_cmd_run=_safe_cmd_run, agy_cmd=agy_cmd
    )

    _sig, _val, _out = _run_doctor_checks_section3(add_check, cfg_dir, has_env_key, key_file)

    _sig, _val, _out = _run_doctor_checks_section4(adb_cmd, add_check, workspace, xcrun_cmd)

    _sig, _val, _out = _run_doctor_checks_section5(add_check, cfg_dir, workspace)

    _sig, _val, _out = _run_doctor_checks_section6(add_check, cfg_dir, h_root, probe_daemon, workspace)

    total = len(checks)
    ok_count = sum(1 for c in checks if c["status"] == "OK")
    warn_count = sum(1 for c in checks if c["status"] == "WARN")
    info_count = sum(1 for c in checks if c["status"] == "INFO")
    fail_count = sum(1 for c in checks if c["status"] == "FAIL")

    return {
        "healthy": fail_count == 0,
        "summary": {
            "total": total,
            "ok": ok_count,
            "warn": warn_count,
            "info": info_count,
            "fail": fail_count,
        },
        "checks": checks,
    }


def build_health_cache_summary(doctor_result: dict[str, Any]) -> dict[str, Any]:
    """Extract compact, zero-secret environment health summary for ``.harness/cache/health.json``."""
    checks = doctor_result.get("checks", [])
    failing = [
        {"name": c["name"], "message": c["message"], "fix": c.get("fix")}
        for c in checks
        if c.get("status") == "FAIL"
    ]
    warnings = [
        {"name": c["name"], "message": c["message"]}
        for c in checks
        if c.get("status") == "WARN"
    ]
    key_status = "missing"
    for c in checks:
        if c.get("name") == "typesafe_api_key":
            key_status = str(c.get("key_status") or "missing")
            break
    return {
        "schemaVersion": CACHE_SCHEMA_VERSION,
        "checkedAt": utc_now_iso(),
        "epoch": int(time.time()),
        "healthy": bool(doctor_result.get("healthy", False)),
        "summary": doctor_result.get("summary", {}),
        "failingChecks": failing,
        "warningChecks": warnings,
        "keyStatus": key_status,
    }


def format_doctor_text(doctor_result: dict[str, Any], workspace: Path, config_dir: Path) -> str:
    """Format doctor diagnostic checks into the standard human-readable report."""
    group_labels = {
        "cli": "1. CLI Tools & GitHub Authentication",
        "plugins": "2. Plugin Dependencies",
        "mcp": "3. Mandatory Global MCP Servers",
        "security": "4. Zero-Secret TYPESAFE_API_KEY Readiness",
        "lsp": "5. LSP & Graphify Tools",
        "mobile": "6. Mobile Platform Tools",
        "workspace": "7. Active Workspace Health",
    }
    sym_map = {"OK": "[OK]  ", "WARN": "[WARN]", "INFO": "[INFO]", "FAIL": "[FAIL]"}
    lines: list[str] = [
        "==================================================",
        " Alps CC Harness - Environment & Setup Doctor",
        "==================================================",
        f"Workspace:  {workspace}",
        f"Config Dir: {config_dir}",
        "",
    ]
    current_group: Optional[str] = None
    for c in doctor_result.get("checks", []):
        g = str(c.get("group", ""))
        if g != current_group:
            current_group = g
            lines.append(f"\n--- {group_labels.get(g, g.upper())} ---")
        lines.append(f"  {sym_map.get(c.get('status', ''), '[????]')} {c.get('name')}: {c.get('message')}")
        fix = c.get("fix")
        if fix:
            fix_str = fix if str(fix).startswith("Fix:") else f"Fix: {fix}"
            lines.append(f"         {fix_str}")

    s = doctor_result.get("summary", {})
    lines.append("\n==================================================")
    lines.append(
        f"Summary: {s.get('total', 0)} checks ({s.get('ok', 0)} OK, {s.get('warn', 0)} WARN, {s.get('info', 0)} INFO, {s.get('fail', 0)} FAIL)"
    )
    if doctor_result.get("healthy"):
        lines.append("✅ Result: ALL MANDATORY CHECKS HEALTHY")
    else:
        lines.append("❌ Result: ACTION REQUIRED — MANDATORY CHECKS FAILED")
    lines.append("==================================================")
    return "\n".join(lines)


DOCTOR_FIX_SUPPORTED_GROUPS: tuple[str, ...] = ("plugins",)


def _compact_cmd_error(res: Optional[subprocess.CompletedProcess[str]], fallback: str) -> str:
    """Extract a concise, single-line error detail from a failed subprocess."""
    if res is None:
        return fallback
    raw = ((res.stderr or "").strip() or (res.stdout or "").strip() or fallback)
    one_line = " ".join(raw.splitlines()).strip()
    if len(one_line) > 280:
        one_line = one_line[:277] + "..."
    return one_line


def run_doctor_fix(
    workspace: Path,
    config_dir: Optional[Path] = None,
    typesafe_key_file: Optional[Path] = None,
    gh_bin: Optional[str] = None,
    xcrun_bin: Optional[str] = None,
    adb_bin: Optional[str] = None,
    agy_bin: Optional[str] = None,
    git_bin: Optional[str] = None,
    harness_root: Optional[Path] = None,
    dry_run: bool = False,
    assume_yes: bool = False,
    only: Optional[str] = None,
    probe_daemon: bool = True,
    confirm_fn: Optional[Callable[[str], bool]] = None,
) -> tuple[dict[str, Any], int]:
    """Idempotently install missing external dependencies (plugins) and re-run doctor checks."""
    only_norm = (only or "").strip().lower()
    if only_norm and only_norm != "all" and only_norm not in DOCTOR_FIX_SUPPORTED_GROUPS:
        supported = ", ".join(DOCTOR_FIX_SUPPORTED_GROUPS)
        err_msg = f"Unsupported --only group '{only}'. Supported group(s): {supported}"
        return (
            {
                "mode": "dry-run" if dry_run else "fix",
                "only": only_norm,
                "error": err_msg,
                "actions": [],
                "fixSummary": {"installed": 0, "skipped": 0, "planned": 0, "aborted": 0, "failed": 1},
                "doctor": None,
            },
            2,
        )

    effective_only = only_norm if only_norm in DOCTOR_FIX_SUPPORTED_GROUPS else "all"
    cfg_dir = config_dir or Path(os.environ.get("HARNESS_CONFIG_DIR") or (Path.home() / ".gemini" / "config"))
    agy_cmd = agy_bin or os.environ.get("HARNESS_AGY_BIN") or "agy"
    git_cmd = git_bin or os.environ.get("HARNESS_GIT_BIN") or "git"

    child_env = dict(os.environ)
    child_env.pop("TYPESAFE_API_KEY", None)

    agy_plugins = _list_agy_installed_plugins(agy_cmd=agy_cmd)

    actions: list[dict[str, Any]] = []
    pending: list[tuple[dict[str, str], list[str], list[str], Optional[Path]]] = []

    git_path = _resolve_doctor_bin(git_cmd)
    agy_path = _resolve_doctor_bin(agy_cmd)

    for dep in DOCTOR_PLUGIN_DEPS:
        p_name = dep["name"]
        kind = dep["kind"]
        if kind == "git":
            target_dir: Optional[Path] = cfg_dir / "plugins" / p_name
            display_cmd = ["git", "clone", dep["repo_url"], str(target_dir)]
            exec_cmd = [git_path or git_cmd, "clone", dep["repo_url"], str(target_dir)]
        else:
            target_dir = None
            display_cmd = ["agy", "plugin", "install", dep["target"]]
            exec_cmd = [agy_path or agy_cmd, "plugin", "install", dep["target"]]

        if _is_plugin_installed(p_name, cfg_dir=cfg_dir, workspace=workspace, agy_plugins=agy_plugins):
            actions.append(
                {
                    "name": p_name,
                    "group": "plugins",
                    "kind": kind,
                    "status": "skipped",
                    "command": display_cmd,
                    "commandStr": shlex.join(display_cmd),
                    "message": f"Plugin {p_name} is already installed; skipping.",
                }
            )
        else:
            pending.append((dep, display_cmd, exec_cmd, target_dir))

    if dry_run:
        for dep, display_cmd, _exec_cmd, _target_dir in pending:
            cmd_str = shlex.join(display_cmd)
            actions.append(
                {
                    "name": dep["name"],
                    "group": "plugins",
                    "kind": dep["kind"],
                    "status": "dry_run",
                    "command": display_cmd,
                    "commandStr": cmd_str,
                    "message": f"Would run: {cmd_str}",
                }
            )
    elif pending:
        proceed = assume_yes
        abort_reason = "Aborted by user; no changes were made."
        if not proceed:
            prompt_msg = f"Install {len(pending)} missing plugin(s)? [y/N]: "
            if confirm_fn is not None:
                proceed = bool(confirm_fn(prompt_msg))
            elif sys.stdin.isatty():
                print("Planned plugin installation command(s):", file=sys.stderr)
                for _dep, display_cmd, _exec_cmd, _target_dir in pending:
                    print(f"  $ {shlex.join(display_cmd)}", file=sys.stderr)
                try:
                    ans = input(prompt_msg).strip().lower()
                except EOFError:
                    ans = ""
                proceed = ans in ("y", "yes")
            else:
                proceed = False
                abort_reason = "Confirmation required in non-interactive mode; re-run with --yes or --dry-run."

        if not proceed:
            for dep, display_cmd, _exec_cmd, _target_dir in pending:
                actions.append(
                    {
                        "name": dep["name"],
                        "group": "plugins",
                        "kind": dep["kind"],
                        "status": "aborted",
                        "command": display_cmd,
                        "commandStr": shlex.join(display_cmd),
                        "message": abort_reason,
                    }
                )
        else:
            for dep, display_cmd, exec_cmd, target_dir in pending:
                p_name = dep["name"]
                kind = dep["kind"]
                cmd_str = shlex.join(display_cmd)
                if kind == "git":
                    assert target_dir is not None
                    if not git_path:
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"git binary ({git_cmd}) not found in PATH.",
                                "manualHint": f"Install git and run: {dep['fix']}",
                            }
                        )
                        continue
                    if target_dir.exists():
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"Target path {target_dir} already exists and is not a plugin directory; refusing to overwrite.",
                                "manualHint": f"Inspect {target_dir} manually, then run: {dep['fix']}",
                            }
                        )
                        continue
                    try:
                        target_dir.parent.mkdir(parents=True, exist_ok=True)
                    except OSError as exc:
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"Unable to create parent directory {target_dir.parent}: {exc}",
                                "manualHint": f"Check directory permissions, then run: {dep['fix']}",
                            }
                        )
                        continue
                    try:
                        proc = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=120.0, env=child_env)
                    except Exception as exc:
                        if target_dir.exists():
                            shutil.rmtree(target_dir, ignore_errors=True)
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"git clone failed: {exc}",
                                "manualHint": f"Run manually: {dep['fix']}",
                            }
                        )
                        continue
                    if proc.returncode == 0 and target_dir.is_dir():
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "installed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"Installed {p_name} into {target_dir}.",
                            }
                        )
                    else:
                        if target_dir.exists():
                            shutil.rmtree(target_dir, ignore_errors=True)
                        err_detail = _compact_cmd_error(proc, "git clone did not create plugin directory")
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"git clone failed (exit {proc.returncode}): {err_detail}",
                                "manualHint": f"Run manually: {dep['fix']}",
                            }
                        )
                else:
                    manual_hint = (
                        f"Install manually via Antigravity Plugins Manager "
                        f"(Marketplace ID: {dep['catalog_id']}) or run after signing in: {dep['fix']}"
                    )
                    if not agy_path:
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"agy CLI ({agy_cmd}) not found in PATH.",
                                "manualHint": manual_hint,
                            }
                        )
                        continue
                    try:
                        proc = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=120.0, env=child_env)
                    except Exception as exc:
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"agy plugin install {dep['target']} failed: {exc}",
                                "manualHint": manual_hint,
                            }
                        )
                        continue
                    if proc.returncode == 0:
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "installed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"Installed {p_name} ({dep['target']}).",
                            }
                        )
                    else:
                        err_detail = _compact_cmd_error(proc, "agy plugin install failed")
                        actions.append(
                            {
                                "name": p_name,
                                "group": "plugins",
                                "kind": kind,
                                "status": "failed",
                                "command": display_cmd,
                                "commandStr": cmd_str,
                                "message": f"agy plugin install {dep['target']} failed (exit {proc.returncode}): {err_detail}",
                                "manualHint": manual_hint,
                            }
                        )

    doctor_res = run_doctor_checks(
        workspace=workspace,
        config_dir=cfg_dir,
        typesafe_key_file=typesafe_key_file,
        gh_bin=gh_bin,
        xcrun_bin=xcrun_bin,
        adb_bin=adb_bin,
        agy_bin=agy_cmd,
        harness_root=harness_root,
        probe_daemon=probe_daemon,
    )

    fix_summary = {
        "installed": sum(1 for a in actions if a["status"] == "installed"),
        "skipped": sum(1 for a in actions if a["status"] == "skipped"),
        "planned": sum(1 for a in actions if a["status"] == "dry_run"),
        "aborted": sum(1 for a in actions if a["status"] == "aborted"),
        "failed": sum(1 for a in actions if a["status"] == "failed"),
    }

    if dry_run:
        rc = 0
    elif fix_summary["aborted"] > 0 or fix_summary["failed"] > 0:
        rc = 1
    elif effective_only == "plugins":
        plugin_checks = [c for c in doctor_res.get("checks", []) if c.get("group") == "plugins"]
        rc = 0 if all(c.get("status") != "FAIL" for c in plugin_checks) else 1
    else:
        rc = 0 if doctor_res.get("healthy") else 1

    payload: dict[str, Any] = {
        "mode": "dry-run" if dry_run else "fix",
        "only": effective_only,
        "actions": actions,
        "fixSummary": fix_summary,
        "doctor": doctor_res,
    }
    return payload, rc


def format_doctor_fix_text(fix_result: dict[str, Any], workspace: Path, config_dir: Path) -> str:
    """Format doctor --fix / setup-deps actions and refreshed doctor report as human-readable text."""
    if fix_result.get("error"):
        return f"Error: {fix_result['error']}"

    mode = str(fix_result.get("mode") or "fix")
    only = str(fix_result.get("only") or "all")
    title = "Alps CC Harness - Dependency Repair (DRY-RUN)" if mode == "dry-run" else "Alps CC Harness - Dependency Repair (--fix)"
    sym_map = {
        "installed": "[DONE]",
        "skipped": "[SKIP]",
        "dry_run": "[PLAN]",
        "aborted": "[STOP]",
        "failed": "[FAIL]",
    }
    lines: list[str] = [
        "==================================================",
        f" {title}",
        "==================================================",
        f"Scope:      {only}",
        f"Workspace:  {workspace}",
        f"Config Dir: {config_dir}",
        "",
    ]

    for act in fix_result.get("actions", []):
        st = str(act.get("status") or "")
        lines.append(f"  {sym_map.get(st, '[????]')} {act.get('name')}: {act.get('message')}")
        if st == "failed" and act.get("manualHint"):
            lines.append(f"         Manual: {act['manualHint']}")

    fs = fix_result.get("fixSummary", {})
    lines.append("")
    lines.append(
        f"Repair Summary: {fs.get('installed', 0)} installed, {fs.get('skipped', 0)} skipped, "
        f"{fs.get('planned', 0)} planned, {fs.get('aborted', 0)} aborted, {fs.get('failed', 0)} failed"
    )
    lines.append("")

    doc = fix_result.get("doctor")
    if isinstance(doc, dict):
        lines.append(format_doctor_text(doc, workspace, config_dir))
    return "\n".join(lines)


def _load_fresh_cache_json(workspace: Path, filename: str, max_age_sec: Optional[int] = None) -> Optional[dict[str, Any]]:
    """Read ``.harness/cache/<filename>`` if present and within optional file mtime age."""
    path = workspace / ".harness" / "cache" / filename
    if not path.is_file():
        return None
    if max_age_sec is not None:
        try:
            age = time.time() - path.stat().st_mtime
            if age > max_age_sec:
                return None
        except OSError:
            return None
    return read_json_file(path)


def build_session_start_payload(
    workspace: Path,
    hook_input: dict[str, Any],
    missing_bins: Optional[list[str]] = None,
    health_cache: Optional[dict[str, Any]] = None,
    tree_state: Optional[dict[str, Any]] = None,
    graphify_status: Optional[dict[str, Any]] = None,
    mobile_crashes: Optional[dict[str, Any]] = None,
    max_crash_age_sec: Optional[int] = None,
) -> dict[str, Any]:
    """Build SessionStart ``injectSteps`` JSON payload enriched with fresh background cache telemetry."""
    if is_harness_ignored(workspace):
        return {}

    try:
        ensure_reference_transaction_hook(workspace)
    except OSError:
        pass

    branch = get_branch_name(workspace)
    parent_model = str(hook_input.get("modelName") or "")
    parent_family = classify_parent_model(parent_model)
    parent_model_display = parent_model or "unspecified"

    canon_glossary = "present" if (workspace / "docs" / "canon" / "glossary.md").is_file() else "missing"
    canon_flows = "present" if (workspace / "docs" / "canon" / "flows.md").is_file() else "missing"
    canon_lessons = "present" if (workspace / "docs" / "canon" / "lessons.md").is_file() else "missing"
    graphify_present = "present" if (workspace / "graphify-out" / "graph.json").is_file() else "missing"
    ui_ws = detect_ui_workspace(workspace)
    imp = detect_impeccable(workspace)
    if ui_ws["hasAnyUi"] and imp["installed"]:
        ui_gate_line = "- Impeccable UI Gate: active (ui-pass.json hard gate enforced when UI files change; run with DO_NOT_TRACK=1 IMPECCABLE_LIVE_COPY_AGENT=chat)"
    elif ui_ws["hasAnyUi"]:
        ui_gate_line = "- Impeccable UI Gate: advisory (UI/Frontend surface detected without Impeccable installed)"
    else:
        ui_gate_line = "- Impeccable UI Gate: dormant (no UI/Frontend surface detected)"

    if missing_bins is None:
        raw_bins = os.environ.get("HARNESS_CHECK_BINS", "gh jq")
        missing_bins = [b for b in raw_bins.split() if b and not shutil.which(b)]

    lines = [
        "[Alps CC Harness - Active Session Context]",
        f"- Active Git Branch: {branch}",
        f"- Active Session Model: {parent_model_display} (family: {parent_family})",
        "- Canon Status:",
        f"  - glossary.md: {canon_glossary}",
        f"  - flows.md: {canon_flows}",
        f"  - lessons.md: {canon_lessons}",
        f"- Graphify Status: {graphify_present} (graphify-out/graph.json)",
        ui_gate_line,
        "- Protocols:",
        "  - Use jev_classify, jev_check, and jev_ask for intent, architecture trade-offs, and verification.",
        "  - Parent-aware Gemini 4 / Orchestrator subagent & workflow routing is enforced by pre-subagent-guard.sh (keeps Neon/Carbon/Opus audits on inherit; escalates Orchestrator/Hydrogen/Sonnet/frontier_low audits to frontier pro).",
        "  - Wrap high-output shell commands with scripts/run-quiet.sh.",
        "  - All documentation must conclude with a ## Teknik Terimler Sözlüğü or ## Technical Glossary section.",
    ]

    if is_deprecated_parent_model(parent_model):
        lines.append(
            f"[MODEL DEPRECATION WARNING] Active model '{parent_model_display}' retires on 2026-11-30. "
            "Migrate to Gemini 4 Neon, Gemini 4 Carbon, Gemini 4 Hydrogen, Claude 5.5, or Orchestrator (Neon/Carbon)."
        )

    live_head = get_head_oid(workspace)
    if branch in ("main", "master") and live_head != "UNBORN":
        lines.append(
            f"[BRANCH GUARD] Active branch is '{branch}' (protected). "
            "Create or switch to a feature branch/worktree (e.g. git checkout -b feat/<topic>) before modifying source files."
        )
    elif branch == "HEAD" and live_head != "UNBORN":
        lines.append(
            "[DETACHED HEAD] Repository is in detached HEAD state. "
            "Before editing source files, create or switch to a named feature branch (git checkout -b feat/<topic>)."
        )

    if missing_bins:
        lines.append(
            f"[WARNING] Missing required tool(s): {' '.join(missing_bins)}. Run scripts/harness-doctor.sh to diagnose and resolve environment prerequisites."
        )

    # Read fallback disk caches if caller did not supply pre-loaded dictionaries
    if health_cache is None:
        health_cache = _load_fresh_cache_json(workspace, "health.json", max_age_sec=DEFAULT_HEALTH_READ_MAX_AGE_SEC)
    if tree_state is None:
        tree_state = _load_fresh_cache_json(workspace, "tree-state.json")
    if graphify_status is None:
        graphify_status = _load_fresh_cache_json(workspace, "graphify-status.json")
    if mobile_crashes is None:
        mobile_crashes = _load_fresh_cache_json(workspace, "mobile-crashes.json")

    if isinstance(health_cache, dict) and not health_cache.get("healthy", True):
        epoch = health_cache.get("epoch")
        is_fresh = not isinstance(epoch, (int, float)) or (time.time() - epoch) <= DEFAULT_HEALTH_READ_MAX_AGE_SEC
        if is_fresh:
            failing = health_cache.get("failingChecks") or []
            names = ", ".join(str(c.get("name")) for c in failing if isinstance(c, dict) and c.get("name"))
            if names:
                lines.append(
                    f"[DAEMON HEALTH WARNING] Cached harness-doctor failures detected ({names}). Run scripts/harness-doctor.sh for exact Fix commands."
                )

    if ui_ws["hasAnyUi"] and not imp["installed"]:
        lines.append(
            "[UI ADVISORY] UI/Frontend surface detected without Impeccable installed. "
            "Run 'npx impeccable install --scope=global' to enable deterministic UI anti-pattern/slop gating."
        )

    if isinstance(tree_state, dict) and tree_state.get("headOid") == live_head:
        active_track = str(tree_state.get("track") or "")
        if active_track != "quick_fix":
            stale_stamps: list[str] = []
            if tree_state.get("prReviewStampStatus") == "stale":
                stale_stamps.append("pr-review-pass")
            if tree_state.get("uiStampStatus") == "stale" and requires_ui_stamp(workspace)[0]:
                stale_stamps.append("ui-pass")
            if tree_state.get("mutationStampStatus") == "stale":
                stale_stamps.append("mutation")
            if stale_stamps:
                lines.append(
                    f"[DAEMON STAMP NOTICE] Stale PR stamp(s) for current HEAD ({', '.join(stale_stamps)}). Re-run pre-pr-readiness audits before gh pr create."
                )
        if tree_state.get("prePrCircuitBreakerTripped"):
            lines.append(
                "[PRE-PR CIRCUIT BREAKER] Pre-PR review circuit breaker is tripped (2 rounds or 3 consecutive errors reached). "
                "Stop automatic loops, present remaining findings to the user, and await explicit approval before override or reset."
            )
        if tree_state.get("prAuditPending"):
            cur_conv = str(hook_input.get("conversationId") or "").strip()
            pending_conv = str(tree_state.get("prAuditConversationId") or "").strip()
            if not cur_conv or not pending_conv or cur_conv == pending_conv:
                lines.append("[DAEMON PR NOTICE] Post-PR audit is still pending (pr-audit-pending.json active); run review-pr.")

    if isinstance(graphify_status, dict):
        g_state = str(graphify_status.get("state") or "")
        if g_state in ("queued", "running"):
            lines.append(f"[DAEMON GRAPHIFY] Background graphify update is currently {g_state}.")
        elif g_state == "failed":
            lines.append(
                f"[DAEMON GRAPHIFY WARNING] Last background graphify update failed (exit: {graphify_status.get('exitCode')}); see .harness/logs/graphify-hook.log."
            )

    crash_age_limit = (
        max_crash_age_sec
        if max_crash_age_sec is not None
        else int(os.environ.get("HARNESS_MOBILE_CRASH_MAX_AGE_SEC", str(DEFAULT_MOBILE_CRASH_MAX_AGE_SEC)))
    )
    if isinstance(mobile_crashes, dict) and mobile_crashes.get("latestMtimeNs"):
        try:
            age_sec = time.time() - (int(mobile_crashes["latestMtimeNs"]) / 1_000_000_000.0)
            if 0 <= age_sec <= crash_age_limit or age_sec < 0:
                report_name = str(mobile_crashes.get("latestReportName") or "crash.ips")
                summary_preview = "; ".join(str(x) for x in (mobile_crashes.get("summaryLines") or [])[:4])
                lines.append(f"[DAEMON MOBILE CRASH] Recent iOS crash detected ({report_name}): {summary_preview}")
        except Exception:
            pass

    if _has_explicit_swarm_slash_command(str(hook_input.get("lastUserInput") or "")):
        lines.append(
            f"[SWARM UNSUPPORTED] {SWARM_UNSUPPORTED_REASON} Standart Faz 2 (jev_classify) iş akışı üzerinden ilerleyin."
        )

    return {"injectSteps": [{"systemMessage": {"systemMessage": "\n".join(lines)}}]}


def _read_stdin_json() -> dict[str, Any]:
    """Read hook JSON payload from stdin, returning empty dict on TTY or invalid input."""
    if sys.stdin.isatty():
        return {}
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _resolve_workspace_arg(explicit_ws: Optional[str], payload: dict[str, Any]) -> Path:
    """Resolve workspace path from CLI flag, hook payload workspacePaths[0], or cwd."""
    if explicit_ws:
        return Path(explicit_ws)
    ws_list = payload.get("workspacePaths")
    if isinstance(ws_list, list) and ws_list and isinstance(ws_list[0], str) and ws_list[0]:
        return Path(ws_list[0])
    return Path.cwd()
