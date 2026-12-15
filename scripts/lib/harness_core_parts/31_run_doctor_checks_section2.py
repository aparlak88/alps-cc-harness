# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

HARNESS_OUTPUT_GITIGNORE_PATHS: tuple[str, ...] = (
    "docs/superpowers/specs/",
    "docs/superpowers/plans/",
    "docs/walkthroughs/",
    "docs/canon/",
    "docs/parking-lot.md",
    ".harness/",
)
OPENROUTER_MODEL_VARS: tuple[str, ...] = (
    "HARNESS_OPENROUTER_MODEL_SPEC_PLAN",
    "HARNESS_OPENROUTER_MODEL_PRE_PR",
    "HARNESS_OPENROUTER_MODEL_TDD",
)


def _resolve_doctor_bin(cmd: str) -> Optional[str]:
    """Resolve an executable path from a command name or explicit absolute path."""
    if not cmd:
        return None
    if os.path.isabs(cmd):
        return cmd if os.path.isfile(cmd) and os.access(cmd, os.X_OK) else None
    return shutil.which(cmd)


def _plugin_install_command(plugin_id: str) -> list[str]:
    """Return the project-scope install command for ``plugin_id`` (display form)."""
    return ["claude", "plugin", "install", plugin_id, "--scope", "project"]


def _list_installed_plugins(
    workspace: Path,
    claude_cmd: str = "claude",
    cmd_runner: Optional[Callable[..., Any]] = None,
) -> set[str]:
    """Return installed ``name@marketplace`` plugin ids from ``claude plugin list --json``.

    Falls back to ``enabledPlugins`` in the project/user settings when the command is unavailable or unparsable.
    """
    claude_path = _resolve_doctor_bin(claude_cmd)
    if claude_path:
        argv = [claude_path, "plugin", "list", "--json"]
        try:
            res = cmd_runner(argv) if cmd_runner is not None else subprocess.run(argv, capture_output=True, text=True, timeout=10.0, cwd=str(workspace))
            parsed = json.loads((res.stdout or "").strip()) if res is not None and res.returncode == 0 else None
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            parsed = parsed.get("plugins")
        if isinstance(parsed, list):
            found: set[str] = set()
            for item in parsed:
                if isinstance(item, str):
                    found.add(item)
                elif isinstance(item, dict) and item.get("enabled") is not False:
                    plugin_id = item.get("id") or (
                        f"{item['name']}@{item['marketplace']}" if item.get("name") and item.get("marketplace") else None
                    )
                    if isinstance(plugin_id, str):
                        found.add(plugin_id)
            return found
    fallback: set[str] = set()
    for path in _claude_settings_files(workspace):
        enabled = (read_json_file(path) or {}).get("enabledPlugins")
        if isinstance(enabled, dict):
            fallback.update(k for k, v in enabled.items() if v is True)
    return fallback


def _doctor_env_value(project: Path, name: str) -> str:
    """Return ``name`` from the process env, else the settings ``env`` blocks (never logged)."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    for path in _claude_settings_files(project):
        env_block = (read_json_file(path) or {}).get("env")
        if isinstance(env_block, dict) and str(env_block.get(name) or "").strip():
            return str(env_block[name]).strip()
    return ""


def _missing_gitignore_paths(project: Path) -> Optional[list[str]]:
    """Return the harness output paths not ignored by version control in ``project``, or None outside a repository."""
    if not (project / ".git").exists():
        return None
    # --no-index: a tracked path is still reported as ignored when a .gitignore rule covers it.
    return [
        p
        for p in HARNESS_OUTPUT_GITIGNORE_PATHS
        if _run_git(project, ["check-ignore", "-q", "--no-index", p + ".harness-probe" if p.endswith("/") else p]).returncode != 0
    ]


def _rules_status(project: Path, h_root: Path) -> tuple[list[str], list[str]]:
    """Return (missing, differing) plugin ``rules/*.md`` names versus the project's ``.claude/rules/``."""
    missing: list[str] = []
    differing: list[str] = []
    for src in sorted((h_root / "rules").glob("*.md")):
        dst = project / ".claude" / "rules" / src.name
        if not dst.is_file():
            missing.append(src.name)
        elif dst.read_bytes() != src.read_bytes():
            differing.append(src.name)
    return missing, differing


def _run_doctor_checks_section2(add_check, installed_plugins: set[str]):
    # 2. Plugin Dependencies (claude plugin list --json)
    for dep in PLUGIN_DEPENDENCIES:
        plugin_id = dep["id"]
        name = plugin_id.split("@", 1)[0]
        if plugin_id in installed_plugins:
            add_check(name, "plugins", "OK", f"Plugin {plugin_id} is installed")
        else:
            add_check(
                name,
                "plugins",
                "FAIL" if dep.get("required") else "WARN",
                f"Plugin {plugin_id} is missing",
                f"Fix: {shlex.join(_plugin_install_command(plugin_id))}",
            )
    return (None, None, {})


def _run_doctor_checks_section3(add_check, h_root, has_env_key, key_file):
    # 3. Harness MCP servers (plugin .mcp.json): jev, graphify required; XcodeBuildMCP optional
    mcp_data = read_json_file(h_root / ".mcp.json")
    mcp_servers: dict[str, Any] = (
        mcp_data["mcpServers"] if isinstance(mcp_data, dict) and isinstance(mcp_data.get("mcpServers"), dict) else {}
    )

    for mcp_name, required in (("jev", True), ("graphify", True), ("XcodeBuildMCP", False)):
        if mcp_name in mcp_servers:
            add_check(mcp_name, "mcp", "OK", f"MCP server {mcp_name} configured in plugin .mcp.json")
        else:
            add_check(
                mcp_name,
                "mcp",
                "FAIL" if required else "WARN",
                f"{'Required' if required else 'Optional'} MCP server {mcp_name} missing from plugin .mcp.json",
                f"Fix: restore {mcp_name} in {h_root / '.mcp.json'}",
            )

    # 4. Zero-Secret-Leakage TYPESAFE_API_KEY Readiness
    has_file_key = False
    if key_file.is_file():
        try:
            has_file_key = bool(key_file.read_text(errors="replace").strip())
        except Exception:
            pass

    has_wrapper = False
    jev_cfg = mcp_servers.get("jev", {})
    if isinstance(jev_cfg, dict) and isinstance(jev_cfg.get("args"), list):
        for arg in jev_cfg["args"]:
            candidate = os.path.expandvars(os.path.expanduser(str(arg)))
            if candidate.endswith(".sh") and os.path.isfile(candidate):
                has_wrapper = True

    if has_env_key or has_file_key or has_wrapper:
        add_check("typesafe_api_key", "security", "OK", "TYPESAFE_API_KEY is present", extra={"key_status": "present"})
    else:
        add_check(
            "typesafe_api_key",
            "security",
            "FAIL",
            "TYPESAFE_API_KEY is missing",
            fix='Fix: export TYPESAFE_API_KEY="<key>" or store in ~/.config/typesafe/key',
            extra={"key_status": "missing"},
        )

    # 5. LSP & Graphify
    if shutil.which("csharp-ls"):
        add_check("csharp-ls", "lsp", "OK", "csharp-ls is installed")
    else:
        add_check("csharp-ls", "lsp", "WARN", "csharp-ls not found in PATH", "Fix: dotnet tool install -g csharp-ls")

    if shutil.which("graphify"):  # the plugin .mcp.json always lists graphify; only the binary proves it runs
        add_check("graphify", "lsp", "OK", "graphify is available")
    else:
        add_check("graphify", "lsp", "WARN", "graphify not found in PATH", "Fix: uv tool install graphifyy")
    return (None, None, {})


def _run_doctor_checks_section4(adb_cmd, add_check, workspace, xcrun_cmd):
    has_ios, has_android = detect_mobile_workspace(workspace)

    xcrun_found = bool(shutil.which(xcrun_cmd) or (os.path.isabs(xcrun_cmd) and os.path.isfile(xcrun_cmd)))
    if has_ios:
        if xcrun_found:
            add_check("xcrun", "mobile", "OK", "xcrun available for iOS simulator")
        else:
            add_check("xcrun", "mobile", "FAIL", "xcrun missing in iOS workspace", "Fix: xcode-select --install")
    else:
        if xcrun_found:
            add_check("xcrun", "mobile", "OK", "xcrun available")
        else:
            add_check("xcrun", "mobile", "WARN", "xcrun missing (not an iOS workspace)")

    adb_found = bool(shutil.which(adb_cmd) or (os.path.isabs(adb_cmd) and os.path.isfile(adb_cmd)))
    if has_android:
        if adb_found:
            add_check("adb", "mobile", "OK", "adb available for Android emulator")
        else:
            add_check("adb", "mobile", "FAIL", "adb missing in Android workspace", "Fix: brew install android-platform-tools")
    else:
        if adb_found:
            add_check("adb", "mobile", "OK", "adb available")
        else:
            add_check("adb", "mobile", "WARN", "adb missing (not an Android workspace)")

    if shutil.which("android"):
        add_check("android_cli", "mobile", "OK", "Android CLI (android) available")
    else:
        add_check("android_cli", "mobile", "WARN", "Android CLI (android) not found in PATH (recommended)", "Fix: install the Android CLI and add `android` to PATH")
    return (None, None, {})


def _run_doctor_checks_project(add_check, workspace, h_root):
    """Project-scope, OpenRouter, harness-output gitignore and rules checks."""
    project = harness_project_root(workspace)
    if harness_scope_state(workspace) == "project":
        add_check("project_scope", "project", "OK", f"{HARNESS_PLUGIN_KEY} is enabled in the project .claude/settings.json")
    else:
        add_check(
            "project_scope",
            "project",
            "FAIL",
            f"{HARNESS_PLUGIN_KEY} is not enabled at project scope (user scope or disabled)",
            f"Fix: claude plugin install {HARNESS_PLUGIN_KEY} --scope project",
        )

    if _doctor_env_value(project, "OPENROUTER_API_KEY"):
        add_check("openrouter_key", "openrouter", "OK", "OPENROUTER_API_KEY is present", extra={"key_status": "present"})
    else:
        add_check(
            "openrouter_key",
            "openrouter",
            "FAIL",
            "OPENROUTER_API_KEY is missing",
            'Fix: export OPENROUTER_API_KEY="<key>"',
            extra={"key_status": "missing"},
        )
    order, order_err = resolve_review_provider_order(project)
    if order_err:
        add_check(
            "review_provider_order",
            "openrouter",
            "FAIL",
            order_err,
            f"Fix: set {REVIEW_PROVIDER_ORDER_ENV} to a comma-separated list of agy and/or openrouter (e.g. agy,openrouter) in the project .claude/settings.json env block",
        )
    else:
        add_check("review_provider_order", "openrouter", "OK", f"Review provider order: {' > '.join(order)} (source: {REVIEW_PROVIDER_ORDER_ENV} or default)")
    or_global = _doctor_env_value(project, "HARNESS_OPENROUTER_MODEL")
    or_per_kind = [v for v in OPENROUTER_MODEL_VARS if _doctor_env_value(project, v)]
    default_note = f"default {OPENROUTER_DEFAULT_MODEL}"
    detail = f"HARNESS_OPENROUTER_MODEL={or_global}" if or_global else default_note
    add_check(
        "openrouter_models",
        "openrouter",
        "OK",
        f"OpenRouter models: {detail}" + (f"; per-review overrides: {', '.join(or_per_kind)}" if or_per_kind else ""),
    )

    rp_profile, rp_source, rp_error = read_routing_profile(project)
    if rp_error:
        add_check("routing_profile", "routing", "WARN", rp_error, f"Fix: set {ROUTING_PROFILE_ENV} to {' or '.join(ROUTING_PROFILES)} in the environment or the project .claude/settings.json env block")
    else:
        add_check("routing_profile", "routing", "OK" if rp_profile == "quality" else "INFO", f"Routing profile: {rp_profile} (source: {rp_source})")

    missing_ignores = _missing_gitignore_paths(project)
    if missing_ignores is None:
        add_check("harness_outputs_gitignored", "gitignore", "INFO", "Not a git repository")
    elif missing_ignores:
        add_check(
            "harness_outputs_gitignored",
            "gitignore",
            "FAIL",
            f"Harness output path(s) not git-ignored: {', '.join(missing_ignores)}",
            f"Fix: \"{PLUGIN_ROOT}/scripts/harness-doctor.sh\" --fix --only gitignore (appends the missing lines to .gitignore)",
        )
    else:
        add_check("harness_outputs_gitignored", "gitignore", "OK", "Harness output paths are git-ignored")

    missing_rules, differing_rules = _rules_status(project, h_root)
    if missing_rules:
        add_check(
            "rules_installed",
            "rules",
            "FAIL",
            f"Rules missing from project .claude/rules/: {', '.join(missing_rules)}",
            f"Fix: \"{PLUGIN_ROOT}/scripts/harness-doctor.sh\" --fix --only rules (copies the plugin rules verbatim)",
        )
    elif differing_rules:
        add_check(
            "rules_installed",
            "rules",
            "WARN",
            f"Project .claude/rules/ copies differ from the plugin: {', '.join(differing_rules)}",
            "Fix: review the differences, then copy the plugin file over the project copy to refresh it",
        )
    else:
        add_check("rules_installed", "rules", "OK", "Plugin rules are installed in project .claude/rules/")
    return (None, None, {})


def _run_doctor_checks_section5(add_check, workspace):
    # 6. Active Workspace Health & Harness Daemon (git hooks)
    git_dir = workspace / ".git"
    if git_dir.exists():
        common_res = _run_git(workspace, ["rev-parse", "--git-common-dir"])
        if common_res.returncode == 0 and common_res.stdout.strip():
            raw_common = common_res.stdout.strip()
            common_dir = Path(raw_common) if os.path.isabs(raw_common) else (workspace / raw_common)
            try:
                common_dir = Path(os.path.realpath(str(common_dir)))
            except OSError:
                pass
            default_hooks_dir = common_dir / "hooks"
            hooks_cfg_res = _run_git(workspace, ["config", "--get", "core.hooksPath"])
            hooks_path_overridden = False
            if hooks_cfg_res.returncode == 0:
                raw_hooks_path = hooks_cfg_res.stdout.strip()
                if not raw_hooks_path:
                    hooks_path_overridden = True
                    add_check(
                        "git_hooks",
                        "workspace",
                        "FAIL",
                        "git core.hooksPath is set to empty string (disables all git hooks)",
                        "Fix: git config --unset core.hooksPath (or --global --unset core.hooksPath)",
                    )
                else:
                    expanded_hooks = os.path.expanduser(raw_hooks_path)
                    cfg_hooks_path = Path(expanded_hooks) if os.path.isabs(expanded_hooks) else (workspace / expanded_hooks)
                    try:
                        cfg_hooks_real = Path(os.path.realpath(str(cfg_hooks_path)))
                    except OSError:
                        cfg_hooks_real = cfg_hooks_path
                    try:
                        default_hooks_real = Path(os.path.realpath(str(default_hooks_dir)))
                    except OSError:
                        default_hooks_real = default_hooks_dir
                    if cfg_hooks_real != default_hooks_real:
                        hooks_path_overridden = True
                        add_check(
                            "git_hooks",
                            "workspace",
                            "FAIL",
                            f"git core.hooksPath overrides default hooks directory ({raw_hooks_path})",
                            "Fix: git config --unset core.hooksPath (or --global --unset core.hooksPath)",
                        )

            if not hooks_path_overridden:
                if default_hooks_dir.is_symlink():
                    add_check(
                        "git_hooks",
                        "workspace",
                        "WARN",
                        "Git hooks directory (.git/hooks) is a symlink (not managed by harness)",
                        f"Fix: replace .git/hooks symlink with a regular directory or run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\"",
                    )
                else:
                    ref_tx = default_hooks_dir / "reference-transaction"
                    if ref_tx.is_symlink():
                        add_check(
                            "git_hooks",
                            "workspace",
                            "WARN",
                            "Git reference-transaction hook is a symlink (not managed by harness)",
                            f"Fix: replace symlink with a regular file or run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\"",
                        )
                    elif not ref_tx.is_file():
                        add_check(
                            "git_hooks",
                            "workspace",
                            "WARN",
                            "Git reference-transaction hook not installed",
                            f"Fix: run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\" to install reference-transaction hook",
                        )
                    else:
                        read_failed = False
                        is_exec = False
                        hook_text = ""
                        try:
                            fd = os.open(str(ref_tx), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                            try:
                                is_exec = bool(os.fstat(fd).st_mode & 0o100)
                                chunks: list[bytes] = []
                                while True:
                                    chunk = os.read(fd, 65536)
                                    if not chunk:
                                        break
                                    chunks.append(chunk)
                                hook_text = b"".join(chunks).decode("utf-8", errors="replace")
                            finally:
                                os.close(fd)
                        except OSError:
                            read_failed = True
                            add_check(
                                "git_hooks",
                                "workspace",
                                "WARN",
                                "Unable to read Git reference-transaction hook",
                                f"Fix: verify file permissions or run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\"",
                            )
                        if not read_failed:
                            if not is_exec:
                                add_check(
                                    "git_hooks",
                                    "workspace",
                                    "WARN",
                                    "Git reference-transaction hook is not executable",
                                    f"Fix: chmod +x or run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\"",
                                )
                            elif REFERENCE_TRANSACTION_START_MARKER in hook_text:
                                if not _is_reference_transaction_block_current(hook_text):
                                    add_check(
                                        "git_hooks",
                                        "workspace",
                                        "WARN",
                                        "Git reference-transaction hook is outdated",
                                        f"Fix: run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\" to update reference-transaction hook",
                                    )
                                elif _REFERENCE_TRANSACTION_USER_CHAIN_MARKER in hook_text:
                                    add_check(
                                        "git_hooks",
                                        "workspace",
                                        "INFO",
                                        "Git reference-transaction hook active (chained with existing user hook)",
                                    )
                                else:
                                    add_check("git_hooks", "workspace", "OK", "Git reference-transaction hook installed")
                            else:
                                add_check(
                                    "git_hooks",
                                    "workspace",
                                    "WARN",
                                    "Custom user reference-transaction hook present without harness chain marker",
                                    "Fix: chain or wrap with ALPS-CC-HARNESS-REF-TX-START",
                                )
        else:
            add_check(
                "git_hooks",
                "workspace",
                "WARN",
                "Unable to resolve git common hooks directory",
                f"Fix: run \"{PLUGIN_ROOT}/scripts/hooks/session-start.sh\" inside a valid git repository",
            )
    else:
        add_check("git_hooks", "workspace", "INFO", "Not a git repository")
    return (None, None, {})
