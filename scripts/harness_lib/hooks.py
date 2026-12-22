"""Claude Code lifecycle hook adapters (SessionStart, PreToolUse, PostToolUse, PostToolUseFailure, Stop)
and the parent-session-aware subagent model/effort lock (Agent|Workflow)."""
from __future__ import annotations

import contextlib, json, os, re, shlex, shutil, subprocess, tempfile, time  # noqa: E401
from pathlib import Path
from typing import Any, Mapping, Optional

from harness_lib import (
    GateResult, HarnessContext, MCP_TOOL_PREFIX, PLATFORM_IDS, close_lifecycle, command_guard as cg,
    config as config_mod, detect_platform_for_path, extract_jit_block, normalize_rel_path, plan_guard,
    shell_parser as sp, stamps as stamps_mod, state as state_mod, validate_stamp_payload,
)

PLUGIN_PREFIX = "alps-cc-harness:"
WRITE_TOOLS: dict[str, str] = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
READONLY_MCP: dict[str, frozenset[str]] = {
    "alps-jev": frozenset(("jev_classify", "jev_ask", "jev_triage", "jev_check", "jev_score")),
    "context7": frozenset(("resolve-library-id", "get-library-docs", "query-docs")),
}
# Claude desktop app built-ins that only read PR status or draw app UI; matched by exact full name.
APP_UI_MCP_TOOLS: frozenset[str] = frozenset(("mcp__ccd_pr__get_status", "mcp__ccd_turn__wrap_up", "mcp__ccd_view__show_pane"))
AUDITOR_AGENTS: frozenset[str] = frozenset(("canon-auditor", "security-reviewer", "pr-auditor"))
NON_CODE_EXTS: tuple[str, ...] = (".md", ".json", ".txt", ".gitignore", ".toml", ".yaml", ".yml", ".lock")
PRIV_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
EVAL_CALL_RE = re.compile(r"(?:^|[^A-Za-z0-9_.$])eval\s*\(")
XSS_SINK_RE = re.compile(r"\bdangerouslySetInnerHTML\b")
SQLI_CONCAT_RE = re.compile(r"(?:SELECT\s+.+?\s+FROM|INSERT\s+INTO\s+\w+|UPDATE\s+\w+\s+SET|DELETE\s+FROM\s+\w+)[^;\n]*(?:['\"]\s*\+\s*[A-Za-z_$]|\$\{[^}]+\})", re.IGNORECASE)
SQLI_FSTR_RE = re.compile(r"\bf['\"][^'\"]*(?:SELECT\s+.+?\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)[^'\"]*\{[^}]+\}", re.IGNORECASE)
BYPASS_TRUST_RE = re.compile(r"\bbypassSecurityTrust(?:Html|Style|Script|Url|ResourceUrl)?\b")
SESSION_CONTEXT_MAX_BYTES = 480  # ~120 tokens of model-visible SessionStart context

# v1 parent-aware routing table (harness_core_parts/23): tier -> (opus|fable|custom, sonnet, opusplan, haiku|unset).
ROUTING_TABLE: dict[str, tuple[str, str, str, str]] = {
    "trivial_lookup": ("haiku", "haiku", "haiku", "haiku"),
    "bounded_execution": ("opus", "inherit", "inherit", "sonnet"),
    "multi_module_integration": ("inherit", "opus", "opus", "opus"),
    "critical_architecture_or_audit": ("inherit", "opus", "opus", "opus"),
}
ROUTING_COLUMN: dict[str, int] = {"opus": 0, "fable": 0, "custom": 0, "sonnet": 1, "opusplan": 2, "haiku": 3, "unset": 3}
ECONOMY_OVERRIDES: dict[tuple[str, int], str] = {("bounded_execution", 0): "sonnet"}
TIER_DEFAULT_EFFORT: dict[str, str] = {"trivial_lookup": "LOW", "bounded_execution": "MEDIUM", "multi_module_integration": "HIGH", "critical_architecture_or_audit": "MAX"}
EFFORT_PROFILE_HEADERS: dict[str, str] = {
    "LOW": "[EFFORT_PROFILE: LOW — Hedef odaklı çalış; en fazla 3 okuma turu yap, spekülatif dallanma yapma, yanıtı kısa tut.]",
    "MEDIUM": "[EFFORT_PROFILE: MEDIUM — Standart TDD döngüsü uygula; yalnız görev kapsamındaki dosyaları ve doğrudan bağımlılıklarını incele.]",
    "HIGH": "[EFFORT_PROFILE: HIGH — Katman sınırlarını, LSP tanılamalarını ve kenar durumları çapraz doğrula; her iddiayı dosya/satır kanıtına bağla.]",
    "XHIGH": "[EFFORT_PROFILE: XHIGH — Derin çok adımlı muhakeme uygula; katman sözleşmelerini, tip güvenliğini ve tüm hata/kenar yollarını uçtan uca doğrula.]",
    "MAX": "[EFFORT_PROFILE: MAX — Sıfır varsayım; tüm bağımlılık zincirini, karşı-örnekleri ve güvenlik/kanon değişmezlerini satır satır kanıtla.]",
}
VALID_SUBAGENT_MODELS: frozenset[str] = frozenset(("inherit", "haiku", "sonnet", "opus"))
TIER_RE = re.compile(r"\[TIER:\s*([A-Za-z0-9_-]+)\s*\]")
WORKFLOW_MODEL_RE = re.compile(r"""(?:['"]model['"]|\bmodel)\s*:\s*(['"`])([^'"`]+)\1""")
MAX_WORKFLOW_SCRIPT_BYTES = 1_048_576


def classify_parent_model(raw: str) -> str:
    """Classify the parent session model into opus|sonnet|opusplan|haiku|fable|unset|custom."""
    norm = (raw or "").strip().lower()
    return "unset" if not norm else next((fam for fam in ("fable", "opusplan", "opus", "sonnet", "haiku") if fam in norm), "custom")


def resolve_subagent_model(parent_model: str, tier: str, parent_effort: str = "", profile: str = "quality") -> str:
    """Resolve the parent-aware Agent model (inherit|haiku|sonnet|opus) from the v1 routing table."""
    if tier not in ROUTING_TABLE:
        raise ValueError(f"Unknown subagent tier: {tier}")
    family = classify_parent_model(parent_model)
    column = ROUTING_COLUMN["sonnet"] if (family == "opus" and parent_effort == "LOW") else ROUTING_COLUMN[family]
    model = ROUTING_TABLE[tier][column]
    if profile == "economy":
        model = ECONOMY_OVERRIDES.get((tier, column), model)
    return "opus" if (model == "inherit" and family == "fable") else model


def _caps(ctx: HarnessContext) -> dict[str, Any]:
    return state_mod.read_json_file(ctx.state_root / "runtime-capabilities.json") or {}


def _metric(ctx: HarnessContext, kind: str, payload: Mapping[str, Any]) -> None:
    if ctx.is_valid_scope:
        with contextlib.suppress(Exception):
            state_mod.append_metric(ctx.main_project_root, kind, payload)


def _ledger(ctx: HarnessContext, conv: Mapping[str, Any], extra: Mapping[str, Any]) -> None:
    keys = ("modelCalls", "toolCalls", "denyCount", "denyRetryTurns", "fixedContextTokensEst", "toolResultBytesEst")
    _metric(ctx, "token_ledger", {"branch": ctx.branch, **{k: int(conv.get(k, 0) or 0) for k in keys}, **extra})


def _write_checked_stamp(state_dir: Path, schema_name: str, payload: dict[str, Any]) -> None:
    ok, err = validate_stamp_payload(schema_name, payload)
    if not ok:
        raise ValueError(err)
    with state_mod.locked_state_file(state_dir, schema_name):
        state_mod.atomic_write_json(state_dir, f"{schema_name}.json", payload)


def _resolve_file_target(raw_path: str, base: Path) -> tuple[Path, Path]:
    """Return (logical, real) absolute paths; '~user' forms never resolve to another account's home."""
    rp = str(Path.home()) + raw_path[1:] if (raw_path == "~" or raw_path.startswith("~/")) else raw_path
    if rp.startswith("~"):
        rp = "/nonexistent_home/" + rp[1:]
    logical = Path(os.path.normpath(str(Path(rp) if os.path.isabs(rp) else (base / rp))))
    try:
        real = logical.resolve()
    except OSError:
        real = logical
    return logical, real


def _rel_under(path: Path, root: Optional[Path]) -> Optional[str]:
    if root is None:
        return None
    with contextlib.suppress(Exception):
        return path.resolve().relative_to(root.resolve()).as_posix()
    with contextlib.suppress(Exception):
        return Path(os.path.normpath(str(path))).relative_to(Path(os.path.normpath(str(root)))).as_posix()
    return None


def _under_any(path: Path, roots: tuple[Path, ...]) -> bool:
    p_norm = os.path.normpath(str(path))
    return any(p_norm == str(r) or p_norm.startswith(str(r).rstrip(os.sep) + os.sep) for r in roots)


def _agent_dirs() -> tuple[Path, ...]:
    """Claude Code's own scratch locations (plans, memory, todos) and the system temp dir stay writable."""
    out = [Path(os.path.normpath(os.path.expanduser("~/.claude")))]
    for raw in (tempfile.gettempdir(), os.environ.get("TMPDIR", "")):
        if raw.strip():
            with contextlib.suppress(OSError):
                out.append(Path(raw).resolve())
    return tuple(out)


def _payload_cwd(payload: Mapping[str, Any], ctx: HarnessContext) -> Path:
    raw = payload.get("cwd")
    if isinstance(raw, str) and os.path.isabs(raw.strip()):
        with contextlib.suppress(OSError):
            real = Path(raw.strip()).resolve()
            if real.is_dir() and _under_any(real, cg.resolve_allowed_project_roots(ctx)):
                return real
    return ctx.workspace


def _is_auditor_role(payload: Mapping[str, Any], conv: Mapping[str, Any]) -> bool:
    agent_type = str(payload.get("agent_type") or "").strip()
    return agent_type.split(":", 1)[-1] in AUDITOR_AGENTS or conv.get("subagentTier") == "auditor"


def _apply_edit(before: str, tool_name: str, args: Mapping[str, Any]) -> tuple[Optional[str], list[str]]:
    """Return (after_text, added_fragments) for Write/Edit/MultiEdit/NotebookEdit, or (None, []) on schema errors."""
    if tool_name == "Write":
        content = args.get("content")
        return (content, [content]) if isinstance(content, str) else (None, [])
    if tool_name == "NotebookEdit":
        src = args.get("new_source")
        return (before + (src if isinstance(src, str) else ""), [src] if isinstance(src, str) else [])
    edits = [args] if tool_name == "Edit" else args.get("edits")
    if not isinstance(edits, list) or not edits:
        return None, []
    after, frags = before, []
    for ed in edits:
        old, new = (ed.get("old_string"), ed.get("new_string")) if isinstance(ed, Mapping) else (None, None)
        if not isinstance(old, str) or not isinstance(new, str):
            return None, []
        after = (after + new) if not old else after.replace(old, new, -1 if ed.get("replace_all") is True else 1)
        frags.append(new)
    return after, frags


def _pin_local_merge_command(cmd_str: str, cmd_cwd: Path, head_oid: str) -> str:
    """Rewrite 'git merge --ff-only <branch>' to the verified commit OID so the branch cannot move after the gate."""
    if not state_mod.HEX_OID_RE.fullmatch(head_oid):
        return ""
    try:
        parsed = sp.analyze_shell_command(cmd_str, cmd_cwd)
    except Exception:
        return ""
    if len(parsed.segments) != 1 or parsed.segments[0].wrappers or parsed.segments[0].redirects:
        return ""
    argv = list(parsed.segments[0].argv)
    if not argv or os.path.basename(argv[0]) != "git":
        return ""
    gi, sub_i = 1, -1
    while gi < len(argv):
        if argv[gi] == "--":
            sub_i = gi + 1 if gi + 1 < len(argv) else -1
            break
        mm = sp._match_opt(argv, gi, ("-C", "-c"), (*sp._pfx_longs("--config-env", 3), *sp._pfx_longs("--git-dir", 3), *sp._pfx_longs("--work-tree", 3), "--namespace", "--super-prefix", "--attr-source"))
        if mm:
            gi = mm[2]
            continue
        if argv[gi].startswith("-"):
            gi += 1
            continue
        sub_i = gi
        break
    if sub_i < 0 or sub_i >= len(argv) or argv[sub_i] != "merge":
        return ""
    pos_idx = _positional_indexes(argv, sub_i + 1)
    if len(pos_idx) != 1:
        return ""
    argv[pos_idx[0]] = head_oid
    return " ".join(shlex.quote(x) for x in argv)


def _positional_indexes(argv: list[str], start: int) -> list[int]:
    out, mi, stop = [], start, False
    while mi < len(argv):
        a = argv[mi]
        if not stop and a == "--":
            stop, mi = True, mi + 1
            continue
        if not stop:
            mo = sp._match_opt(argv, mi, ("-m", "-s", "-X", "-F"), ("--message", "--strategy", "--strategy-option", "--file"))
            if mo:
                mi = mo[2]
                continue
            if a.startswith("-"):
                mi += 1
                continue
        out.append(mi)
        mi += 1
    return out


# ---------------------------------------------------------------------------- SessionStart
def _handle_session_start(payload: dict[str, Any], ctx: HarnessContext, conv_id: str) -> dict[str, Any]:
    cli = f"python3 {ctx.cli_path}"
    ref_st = state_mod.install_reference_transaction(ctx.workspace, strict=False) if ctx.git_common_dir is not None else "not_git"
    if ctx.git_common_dir is not None and not (ctx.state_root / "pinned-origin.json").is_file():
        u_res = state_mod.run_git(ctx.workspace, ["remote", "get-url", "origin"])
        url = u_res.stdout.strip() if u_res.returncode == 0 else ""
        if url and not cg._is_local_or_same_repo_url(url, ctx.workspace, ctx.git_common_dir, is_remote_url=True):
            state_mod.atomic_write_json(ctx.state_root, "pinned-origin.json", {"originUrl": url, "pinnedAt": state_mod.utc_now_iso()})
    closed = state_mod.detect_merged_lifecycles(ctx)
    refreshed = plan_guard.refresh_phase_brief_if_stale(ctx)
    track = state_mod.read_json_file(ctx.branch_state_dir / "track.json") or {}
    brief_rel = f".harness/state/{ctx.branch_slug}/phase-brief.md" if (ctx.branch_state_dir / "phase-brief.md").is_file() else ""
    warns: list[str] = []
    if not (ctx.main_project_root / "AGENTS.md").is_file():
        warns.append(f"AGENTS.md missing (Run: {cli} doctor --fix --only agents-md)")
    if (ctx.branch_state_dir / "pr-audit-pending.json").is_file():
        warns.append("pending Post-PR audit (review-pr skill)")
    if ctx.git_common_dir is not None and ref_st not in ("installed", "unchanged", "updated", "chained"):
        warns.append(f"ref-tx={ref_st}")
    fixed_bytes = sum(len(p.read_bytes()) for p in (ctx.plugin_root / "rules" / "AGENTS.md", ctx.main_project_root / "AGENTS.md") if p.is_file())
    if conv_id:
        def _upd(d: dict[str, Any]) -> None:
            d["fixedContextTokensEst"] = max(1, fixed_bytes // 4)
            if str(payload.get("model") or "").strip():
                d["parentModel"] = str(payload["model"]).strip()
        state_mod.update_conv_state(ctx.main_project_root, conv_id, _upd)
    model_ctx = " | ".join([f"[alps-cc-harness] cli={cli}", f"branch={ctx.branch}", f"track={track.get('class') or 'unset'}", *([f"brief={brief_rel}"] if brief_rel else []), *(["WARN: " + "; ".join(warns)] if warns else [])])
    raw_ctx = model_ctx.encode("utf-8")
    if len(raw_ctx) > SESSION_CONTEXT_MAX_BYTES:
        model_ctx = raw_ctx[: SESSION_CONTEXT_MAX_BYTES - 3].decode("utf-8", errors="ignore") + "..."
    ready = config_mod.provider_readiness(ctx.main_project_root, config=ctx.config)
    banner = [f"alps-cc-harness: branch={ctx.branch} track={track.get('class') or 'unset'}", "providers " + ", ".join(f"{k}={'OK' if v.get('ready') else 'OFF'}" for k, v in ready.items())]
    if closed:
        banner.append(f"closed merged PR lifecycles: {', '.join(closed)}")
    if refreshed:
        banner.append(f"refreshed {brief_rel}")
    out: dict[str, Any] = {"systemMessage": " | ".join(banner + (["WARN: " + "; ".join(warns)] if warns else []))}
    if _caps(ctx).get("sessionStartSplit") is not False:
        out["hookSpecificOutput"] = {"hookEventName": "SessionStart", "additionalContext": model_ctx}
    return out


# ---------------------------------------------------------------------------- PreToolUse
class _Pre:
    """Per-call PreToolUse envelope builder that also keeps the conversation ledger."""

    def __init__(self, ctx: HarnessContext, payload: dict[str, Any], conv_id: str) -> None:
        self.ctx, self.payload, self.cid = ctx, payload, conv_id or "default"
        self.tool = str(payload.get("tool_name") or "").strip()
        raw_args = payload.get("tool_input")
        self.args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
        self.conv = state_mod.load_conv_state(ctx.main_project_root, self.cid)
        self.cli = f"python3 {ctx.cli_path}"
        self.platform: Optional[str] = None

    def finish(self, decision: str, hso: dict[str, Any], rule_id: str = "") -> dict[str, Any]:
        if rule_id:
            _metric(self.ctx, "rule_hit", {"ruleId": rule_id, "source": "hook"})
        context = ""
        if decision != "deny" and self.platform and self.platform not in (self.conv.get("injectedPlatforms") or []):
            context = self._jit_block(self.platform)

        def _upd(d: dict[str, Any]) -> None:
            d["toolCalls"] = int(d.get("toolCalls", 0)) + 1
            if decision == "deny":
                if d.get("lastToolDenied"):
                    d["denyRetryTurns"] = int(d.get("denyRetryTurns", 0)) + 1
                d["denyCount"], d["lastToolDenied"] = int(d.get("denyCount", 0)) + 1, True
            else:
                d["lastToolDenied"] = False
            if context and self.platform:
                d["injectedPlatforms"] = list(dict.fromkeys([*(d.get("injectedPlatforms") or []), self.platform]))
        updated = state_mod.update_conv_state(self.ctx.main_project_root, self.cid, _upd)
        _ledger(self.ctx, updated, {"event": "pre-tool", "tool": self.tool or "unknown", "decision": decision})
        if context:
            hso = {**hso, "additionalContext": context}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **hso}} if hso else {}

    def _jit_block(self, platform: str) -> str:
        if platform not in PLATFORM_IDS or _caps(self.ctx).get("preToolAdditionalContext") is False:
            return ""
        pfile = self.ctx.plugin_root / "skills" / "spec-governance" / "references" / "platform-contracts.md"
        return extract_jit_block(pfile.read_text(encoding="utf-8", errors="replace"), platform) if pfile.is_file() else ""

    def allow(self, updated_input: Optional[dict[str, Any]] = None, reason: str = "") -> dict[str, Any]:
        hso: dict[str, Any] = {}
        if updated_input is not None:
            hso = {"permissionDecision": "allow", "updatedInput": updated_input, **({"permissionDecisionReason": reason} if reason else {})}
        return self.finish("allow", hso)

    def deny(self, reason: str, run_cmd: str, rule_id: str, emit: bool = True) -> dict[str, Any]:
        msg = reason.strip() if "Run: " in reason else f"{reason.strip()} Run: {run_cmd}"
        return self.finish("deny", {"permissionDecision": "deny", "permissionDecisionReason": msg}, rule_id if emit else "")

    def ask(self, reason: str, rule_id: str, emit: bool = True) -> dict[str, Any]:
        return self.finish("ask", {"permissionDecision": "ask", "permissionDecisionReason": reason.strip()}, rule_id if emit else "")


def _pre_file(pre: _Pre) -> dict[str, Any]:
    ctx, tool, args, cli = pre.ctx, pre.tool, pre.args, pre.cli
    key = WRITE_TOOLS.get(tool, "file_path")
    raw_p = str(args.get(key) or args.get("path") or "").strip()
    if not raw_p:
        return pre.allow() if tool == "Grep" else pre.deny(f"{tool} missing {key}.", f"{cli} doctor", "HOOK-FILE-PATH")
    logical, real = _resolve_file_target(raw_p, _payload_cwd(pre.payload, ctx))
    rels = [normalize_rel_path(r).lower() for p in (logical, real) for root in (ctx.main_project_root, ctx.workspace) for r in (_rel_under(p, root),) if r]
    git_rels = [normalize_rel_path(r).lower() for p in (logical, real) for r in (_rel_under(p, ctx.git_common_dir),) if r]
    ws_rel = _rel_under(real, ctx.workspace) or _rel_under(logical, ctx.workspace) or normalize_rel_path(raw_p)
    main_rel = normalize_rel_path(_rel_under(real, ctx.main_project_root) or _rel_under(logical, ctx.main_project_root) or "").lower()
    if any(r == ".harness/secrets.env" or r.endswith("/.harness/secrets.env") for r in rels) or (logical.name.lower() == "secrets.env" and ".harness" in [x.lower() for x in logical.parts]) or (tool == "Grep" and (any(r == ".harness" for r in rels) or re.search(r"\.harness|secrets\.env", str(args.get("glob") or ""), re.IGNORECASE))):
        return pre.deny("Agent access to .harness/secrets.env is strictly forbidden.", f"{cli} doctor", "HOOK-SECRETS-ENV")
    if tool in ("Read", "Grep"):
        pre.platform = detect_platform_for_path(ws_rel, project_root=ctx.workspace) if tool == "Read" else None
        return pre.allow()
    pre.platform = detect_platform_for_path(ws_rel, project_root=ctx.workspace) or (detect_platform_for_path(ws_rel, project_root=ctx.main_project_root) if ctx.workspace != ctx.main_project_root else None)
    if _is_auditor_role(pre.payload, pre.conv):
        return pre.deny(f"Read-only auditor cannot invoke '{tool}'.", "git status", "HOOK-AUDITOR-READONLY")
    hook_dirs = cg.resolve_git_hooks_dirs(ctx)
    if (hook_dirs and any(_under_any(p, hook_dirs) for p in (logical, real))) or any(cg.is_global_git_or_shell_config(p, raw_p) for p in (logical, real)) \
            or any(r in (".git", ".git/packed-refs", ".git/head", ".git/config") or r.startswith((".git/refs/", ".git/hooks/", ".git/worktrees/")) for r in rels) \
            or any(g in ("packed-refs", "head", "config") or g.startswith(("refs/", "hooks/", "worktrees/")) for g in git_rels):
        return pre.deny("Direct modification of git refs, active hooks directory, or git config is forbidden.", "git status", "direct_write_dot_git_refs_or_packed_refs")
    roots = cg.resolve_allowed_project_roots(ctx)
    in_project = _under_any(logical, roots) and _under_any(real, roots)
    if not in_project:
        if _under_any(logical, _agent_dirs()) and _under_any(real, _agent_dirs()):
            return pre.allow()
        return pre.deny(f"Direct file write outside allowed project/worktree roots ('{raw_p}') is forbidden.", "git status", "HOOK-WRITE-OUTSIDE-PROJECT")
    if any(r in (".harness", ".harness/config.json", ".harness/evolution.jsonl", ".harness/mutation.json", ".harness/metrics.jsonl", ".harness/state") or r.startswith(".harness/state/") for r in rels):
        return pre.deny(f"Direct agent modification of protected harness file '{raw_p}' is forbidden; stamps and track state change only through the harness CLI.", f"{cli} doctor", "HOOK-HARNESS-WRITE")
    try:
        before = real.read_text(encoding="utf-8", errors="replace") if real.is_file() else ""
    except OSError:
        before = ""
    after, frags = _apply_edit(before, tool, args)
    if after is None:
        return pre.deny(f"{tool} input does not match the Claude Code schema.", f"{cli} doctor", "HOOK-FILE-SCHEMA")
    if main_rel == "agents.md":
        sb, sa = state_mod.split_agents_md(before), state_mod.split_agents_md(after)
        if not sa.marker_valid or (sb.has_markers and (not sa.has_markers or sa.evolved_sha256 != sb.evolved_sha256)) or (not sb.has_markers and sa.has_markers):
            return pre.deny("HARNESS_EVOLVED block is sha256-locked; markers and evolved rules can only be updated via harness evolve.", f"{cli} evolve --propose", "HOOK-EVOLVED-SHA256-LOCK")
    if (state_mod.read_json_file(ctx.branch_state_dir / "track.json") or {}).get("class") == "pr_review":
        return pre.deny("Track 'pr_review' is strictly read-only.", f"{cli} track --class small_change", "HOOK-PR-REVIEW-READONLY")
    wt_top, _, _ = state_mod.resolve_git_roots(real.parent)
    eff_branch = state_mod.get_branch_name(wt_top) if wt_top is not None else ctx.branch
    n_ws = normalize_rel_path(ws_rel).lower()
    if eff_branch.lower() in cg.protected_branches(ctx) and wt_top is not None and state_mod.get_head_oid(wt_top) != "UNBORN":
        if not ((main_rel == "agents.md" and n_ws == "agents.md") or n_ws in ("product.md", "design.md") or n_ws.startswith(("docs/superpowers/specs/", "docs/canon/"))):
            return pre.deny(f"Direct writes to '{normalize_rel_path(ws_rel)}' on protected branch '{eff_branch}' are forbidden.", "git switch -c feat/topic", "HOOK-PROTECTED-BRANCH-WRITE")
    if ctx.config.get("glossary") == "on" and stamps_mod.is_glossary_scoped_doc(ws_rel) and not stamps_mod.has_glossary_section(after):
        return pre.deny(f"Document '{ws_rel}' must end with a non-empty Technical Glossary / Teknik Terimler Sözlüğü section.", f"{cli} verify-pr-stamps", "HOOK-GLOSSARY-REQUIRED")
    if not stamps_mod.is_test_file(normalize_rel_path(ws_rel)):
        before_lines = set(before.splitlines())
        blob = "\n".join([*frags, *(ln for ln in after.splitlines() if ln not in before_lines)])
        if PRIV_KEY_RE.search(blob):
            return pre.deny("Hardcoded private key PEM block detected in non-test file.", "git status", "HOOK-SEC-PRIVATE-KEY")
        if not n_ws.endswith(NON_CODE_EXTS):
            if EVAL_CALL_RE.search(blob):
                return pre.deny("Dynamic eval() detected in production code.", "git status", "HOOK-SEC-EVAL")
            if XSS_SINK_RE.search(blob):
                return pre.deny("Unsafe dangerouslySetInnerHTML sink detected in production code.", "git status", "HOOK-SEC-XSS")
            if SQLI_CONCAT_RE.search(blob) or SQLI_FSTR_RE.search(blob):
                return pre.deny("Raw SQL string concatenation/interpolation detected; use parameterized queries.", "git status", "HOOK-SEC-SQLI")
            if BYPASS_TRUST_RE.search(blob):
                return pre.ask("Angular DomSanitizer bypassSecurityTrust* requires explicit user security review.", "HOOK-SEC-BYPASS-TRUST")
    return pre.allow()


def _pre_bash(pre: _Pre) -> dict[str, Any]:
    ctx, args = pre.ctx, pre.args
    cmd_cwd = _payload_cwd(pre.payload, ctx)
    cmd_str = str(args.get("command") or "")
    conv_state = {**pre.conv, **({"subagentTier": "auditor"} if _is_auditor_role(pre.payload, pre.conv) else {})}
    dec = cg.evaluate_command(cmd_str, ctx, conv_state=conv_state, base_cwd=cmd_cwd)
    if dec.decision == "deny":
        return pre.deny(dec.reason, "git status", dec.rule_id, emit=False)
    if dec.decision == "force_ask":
        return pre.ask(dec.reason, dec.rule_id, emit=False)
    can_rewrite = _caps(ctx).get("preToolUpdatedInput") is not False
    if dec.pr_intent_mode in ("remote", "local"):
        if args.get("run_in_background") is True:
            return pre.deny("Gated 'git merge' / 'gh pr create' cannot run in the background.", "git status", "GUARD-COMPOUND-TOCTOU")
        p_ws = dec.pr_intent_workspace or cmd_cwd
        p_br = dec.pr_intent_branch or ctx.branch
        p_ref = p_br if dec.pr_intent_mode == "local" else "HEAD"
        p_dir = ctx.state_root / state_mod.slugify_branch(p_br)
        now, h_oid, c_sha = state_mod.utc_now_iso(), (dec.pr_intent_head_oid or state_mod.get_head_oid(p_ws, p_ref)), state_mod.compute_code_tree_sha(p_ws, p_ref)
        if "UNBORN" not in (h_oid, c_sha):
            _write_checked_stamp(p_dir, "pr-create-intent", {"branch": p_br, "headOid": h_oid, "codeTreeSha": c_sha, "mode": dec.pr_intent_mode, "conversationId": pre.cid, "timestamp": now})
            _write_checked_stamp(p_dir, "pr-lifecycle", {"branch": p_br, "headOid": h_oid, "mode": dec.pr_intent_mode, "status": "open", "timestamp": now})
            if dec.pr_intent_mode == "local" and can_rewrite:
                pin = _pin_local_merge_command(cmd_str.strip(), cmd_cwd, h_oid)
                if not pin or pin == cmd_str.strip() or cg.evaluate_command(pin, ctx, conv_state=conv_state, is_second_pass=True, base_cwd=cmd_cwd).decision != "allow":
                    return pre.deny("Failed to bind local fast-forward merge to the verified commit OID.", "git status", "HOOK-MERGE-PIN-FAILED")
                return pre.allow({**args, "command": pin}, "merge pinned to verified head")
    if dec.overwrite_command and can_rewrite:
        return pre.allow({**args, "command": dec.overwrite_command}, "auto-quiet")
    return pre.allow()


def _pre_agent(pre: _Pre) -> dict[str, Any]:
    ctx, args, payload = pre.ctx, pre.args, pre.payload
    type_name = str(args.get("subagent_type") or "") or "general-purpose"
    agent = type_name[len(PLUGIN_PREFIX):] if type_name.startswith(PLUGIN_PREFIX) else type_name
    prompt, caller_model = str(args.get("prompt") or ""), str(args.get("model") or "")
    if "fable" in caller_model.lower():
        return pre.deny("Fable models are not used for harness subagents.", "omit the model field", "HOOK-SUBAGENT-MODEL")
    if caller_model and caller_model not in VALID_SUBAGENT_MODELS:
        return pre.deny(f"Unknown subagent model '{caller_model}'; the harness locks inherit|haiku|sonnet|opus.", "omit the model field", "HOOK-SUBAGENT-MODEL")
    if str(args.get("isolation") or "").strip().lower() == "branch":
        return pre.deny("Subagent isolation='branch' is forbidden; use init-worktrees linked worktrees.", f"{pre.cli} init-worktrees --plan PLAN.md", "HOOK-WORKSPACE-BRANCH")
    parent_model = str(pre.conv.get("parentModel") or payload.get("model") or os.environ.get("ANTHROPIC_MODEL") or "")
    raw_eff = payload.get("effort")
    p_eff = str((raw_eff.get("level") if isinstance(raw_eff, Mapping) else raw_eff) or "").strip().upper()
    p_eff = p_eff if p_eff in EFFORT_PROFILE_HEADERS else ""
    profile = str(ctx.config.get("routingProfile") or "quality")
    m_tier = TIER_RE.search(prompt)
    tier = m_tier.group(1) if m_tier else ""
    extra_hdr = ""
    if agent == "security-reviewer":
        tier, effort = "critical_architecture_or_audit", "MAX"
    elif agent == "pr-auditor":
        tier, effort = "critical_architecture_or_audit", (p_eff if p_eff in ("XHIGH", "MAX") else "HIGH")
        if ctx.config.get("review", {}).get("prAuditorMode") == "hybrid" and (ctx.branch_state_dir / "pr-review-pass.json").is_file():
            extra_hdr = "[AUDIT_MODE: HYBRID]"
        _mark_audit_dispatched(ctx, pre.cid)
    else:
        if tier not in ROUTING_TABLE:
            return pre.deny(
                f"Subagent '{type_name}' needs a '[TIER: <tier>]' header in its prompt (tiers: {', '.join(ROUTING_TABLE)}); classify with jev_classify/jev_score first.",
                "prefix the prompt with [TIER: bounded_execution]", "HOOK-SUBAGENT-TIER",
            )
        effort = TIER_DEFAULT_EFFORT[tier]
        if agent == "canon-auditor":
            tier = "multi_module_integration" if tier in ("trivial_lookup", "bounded_execution") else tier
            effort = "HIGH" if effort in ("LOW", "MEDIUM") else effort
    model = resolve_subagent_model(parent_model, tier, p_eff, profile)
    headers = "\n".join(h for h in (extra_hdr, "" if prompt.lstrip().startswith("[EFFORT_PROFILE:") else EFFORT_PROFILE_HEADERS[effort]) if h and h not in prompt)
    updated = {k: v for k, v in args.items() if k != "model"}
    updated.update({"effort": effort.lower(), "prompt": f"{headers}\n\n{prompt}" if headers else prompt})
    if model != "inherit":
        updated["model"] = model
    if _caps(ctx).get("preToolUpdatedInput") is False:
        return pre.allow()
    return pre.allow(updated, f"routing profile: {profile}; tier={tier} model={model} effort={effort}")


def _pre_workflow(pre: _Pre) -> dict[str, Any]:
    script = str(pre.args.get("script") or "")
    raw_sp = str(pre.args.get("scriptPath") or "").strip()
    if raw_sp:
        _, real = _resolve_file_target(raw_sp, _payload_cwd(pre.payload, pre.ctx))
        try:
            if real.stat().st_size > MAX_WORKFLOW_SCRIPT_BYTES:
                return pre.deny(f"Workflow scriptPath '{raw_sp}' exceeds the {MAX_WORKFLOW_SCRIPT_BYTES}-byte limit.", "git status", "HOOK-WORKFLOW-SCRIPT")
            script += "\n" + real.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return pre.deny(f"Unable to read Workflow scriptPath '{raw_sp}': {exc}", "git status", "HOOK-WORKFLOW-SCRIPT")
    for _q, m_val in WORKFLOW_MODEL_RE.findall(script):
        if m_val.strip() not in VALID_SUBAGENT_MODELS:
            return pre.deny(f"Invalid workflow agent model '{m_val}'; workflow agents accept only inherit|haiku|sonnet|opus.", "remove the model override", "HOOK-WORKFLOW-MODEL")
    return pre.allow()


def _mark_audit_dispatched(ctx: HarnessContext, cid: str) -> None:
    if not ctx.state_root.is_dir():
        return
    for entry in sorted(ctx.state_root.iterdir()):
        pend = state_mod.read_json_file(entry / "pr-audit-pending.json") if (entry.is_dir() and not entry.is_symlink()) else None
        if isinstance(pend, dict) and pend.get("conversationId") in (cid, "") and not pend.get("auditDispatched"):
            pend["auditDispatched"] = True
            _write_checked_stamp(entry, "pr-audit-pending", pend)
            return


def _handle_pre_tool(payload: dict[str, Any], ctx: HarnessContext, conv_id: str) -> tuple[str, dict[str, Any]]:
    pre = _Pre(ctx, payload, conv_id)
    tool = pre.tool
    if tool == "Bash":
        return tool, _pre_bash(pre)
    if tool in WRITE_TOOLS or tool in ("Read", "Grep"):
        return tool, _pre_file(pre)
    if tool == "Agent":
        return tool, _pre_agent(pre)
    if tool == "Workflow":
        return tool, _pre_workflow(pre)
    if tool.startswith(MCP_TOOL_PREFIX):
        if tool in APP_UI_MCP_TOOLS or tool in ctx.config["mcp"]["allowTools"]:
            return tool, pre.allow()
        parts = tool[len(MCP_TOOL_PREFIX):].split("__")
        server, name = (parts[0], parts[-1]) if len(parts) >= 2 else ("", "")
        if any(name in tools and (server == srv or server.endswith(("_" + srv, ":" + srv))) for srv, tools in READONLY_MCP.items()):
            return tool, pre.allow()
        return tool, pre.ask(f"External MCP tool '{tool}' requires explicit user approval. To stop being asked, the user can add this exact name to mcp.allowTools in .harness/config.json.", "HOOK-MCP-MUTATE")
    return tool, pre.allow()  # Glob, TodoWrite, WebFetch, ... are outside the harness write surface


# ---------------------------------------------------------------------------- PostToolUse / PostToolUseFailure
def _promote_intent(ctx: HarnessContext, p_dir: Path, branch: str, ws: Path, ref: str, mode: str, cid: str, pr_url: str = "") -> None:
    """Turn a gated pr-create-intent into pr-audit-pending once the PR/merge actually happened."""
    ip = p_dir / "pr-create-intent.json"
    intent = state_mod.read_json_file(ip)
    now, h_oid, c_sha = state_mod.utc_now_iso(), state_mod.get_head_oid(ws, ref), state_mod.compute_code_tree_sha(ws, ref)
    if isinstance(intent, dict) and intent.get("headOid") != h_oid:
        _metric(ctx, "rule_hit", {"ruleId": "HOOK-PR-OID-DRIFT", "source": "hook"})
        base = None
    elif isinstance(intent, dict):
        base = intent if intent.get("conversationId") in (cid, "") else None
    else:
        base = {"branch": branch, "headOid": h_oid, "codeTreeSha": c_sha, "mode": mode, "conversationId": cid, "timestamp": now} if "UNBORN" not in (h_oid, c_sha) else None
    with contextlib.suppress(OSError):
        ip.unlink()
    if base is not None:
        _write_checked_stamp(p_dir, "pr-audit-pending", {**base, "stopRetries": 0, "auditDispatched": False, **({"prUrl": pr_url} if pr_url else {})})
        _write_checked_stamp(p_dir, "pr-lifecycle", {"branch": branch, "headOid": h_oid, "mode": mode, "status": "open", "timestamp": now})


def _handle_post_tool(payload: dict[str, Any], ctx: HarnessContext, conv_id: str, failed: bool) -> tuple[str, dict[str, Any]]:
    tool = str(payload.get("tool_name") or "").strip()
    args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    cid = conv_id or "default"
    resp = payload.get("tool_response")
    res_txt = str(payload.get("error") or "") if failed else (resp if isinstance(resp, str) else json.dumps(resp or "", ensure_ascii=False))
    res_bytes = len(res_txt.encode("utf-8"))
    state_mod.update_conv_state(ctx.main_project_root, cid, lambda d: d.__setitem__("toolResultBytesEst", int(d.get("toolResultBytesEst", 0)) + res_bytes))
    if tool != "Bash":
        return tool, {}
    cmd_cwd, cmd_str = _payload_cwd(payload, ctx), str(args.get("command") or "").strip()
    try:
        segs = sp.analyze_shell_command(cmd_str, cmd_cwd).segments if cmd_str else []
    except Exception:
        segs = []
    interrupted = isinstance(resp, Mapping) and resp.get("interrupted") is True
    for seg in segs:
        if not seg.argv:
            continue
        gh_kind = sp.parse_gh_invocation(seg.argv, seg.arg_dynamic).get("kind") if os.path.basename(seg.argv[0]) == "gh" else ""
        git_inv = sp.parse_git_invocation(seg)
        if failed or interrupted:
            if gh_kind == "pr_create":  # the PR never opened: drop the stale intent so it cannot be promoted later
                with contextlib.suppress(OSError):
                    (ctx.state_root / state_mod.slugify_branch(cg._target_ctx_for(ctx, seg.cwd).branch) / "pr-create-intent.json").unlink()
            continue
        if gh_kind == "pr_create":
            t_ctx = cg._target_ctx_for(ctx, seg.cwd)
            m_url = re.search(r"https://github\.com/[^\s\"'\\]+/pull/\d+", res_txt)
            _promote_intent(ctx, ctx.state_root / state_mod.slugify_branch(t_ctx.branch), t_ctx.branch, t_ctx.workspace, "HEAD", "remote", cid, m_url.group(0) if m_url else "")
        elif git_inv is not None and git_inv.subcommand == "merge" and "--ff-only" in git_inv.subcommand_args:
            m_pos = cg._git_pos(git_inv.subcommand_args, ("-m", "-s", "-X", "-F"), ("--message", "--strategy", "--strategy-option", "--file"))
            if len(m_pos) != 1:
                continue
            dal = cg._clean_ref_short(m_pos[0])
            if state_mod.HEX_OID_RE.fullmatch(dal) and ctx.state_root.is_dir():
                for entry in sorted(ctx.state_root.iterdir()):
                    cand = state_mod.read_json_file(entry / "pr-create-intent.json") if (entry.is_dir() and not entry.is_symlink()) else None
                    if isinstance(cand, dict) and cand.get("headOid") == dal and cand.get("branch"):
                        dal = str(cand["branch"])
                        break
            for tdir in git_inv.target_dirs:
                b_res = cg._run_git_target(tdir, git_inv.git_dir, ["symbolic-ref", "--quiet", "--short", "HEAD"])
                prot = cg.protected_branches(ctx)
                if b_res.returncode == 0 and b_res.stdout.strip().lower() in prot and dal.lower() not in prot:
                    t_ctx = cg._target_ctx_for(ctx, tdir)
                    _promote_intent(ctx, ctx.state_root / state_mod.slugify_branch(dal), dal, t_ctx.workspace, dal, "local", cid)
        elif gh_kind == "pr_merge":
            t_ctx = cg._target_ctx_for(ctx, seg.cwd)
            cres = close_lifecycle(t_ctx, branch=t_ctx.branch, mode="remote")
            if cres.ok or cres.summary == "module-not-loaded":
                if cres.summary == "module-not-loaded":
                    _metric(ctx, "lifecycle_closed", {"branch": t_ctx.branch, "mode": "remote", "escapeCount": 0})
                lc = state_mod.read_json_file(t_ctx.branch_state_dir / "pr-lifecycle.json")
                if isinstance(lc, dict) and lc.get("status") != "closed":
                    lc["status"], lc["closedAt"] = "closed", state_mod.utc_now_iso()
                    state_mod.atomic_write_json(t_ctx.branch_state_dir, "pr-lifecycle.json", lc)
            g_bin = os.environ.get("HARNESS_GRAPHIFY_BIN") or shutil.which("graphify")
            if g_bin and (t_ctx.workspace / "graphify-out").is_dir():  # K2: graphify only as an installed CLI
                with contextlib.suppress(Exception):
                    ctx.logs_dir.mkdir(parents=True, exist_ok=True)
                    gp = subprocess.run([g_bin, "--update", "--no-viz"], cwd=t_ctx.workspace, capture_output=True, text=True, timeout=15)
                    with open(ctx.logs_dir / "graphify-hook.log", "a", encoding="utf-8") as lfh:
                        lfh.write(f"[{state_mod.utc_now_iso()}] rc={gp.returncode}\n{gp.stdout}{gp.stderr}\n")
    if failed or len(segs) != 1 or not segs[0].argv or not isinstance(resp, Mapping) or _caps(ctx).get("postToolUpdatedOutputObject") is False:
        return tool, {}
    a0, rest = os.path.basename(segs[0].argv[0]), segs[0].argv[1:]
    pkgs, _ = sp.extract_install_packages(segs[0].argv, segs[0].cwd)
    if (a0 in ("npm", "pnpm", "yarn", "bun") and rest[:1] in (["install"], ["ci"], ["i"]) and not pkgs) or (a0 == "dotnet" and rest[:1] == ["restore"]) or (a0 == "git" and rest[:1] == ["fetch"]):
        if not str(resp.get("stderr") or "").strip() or a0 == "git":
            compact = {**resp, "stdout": f"OK ({' '.join(segs[0].argv[:2])})", "stderr": ""}
            return tool, {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": compact}}
    return tool, {}


# ---------------------------------------------------------------------------- Stop
def _handle_stop(payload: dict[str, Any], ctx: HarnessContext, conv_id: str) -> dict[str, Any]:
    cid = conv_id or "default"
    conv = state_mod.update_conv_state(ctx.main_project_root, cid, lambda d: d.__setitem__("modelCalls", int(d.get("modelCalls", 0)) + 1))
    _ledger(ctx, conv, {"event": "stop", "stopHookActive": bool(payload.get("stop_hook_active"))})
    if _caps(ctx).get("stopBlock") is False or not ctx.state_root.is_dir():
        return {}
    for entry in sorted(ctx.state_root.iterdir()):
        pend = state_mod.read_json_file(entry / "pr-audit-pending.json") if (entry.is_dir() and not entry.is_symlink()) else None
        if not isinstance(pend, dict) or pend.get("conversationId") not in (cid, "") or pend.get("auditDispatched") is True:
            continue
        retries = pend.get("stopRetries", 0)
        if type(retries) is not int or retries < 0 or retries >= 2:
            continue  # loop guard: at most two blocks per pending audit, whatever stop_hook_active says
        pend["stopRetries"] = retries + 1
        _write_checked_stamp(entry, "pr-audit-pending", pend)
        return {"decision": "block", "reason": "PR açıldı/merge edildi; oturumu kapatmadan önce review-pr skill'i ile pr-auditor denetimini tamamla (clear-pr-audit)."}
    return {}


def cmd_hook(args: Any, ctx: HarnessContext) -> GateResult:
    """Dispatch one Claude Code hook event and return its JSON envelope as raw stdout."""
    event = str(getattr(args, "event", "pre-tool") or "pre-tool")
    raw = getattr(args, "hook_payload", None)
    payload: dict[str, Any] = raw if isinstance(raw, dict) else {}
    conv_id = str(payload.get("session_id") or "").strip()
    t0, tool = time.perf_counter(), event
    if event == "session-start":
        out = _handle_session_start(payload, ctx, conv_id)
    elif event == "pre-tool":
        tool, out = _handle_pre_tool(payload, ctx, conv_id)
    elif event in ("post-tool", "post-tool-failure"):
        tool, out = _handle_post_tool(payload, ctx, conv_id, failed=(event == "post-tool-failure"))
    elif event == "stop":
        out = _handle_stop(payload, ctx, conv_id)
    else:
        return GateResult(ok=False, gate="hook", summary=f"unknown-event:{event}")
    _metric(ctx, "hook_latency_ms", {"event": event, "tool": tool or "none", "durationMs": round((time.perf_counter() - t0) * 1000.0, 3)})
    return GateResult(ok=True, gate="hook", summary=event, raw_stdout=json.dumps(out, ensure_ascii=False))
