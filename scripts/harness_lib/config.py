"""Project-scoped configuration, in-memory secrets, scope guard, and provider readiness."""
from __future__ import annotations

import copy, fnmatch, hashlib, json, os, re, shutil  # noqa: E401
from pathlib import Path
from typing import Any, Mapping, Optional

from harness_lib import REVIEW_KINDS, REVIEW_PROVIDERS, normalize_rel_path

DEFAULT_CONFIG: dict[str, Any] = {
    "routingProfile": "quality", "walkthrough": "off", "glossary": "off", "mutationThreshold": 70,
    # Integration branch PRs target; empty means main|master|trunk auto-detection.
    "baseBranch": "",
    "budgets": {
        "fixedContextWarnTokens": 8000, "projectAgentsMaxBytes": 6144, "evolvedSectionMaxBytes": 3072, "nanoFileThresholdLines": 35,
        "budgetExcludeGlobs": ["AGENTS.md", "CLAUDE.md", "SPEC.md", "PLAN.md", "README.md", "CHANGELOG.md"],
        "quick_fix": {"maxNewProdFiles": 0, "maxNetProdLoc": 80},
        "bug_investigation": {"maxNewProdFiles": 1, "maxNetProdLoc": 120},
        "small_change": {"maxNewProdFiles": 2, "maxTouchedFiles": 5, "maxNetProdLoc": 250},
        "entropy_sweep": {"maxNewProdFiles": 0, "maxTouchedFiles": 5, "maxNetProdLoc": 150},
        "pr_review": {"maxNewProdFiles": 0, "maxTouchedFiles": 0, "maxNetProdLoc": 0},
    },
    # Exact MCP tool names (no wildcards) the pre-tool hook lets through without its own approval prompt.
    "mcp": {"allowTools": []},
    "shield": {"autoQuiet": "on", "quietAutoWrapExtraBins": []},
    "evolution": {"enabled": "on", "windowMerges": 3, "staleRuleWindowMerges": 6, "hookLatencyWarnMs": 100},
    "review": {
        "maxReviewRounds": 2, "providers": ["agy_cli", "openrouter"],
        "agyModels": {"spec-plan": "gemini-4-neon-medium", "pre-pr": "gemini-4-neon-medium", "tdd": "gemini-4-neon-medium"},
        "agyEfforts": {"spec-plan": "medium", "pre-pr": "medium", "tdd": "medium"},
        "openrouterModel": "nvidia/nemotron-3-ultra-550b-a55b:free",
        "openrouterModels": {"spec-plan": "", "pre-pr": "", "tdd": ""},
        "openrouterEfforts": {"spec-plan": "medium", "pre-pr": "high", "tdd": "high"},
        "prAuditorMode": "hybrid", "prAuditorFullDimensions": [1, 3, 4],
    },
}

# v1 env names kept as overrides: HARNESS_<GROUP>_<KIND> with KIND in SPEC_PLAN | PRE_PR | TDD.
KIND_ENV_SUFFIX: dict[str, str] = {"spec-plan": "SPEC_PLAN", "pre-pr": "PRE_PR", "tdd": "TDD"}
PER_KIND_ENV: tuple[tuple[str, str], ...] = (
    ("HARNESS_AGY_MODEL_", "agyModels"), ("HARNESS_AGY_EFFORT_", "agyEfforts"),
    ("HARNESS_OPENROUTER_MODEL_", "openrouterModels"), ("HARNESS_OPENROUTER_EFFORT_", "openrouterEfforts"),
)
BASE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
MCP_TOOL_NAME_RE = re.compile(r"mcp__[A-Za-z0-9_.:-]+__[A-Za-z0-9_.-]+")
class ConfigValidationError(ValueError):
    """Raised when .harness/config.json, env overrides, or CLI flags violate schema rules."""
def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, val in override.items():
        merged[key] = _deep_merge(merged[key], val) if (isinstance(val, Mapping) and isinstance(merged.get(key), dict)) else copy.deepcopy(val)
    return merged
def _require_on_off(name: str, val: Any) -> None:
    if not isinstance(val, str) or val not in ("on", "off"):
        raise ConfigValidationError(f"Invalid {name}='{val}': expected 'on' or 'off'")
def _require_int_range(name: str, val: Any, low: int, high: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < low or val > high:
        raise ConfigValidationError(f"Invalid {name}='{val}': expected integer in {low}..{high}")
    return val
def _validate_model_name(field_name: str, value: Any, allow_empty: bool = False) -> None:
    if not isinstance(value, str):
        raise ConfigValidationError(f"Invalid {field_name}: expected string")
    stripped = value.strip()
    if not stripped and not allow_empty:
        raise ConfigValidationError(f"Invalid {field_name}: cannot be empty")
    if stripped.startswith("-"):
        raise ConfigValidationError(f"Invalid {field_name}='{value}': flag-like model names are forbidden")
def _validate_per_kind(field_name: str, value: Any, allow_empty: bool) -> None:
    if not isinstance(value, dict):
        raise ConfigValidationError(f"Invalid review.{field_name}")
    for kind, val in value.items():
        if kind not in REVIEW_KINDS:
            raise ConfigValidationError(f"Unknown review.{field_name} key '{kind}'")
        _validate_model_name(f"review.{field_name}.{kind}", val, allow_empty=allow_empty)
def validate_config_dict(cfg: dict[str, Any]) -> None:
    """Validate a merged configuration dictionary strictly against SPEC §3.1 constraints."""
    if cfg.get("routingProfile") not in ("quality", "economy"):
        raise ConfigValidationError(f"Invalid routingProfile='{cfg.get('routingProfile')}'")
    _require_on_off("walkthrough", cfg.get("walkthrough"))
    _require_on_off("glossary", cfg.get("glossary"))
    _require_int_range("mutationThreshold", cfg.get("mutationThreshold"), 0, 100)
    base_branch = cfg.get("baseBranch")
    if not isinstance(base_branch, str) or (base_branch and (not BASE_BRANCH_RE.fullmatch(base_branch) or ".." in base_branch)):
        raise ConfigValidationError(f"Invalid baseBranch='{base_branch}'")

    shield, evolution, budgets, review = cfg.get("shield"), cfg.get("evolution"), cfg.get("budgets"), cfg.get("review")
    if not isinstance(shield, dict) or not isinstance(shield.get("quietAutoWrapExtraBins"), list):
        raise ConfigValidationError("Invalid shield configuration")
    _require_on_off("shield.autoQuiet", shield.get("autoQuiet"))
    mcp = cfg.get("mcp")
    allow_tools = mcp.get("allowTools") if isinstance(mcp, dict) else None
    if not isinstance(allow_tools, list) or any(not isinstance(t, str) or not MCP_TOOL_NAME_RE.fullmatch(t) for t in allow_tools):
        raise ConfigValidationError("Invalid mcp.allowTools: expected a list of exact 'mcp__<server>__<tool>' names (no wildcards)")
    if not isinstance(evolution, dict):
        raise ConfigValidationError("Invalid evolution configuration")
    _require_on_off("evolution.enabled", evolution.get("enabled"))
    _require_int_range("evolution.windowMerges", evolution.get("windowMerges"), 1, 100)
    _require_int_range("evolution.staleRuleWindowMerges", evolution.get("staleRuleWindowMerges"), 1, 100)
    _require_int_range("evolution.hookLatencyWarnMs", evolution.get("hookLatencyWarnMs"), 10, 10000)
    if not isinstance(budgets, dict) or not isinstance(budgets.get("budgetExcludeGlobs"), list):
        raise ConfigValidationError("Invalid budgets.budgetExcludeGlobs")
    if not isinstance(review, dict):
        raise ConfigValidationError("Invalid review configuration")
    _require_int_range("review.maxReviewRounds", review.get("maxReviewRounds"), 1, 5)
    providers = review.get("providers")
    if not isinstance(providers, list) or not providers or any(p not in REVIEW_PROVIDERS for p in providers):
        raise ConfigValidationError("Invalid review.providers")
    if review.get("prAuditorMode") not in ("hybrid", "full"):
        raise ConfigValidationError(f"Invalid review.prAuditorMode='{review.get('prAuditorMode')}'")
    _validate_model_name("review.openrouterModel", review.get("openrouterModel"))
    _validate_per_kind("agyModels", review.get("agyModels"), allow_empty=False)
    _validate_per_kind("agyEfforts", review.get("agyEfforts"), allow_empty=False)
    _validate_per_kind("openrouterModels", review.get("openrouterModels"), allow_empty=True)
    _validate_per_kind("openrouterEfforts", review.get("openrouterEfforts"), allow_empty=False)
def resolve_review_model(review: Mapping[str, Any], provider: str, kind: str) -> str:
    """Return the effective model for provider/kind (per-kind OpenRouter model falls back to openrouterModel)."""
    if provider == "agy_cli":
        return str((review.get("agyModels") or {}).get(kind) or "").strip()
    if provider == "openrouter":
        return str((review.get("openrouterModels") or {}).get(kind) or review.get("openrouterModel") or "").strip()
    return ""
def compute_config_sha256(cfg_or_raw: Any) -> str:
    """Compute canonical SHA-256 over raw config bytes or canonicalized config dict."""
    if isinstance(cfg_or_raw, bytes):
        return hashlib.sha256(cfg_or_raw).hexdigest()
    if isinstance(cfg_or_raw, str):
        return hashlib.sha256(cfg_or_raw.encode("utf-8")).hexdigest()
    return hashlib.sha256(json.dumps(cfg_or_raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
def _load_base_file_config(main_project_root: Path) -> tuple[dict[str, Any], str]:
    cfg_path = main_project_root / ".harness" / "config.json"
    if not cfg_path.is_file():
        base = copy.deepcopy(DEFAULT_CONFIG)
        validate_config_dict(base)
        return base, compute_config_sha256(base)
    try:
        raw_bytes = cfg_path.read_bytes()
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ConfigValidationError(f"Failed to parse {cfg_path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ConfigValidationError(f"{cfg_path} root must be a JSON object")
    merged = _deep_merge(DEFAULT_CONFIG, parsed)
    validate_config_dict(merged)
    return merged, compute_config_sha256(raw_bytes)
def load_config(main_project_root: Path, cli_overrides: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> tuple[dict[str, Any], str]:
    """Load effective config applying precedence: CLI > env (downward-only rounds) > file > defaults."""
    cfg, config_sha = _load_base_file_config(main_project_root)
    env_map = os.environ if env is None else env
    for env_name, key in (("HARNESS_ROUTING_PROFILE", "routingProfile"), ("HARNESS_WALKTHROUGH", "walkthrough"),
                          ("HARNESS_GLOSSARY", "glossary"), ("HARNESS_BASE_BRANCH", "baseBranch")):
        if env_map.get(env_name, "").strip():
            cfg[key] = env_map[env_name].strip()
    rev = cfg["review"]
    if env_map.get("HARNESS_REVIEW_PROVIDERS", "").strip():
        rev["providers"] = [p.strip() for p in env_map["HARNESS_REVIEW_PROVIDERS"].split(",") if p.strip()]
    if env_map.get("HARNESS_OPENROUTER_MODEL", "").strip():
        rev["openrouterModel"] = env_map["HARNESS_OPENROUTER_MODEL"].strip()
    for prefix, key in PER_KIND_ENV:
        for kind, suffix in KIND_ENV_SUFFIX.items():
            val = env_map.get(prefix + suffix, "").strip()
            if val:
                rev[key][kind] = val
    if env_map.get("HARNESS_MAX_REVIEW_ROUNDS", "").strip():
        raw_r = env_map["HARNESS_MAX_REVIEW_ROUNDS"].strip()
        try:
            env_r = int(raw_r)
        except ValueError as exc:
            raise ConfigValidationError(f"Invalid HARNESS_MAX_REVIEW_ROUNDS='{raw_r}'") from exc
        _require_int_range("HARNESS_MAX_REVIEW_ROUNDS", env_r, 1, 5)
        rev["maxReviewRounds"] = min(rev["maxReviewRounds"], env_r)

    if cli_overrides:
        kind = str(cli_overrides.get("kind") or "pre-pr")
        if cli_overrides.get("provider"):
            rev["providers"] = [str(cli_overrides["provider"]).strip()]
        if cli_overrides.get("model"):
            m_str = str(cli_overrides["model"]).strip()
            _validate_model_name("cli.--model", m_str)
            prov = rev["providers"][0] if rev["providers"] else ""
            if prov == "agy_cli" and kind in REVIEW_KINDS:
                rev["agyModels"][kind] = m_str
            elif prov == "openrouter" and kind in REVIEW_KINDS:
                rev["openrouterModels"][kind] = m_str
        if cli_overrides.get("max_rounds") is not None:
            rev["maxReviewRounds"] = _require_int_range("cli.--max-rounds", cli_overrides["max_rounds"], 1, 5)
        if cli_overrides.get("threshold") is not None:
            cfg["mutationThreshold"] = _require_int_range("cli.--threshold", cli_overrides["threshold"], 0, 100)

    validate_config_dict(cfg)
    return cfg, config_sha
def is_provider_override(
    main_project_root: Path, cli_provider: Optional[str] = None, cli_model: Optional[str] = None,
    cli_max_rounds: Optional[int] = None, review_kind: str = "pre-pr", env: Optional[Mapping[str, str]] = None,
) -> tuple[bool, list[str]]:
    """Detect CLI/env deviations from base .harness/config.json requiring PreToolUse force_ask."""
    base_rev = _load_base_file_config(main_project_root)[0]["review"]
    env_map = os.environ if env is None else env
    reasons: list[str] = []
    env_provs = env_map.get("HARNESS_REVIEW_PROVIDERS", "").strip()
    if env_provs and [p.strip() for p in env_provs.split(",") if p.strip()] != base_rev["providers"]:
        reasons.append("HARNESS_REVIEW_PROVIDERS")
    env_or = env_map.get("HARNESS_OPENROUTER_MODEL", "").strip()
    if env_or and env_or != str(base_rev["openrouterModel"]).strip():
        reasons.append("HARNESS_OPENROUTER_MODEL")
    suffix = KIND_ENV_SUFFIX.get(review_kind, "")
    for prefix, key in PER_KIND_ENV:
        val = env_map.get(prefix + suffix, "").strip() if suffix else ""
        if val and val != str((base_rev.get(key) or {}).get(review_kind) or "").strip():
            reasons.append(prefix + suffix)
    if cli_provider and [cli_provider.strip()] != base_rev["providers"]:
        reasons.append("--provider")
    if cli_model:
        t_prov = (cli_provider or base_rev["providers"][0]).strip()
        if cli_model.strip() != resolve_review_model(base_rev, t_prov, review_kind):
            reasons.append("--model")
    eff_cap = base_rev["maxReviewRounds"]
    if env_map.get("HARNESS_MAX_REVIEW_ROUNDS", "").strip().isdigit():
        eff_cap = min(eff_cap, int(env_map["HARNESS_MAX_REVIEW_ROUNDS"].strip()))
    if cli_max_rounds is not None and cli_max_rounds > eff_cap:
        reasons.append("--max-rounds")
    return bool(reasons), reasons
def is_budget_excluded(rel_path: str, config: Mapping[str, Any]) -> bool:
    """Match budgetExcludeGlobs against full repository-root-relative path (never basename-only)."""
    norm = normalize_rel_path(rel_path)
    globs = config.get("budgets", {}).get("budgetExcludeGlobs", [])
    return any(fnmatch.fnmatchcase(norm, normalize_rel_path(str(pat))) for pat in globs)
def load_secrets_env(main_project_root: Path) -> dict[str, str]:
    """Read .harness/secrets.env strictly into process memory without mutating os.environ."""
    secrets_path = main_project_root / ".harness" / "secrets.env"
    if not secrets_path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in secrets_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" in line:
            key, val = [part.strip() for part in line.split("=", 1)]
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                values[key] = val
    return values
PLUGIN_NAME = "alps-cc-harness"
def _is_self_host_manifest(directory: Path) -> bool:
    manifest = directory / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        return False
    try:
        return json.loads(manifest.read_text(encoding="utf-8")).get("name") == PLUGIN_NAME
    except Exception:
        return False
def _within(parent: Path, child: Path) -> bool:
    try:
        return os.path.commonpath([str(parent), str(child)]) == str(parent)
    except ValueError:
        return False
def validate_install_scope(
    plugin_root: Path, workspace: Path, main_project_root: Path, git_common_dir: Optional[Path],
    plugin_git_common_dir: Optional[Path] = None, plugin_worktree_top: Optional[Path] = None,
) -> tuple[bool, str, str]:
    """Classify a Claude Code plugin install: marketplace/--plugin-dir install, self-host root, or self-host worktree."""
    real_plugin, real_ws, real_main = plugin_root.resolve(), workspace.resolve(), main_project_root.resolve()
    if not _is_self_host_manifest(real_plugin):
        return False, "invalid", f"Plugin root lacks .claude-plugin/plugin.json named {PLUGIN_NAME}"
    if real_plugin == real_main:
        return True, "self_host_root", "Self-hosting root repository mode"
    if (
        git_common_dir is not None and plugin_git_common_dir is not None
        and plugin_git_common_dir.resolve() == git_common_dir.resolve()
        and plugin_worktree_top is not None and real_plugin == plugin_worktree_top.resolve()
    ):
        return True, "self_host_worktree", "Self-hosting linked worktree mode"
    if _within(real_plugin, real_ws):
        return False, "invalid", "Workspace is inside the plugin install directory; open the target project instead"
    return True, "plugin_install", "Claude Code plugin install (CLAUDE_PLUGIN_ROOT) serving CLAUDE_PROJECT_DIR"
def provider_readiness(
    main_project_root: Path, config: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None, review_kind: str = "pre-pr",
) -> dict[str, dict[str, Any]]:
    """Inspect readiness of agy_cli and openrouter without leaking secret values."""
    cfg = DEFAULT_CONFIG if config is None else config
    rev = cfg["review"]
    env_map = os.environ if env is None else env
    agy_bin = shutil.which("agy", path=env_map.get("PATH", os.environ.get("PATH", "")))
    agy_ready, agy_reason = bool(agy_bin), ("agy_binary_found" if agy_bin else "agy binary not found on PATH")
    caps_path = main_project_root / ".harness" / "state" / "runtime-capabilities.json"
    if agy_ready and caps_path.is_file():
        try:
            caps = json.loads(caps_path.read_text(encoding="utf-8"))
            if isinstance(caps, dict) and caps.get("agyCliSupported") is False:
                agy_ready, agy_reason = False, "agyCliSupported is false in runtime-capabilities.json"
        except Exception:
            agy_ready, agy_reason = False, "runtime-capabilities.json unreadable"
    secrets = load_secrets_env(main_project_root)
    has_or = bool((secrets.get("OPENROUTER_API_KEY") or env_map.get("OPENROUTER_API_KEY") or "").strip())
    return {
        "agy_cli": {
            "ready": agy_ready, "model": resolve_review_model(rev, "agy_cli", review_kind),
            "effort": str((rev.get("agyEfforts") or {}).get(review_kind) or ""), "reason": agy_reason,
            **({"binary": agy_bin} if agy_bin else {}),
        },
        "openrouter": {
            "ready": has_or, "model": resolve_review_model(rev, "openrouter", review_kind),
            "effort": str((rev.get("openrouterEfforts") or {}).get(review_kind) or ""),
            "reason": "api_key_present" if has_or else "OPENROUTER_API_KEY missing in .harness/secrets.env and environment",
        },
    }
