"""Project-scoped Claude Code doctor, root AGENTS.md bootstrapper, tamper detector, and 4-part context budget gate.

The doctor reads plugin assets (rules, skills, .mcp.json) but only ever writes inside the project root and its
git directory; CLAUDE_PLUGIN_DATA and the plugin install directory are never written."""
from __future__ import annotations

import contextlib, copy, dataclasses, json, os  # noqa: E401
from pathlib import Path
from typing import Any, Optional

from harness_lib import GateResult, HarnessContext, config as config_mod, plan_guard, state as state_mod

FIXED_CONTEXT_FAIL_TOKENS = 20000
PLUGIN_CLI_REL = "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"
JEV_SERVER_NAMES: frozenset[str] = frozenset({"jev", "alps-jev"})
DISCOVERED_DOC_NAMES: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md", "CLAUDE.local.md")
COMPRESSED_JEV_SCHEMA_EST_BYTES, GENERIC_MCP_SCHEMA_EST_BYTES = 2800, 3500
INTEGRITY_FILE = "integrity.json"
REQUIRED_GITIGNORE_BASE: tuple[str, ...] = (
    ".harness/", ".worktrees/", "docs/canon/", "docs/superpowers/", "docs/walkthroughs/", "docs/parking-lot.md",
)
def read_recorded_integrity(main_project_root: Path) -> dict[str, str]:
    """Load last harness-approved configSha256 and evolvedBlockSha256 with integrity.json as primary source."""
    base = state_mod.read_json_file(main_project_root / ".harness" / "state" / INTEGRITY_FILE) or {}
    out = {k: str(base[k]) for k in ("configSha256", "evolvedBlockSha256") if isinstance(base.get(k), str) and base[k]}
    if len(out) == 2:
        return out
    evo_path = main_project_root / ".harness" / "evolution.jsonl"
    if evo_path.is_file():
        rolled_back: set[str] = set()
        records: list[dict[str, Any]] = []
        for raw in evo_path.read_text(encoding="utf-8", errors="replace").splitlines():
            with contextlib.suppress(Exception):
                obj = json.loads(raw) if raw.strip() else None
                if isinstance(obj, dict):
                    records.append(obj)
                    if obj.get("action") == "rollback" and obj.get("targetEvolutionId"):
                        rolled_back.add(str(obj["targetEvolutionId"]))
        for rec in reversed(records):
            if rec.get("evolutionId") not in rolled_back:
                for key in ("configSha256", "evolvedBlockSha256"):
                    if key not in out and isinstance(rec.get(key), str) and rec[key]:
                        out[key] = str(rec[key])
    return out
def record_integrity(main_project_root: Path, config_sha256: Optional[str] = None, evolved_sha256: Optional[str] = None) -> None:
    """Atomically update harness-approved integrity digests in .harness/state/integrity.json."""
    sdir = main_project_root / ".harness" / "state"
    with state_mod.locked_state_file(sdir, "integrity"):
        cur = state_mod.read_json_file(sdir / INTEGRITY_FILE) or {}
        if config_sha256 is not None:
            cur["configSha256"] = config_sha256
        if evolved_sha256 is not None:
            cur["evolvedBlockSha256"] = evolved_sha256
        cur["updatedAt"] = state_mod.utc_now_iso()
        state_mod.atomic_write_json(sdir, INTEGRITY_FILE, cur)
def detect_project_profile(main_project_root: Path, cli_path: Path) -> tuple[list[str], list[str], list[str]]:
    """Detect project tech stacks, directory layers, and verified quiet-wrapped build/test commands."""
    stacks, layers, commands = [], [], []
    if config_mod._is_self_host_manifest(main_project_root) and (main_project_root / "scripts" / "harness.py").is_file():
        cli_rel = "scripts/harness.py"
    elif state_mod.is_path_within(main_project_root, cli_path):
        raw_rel = os.path.relpath(str(cli_path), str(main_project_root)).replace(os.sep, "/")
        cli_rel = PLUGIN_CLI_REL if raw_rel.startswith(".worktrees/") else raw_rel
    else:
        # Plugin installs live outside the project (plugin cache); never bake an absolute home path into AGENTS.md.
        cli_rel = PLUGIN_CLI_REL
    qp = f"python3 {cli_rel} quiet"
    if any((main_project_root / m).is_file() for m in ("pyproject.toml", "setup.py", "requirements.txt")) or (main_project_root / "tests").is_dir():
        stacks.append("Python 3")
        commands.append(f"{qp} test -- python3 -m unittest discover -s tests -v")
    if list(main_project_root.glob("*.sln")) or list(main_project_root.glob("*.slnx")) or list(main_project_root.glob("*/*.csproj")):
        stacks.append(".NET / C#")
        commands.append(f"{qp} test -- dotnet test")
    if (main_project_root / "package.json").is_file():
        stacks.append("TypeScript / Node.js")
        commands.append(f"{qp} test -- npm test")
    if (main_project_root / "Cargo.toml").is_file():
        stacks.append("Rust")
        commands.append(f"{qp} test -- cargo test")
    if (main_project_root / "go.mod").is_file():
        stacks.append("Go")
        commands.append(f"{qp} test -- go test ./...")
    if (main_project_root / "Package.swift").is_file() or list(main_project_root.glob("*.xcodeproj")):
        stacks.append("Swift / iOS")
        commands.append(f"{qp} test -- swift test")
    if (main_project_root / "build.gradle").is_file() or (main_project_root / "build.gradle.kts").is_file():
        stacks.append("Kotlin / Gradle")
        commands.append(f"{qp} test -- ./gradlew test")
    for cand in ("src", "scripts", "domain", "application", "infrastructure", "tests"):
        if (main_project_root / cand).is_dir():
            subs = sorted(p.name for p in (main_project_root / "src").iterdir() if p.is_dir() and not p.name.startswith("."))[:6] if cand == "src" else []
            layers.append(f"`src/` ({', '.join(subs)})" if subs else f"`{cand}/`")
    return stacks or ["Polyglot / General"], layers or ["Kök çalışma alanı"], commands or [f"{qp} test -- <proje-test-komutu>"]
def build_initial_agents_md(ctx: HarnessContext) -> str:
    """Synthesize a <= 6 KB two-section root AGENTS.md tailored to the target project's stack and layers."""
    stacks, layers, commands = detect_project_profile(ctx.main_project_root, ctx.cli_path)
    evo_max = int(ctx.config.get("budgets", {}).get("evolvedSectionMaxBytes", 3072))
    user_sec = "\n".join([
        "# AGENTS.md — Proje Mühendislik Kuralları", "", "## Proje Temel Kuralları",
        f"- **Teknoloji Yığını:** {', '.join(stacks)}",
        f"- **Mimari Katmanlar:** {', '.join(layers)}",
        "- **Doğrulanmış Derleme ve Test Komutları:**",
        *(f"  - `{c}`" for c in commands),
        "- **Mimari Değişmezler:** Clean Architecture bağımlılık yönünü koru; aynı Use-Case bileşenlerini tek dikey dilim dosyasında ko-loke et (`< 35` satırlık nano-dosyalardan kaçın); korumalı `main` dalına doğrudan commit atma.",
    ])
    return state_mod.render_agents_md(user_sec, "", max_evolved_bytes=evo_max)
def compute_fixed_context_budget(ctx: HarnessContext) -> dict[str, Any]:
    """Estimate 4-component always-on context token tax strictly inside project roots."""
    rules_md = ctx.plugin_root / "rules" / "AGENTS.md"
    c1_bytes = len(rules_md.read_bytes()) if (ctx.is_valid_scope and rules_md.is_file() and not rules_md.is_symlink()) else 0
    rules_real = rules_md.resolve() if (ctx.is_valid_scope and rules_md.is_file()) else None

    seen_docs: set[Path] = set()
    c2_bytes = 0
    stop_root = ctx.main_project_root.resolve()
    cur = ctx.workspace.resolve() if state_mod.is_path_within(stop_root, ctx.workspace) else stop_root
    while state_mod.is_path_within(stop_root, cur):
        for doc_name in DISCOVERED_DOC_NAMES + ((".claude/CLAUDE.md",) if cur == stop_root else ()):
            cand = cur / doc_name
            if cand.is_file() and not cand.is_symlink():
                real_c = cand.resolve()
                if real_c != rules_real and real_c not in seen_docs:
                    seen_docs.add(real_c)
                    c2_bytes += len(cand.read_bytes())
        if cur == stop_root or cur.parent == cur:
            break
        cur = cur.parent
    rules_sha = state_mod.sha256_bytes(rules_md.read_bytes()) if rules_real is not None else ""
    proj_rules = stop_root / ".claude" / "rules"
    if proj_rules.is_dir() and not proj_rules.is_symlink():
        for rmd in sorted(proj_rules.glob("*.md")):
            if rmd.is_file() and not rmd.is_symlink() and rmd.resolve() not in seen_docs:
                raw_r = rmd.read_bytes()
                # A verbatim project copy of the plugin constitution is already counted as component 1.
                if not (rules_sha and rmd.name == "AGENTS.md" and state_mod.sha256_bytes(raw_r) == rules_sha):
                    seen_docs.add(rmd.resolve())
                    c2_bytes += len(raw_r)

    c3_bytes = 0
    cached_mcp = ctx.harness_dir / "cache" / "mcp-tools-list.json"
    if ctx.is_valid_scope and cached_mcp.is_file():
        c3_bytes = len(cached_mcp.read_bytes())
    elif ctx.is_valid_scope:
        seen_servers: set[str] = set()
        for mcp_file in (ctx.plugin_root / ".mcp.json", stop_root / ".mcp.json"):
            if not mcp_file.is_file() or mcp_file.is_symlink():
                continue
            servers = (state_mod.read_json_file(mcp_file) or {}).get("mcpServers") or {}
            for sname, sdef in (servers.items() if isinstance(servers, dict) else ()):
                if isinstance(sdef, dict) and not sdef.get("disabled") and sname not in seen_servers:
                    seen_servers.add(sname)
                    c3_bytes += COMPRESSED_JEV_SCHEMA_EST_BYTES if sname in JEV_SERVER_NAMES else GENERIC_MCP_SCHEMA_EST_BYTES

    c4_bytes = 0
    seen_skills: set[Path] = set()
    skill_roots = ([ctx.plugin_root / "skills"] if ctx.is_valid_scope else []) + ([stop_root / ".claude" / "skills"] if (stop_root / ".claude" / "skills").is_dir() else [])
    for sroot in skill_roots:
        if sroot.is_dir() and not sroot.is_symlink():
            for smd in sorted(sroot.glob("*/SKILL.md")):
                if smd.is_file() and not smd.is_symlink() and smd.resolve() not in seen_skills:
                    seen_skills.add(smd.resolve())
                    fm, _ = plan_guard._parse_frontmatter(smd.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(fm, dict):
                        c4_bytes += len(f"{fm.get('name') or smd.parent.name}: {fm.get('description') or ''}\n".encode("utf-8"))

    total_bytes = c1_bytes + c2_bytes + c3_bytes + c4_bytes
    est_tokens = (total_bytes + 3) // 4
    warn_tokens = int(ctx.config.get("budgets", {}).get("fixedContextWarnTokens", 8000))
    status = "FAIL" if est_tokens > FIXED_CONTEXT_FAIL_TOKENS else ("WARN" if est_tokens > warn_tokens else "OK")
    return {
        "status": status, "estimatedTokens": est_tokens, "totalBytes": total_bytes,
        "warnTokens": warn_tokens, "failTokens": FIXED_CONTEXT_FAIL_TOKENS,
        "components": {"rulesAgentsBytes": c1_bytes, "discoveredAgentsClaudeBytes": c2_bytes, "mcpSchemaBytes": c3_bytes, "skillDescriptionsBytes": c4_bytes},
    }
def _missing_gitignore_entries(ctx: HarnessContext) -> list[str]:
    prefix = ["/AGENTS.md"] if ctx.scope_mode in ("self_host_root", "self_host_worktree") else []
    req = prefix + list(REQUIRED_GITIGNORE_BASE)
    if ctx.git_common_dir is None:
        return req
    missing: list[str] = []
    for p in req:
        probe = p.lstrip("/")
        probe = f"{probe}.probe" if probe.endswith("/") else probe
        if state_mod.run_git(ctx.main_project_root, ["check-ignore", "-q", "--no-index", probe]).returncode != 0:
            missing.append(p)
    return missing
def _has_leaked_plugin_agents_md(ctx: HarnessContext) -> tuple[bool, str]:
    if ctx.scope_mode == "plugin_install" and ctx.plugin_root.resolve() not in {ctx.main_project_root.resolve(), ctx.workspace.resolve()}:
        for doc_name in ("AGENTS.md", "CLAUDE.md"):
            if (ctx.plugin_root / doc_name).exists():
                return True, f"Leaked {doc_name} inside plugin root: {ctx.plugin_root / doc_name}"
    if ctx.scope_mode in ("self_host_root", "self_host_worktree") and ctx.git_common_dir is not None:
        if state_mod.run_git(ctx.workspace, ["ls-files", "--error-unmatch", "AGENTS.md"]).returncode == 0:
            return True, "Self-hosting root /AGENTS.md is tracked in git (would leak into target projects)"
    return False, ""
def check_plugin_assets(plugin_root: Path) -> tuple[str, str]:
    """Read-only check of the Claude Code plugin manifest, hooks.json and optional .mcp.json."""
    problems: list[str] = []
    manifest = state_mod.read_json_file(plugin_root / ".claude-plugin" / "plugin.json")
    if not isinstance(manifest, dict) or manifest.get("name") != config_mod.PLUGIN_NAME:
        problems.append(f".claude-plugin/plugin.json missing or not named {config_mod.PLUGIN_NAME}")
    hooks_doc = state_mod.read_json_file(plugin_root / "hooks" / "hooks.json")
    if not isinstance(hooks_doc, dict) or not isinstance(hooks_doc.get("hooks"), dict):
        problems.append("hooks/hooks.json missing or lacks a 'hooks' object")
    mcp_path = plugin_root / ".mcp.json"
    if mcp_path.exists() and not isinstance((state_mod.read_json_file(mcp_path) or {}).get("mcpServers"), dict):
        problems.append(".mcp.json lacks an 'mcpServers' object")
    return ("FAIL", "; ".join(problems)) if problems else ("OK", "plugin.json, hooks/hooks.json and .mcp.json are well-formed")
def _claude_md_imports_agents(main_project_root: Path) -> bool:
    for cand in (main_project_root / "CLAUDE.md", main_project_root / ".claude" / "CLAUDE.md"):
        if cand.is_file() and not cand.is_symlink() and "@AGENTS.md" in cand.read_text(encoding="utf-8", errors="replace"):
            return True
    return False
def _apply_fixes(args: Any, ctx: HarnessContext) -> tuple[list[dict[str, Any]], Optional[str]]:
    if not ctx.is_valid_scope:
        return [], f"refusing --fix in invalid project scope: {ctx.scope_reason}"
    only, dry_run, assume_yes = getattr(args, "only", None), bool(getattr(args, "dry_run", False)), bool(getattr(args, "yes", False))
    actions: list[dict[str, Any]] = []

    if only in (None, "gitignore"):
        missing_gi = _missing_gitignore_entries(ctx)
        if missing_gi:
            if not dry_run:
                gi_path = ctx.main_project_root / ".gitignore"
                existing = gi_path.read_text(encoding="utf-8", errors="replace") if gi_path.is_file() else ""
                present = {ln.strip() for ln in existing.splitlines()}
                sep = "" if (not existing or existing.endswith("\n")) else "\n"
                state_mod.atomic_write_text(gi_path, f"{existing}{sep}" + "".join(f"{p}\n" for p in missing_gi if p not in present))
            actions.append({"target": "gitignore", "status": "planned" if dry_run else "applied", "entries": missing_gi})
        else:
            actions.append({"target": "gitignore", "status": "up_to_date"})

    if only in (None, "config"):
        cfg_path = ctx.harness_dir / "config.json"
        rec_cfg_sha = read_recorded_integrity(ctx.main_project_root).get("configSha256", "")
        if not cfg_path.is_file():
            if not dry_run:
                state_mod.atomic_write_json(ctx.harness_dir, "config.json", copy.deepcopy(config_mod.DEFAULT_CONFIG))
                record_integrity(ctx.main_project_root, config_sha256=config_mod.compute_config_sha256(cfg_path.read_bytes()))
            actions.append({"target": "config", "status": "planned" if dry_run else "created"})
        else:
            cur_sha = config_mod.compute_config_sha256(cfg_path.read_bytes())
            if rec_cfg_sha and rec_cfg_sha != cur_sha and not assume_yes:
                actions.append({"target": "config", "status": "tampered_preserved"})
            else:
                if not dry_run:
                    record_integrity(ctx.main_project_root, config_sha256=cur_sha)
                actions.append({"target": "config", "status": "planned" if dry_run else "verified"})

    if only in (None, "agents-md"):
        agents_path = ctx.main_project_root / "AGENTS.md"
        evo_max = int(ctx.config.get("budgets", {}).get("evolvedSectionMaxBytes", 3072))
        if not agents_path.is_file():
            rendered = build_initial_agents_md(ctx)
            if not dry_run:
                state_mod.atomic_write_text(agents_path, rendered)
                record_integrity(ctx.main_project_root, evolved_sha256=state_mod.split_agents_md(rendered).evolved_sha256)
            actions.append({"target": "agents-md", "status": "planned" if dry_run else "created"})
        else:
            cur_txt = agents_path.read_text(encoding="utf-8", errors="replace")
            sp = state_mod.split_agents_md(cur_txt)
            if not sp.marker_valid:
                return actions, f"cannot adopt root AGENTS.md with corrupted markers: {sp.error}"
            if not sp.has_markers:
                adopted = state_mod.render_agents_md(cur_txt, "", max_evolved_bytes=evo_max)
                if not dry_run:
                    state_mod.atomic_write_text(agents_path, adopted)
                    record_integrity(ctx.main_project_root, evolved_sha256=state_mod.split_agents_md(adopted).evolved_sha256)
                actions.append({"target": "agents-md", "status": "planned" if dry_run else "adopted"})
            else:
                if not dry_run and not read_recorded_integrity(ctx.main_project_root).get("evolvedBlockSha256"):
                    record_integrity(ctx.main_project_root, evolved_sha256=sp.evolved_sha256)
                actions.append({"target": "agents-md", "status": "up_to_date"})

    if only is None and ctx.git_common_dir is not None and not state_mod.is_reference_transaction_installed(ctx.workspace):
        if dry_run:
            actions.append({"target": "reference-transaction", "status": "planned"})
        else:
            inst_res = state_mod.install_reference_transaction(ctx.workspace, strict=False)
            if inst_res not in ("installed", "updated", "chained", "unchanged"):
                return actions, f"reference-transaction install failed: {inst_res}"
            actions.append({"target": "reference-transaction", "status": inst_res})
    return actions, None
def run_doctor_checks(ctx: HarnessContext) -> dict[str, Any]:
    """Run all project-scoped environment, leak, provider, budget, and tamper checks with zero outside reads."""
    checks: list[dict[str, Any]] = []
    cli = f"python3 {ctx.cli_path}"

    def _add(name: str, status: str, message: str, fix: str = "") -> None:
        checks.append({"name": name, "status": status, "message": message, **({"fix": fix} if fix else {})})

    _add("project_scope", "OK" if ctx.is_valid_scope else "FAIL", f"{ctx.scope_mode}: {ctx.scope_reason}")
    leaked, leak_msg = _has_leaked_plugin_agents_md(ctx)
    _add("leaked_plugin_agents_md", "FAIL" if leaked else "OK", leak_msg if leaked else "No leaked root AGENTS.md inside plugin directory")
    asset_status, asset_msg = check_plugin_assets(ctx.plugin_root) if ctx.is_valid_scope else ("FAIL", "plugin assets not inspected in invalid scope")
    _add("plugin_assets", asset_status, asset_msg)
    reftx_ok = ctx.git_common_dir is not None and state_mod.is_reference_transaction_installed(ctx.workspace)
    _add("reference_transaction_hook", "OK" if reftx_ok else "FAIL", "Active branch-tip reference-transaction hook verified" if reftx_ok else "Missing or inactive reference-transaction hook", "" if reftx_ok else f"{cli} doctor --fix")

    readiness = config_mod.provider_readiness(ctx.main_project_root, config=ctx.config, env={"PATH": ""} if not ctx.is_valid_scope else None)
    cfg_providers = list(ctx.config.get("review", {}).get("providers") or [])
    ready_provs = [p for p in cfg_providers if readiness.get(p, {}).get("ready")]
    _add("review_providers", "OK" if ready_provs else "FAIL", f"Ready ({len(ready_provs)}/{len(cfg_providers)}): {', '.join(ready_provs)}" if ready_provs else f"0/{len(cfg_providers)} review providers ready", "" if ready_provs else "Install the agy CLI or set OPENROUTER_API_KEY in .harness/secrets.env (behind a credential-injecting egress proxy a placeholder value such as OPENROUTER_API_KEY=dummy is enough)")

    secrets = config_mod.load_secrets_env(ctx.main_project_root) if ctx.is_valid_scope else {}
    has_ts = bool((secrets.get("TYPESAFE_API_KEY") or os.environ.get("TYPESAFE_API_KEY") or "").strip())
    _add("typesafe_api_key", "OK" if has_ts else "WARN", "TYPESAFE_API_KEY present" if has_ts else "TYPESAFE_API_KEY not set in .harness/secrets.env")

    missing_gi = _missing_gitignore_entries(ctx)
    _add("gitignore_hygiene", "WARN" if missing_gi else "OK", f"Unignored harness paths: {', '.join(missing_gi)}" if missing_gi else "All harness runtime paths git-ignored", f"{cli} doctor --fix --only gitignore" if missing_gi else "")

    recorded = read_recorded_integrity(ctx.main_project_root) if ctx.is_valid_scope else {}
    agents_path = ctx.main_project_root / "AGENTS.md"
    proj_max = int(ctx.config.get("budgets", {}).get("projectAgentsMaxBytes", 6144))
    evo_max = int(ctx.config.get("budgets", {}).get("evolvedSectionMaxBytes", 3072))
    sp: Optional[state_mod.AgentsMdSplit] = None
    if not agents_path.is_file():
        _add("root_agents_md", "WARN", "Root <main_project_root>/AGENTS.md missing", f"{cli} doctor --fix --only agents-md")
    else:
        raw_agents = agents_path.read_text(encoding="utf-8", errors="replace")
        sp = state_mod.split_agents_md(raw_agents)
        user_bytes = len(sp.user_section.encode("utf-8"))
        if not sp.marker_valid:
            _add("root_agents_md", "FAIL", f"Invalid HARNESS_EVOLVED markers: {sp.error}")
        elif sp.has_markers and sp.evolved_bytes > evo_max:
            _add("root_agents_md", "FAIL", f"HARNESS_EVOLVED block ({sp.evolved_bytes}B) exceeds hard cap ({evo_max}B)")
        elif not sp.has_markers:
            _add("root_agents_md", "WARN", "Root AGENTS.md lacks HARNESS_EVOLVED markers", f"{cli} doctor --fix --only agents-md")
        elif user_bytes > proj_max or len(raw_agents.encode("utf-8")) > proj_max:
            _add("root_agents_md", "WARN", f"Root AGENTS.md exceeds {proj_max}B advisory budget (user section={user_bytes}B preserved)")
        else:
            _add("root_agents_md", "OK", f"Root AGENTS.md healthy ({len(raw_agents.encode('utf-8'))}B/{proj_max}B, evolved={sp.evolved_bytes}B/{evo_max}B)")
        # Claude Code loads CLAUDE.md natively; AGENTS.md reaches the model through an @AGENTS.md import.
        bridged = _claude_md_imports_agents(ctx.main_project_root)
        _add("claude_md_bridge", "OK" if bridged else "WARN", "CLAUDE.md imports @AGENTS.md" if bridged else "No CLAUDE.md imports @AGENTS.md; Claude Code will not load root AGENTS.md natively", "" if bridged else "Add a line '@AGENTS.md' to the project CLAUDE.md")

    budget = compute_fixed_context_budget(ctx)
    _add("fixed_context_budget", budget["status"], f"estTokens={budget['estimatedTokens']} (warn>{budget['warnTokens']}, fail>{budget['failTokens']})")

    cfg_file = ctx.harness_dir / "config.json"
    cur_cfg_sha = config_mod.compute_config_sha256(cfg_file.read_bytes()) if (ctx.is_valid_scope and cfg_file.is_file()) else ""
    cfg_tampered = bool(cur_cfg_sha and recorded.get("configSha256") and cur_cfg_sha != recorded["configSha256"])
    _add("config_integrity", "WARN" if cfg_tampered else "OK", "configSha256 differs from last harness-recorded digest" if cfg_tampered else "configSha256 integrity clean")

    evo_tampered = bool(sp is not None and sp.has_markers and sp.marker_valid and recorded.get("evolvedBlockSha256") and sp.evolved_sha256 != recorded["evolvedBlockSha256"])
    _add("evolved_block_integrity", "WARN" if evo_tampered else "OK", "evolvedBlockSha256 modified outside harness evolve" if evo_tampered else "evolvedBlockSha256 integrity clean")

    tampered_rounds = [
        f"{rf.parent.name}/{rf.name}"
        for rf in (sorted(ctx.state_root.glob("*/review-rounds-*.json")) if (ctx.is_valid_scope and ctx.state_root.is_dir()) else [])
        for rdata in (state_mod.read_json_file(rf),)
        if not isinstance(rdata, dict) or rdata.get("roundsStateSha256") != state_mod.compute_rounds_state_sha256(rdata)
    ]
    _add("rounds_state_integrity", "WARN" if tampered_rounds else "OK", f"roundsStateSha256 mismatch in: {', '.join(tampered_rounds)}" if tampered_rounds else "roundsStateSha256 integrity clean")

    counts = {lvl: sum(1 for c in checks if c["status"] == lvl) for lvl in ("OK", "WARN", "FAIL")}
    return {
        "healthy": counts["FAIL"] == 0,
        "summary": {"total": len(checks), "ok": counts["OK"], "warn": counts["WARN"], "fail": counts["FAIL"]},
        "checks": checks, "fixedContextBudget": budget,
        "providers": {p: {"ready": bool(readiness.get(p, {}).get("ready")), "reason": str(readiness.get(p, {}).get("reason", ""))} for p in cfg_providers},
    }
def cmd_doctor(args: Any, ctx: HarnessContext) -> GateResult:
    """CLI handler for project-scoped environment diagnostics and --fix bootstrap."""
    fix_actions: list[dict[str, Any]] = []
    if getattr(args, "fix", False):
        fix_actions, fix_err = _apply_fixes(args, ctx)
        if fix_err:
            return GateResult(ok=False, gate="doctor", summary=f"fix-failed:{fix_err}", details=[fix_err], data={"fixActions": fix_actions})
        if ctx.is_valid_scope and (ctx.harness_dir / "config.json").is_file():
            fresh_cfg, _ = config_mod.load_config(ctx.main_project_root)
            ctx = dataclasses.replace(ctx, config=fresh_cfg, config_sha256=config_mod.compute_config_sha256((ctx.harness_dir / "config.json").read_bytes()))
    report = run_doctor_checks(ctx)
    if fix_actions:
        report["fixActions"] = fix_actions
    s = report["summary"]
    failing = [f"[FAIL] {c['name']}: {c['message']}" + (f" (Fix: {c['fix']})" if c.get("fix") else "") for c in report["checks"] if c["status"] == "FAIL"]
    return GateResult(ok=bool(report["healthy"]), gate="doctor", summary=f"ok={s['ok']} warn={s['warn']} fail={s['fail']} tokensEst={report['fixedContextBudget']['estimatedTokens']}", details=failing, data=report)
