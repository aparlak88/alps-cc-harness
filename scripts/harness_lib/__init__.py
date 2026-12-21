"""Frozen shared contract surface for alps-cc-harness parallel phases (Claude Code port of the AGY core)."""
from __future__ import annotations

from dataclasses import dataclass, field
import importlib, json, re  # noqa: E401
from pathlib import Path
from typing import Any, Optional

EXIT_OK, EXIT_FAIL = 0, 1
EXIT_PROVIDER_UNAVAILABLE, EXIT_CIRCUIT_BREAKER = 42, 43

VERIFY_STATUS_OK = "OK"
VERIFY_STATUS_STAMP_MISSING = "STAMP_MISSING"
VERIFY_STATUS_BUDGET_EXCEEDED = "BUDGET_EXCEEDED"

PROTECTED_BRANCHES: tuple[str, ...] = ("main", "master", "trunk")
PROTECTED_REF_BYPASS_SURFACES: tuple[str, ...] = (
    "git_commit_on_protected", "git_push_to_protected", "git_merge_non_ff",
    "git_pull_local_or_fake_remote", "git_fetch_refspec_to_protected",
    "git_reset_rebase_update_ref", "git_branch_force_or_checkout_B_switch_C",
    "git_symbolic_ref_protected", "git_c_core_hooksPath_or_GIT_CONFIG_env",
    "direct_write_dot_git_refs_or_packed_refs",
)
TRACK_CLASSES: tuple[str, ...] = ("quick_fix", "bug_investigation", "small_change", "full_project", "pr_review", "entropy_sweep")
REVIEW_KINDS: tuple[str, ...] = ("spec-plan", "pre-pr", "tdd")
# Code is written by Claude, so reviews run cross-family: agy -p (Gemini) first, then OpenRouter.
REVIEW_PROVIDERS: tuple[str, ...] = ("agy_cli", "openrouter")
PR_AUDIT_DIMENSIONS: tuple[str, ...] = ("d1", "d2", "d3", "d4", "d5", "d6", "d7")

TOOL_NAMES: dict[str, str] = {
    "write": "Write", "edit": "Edit", "read": "Read",
    "command": "Bash", "subagent": "Agent", "workflow": "Workflow",
}
MCP_TOOL_PREFIX = "mcp__"
PLATFORM_IDS: tuple[str, ...] = ("dotnet", "android", "angular", "ios")
PLATFORM_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "dotnet": (".cs", ".csproj", ".sln", ".slnx", ".props"),
    "android": (".kt", ".kts"),
    "angular": (".ts", ".tsx", ".component.html", ".html", ".scss", ".css"),
    "ios": (".swift", ".pbxproj"),
}

HARNESS_EVOLVED_START = "<!-- HARNESS_EVOLVED_START -->"
HARNESS_EVOLVED_END = "<!-- HARNESS_EVOLVED_END -->"
JIT_START_FMT = "<!-- JIT_START:{platform_id} -->"
JIT_END_FMT = "<!-- JIT_END:{platform_id} -->"

COMMANDS: dict[str, tuple[str, str]] = {
    "hook": ("harness_lib.hooks", "cmd_hook"), "validate-plan": ("harness_lib.plan_guard", "cmd_validate_plan"),
    "init-worktrees": ("harness_lib.plan_guard", "cmd_init_worktrees"), "track": ("harness_lib.stamps", "cmd_track"),
    "quick-fix": ("harness_lib.stamps", "cmd_quick_fix"), "context7": ("harness_lib.stamps", "cmd_context7"),
    "ui": ("harness_lib.stamps", "cmd_ui"), "security-scope": ("harness_lib.stamps", "cmd_security_scope"),
    "security": ("harness_lib.stamps", "cmd_security"), "verify-pr-stamps": ("harness_lib.stamps", "cmd_verify_pr_stamps"),
    "clear-pr-audit": ("harness_lib.stamps", "cmd_clear_pr_audit"), "review": ("harness_lib.review", "cmd_review"),
    "pr-review": ("harness_lib.review", "cmd_pr_review"), "pre-pr-run": ("harness_lib.ops", "cmd_pre_pr_run"),
    "quiet": ("harness_lib.ops", "cmd_quiet"), "mobile-logs": ("harness_lib.ops", "cmd_mobile_logs"),
    "retro": ("harness_lib.ops", "cmd_retro"), "lessons-suggest": ("harness_lib.ops", "cmd_lessons_suggest"),
    "mutation": ("harness_lib.mutation", "cmd_mutation"), "doctor": ("harness_lib.doctor", "cmd_doctor"),
    "evolve": ("harness_lib.evolve", "cmd_evolve"),
}

VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["verdict", "criticalCount", "importantCount", "summary", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "criticalCount": {"type": "integer", "minimum": 0},
        "importantCount": {"type": "integer", "minimum": 0},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["id", "severity", "file", "line", "message"],
                "properties": {
                    "id": {"type": "string"}, "severity": {"type": "string", "enum": ["Critical", "Important", "Minor"]},
                    "file": {"type": "string"}, "line": {"type": "integer", "minimum": 0},
                    "ruleId": {"type": "string"}, "dimension": {"type": "string"}, "message": {"type": "string"},
                },
            },
        },
    },
}

METRIC_SCHEMAS: dict[str, tuple[str, ...]] = {
    "escapeCount": ("branch", "postPrCritical", "postPrImportant", "escapedDimensions", "postPrFixCommits"),
    "rule_hit": ("ruleId", "source"),
    "code_footprint": ("branch", "createdFiles", "deletedFiles", "netLocDelta", "avgLinesPerNewFile", "nanoFileCount", "budgetBreached"),
    "hook_latency_ms": ("event", "tool", "durationMs"),
    "provider_attempt": ("kind", "provider", "model", "status", "durationMs"),
    "mutation_efficiency": ("mode", "totalUnits", "executedUnits", "score"),
    "context_shield": ("label", "rawBytes", "emittedBytes", "exitCode"),
    "token_ledger": ("branch", "modelCalls", "toolCalls", "denyCount", "denyRetryTurns", "fixedContextTokensEst", "toolResultBytesEst"),
    "pre_pr_catch": ("branch", "round", "criticalCount", "importantCount"),
    "lifecycle_closed": ("branch", "mode", "escapeCount"),
}

STAMP_SCHEMAS: dict[str, tuple[str, ...]] = {
    "pr-review-pass": ("verdict", "codeTreeSha", "headOid", "provider", "model", "criticalCount", "importantCount", "timestamp"),
    "mutation": ("schemaVersion", "verdict", "codeTreeSha", "score", "threshold", "timestamp"),
    "ui-pass": ("verdict", "codeTreeSha", "headOid", "p0Count", "p1Count", "targets", "timestamp"),
    "security-pass": ("verdict", "securityTreeSha", "auditedHeadOid", "mergeBaseOid", "baseRef", "criticalCount", "importantCount", "timestamp"),
    "track": ("class", "confidence", "maxNewFiles", "maxNetLoc", "timestamp"),
    "context7-verified": ("packages", "updatedAt"),
    "pr-create-intent": ("branch", "headOid", "codeTreeSha", "mode", "conversationId", "timestamp"),
    "pr-audit-pending": ("branch", "headOid", "codeTreeSha", "mode", "conversationId", "timestamp"),
    "pr-lifecycle": ("branch", "headOid", "mode", "status", "timestamp"),
    "review-rounds": ("kind", "currentRound", "maxRoundsLocked", "maxRoundsSource", "providersLocked", "openFindings", "roundsStateSha256", "updatedAt"),
    "runtime-capabilities": ("schemaVersion", "verifiedAt", "agyCliSupported", "toolNames"),
}
def normalize_rel_path(raw_path: str) -> str:
    """Normalize a workspace-relative path without stripping leading dotfile dots."""
    norm = (raw_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")

@dataclass
class HarnessContext:
    """Resolved execution context shared across all CLI commands and lifecycle hooks."""
    plugin_root: Path
    workspace: Path
    main_project_root: Path
    git_common_dir: Optional[Path]
    scope_mode: str
    scope_reason: str
    config: dict[str, Any]
    config_sha256: str
    branch: str
    branch_slug: str
    cli_path: Path

    @property
    def is_valid_scope(self) -> bool: return self.scope_mode in ("plugin_install", "self_host_root", "self_host_worktree")
    @property
    def harness_dir(self) -> Path: return self.main_project_root / ".harness"
    @property
    def state_root(self) -> Path: return self.harness_dir / "state"
    @property
    def branch_state_dir(self) -> Path: return self.state_root / self.branch_slug
    @property
    def logs_dir(self) -> Path: return self.harness_dir / "logs"
    @property
    def cache_dir(self) -> Path: return self.harness_dir / "cache"

@dataclass
class GateResult:
    """Standardized return envelope for every harness CLI subcommand."""
    ok: bool
    gate: str
    summary: str
    exit_code: int = EXIT_OK
    status: str = ""
    next_cmd: str = ""
    details: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    raw_stdout: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.ok and self.exit_code == EXIT_OK:
            self.exit_code = EXIT_FAIL
        if not self.status:
            self.status = "OK" if self.ok else "FAIL"
def _has_angular_marker(project_root: Path) -> bool:
    """Return True when project_root contains angular.json or package.json mentioning '@angular/'."""
    try:
        root = Path(project_root)
        ang_json, pkg_json = root / "angular.json", root / "package.json"
        if ang_json.is_file() and not ang_json.is_symlink():
            return True
        if pkg_json.is_file() and not pkg_json.is_symlink():
            return "@angular/" in pkg_json.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return False
def detect_platform_for_path(rel_path: str, project_root: Optional[Path] = None) -> Optional[str]:
    """Map a workspace-relative path to one of PLATFORM_IDS when applicable."""
    lower = normalize_rel_path(rel_path).lower()
    if lower.endswith("androidmanifest.xml") or re.search(r"(?:^|/)res/layout/[^/]+\.xml$", lower):
        return "android"
    if lower.endswith(".xcodeproj") or "/.xcodeproj/" in lower:
        return "ios"
    if lower.endswith((".component.ts", ".component.html")) or lower == "angular.json" or lower.endswith("/angular.json"):
        return "angular"
    matched = next((pid for pid in ("angular", "dotnet", "android", "ios") if any(lower.endswith(ext) for ext in PLATFORM_EXTENSIONS[pid])), None)
    if matched == "angular" and project_root is not None:
        return "angular" if _has_angular_marker(project_root) else None
    return matched
def extract_jit_block(markdown_text: str, platform_id: str) -> str:
    """Extract the concise JIT contract slice for platform_id from platform-contracts.md."""
    if platform_id not in PLATFORM_IDS:
        raise ValueError(f"Unknown platform_id: {platform_id}")
    s_tag, e_tag = JIT_START_FMT.format(platform_id=platform_id), JIT_END_FMT.format(platform_id=platform_id)
    s_idx = markdown_text.find(s_tag)
    e_idx = markdown_text.find(e_tag, s_idx + len(s_tag)) if s_idx >= 0 else -1
    return "" if (s_idx < 0 or e_idx < 0) else markdown_text[s_idx + len(s_tag) : e_idx].strip()
def validate_metric_payload(kind: str, payload: dict[str, Any]) -> tuple[bool, str]:
    """Verify required keys for a telemetry record before appending to metrics.jsonl."""
    req = METRIC_SCHEMAS.get(kind)
    if req is None:
        return False, f"Unknown metric kind '{kind}'"
    miss = [k for k in req if k not in payload]
    return (False, f"Metric '{kind}' missing keys: {', '.join(miss)}") if miss else (True, "")
def validate_stamp_payload(stamp_name: str, payload: dict[str, Any]) -> tuple[bool, str]:
    """Verify required keys for one of the 11 frozen stamp schemas."""
    if stamp_name.startswith("review-rounds-"):
        suffix = stamp_name[len("review-rounds-") :]
        if suffix not in REVIEW_KINDS or payload.get("kind") not in REVIEW_KINDS:
            return False, f"Invalid review-rounds kind '{suffix}'"
        key = "review-rounds"
    else:
        key = stamp_name
    req = STAMP_SCHEMAS.get(key)
    if req is None:
        return False, f"Unknown stamp schema '{stamp_name}'"
    miss = [k for k in req if k not in payload]
    return (False, f"Stamp '{stamp_name}' missing keys: {', '.join(miss)}") if miss else (True, "")
def format_gate_result(result: GateResult, as_json: bool = False) -> str:
    """Render compact single-line output (with bounded FAIL details) or structured JSON."""
    if result.raw_stdout is not None:
        return result.raw_stdout
    if as_json:
        env: dict[str, Any] = {"ok": result.ok, "gate": result.gate, "status": result.status, "summary": result.summary, "exitCode": result.exit_code}
        if result.next_cmd:
            env["next"] = result.next_cmd
        if result.details:
            env["details"] = result.details[:60]
        if result.data:
            env["data"] = result.data
        return json.dumps(env, ensure_ascii=False)
    head = f"{'OK' if result.ok else 'FAIL'} {result.gate} {result.summary}".rstrip()
    if result.next_cmd:
        head = f"{head} next={result.next_cmd}"
    return f"{head}\n" + "\n".join(result.details[:60]) if (not result.ok and result.details) else head
def dispatch_command(cmd_name: str, args: Any, ctx: HarnessContext) -> GateResult:
    """Lazily import and invoke a registered command handler from COMMANDS."""
    target = COMMANDS.get(cmd_name)
    if target is None:
        return GateResult(ok=False, gate=cmd_name, summary="unknown-subcommand", exit_code=EXIT_FAIL)
    mod_name, fn_name = target
    try:
        module = importlib.import_module(mod_name)
    except ModuleNotFoundError as exc:
        if exc.name == mod_name or (exc.name and mod_name.startswith(exc.name)):
            return GateResult(ok=False, gate=cmd_name, summary="module-not-loaded", exit_code=EXIT_FAIL)
        raise
    handler = getattr(module, fn_name, None)
    return handler(args, ctx) if handler is not None else GateResult(ok=False, gate=cmd_name, summary="module-not-loaded", exit_code=EXIT_FAIL)
def close_lifecycle(ctx: HarnessContext, branch: str, mode: str = "local") -> GateResult:
    """Shared protocol entrypoint to close a merged branch lifecycle via evolve."""
    if mode not in ("local", "remote"):
        return GateResult(ok=False, gate="evolve", summary=f"invalid-lifecycle-mode:{mode}")
    ns = type("_CloseArgs", (), {"check": False, "propose": False, "apply": None, "rollback": None, "close_branch": branch, "lifecycle_mode": mode, "json": False})()
    return dispatch_command("evolve", ns, ctx)
