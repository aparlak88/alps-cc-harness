# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def classify_ui_files(file_paths: list[str]) -> dict[str, Any]:
    """Classify changed repository paths into Web UI, Native UI, or non-UI files."""
    web_files: set[str] = set()
    native_files: set[str] = set()
    ignored_prefixes = (
        "docs/",
        "tests/",
        "test/",
        ".harness/",
        ".impeccable/",
        ".superpowers/",
        "medium-kit/",
        ".github/",
        ".agent/",
        ".agents/",
    )

    for raw in file_paths:
        norm = raw.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm or norm.startswith(ignored_prefixes):
            continue
        base = os.path.basename(norm)
        if UI_TEST_FILE_RE.search(base):
            continue

        lower = norm.lower()
        base_lower = base.lower()
        parts = [p for p in norm.split("/") if p]
        lower_parts = {p.lower() for p in parts[:-1]}

        if any(lower.endswith(ext) for ext in WEB_UI_EXTENSIONS):
            web_files.add(norm)
        elif (
            lower.endswith(".xaml")
            or (
                lower.endswith(".swift")
                and (
                    bool(lower_parts & {"features", "presentation", "views", "ui", "screens"})
                    or base_lower.endswith("view.swift")
                    or base_lower.endswith("screen.swift")
                )
            )
            or (
                lower.endswith(".kt")
                and (
                    bool(lower_parts & {"features", "presentation", "ui", "compose", "screens"})
                    or base_lower.endswith("screen.kt")
                    or base_lower.endswith("view.kt")
                )
            )
            or bool(ANDROID_RES_LAYOUT_RE.search(norm))
        ):
            native_files.add(norm)

    sorted_web = sorted(web_files)
    sorted_native = sorted(native_files)
    sorted_all = sorted(web_files | native_files)
    return {
        "webFiles": sorted_web,
        "nativeFiles": sorted_native,
        "allUiFiles": sorted_all,
        "hasUiChanges": bool(sorted_web or sorted_native),
    }


def _resolve_executable_detect_cmd(candidate_raw: str) -> list[str]:
    """Build a command prefix ending in ``detect`` for an executable binary or launcher path."""
    if not candidate_raw:
        return []
    expanded = os.path.expanduser(candidate_raw)
    if os.path.sep in expanded or (os.altsep and os.altsep in expanded) or expanded.startswith("."):
        p = Path(expanded)
        if p.is_file() and os.access(p, os.X_OK):
            return [str(p), "detect"]
        return []
    which = shutil.which(expanded)
    return [which, "detect"] if which else []


def detect_impeccable(
    workspace: Path,
    config_dir: Optional[Path] = None,
    home_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Detect Impeccable skill and CLI detector availability with strict test isolation."""
    if os.environ.get("HARNESS_DISABLE_IMPECCABLE") == "1":
        return {"installed": False, "projectConfigured": False, "skillPath": "", "detectorCmd": []}

    project_configured = (
        (workspace / ".impeccable").is_dir()
        or (workspace / "DESIGN.md").is_file()
        or (workspace / "PRODUCT.md").is_file()
    )

    explicit_cfg = (config_dir is not None) or bool(os.environ.get("HARNESS_CONFIG_DIR", "").strip())
    cfg_dir = config_dir or Path(os.environ.get("HARNESS_CONFIG_DIR") or (Path.home() / ".claude"))
    raw_home_env = os.environ.get("HARNESS_HOME_DIR", "").strip()
    if raw_home_env:
        eff_home: Optional[Path] = Path(os.path.expanduser(raw_home_env))
    elif home_dir is not None:
        eff_home = home_dir
    elif explicit_cfg:
        eff_home = None
    else:
        eff_home = Path.home()

    skill_candidates: list[Path] = []
    explicit_skill = os.environ.get("HARNESS_IMPECCABLE_SKILL_DIR", "").strip()
    if explicit_skill:
        skill_candidates.append(Path(os.path.expanduser(explicit_skill)))
    skill_candidates.extend(
        [
            workspace / ".claude" / "skills" / "impeccable",
            cfg_dir / "skills" / "impeccable",
        ]
    )

    skill_path = ""
    matched_skill_dir: Optional[Path] = None
    for sdir in skill_candidates:
        if (sdir / "SKILL.md").is_file():
            skill_path = str(sdir)
            matched_skill_dir = sdir
            break

    detector_cmd: list[str] = []
    explicit_bin = os.environ.get("HARNESS_IMPECCABLE_BIN", "").strip()
    if not explicit_bin and not explicit_cfg:
        explicit_bin = os.environ.get("IMPECCABLE_BIN", "").strip()

    if explicit_bin:
        detector_cmd = _resolve_executable_detect_cmd(explicit_bin)

    # Prefer trusted global/user launchers before the workspace-local .claude/skills script so a PR
    # branch cannot shadow the machine's Impeccable detector with an in-repo stub.
    trusted_launchers: list[Path] = [cfg_dir / "skills" / "impeccable" / "scripts" / "impeccable"]
    if eff_home is not None:
        trusted_launchers.append(eff_home / ".impeccable" / "bin" / "impeccable")
    if not detector_cmd:
        for tlauncher in trusted_launchers:
            if tlauncher.is_file() and os.access(tlauncher, os.X_OK):
                detector_cmd = [str(tlauncher), "detect"]
                break

    if not detector_cmd and not explicit_cfg:
        which_imp = shutil.which("impeccable")
        if which_imp:
            detector_cmd = [which_imp, "detect"]

    if not detector_cmd and matched_skill_dir is not None:
        launcher = matched_skill_dir / "scripts" / "impeccable"
        if launcher.is_file() and os.access(launcher, os.X_OK):
            detector_cmd = [str(launcher), "detect"]

    installed = bool(skill_path or detector_cmd)
    return {
        "installed": installed,
        "projectConfigured": project_configured,
        "skillPath": skill_path,
        "detectorCmd": detector_cmd,
    }


def _collect_branch_diff_files(
    workspace: Path,
    target_ref: str = "HEAD",
    include_deleted: bool = False,
) -> list[str]:
    """Return changed file paths relative to base branch merge-base."""
    base = _resolve_base_branch(workspace)
    if not base or get_head_oid(workspace) == "UNBORN":
        return []
    mb_res = _run_git(workspace, ["merge-base", base, target_ref])
    merge_base = mb_res.stdout.strip() if mb_res.returncode == 0 else base
    git_args = ["diff", "--name-only"]
    if not include_deleted:
        git_args.append("--diff-filter=ACMR")
    git_args.append(f"{merge_base}..{target_ref}")
    diff_res = _run_git(workspace, git_args)
    if diff_res.returncode != 0:
        return []
    return [line.strip() for line in diff_res.stdout.splitlines() if line.strip()]


def requires_ui_stamp(
    workspace: Path,
    diff_files: Optional[list[str]] = None,
    config_dir: Optional[Path] = None,
) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Return ``(required, ui_info, impeccable_info)`` under dual-condition UI gate activation."""
    files = diff_files if diff_files is not None else _collect_branch_diff_files(workspace, "HEAD")
    ui_info = classify_ui_files(files)
    imp = detect_impeccable(workspace, config_dir=config_dir)
    return bool(ui_info["hasUiChanges"] and imp["installed"]), ui_info, imp


def run_impeccable_detect(
    workspace: Path,
    web_rel_paths: list[str],
    detector_cmd: list[str],
) -> tuple[int, str, int]:
    """Execute deterministic Impeccable CLI detector on existing Web UI files with safe env."""
    existing = [p for p in web_rel_paths if (workspace / p).is_file()]
    if not existing:
        return 0, "[]", 0

    safe_args = [f"./{p}" if p.startswith("-") else p for p in existing]
    cmd = [*detector_cmd, "--json", *safe_args]
    env = dict(os.environ)
    env.update(IMPECCABLE_SAFE_ENV)
    timeout_sec = max(5, int(os.environ.get("HARNESS_IMPECCABLE_TIMEOUT_SEC", "30")))

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workspace),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return 1, f"detector timed out after {timeout_sec}s", 0
    except OSError as exc:
        return 1, str(exc), 0

    if proc.returncode == 0:
        return 0, proc.stdout.strip(), 0

    if proc.returncode == 2:
        items: list[Any] = []
        raw_out = (proc.stdout or "").strip()
        if raw_out:
            try:
                parsed = json.loads(raw_out)
                if isinstance(parsed, list):
                    items = parsed
                elif isinstance(parsed, dict):
                    cand = parsed.get("findings") if isinstance(parsed.get("findings"), list) else parsed.get("results")
                    if isinstance(cand, list):
                        items = cand
            except Exception:
                pass
        count = max(1, len(items))
        summaries: list[str] = []
        for item in items[:3]:
            if isinstance(item, dict):
                rule = str(item.get("rule") or item.get("id") or item.get("ruleId") or "finding")
                fpath = str(item.get("file") or item.get("path") or "")
                summaries.append(f"{rule}@{fpath}" if fpath else rule)
            else:
                summaries.append(str(item)[:80])
        summary_text = "; ".join(summaries) if summaries else (raw_out[:240] or "anti-pattern findings reported")
        return 2, summary_text, count

    err_msg = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:400]
    return 1, err_msg, 0


def ui_stamp_register(
    workspace: Path,
    verdict: str,
    p0: int,
    p1: int,
    explicit_targets: Optional[list[str]] = None,
    config_dir: Optional[Path] = None,
) -> tuple[bool, str, int]:
    """Validate Web/Native UI gates and write ``ui-pass.json`` bound to current ``codeTreeSha``."""
    if verdict not in ("PASS", "FAIL"):
        return False, f"Error: ui --verdict must be PASS or FAIL (got '{verdict}')", 1
    if p0 < 0 or p1 < 0:
        return False, "Error: ui --p0 and --p1 must be non-negative integers", 1
    if verdict == "PASS" and (p0 != 0 or p1 != 0):
        return False, f"Error: ui stamp cannot record PASS when p0Count ({p0}) or p1Count ({p1}) is non-zero", 1

    branch_files = _collect_branch_diff_files(workspace, "HEAD")
    if explicit_targets:
        norm_targets: list[str] = []
        for raw_t in explicit_targets:
            nt = raw_t.strip()
            while nt.startswith("./"):
                nt = nt[2:]
            if nt:
                norm_targets.append(nt)
        candidates = list(dict.fromkeys([*branch_files, *norm_targets])) if verdict == "PASS" else norm_targets
    else:
        candidates = branch_files

    ui_info = classify_ui_files(candidates)
    scanned_web: list[str] = []

    if verdict == "PASS":
        existing_web = [f for f in ui_info["webFiles"] if (workspace / f).is_file()]
        if existing_web:
            imp = detect_impeccable(workspace, config_dir=config_dir)
            if not imp["detectorCmd"]:
                return (
                    False,
                    "Error: ui stamp requires an executable Impeccable detector to scan Web UI files, but none was found. Install Impeccable ('npx impeccable install --scope=global') or set HARNESS_IMPECCABLE_BIN.",
                    1,
                )
            rc, summary, count = run_impeccable_detect(workspace, existing_web, imp["detectorCmd"])
            if rc == 2:
                return (
                    False,
                    f"Error: ui stamp rejected by deterministic Impeccable detector ({count} finding(s)): {summary}",
                    2,
                )
            if rc != 0:
                return False, f"Error: ui stamp failed due to Impeccable detector error: {summary}", 1
            scanned_web = existing_web

    state_dir = get_state_dir(workspace)
    payload = {
        "verdict": verdict,
        "codeTreeSha": compute_code_tree_sha(workspace),
        "p0Count": p0,
        "p1Count": p1,
        # PASS rejects rc == 2 above; FAIL records pre-scan status as 0 findings.
        "detectorFindings": 0,
        "scannedWebFiles": scanned_web,
        "auditedNativeFiles": ui_info["nativeFiles"],
        "timestamp": utc_now_iso(),
    }
    atomic_write_json(state_dir, "ui-pass.json", payload)
    return True, "", 0


REVIEW_AGY_UNAVAILABLE_EXIT = 42
REVIEW_CIRCUIT_BREAKER_EXIT = 43
DEFAULT_REVIEW_TIMEOUT_SEC = 300
MAX_PRE_PR_REVIEW_ROUNDS = 2
MAX_PRE_PR_CONSECUTIVE_ERRORS = 3
PROTECTED_HARNESS_STATE_FILES = frozenset(
    (
        "pr-review-pass.json",
        "pre-pr-review.json",
        "pre-pr-review.md",
        "pre-pr-review-round-1.md",
        "pre-pr-review-round-2.md",
        "pre-pr-diff.patch",
        "pre-pr-fix-diff.patch",
        "track.json",
        "ui-pass.json",
        "pr-audit-pending.json",
        "mutation.json",
        "mutation-rounds.json",
    )
)
VALID_TRACK_CLASSES = frozenset(
    ("quick_fix", "bug_investigation", "small_change", "full_project", "pr_review", "entropy_sweep")
)
VALID_PR_REVIEW_PROVIDERS = frozenset(("agy-cli", "openrouter", "manual"))
# Default agy -p model/effort for every review; each review overrides them with its own
# HARNESS_AGY_MODEL_<KIND> / HARNESS_AGY_EFFORT_<KIND> key (process env, else the project settings ``env`` blocks).
AGY_DEFAULT_MODEL = "gemini-4-neon-medium"
AGY_DEFAULT_EFFORT = "medium"
# OpenRouter default model; ``HARNESS_OPENROUTER_MODEL`` (all reviews) and ``HARNESS_OPENROUTER_MODEL_<KIND>`` override it.
OPENROUTER_DEFAULT_MODEL = "meta/muse-ember-1.1:free"
# Review provider priority (``HARNESS_REVIEW_PROVIDER_ORDER``, comma-separated): the first entry runs by default and
# the next one is offered on ``exit 42``. Settings ``env`` keys also accept generic ``HARNESS_AGY_MODEL`` / ``HARNESS_AGY_EFFORT``.
REVIEW_PROVIDER_ORDER_ENV = "HARNESS_REVIEW_PROVIDER_ORDER"
REVIEW_PROVIDERS = ("agy", "openrouter")
DEFAULT_REVIEW_PROVIDER_ORDER = REVIEW_PROVIDERS
REVIEW_PROFILES: dict[str, dict[str, str]] = {
    "spec-plan": {
        "agyModel": AGY_DEFAULT_MODEL,
        "agyEffort": AGY_DEFAULT_EFFORT,
        "agyModelEnv": "HARNESS_AGY_MODEL_SPEC_PLAN",
        "agyEffortEnv": "HARNESS_AGY_EFFORT_SPEC_PLAN",
        "openrouterEnv": "HARNESS_OPENROUTER_MODEL_SPEC_PLAN",
        "openrouterEffort": "medium",
        "stateFile": "spec-plan-review.json",
        "reportFile": "spec-plan-review.md",
    },
    "pre-pr": {
        "agyModel": AGY_DEFAULT_MODEL,
        "agyEffort": AGY_DEFAULT_EFFORT,
        "agyModelEnv": "HARNESS_AGY_MODEL_PRE_PR",
        "agyEffortEnv": "HARNESS_AGY_EFFORT_PRE_PR",
        "openrouterEnv": "HARNESS_OPENROUTER_MODEL_PRE_PR",
        "openrouterEffort": "high",
        "stateFile": "pre-pr-review.json",
        "reportFile": "pre-pr-review.md",
    },
    "tdd": {
        "agyModel": AGY_DEFAULT_MODEL,
        "agyEffort": AGY_DEFAULT_EFFORT,
        "agyModelEnv": "HARNESS_AGY_MODEL_TDD",
        "agyEffortEnv": "HARNESS_AGY_EFFORT_TDD",
        "openrouterEnv": "HARNESS_OPENROUTER_MODEL_TDD",
        "openrouterEffort": "high",
        "stateFile": "tdd-review.json",
        "reportFile": "tdd-review.md",
    },
}
TDD_EXEMPT_PREFIXES = ("docs/", "assets/", "medium-kit/", ".impeccable/", ".superpowers/", ".harness/", ".claude/")
TDD_EXEMPT_FILENAMES = frozenset(
    ("README.md", "PRODUCT.md", "DESIGN.md", "CHANGELOG.md", "LICENSE", ".gitignore")
)
TDD_EXEMPT_EXTENSIONS = frozenset((".md", ".png", ".jpg", ".jpeg", ".svg", ".webp", ".pdf"))
VALID_TDD_PROVIDERS = frozenset(("agy-cli", "openrouter", "subagent"))
VERDICT_JSON_RE = re.compile(r"VERDICT_JSON\s*:\s*(\{[^\n]*\})")
REVIEW_SCRUB_ENV_KEYS = frozenset(
    (
        "CLAUDECODE",
        "TYPESAFE_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "STRIPE_SECRET_KEY",
        "STRIPE_API_KEY",
    )
)
SECRET_REDACT_RE = re.compile(
    r"(?:ts_live_[A-Za-z0-9_-]{8,}|(?:sk|rk)(?:_live)?-[A-Za-z0-9_-]{8,}|(?:sk|rk)_live_[A-Za-z0-9_-]{8,}|gh[pors]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{12,}|AIza[0-9A-Za-z_-]{16,}|Bearer\s+[A-Za-z0-9._+/=-]{8,})",
    re.IGNORECASE,
)


def _normalize_rel_path(raw: str) -> str:
    """Strip leading ``./`` prefixes without corrupting dotfiles or dot-directories."""
    norm = str(raw or "").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _atomic_write_text(target_dir: Path, filename: str, content: str) -> Path:
    """Atomically write text to ``target_dir/filename`` via temp file + ``os.replace`` without following symlinks."""
    if target_dir.is_symlink():
        raise OSError(f"Refusing to write into symlink directory: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    if not content.endswith("\n"):
        content += "\n"
    tmp_path = target_dir / f".{filename}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, target_dir / filename)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return target_dir / filename


def requires_tdd_stamp(workspace: Path, diff_files: Optional[list[str]] = None) -> tuple[bool, list[str]]:
    """Return ``(required, code_files)`` when branch diff modifies or deletes non-documentation code or script files."""
    files = _collect_branch_diff_files(workspace, include_deleted=True) if diff_files is None else list(diff_files)
    code_files: list[str] = []
    for raw_f in files:
        norm = _normalize_rel_path(raw_f)
        if not norm:
            continue
        if any(norm.startswith(pref) for pref in TDD_EXEMPT_PREFIXES):
            continue
        base = os.path.basename(norm)
        if base in TDD_EXEMPT_FILENAMES:
            continue
        _, ext = os.path.splitext(base.lower())
        if ext in TDD_EXEMPT_EXTENSIONS:
            continue
        code_files.append(norm)
    return len(code_files) > 0, code_files
