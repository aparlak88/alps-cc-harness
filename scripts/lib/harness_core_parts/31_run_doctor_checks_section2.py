# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

DOCTOR_PLUGIN_DEPS: tuple[dict[str, str], ...] = (
    {
        "name": "superpowers",
        "description": "superpowers framework plugin",
        "kind": "git",
        "repo_url": "https://github.com/obra/superpowers.git",
        "fix": "git clone https://github.com/obra/superpowers.git ~/.gemini/config/plugins/superpowers",
    },
    {
        "name": "chrome-devtools-plugin",
        "description": "chrome-devtools-plugin marketplace plugin",
        "kind": "marketplace",
        "target": "chrome-devtools-plugin@antigravity-plugins-official",
        "catalog_id": "antigravity-plugins-official/plugin/chrome-devtools-plugin",
        "fix": "agy plugin install chrome-devtools-plugin@antigravity-plugins-official",
    },
    {
        "name": "firebase",
        "description": "firebase marketplace plugin",
        "kind": "marketplace",
        "target": "firebase@antigravity-plugins-official",
        "catalog_id": "antigravity-plugins-official/plugin/firebase",
        "fix": "agy plugin install firebase@antigravity-plugins-official",
    },
    {
        "name": "postman",
        "description": "postman marketplace plugin",
        "kind": "marketplace",
        "target": "postman@antigravity-plugins-partners",
        "catalog_id": "antigravity-plugins-partners/plugin/postman",
        "fix": "agy plugin install postman@antigravity-plugins-partners",
    },
)


def _resolve_doctor_bin(cmd: str) -> Optional[str]:
    """Resolve an executable path from a command name or explicit absolute path."""
    if not cmd:
        return None
    if os.path.isabs(cmd):
        return cmd if os.path.isfile(cmd) and os.access(cmd, os.X_OK) else None
    return shutil.which(cmd)


def _normalize_plugin_identifier(raw: str) -> set[str]:
    """Extract normalized plugin names from bare names, plugin@marketplace, catalog IDs, or paths."""
    cleaned = raw.strip()
    if not cleaned:
        return set()
    names: set[str] = {cleaned}
    if "@" in cleaned:
        base = cleaned.split("@", 1)[0].strip()
        if base:
            names.add(base)
    if "/" in cleaned:
        tail = cleaned.rstrip("/").rsplit("/", 1)[-1].strip()
        if tail:
            names.add(tail)
            if "@" in tail:
                tail_base = tail.split("@", 1)[0].strip()
                if tail_base:
                    names.add(tail_base)
    return names


def _list_agy_installed_plugins(
    agy_cmd: str = "agy",
    cmd_runner: Optional[Callable[..., Any]] = None,
) -> set[str]:
    """Query ``agy plugin list --json`` and return normalized installed plugin identifiers.

    Silently returns an empty set if ``agy`` is missing, fails, times out, or emits invalid JSON.
    """
    agy_path = _resolve_doctor_bin(agy_cmd)
    if not agy_path:
        return set()
    if cmd_runner is not None:
        res = cmd_runner([agy_path, "plugin", "list", "--json"])
    else:
        try:
            res = subprocess.run([agy_path, "plugin", "list", "--json"], capture_output=True, text=True, timeout=10.0)
        except Exception:
            return set()
    if res is None or res.returncode != 0:
        return set()
    raw_out = (res.stdout or "").strip()
    if not raw_out:
        return set()
    try:
        parsed = json.loads(raw_out)
    except Exception:
        return set()

    entries: list[Any] = []
    if isinstance(parsed, list):
        entries = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("plugins"), list):
        entries = parsed["plugins"]
    else:
        return set()

    found: set[str] = set()
    for item in entries:
        if isinstance(item, str):
            found.update(_normalize_plugin_identifier(item))
        elif isinstance(item, dict):
            if item.get("installed") is False:
                continue
            for key in ("name", "id", "pluginId", "catalogId", "catalog_id", "target", "dir", "path"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    found.update(_normalize_plugin_identifier(val))
    return found


def _plugin_entry_allows(plugin_name: str, include_only: Any, exclude: Any) -> bool:
    def _pat_match(pat: str, target: str) -> bool:
        if pat == target:
            return True
        try:
            return bool(re.fullmatch(pat, target))
        except re.error:
            return False

    if isinstance(include_only, list) and include_only:
        if not any(isinstance(p, str) and _pat_match(p, plugin_name) for p in include_only):
            return False
    if isinstance(exclude, list):
        if any(isinstance(p, str) and _pat_match(p, plugin_name) for p in exclude):
            return False
    return True


def _is_plugin_installed(
    name: str,
    cfg_dir: Path,
    workspace: Path,
    agy_plugins: Optional[set[str]] = None,
) -> bool:
    """Detect whether a plugin is installed via directories, config/plugins.json, or agy CLI."""
    if (cfg_dir / "plugins" / name).is_dir() or (workspace / ".agents" / "plugins" / name).is_dir():
        return True
    if agy_plugins and name in agy_plugins:
        return True
    for base in (cfg_dir, workspace / ".agents"):
        for fn in ("plugins.json", "config.json"):
            fp = base / fn
            if fp.is_file():
                try:
                    data = json.loads(fp.read_text(errors="replace"))
                    if isinstance(data, dict):
                        plugins_val = data.get("plugins")
                        if isinstance(plugins_val, dict) and name in plugins_val:
                            return True
                        if isinstance(plugins_val, list):
                            for p in plugins_val:
                                if (isinstance(p, dict) and p.get("name") == name) or p == name:
                                    return True
                        entries_val = data.get("entries")
                        if isinstance(entries_val, list):
                            for entry in entries_val:
                                if not isinstance(entry, dict):
                                    continue
                                raw_path = entry.get("path")
                                if not isinstance(raw_path, str) or not raw_path.strip():
                                    continue
                                if not _plugin_entry_allows(name, entry.get("include_only"), entry.get("exclude")):
                                    continue
                                expanded_p = os.path.expanduser(raw_path.strip())
                                if os.path.isabs(expanded_p):
                                    cand_dirs = [Path(expanded_p)]
                                else:
                                    cand_dirs = [base.parent / expanded_p, base / expanded_p, workspace / expanded_p]
                                for cdir in cand_dirs:
                                    if (cdir / name).is_dir() or (cdir.name == name and cdir.is_dir()):
                                        return True
                    elif isinstance(data, list) and name in data:
                        return True
                except Exception:
                    pass
    return False


def _run_doctor_checks_section2(
    add_check,
    cfg_dir,
    h_root,
    workspace,
    _safe_cmd_run: Optional[Callable[..., Any]] = None,
    agy_cmd: str = "agy",
):
    # 2. Plugin Dependencies
    agy_plugins = _list_agy_installed_plugins(agy_cmd=agy_cmd, cmd_runner=_safe_cmd_run)

    def check_plugin(name: str) -> bool:
        return _is_plugin_installed(name, cfg_dir=cfg_dir, workspace=workspace, agy_plugins=agy_plugins)

    for dep in DOCTOR_PLUGIN_DEPS:
        p_name = dep["name"]
        p_desc = dep["description"]
        p_fix = dep["fix"]
        if check_plugin(p_name):
            add_check(p_name, "plugins", "OK", f"Plugin {p_name} is installed")
        else:
            add_check(p_name, "plugins", "FAIL", f"Plugin {p_name} is missing ({p_desc})", f"Fix: {p_fix}")

    # 2b. Subagent frontmatter validation
    agent_dirs = [
        h_root / "agents",
        workspace / "agents",
        workspace / ".agents" / "agents",
    ]
    agent_dirs.extend(Path(p) for p in glob.glob(str(workspace / ".agents" / "plugins" / "*" / "agents")))
    agent_dirs.extend(Path(p) for p in glob.glob(str(cfg_dir / "plugins" / "*" / "agents")))

    seen_agent_files: set[str] = set()
    subagent_errors: list[str] = []
    checked_agent_count = 0

    for adir in agent_dirs:
        if not adir.is_dir():
            continue
        for fp in sorted(adir.glob("*.md")):
            real_fp = os.path.realpath(fp)
            if real_fp in seen_agent_files:
                continue
            seen_agent_files.add(real_fp)
            fm = _extract_yaml_frontmatter(fp)
            if fm is None:
                continue
            checked_agent_count += 1
            tools_list = _parse_frontmatter_tools(fm)
            if "call_mcp_tool" in tools_list:
                subagent_errors.append(f"{fp}: invalid builtin tool 'call_mcp_tool' in tools")
            if fp.name in AUDITOR_BASENAMES:
                if not re.search(r"^\s*inheritMcp:\s*true(?:\s+#.*)?\s*$", fm, re.MULTILINE):
                    subagent_errors.append(f"{fp}: missing 'inheritMcp: true' for MCP inheritance")

    if subagent_errors:
        add_check(
            "subagent_frontmatter",
            "plugins",
            "FAIL",
            "Invalid subagent frontmatter: " + "; ".join(subagent_errors),
            "Fix: Set inheritMcp: true and remove call_mcp_tool from tools: in agents/*.md frontmatter",
        )
    else:
        add_check(
            "subagent_frontmatter",
            "plugins",
            "OK",
            f"Validated {checked_agent_count} subagent definition(s) (inheritMcp: true, zero invalid call_mcp_tool)",
        )
    return (None, None, {})


def _run_doctor_checks_section3(add_check, cfg_dir, has_env_key, key_file):
    # 3. 8 Mandatory Global MCP Servers
    mcp_file = cfg_dir / "mcp_config.json"
    mcp_servers: dict[str, Any] = {}
    if mcp_file.is_file():
        try:
            mcp_data = json.loads(mcp_file.read_text(errors="replace"))
            if isinstance(mcp_data, dict) and isinstance(mcp_data.get("mcpServers"), dict):
                mcp_servers = mcp_data["mcpServers"]
        except Exception:
            pass

    mandatory_mcps = [
        ("jev", "Add jev to ~/.gemini/config/mcp_config.json with jev-mcp binary or command"),
        ("context7", "Add context7 to ~/.gemini/config/mcp_config.json: npx -y @upstash/context7-mcp"),
        ("csharp-lsp", "Add csharp-lsp to ~/.gemini/config/mcp_config.json"),
        ("typescript-lsp", "Add typescript-lsp to ~/.gemini/config/mcp_config.json"),
        ("playwright", "Add playwright to ~/.gemini/config/mcp_config.json: npx -y @playwright/mcp"),
        ("graphify", "Add graphify to ~/.gemini/config/mcp_config.json"),
        ("revenuecat", "Add revenuecat to ~/.gemini/config/mcp_config.json"),
        ("filesystem", "Add filesystem to ~/.gemini/config/mcp_config.json: npx -y @modelcontextprotocol/server-filesystem"),
    ]
    for mcp_name, mcp_fix in mandatory_mcps:
        if mcp_name in mcp_servers:
            add_check(mcp_name, "mcp", "OK", f"MCP server {mcp_name} configured")
        else:
            add_check(mcp_name, "mcp", "FAIL", f"Mandatory MCP server {mcp_name} missing from mcp_config.json", f"Fix: {mcp_fix}")

    # 4. Zero-Secret-Leakage TYPESAFE_API_KEY Readiness
    has_file_key = False
    if key_file.is_file():
        try:
            has_file_key = bool(key_file.read_text(errors="replace").strip())
        except Exception:
            pass

    has_mcp_key = False
    jev_cfg = mcp_servers.get("jev", {})
    if isinstance(jev_cfg, dict):
        jev_env = jev_cfg.get("env", {})
        if isinstance(jev_env, dict):
            raw_key_val = str(jev_env.get("TYPESAFE_API_KEY", "")).strip()
            if raw_key_val and not (raw_key_val.startswith("<") and raw_key_val.endswith(">")):
                has_mcp_key = True
            del raw_key_val
        cmd = str(jev_cfg.get("command", "")).strip()
        args_list = jev_cfg.get("args", [])
        all_cmd_str = f"{cmd} {' '.join(str(a) for a in args_list)}" if isinstance(args_list, list) else cmd
        is_custom_script = cmd.endswith(".sh") and os.path.isfile(os.path.expanduser(cmd))
        is_keychain = ("keychain" in all_cmd_str.lower()) or ("security find-generic-password" in all_cmd_str.lower())
        if is_custom_script or is_keychain:
            has_mcp_key = True

    key_present = has_env_key or has_file_key or has_mcp_key
    if key_present:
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

    # 5. LSP, Graphify & Platform-Sensitive Mobile Tools
    if shutil.which("csharp-ls"):
        add_check("csharp-ls", "lsp", "OK", "csharp-ls is installed")
    else:
        add_check("csharp-ls", "lsp", "WARN", "csharp-ls not found in PATH", "Fix: dotnet tool install -g csharp-ls")

    if shutil.which("csharp-lsp-mcp"):
        add_check("csharp-lsp-mcp", "lsp", "OK", "csharp-lsp-mcp is installed")
    else:
        add_check("csharp-lsp-mcp", "lsp", "WARN", "csharp-lsp-mcp not found in PATH", "Fix: npm install -g @alps/csharp-lsp-mcp")

    if shutil.which("graphify") or ("graphify" in mcp_servers):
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
    return (None, None, {})


def _run_doctor_checks_section5(add_check, cfg_dir, workspace):
    # 6. Active Workspace Health & Harness Daemon
    if is_harness_ignored(workspace):
        add_check("install_mode", "workspace", "INFO", "Plugin not enabled in project .claude/settings.json (harness disabled for this workspace)")
    elif (workspace / ".agents" / "plugins").is_dir() or (workspace / ".agents" / "plugins.json").is_file():
        add_check("install_mode", "workspace", "OK", "Project-level plugin installed")
    elif (cfg_dir / "plugins" / "alps-cc-harness").is_dir():
        add_check("install_mode", "workspace", "OK", "Global plugin active")
    else:
        add_check("install_mode", "workspace", "INFO", "Standalone workspace")

    git_dir = workspace / ".git"
    if git_dir.exists():
        res = _run_git(workspace, ["check-ignore", "-q", ".harness/"])
        is_git_ignored = res.returncode == 0
        if not is_git_ignored:
            for ef in (git_dir / "info" / "exclude", workspace / ".gitignore"):
                if ef.is_file():
                    try:
                        if ".harness/" in ef.read_text(errors="replace"):
                            is_git_ignored = True
                            break
                    except Exception:
                        pass
        if is_git_ignored:
            add_check("git_exclude", "workspace", "OK", ".harness/ is git-ignored")
        else:
            add_check("git_exclude", "workspace", "WARN", ".harness/ not ignored in git", "Fix: add .harness/ to .git/info/exclude")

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
                        "Fix: replace .git/hooks symlink with a regular directory or run scripts/hooks/session-start.sh",
                    )
                else:
                    ref_tx = default_hooks_dir / "reference-transaction"
                    if ref_tx.is_symlink():
                        add_check(
                            "git_hooks",
                            "workspace",
                            "WARN",
                            "Git reference-transaction hook is a symlink (not managed by harness)",
                            "Fix: replace symlink with a regular file or run scripts/hooks/session-start.sh",
                        )
                    elif not ref_tx.is_file():
                        add_check(
                            "git_hooks",
                            "workspace",
                            "WARN",
                            "Git reference-transaction hook not installed",
                            "Fix: run scripts/hooks/session-start.sh to install reference-transaction hook",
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
                                "Fix: verify file permissions or run scripts/hooks/session-start.sh",
                            )
                        if not read_failed:
                            if not is_exec:
                                add_check(
                                    "git_hooks",
                                    "workspace",
                                    "WARN",
                                    "Git reference-transaction hook is not executable",
                                    "Fix: chmod +x or run scripts/hooks/session-start.sh",
                                )
                            elif REFERENCE_TRANSACTION_START_MARKER in hook_text:
                                if not _is_reference_transaction_block_current(hook_text):
                                    add_check(
                                        "git_hooks",
                                        "workspace",
                                        "WARN",
                                        "Git reference-transaction hook is outdated",
                                        "Fix: run scripts/hooks/session-start.sh to update reference-transaction hook",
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
                "Fix: run scripts/hooks/session-start.sh inside a valid git repository",
            )
    else:
        add_check("git_exclude", "workspace", "INFO", "Not a git repository")
        add_check("git_hooks", "workspace", "INFO", "Not a git repository")
    return (None, None, {})
