# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

import urllib.error
import urllib.request


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so the OpenRouter Bearer key is never re-sent to a ``Location`` target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def _run_git_diff_safe(workspace: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run ``git -C workspace ...`` decoding non-UTF8 diff hunks safely with replacement."""
    cmd = ["git", "-C", str(workspace), *args]
    timeout_sec = max(1, int(os.environ.get("HARNESS_GIT_TIMEOUT_SEC", "15")))
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args=cmd, returncode=124, stdout="", stderr="git timed out")


def _materialize_pre_pr_diff_patch(
    workspace: Path,
    diff_range: str,
    state_dir: Path,
    filename: str,
) -> tuple[Optional[Path], str]:
    """Materialize ``git diff --name-status``, a per-file line-offset index, and unified ``git diff`` (fail-closed)."""
    ns_res = _run_git_diff_safe(workspace, ["-c", "core.quotePath=true", "diff", "--name-status", diff_range])
    if ns_res.returncode != 0:
        return None, f"git diff --name-status failed for '{diff_range}' (exit {ns_res.returncode})"
    diff_res = _run_git_diff_safe(workspace, ["-c", "core.quotePath=true", "diff", diff_range])
    if diff_res.returncode != 0:
        return None, f"git diff failed for '{diff_range}' (exit {diff_res.returncode})"
    ns_body = ns_res.stdout.strip()
    diff_body = diff_res.stdout or "(empty diff)\n"

    diff_lines = diff_body.splitlines()
    raw_sections: list[tuple[str, int, int, int, int]] = []
    cur_label = ""
    cur_start = 0
    cur_add = 0
    cur_del = 0
    for idx, line in enumerate(diff_lines, start=1):
        if line.startswith("diff --git "):
            if cur_label:
                raw_sections.append((cur_label, cur_start, idx - 1, cur_add, cur_del))
            parts = line.split(" b/", 1)
            cur_label = parts[1].strip() if len(parts) == 2 else line[len("diff --git ") :].strip()
            cur_start = idx
            cur_add = 0
            cur_del = 0
        elif cur_label:
            if line.startswith("+") and not line.startswith("+++"):
                cur_add += 1
            elif line.startswith("-") and not line.startswith("---"):
                cur_del += 1
    if cur_label:
        raw_sections.append((cur_label, cur_start, len(diff_lines), cur_add, cur_del))

    header_lines = [
        f"# Diff Range: {diff_range}",
        "# Changed Files (--name-status):",
        *(ns_body.splitlines() if ns_body else ["(none)"]),
        "",
        "# Diff File Line Index (jump directly by StartLine..EndLine instead of sequential paging):",
    ]
    base_offset = len(header_lines) + (len(raw_sections) if raw_sections else 1) + 2
    if raw_sections:
        index_lines = [
            f"L{s + base_offset}-L{e + base_offset} (+{a}/-{d}): {lbl}"
            for lbl, s, e, a, d in raw_sections
        ]
    else:
        index_lines = ["(no file sections)"]
    full_lines = [*header_lines, *index_lines, "", "# Unified Diff:", *diff_lines]
    return _atomic_write_text(state_dir, filename, "\n".join(full_lines) + "\n"), ""


OPENROUTER_MAX_PROMPT_BYTES = 400_000
OPENROUTER_NO_TOOLS_NOTE = "You have no tool or filesystem access: every file you must review is inlined below in full.\n"


INLINE_SECRET_NAME_GLOBS = (
    ".env*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "id_ed25519*",
    ".npmrc",
    "*credentials*",
    "*.p12",
    "*.pfx",
)


_INLINE_OVERSIZE_SCOPE = threading.local()


@contextlib.contextmanager
def inline_oversize_scope() -> Iterator[list[str]]:
    """Collect labels of files ``_inline_review_files`` skipped for size while building one prompt (per thread)."""
    prev = getattr(_INLINE_OVERSIZE_SCOPE, "hits", None)
    hits: list[str] = []
    _INLINE_OVERSIZE_SCOPE.hits = hits
    try:
        yield hits
    finally:
        _INLINE_OVERSIZE_SCOPE.hits = prev


def _inline_review_file_body(workspace_real: str, fp: Path) -> tuple[str, bool]:
    """Return ``(text or (skipped: ...) placeholder, oversized)`` for one file; never reads outside the workspace."""
    real = os.path.realpath(str(fp))
    if real != workspace_real and not real.startswith(workspace_real.rstrip(os.sep) + os.sep):
        return "(skipped: outside workspace)\n", False
    # Check the given (possibly symlink) name and the resolved name: a `.env` link to an innocent file stays out too.
    names = {os.path.basename(str(fp)).lower(), os.path.basename(real).lower()}
    if any(fnmatch.fnmatchcase(name, pat) for name in names for pat in INLINE_SECRET_NAME_GLOBS):
        return "(skipped: secret-like file)\n", False
    try:
        if not os.path.isfile(real):
            return "(file not present in the working tree)\n", False
        size = os.path.getsize(real)
        if size > OPENROUTER_MAX_PROMPT_BYTES:
            return f"(skipped: oversized file, {size} bytes, over the {OPENROUTER_MAX_PROMPT_BYTES}-byte inline cap)\n", True
        with open(real, "rb") as fh:
            data = fh.read(OPENROUTER_MAX_PROMPT_BYTES + 1)
    except OSError:
        return "(file not present in the working tree)\n", False
    if b"\x00" in data[:8192]:
        return "(skipped: binary file)\n", False
    return SECRET_REDACT_RE.sub("[REDACTED]", data.decode("utf-8", errors="replace")), False


def _inline_review_files(workspace: Path, paths: list[Any]) -> str:
    """Return the full text of ``paths`` (workspace-relative or absolute) as labelled blocks for a tool-less reviewer.

    The prompt leaves the machine, so only regular text files inside the workspace are inlined: files outside it,
    secret-like names, binaries and oversized files become placeholders, and token-shaped secrets are redacted.
    Oversized labels are also recorded in the active ``inline_oversize_scope`` so the caller can fail closed.
    """
    workspace_real = os.path.realpath(str(workspace))
    blocks: list[str] = []
    for raw in paths:
        fp = raw if isinstance(raw, Path) else workspace / str(raw)
        label = str(raw)
        body, oversized = _inline_review_file_body(workspace_real, fp)
        hits = getattr(_INLINE_OVERSIZE_SCOPE, "hits", None)
        if oversized and hits is not None:
            hits.append(label)
        if not body.endswith("\n"):
            body += "\n"
        blocks.append(f"=== FILE: {label} ===\n{body}=== END FILE: {label} ===\n")
    return "\n" + "".join(blocks) if blocks else "\n(no files to inline)\n"


def _format_prompt_path_list(label: str, items: list[str], limit: int = 50) -> str:
    """Format a bounded bullet list of relative paths for CLI prompts."""
    if not items:
        return ""
    shown = items[:limit]
    lines = [f"{label}:"] + [f"- {item}" for item in shown]
    if len(items) > limit:
        lines.append(f"- ... (+{len(items) - limit} more; see diff patch)")
    return "\n".join(lines) + "\n"


def _build_pre_pr_review_prompt(
    workspace: Path,
    round_num: int,
    targets: Optional[list[str]] = None,
    plan: str = "",
    allowed_files: Optional[list[str]] = None,
    diff_patch_path: Optional[Path] = None,
    round1_report_path: Optional[Path] = None,
    fix_diff_patch_path: Optional[Path] = None,
    inline: bool = False,
    post_pass_regression: bool = False,
) -> str:
    """Build a read-only Round 1 Full or Round 2 Regression Pre-PR review prompt.

    ``post_pass_regression`` (v1.0.6): a previous PASS exists and production files changed since; the
    review is regression-only over that diff (``round1_report_path`` is the earlier PASS report).

    ``inline`` (OpenRouter) embeds the diff patches and Round 1 report instead of asking for tool reads.
    """
    clean_targets = [_normalize_rel_path(t) for t in (targets or []) if _normalize_rel_path(t)]
    clean_allowed = [_normalize_rel_path(f) for f in (allowed_files or []) if _normalize_rel_path(f)]
    clean_plan = _normalize_rel_path(plan)

    plan_line = f"Plan file: {clean_plan}\n" if clean_plan else ""
    allowed_block = _format_prompt_path_list("Allowed files scope lock", clean_allowed)
    target_block = _format_prompt_path_list("Focus targets", clean_targets)
    patch_str = str(diff_patch_path) if diff_patch_path else "(not generated)"

    verdict_footer = (
        "Report concrete file:line findings grouped by Critical, Important, and Minor.\n"
        "End your response with a single final line in exact JSON format:\n"
        'VERDICT_JSON: {"verdict":"PASS"|"FAIL","criticalCount":<int>,"importantCount":<int>,"summary":"<one sentence>"}\n'
        "(Use verdict PASS only when criticalCount == 0 and importantCount == 0.)\n"
    )

    if round_num >= 2 or post_pass_regression:
        r1_str = str(round1_report_path) if round1_report_path else "(round 1 report unavailable)"
        fix_str = str(fix_diff_patch_path) if fix_diff_patch_path else "(fix diff unavailable)"
        if post_pass_regression:
            header = (
                "You are performing a read-only Unified Pre-PR Review in REGRESSION-ONLY MODE "
                f"(re-approval after an earlier PASS, round {round_num} of 2). The rest of the branch was already approved.\n"
            )
            report_line = f"Earlier PASS report (context): {r1_str}\n"
            fix_line = f"Diff since the previously approved head (the ONLY unreviewed change; Read this first): {fix_str}\n"
            closure = "1. Baseline: the branch was approved at an earlier head; only the diff since then is under review. There is no Round 1 finding list to close.\n"
        else:
            header = "You are performing a read-only Unified Pre-PR Review in REGRESSION-ONLY MODE (Round 2 of 2).\n"
            report_line = f"Round 1 findings report (Read this first): {r1_str}\n"
            fix_line = f"Fix diff since Round 1 (Read this first): {fix_str}\n"
            closure = "1. Closure Check: Verify whether every Critical and Important blocking finding from Round 1 is resolved.\n"
        return (
            header
            + f"Workspace: {workspace}\n"
            f"{plan_line}"
            f"{allowed_block}"
            f"{target_block}"
            f"{report_line}"
            f"{fix_line}"
            f"Full branch diff for context (Read only if needed): {patch_str}\n\n"
            + (
                OPENROUTER_NO_TOOLS_NOTE
                if inline
                else (
                    "Use your read-only tools (Read, Grep, Glob) to inspect the earlier report, the diff since then, and touched files.\n"
                    if post_pass_regression
                    else "Use your read-only tools (Read, Grep, Glob) to inspect the Round 1 report, the fix diff, and touched files.\n"
                )
            )
            +
            "Evaluate STRICTLY under Regression-Only rules:\n"
            + closure +
            "2. Fix Regression Check: Verify whether the fix diff introduces any NEW Critical or Important security, correctness, scope (`allowedFiles`), or test-regression defect.\n"
            "3. STRICTLY PROHIBITED: Do NOT invent new style preferences, speculative abstractions, or unrelated edge-case test requests on untouched code.\n\n"
            f"{verdict_footer}"
            + (
                _inline_review_files(workspace, [p for p in (round1_report_path, fix_diff_patch_path, diff_patch_path) if p])
                if inline
                else ""
            )
        )

    need_tdd, branch_code_files = requires_tdd_stamp(workspace)
    if need_tdd:
        code_scope = _format_prompt_path_list("Changed code/script files requiring TDD coverage", branch_code_files, limit=40)
        tdd_section = (
            "4. TDD Behavioral Rigor: Inspect changed production files and tests for real observable behavior "
            "(reject tautological mock-echo assertions), edge cases/fail-closed guards, mutation resistance, "
            "and deterministic concurrency synchronization (no sleep-based timing).\n"
            f"{code_scope}"
        )
    else:
        tdd_section = (
            "4. TDD Behavioral Rigor: N/A (docs-only or exempt diff — mark TDD N/A and do NOT fail for missing code tests).\n"
        )

    return (
        "You are performing a read-only Unified Pre-PR Review in FULL AUDIT MODE (Round 1 of 2).\n"
        f"Workspace: {workspace}\n"
        f"{plan_line}"
        f"{allowed_block}"
        f"{target_block}"
        f"Branch diff patch (Read lines 1-80 first for `# Changed Files` and `# Diff File Line Index`, then Read runtime/security/contract sections directly by line offset instead of paging sequentially through large deleted blocks): {patch_str}\n\n"
        + (
            OPENROUTER_NO_TOOLS_NOTE
            if inline
            else "Use your read-only tools (Read, Grep, Glob) to inspect the branch diff patch and changed workspace files.\n"
        )
        +
        "Audit all 4 dimensions in a single pass:\n"
        "1. Intent, Scope Lock & YAGNI / Rule of Three: Verify changes align with the plan/intent, stay within allowedFiles (if specified), and avoid speculative bloat.\n"
        "2. Domain Canon & Clean Architecture: Check docs/canon/ alignment (if present), Clean Architecture boundaries, English `REMEDIATION:` architectural fitness rule guidance where applicable, "
        "and end-of-doc Glossary (`## Teknik Terimler Sözlüğü` or `## Technical Glossary`) ONLY on modified `README.md` and `docs/**/*.md` "
        "(excluding `docs/canon/glossary.md`, `docs/parking-lot.md`, and post-freeze `docs/walkthroughs/*`; `PRODUCT.md`, `DESIGN.md`, and `.impeccable/**` are explicitly exempt — do NOT fail them for missing a glossary). "
        "EXPLICITLY EXCLUDE Walkthrough checks (`docs/walkthroughs/*`); Walkthroughs are generated post-freeze after this review passes.\n"
        "3. 7-Surface Security: Check Authn/Authz/IDOR/fail-closed guards, Injection & cache-key safety, Secrets/PII/`RequestUri` leakage, "
        "Serialization boundaries, Firebase/Firestore rules (if present), Mobile Keychain/Keystore & ATS (if present), and CI/CD SHA pinning & permissions.\n"
        f"{tdd_section}\n"
        f"{verdict_footer}"
        + (
            # Plan and canon are untracked harness outputs (spec §4.12), so they never appear in the diff patch.
            _inline_review_files(
                workspace,
                [p for p in (diff_patch_path, clean_plan) if p]
                + [c for c in ("docs/canon/glossary.md", "docs/canon/flows.md", "docs/canon/lessons.md") if (workspace / c).is_file()],
            )
            if inline
            else ""
        )
    )


def _extract_verdict_json(output_text: str) -> Optional[dict[str, Any]]:
    """Extract ``VERDICT_JSON: {...}`` strictly from the final non-empty output line."""
    non_empty = [line.strip() for line in (output_text or "").splitlines() if line.strip()]
    if not non_empty:
        return None
    m = VERDICT_JSON_RE.search(non_empty[-1])
    if not m:
        return None
    try:
        parsed = json.loads(m.group(1))
    except Exception:
        return None
    if not isinstance(parsed, dict) or parsed.get("verdict") not in ("PASS", "FAIL"):
        return None
    crit = parsed["criticalCount"] if "criticalCount" in parsed else parsed.get("criticalGaps")
    imp = parsed["importantCount"] if "importantCount" in parsed else parsed.get("importantGaps")
    if type(crit) is not int or crit < 0 or type(imp) is not int or imp < 0:
        return None
    if parsed.get("verdict") == "PASS" and (crit != 0 or imp != 0):
        return None
    normalized = dict(parsed)
    normalized["criticalCount"] = crit
    normalized["importantCount"] = imp
    normalized["criticalGaps"] = crit
    normalized["importantGaps"] = imp
    return normalized


def _has_dirty_code_working_tree(workspace: Path) -> bool:
    """Return True if tracked or untracked non-exempt code/test files have uncommitted changes."""
    st = _run_git(workspace, ["status", "--porcelain"])
    if st.returncode != 0:
        return True
    for raw_line in st.stdout.splitlines():
        if not raw_line.strip():
            continue
        path_part = raw_line[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        path_part = path_part.strip('"')
        norm = _normalize_rel_path(path_part)
        if not norm:
            continue
        if norm.startswith((".harness/", "docs/walkthroughs/")) or norm == "docs/parking-lot.md":
            continue
        req, _ = requires_tdd_stamp(workspace, diff_files=[norm])
        if req:
            return True
    return False


def _summarize_cli_failure(returncode: int, stderr_text: str, stdout_text: str) -> str:
    """Produce a concise, secret-redacted single-line failure reason from CLI stderr/stdout."""
    raw = (stderr_text or "").strip() or (stdout_text or "").strip()
    if raw:
        redacted = SECRET_REDACT_RE.sub("[REDACTED]", raw)
        first_lines = " | ".join(line.strip() for line in redacted.splitlines() if line.strip())[:320]
        return f"exit {returncode}: {first_lines}"
    return f"exit {returncode} (empty output)"


def _resolve_cli_binary(env_var: str, default_name: str) -> str:
    """Resolve an executable binary path before changing ``cwd`` into an untrusted workspace."""
    override = os.environ.get(env_var, "").strip()
    if override:
        if os.path.isabs(override):
            return override
        if "/" in override:
            return os.path.abspath(override)
        return shutil.which(override) or ""
    return shutil.which(default_name) or ""


# Per-run agy settings: deny every MCP tool and every write/command tool, allow only file reads. The review prompt
# already inlines the diff and context, so the model never needs MCP or mutation; this only narrows permissions.
AGY_READ_ONLY_SETTINGS: dict[str, Any] = {
    "permissions": {
        "allow": ["read_file(*)"],
        "deny": ["mcp(*)", "command(*)", "write_file(*)", "edit_file(*)"],
    }
}
_AGY_SETTINGS_SUPPORT: dict[str, bool] = {}


def _agy_supports_settings(agy_bin: str, env: dict[str, str]) -> bool:
    """Return True when ``agy --help`` lists a ``--settings`` flag (cached per binary; False on any probe failure)."""
    cached = _AGY_SETTINGS_SUPPORT.get(agy_bin)
    if cached is not None:
        return cached
    try:
        res = subprocess.run(
            [agy_bin, "--help"], stdin=subprocess.DEVNULL, env=env, capture_output=True, text=True, timeout=15
        )
        supported = re.search(r"(?<![\w-])--settings\b", f"{res.stdout}\n{res.stderr}") is not None
    except (OSError, subprocess.SubprocessError):
        supported = False
    _AGY_SETTINGS_SUPPORT[agy_bin] = supported
    return supported


def _is_agy_permission_denial(*streams: Optional[str]) -> bool:
    """Return True when agy output reports a tool permission that headless mode auto-denied."""
    text = "\n".join(s for s in streams if s).lower()
    return "permission" in text and "auto-denied" in text


def _resolve_agy_model_effort(workspace: Path, kind: str, model: str, effort: str) -> tuple[str, str]:
    """Return the agy ``(model, effort)``: explicit flags, else this review's ``HARNESS_AGY_*_<KIND>`` keys, else defaults."""
    profile = REVIEW_PROFILES[kind]
    project = harness_project_root(workspace)
    use_model = (
        (model or "").strip()
        or _doctor_env_value(project, profile["agyModelEnv"])
        or _doctor_env_value(project, "HARNESS_AGY_MODEL")
        or profile["agyModel"]
    )
    use_effort = (
        (effort or "").strip()
        or _doctor_env_value(project, profile["agyEffortEnv"])
        or _doctor_env_value(project, "HARNESS_AGY_EFFORT")
        or profile["agyEffort"]
    )
    return use_model.strip(), use_effort.strip()


def resolve_review_provider_order(workspace: Path) -> tuple[list[str], Optional[str]]:
    """Return ``(order, error)`` from ``HARNESS_REVIEW_PROVIDER_ORDER`` (env, else settings ``env``); default ``agy,openrouter``.

    Entries are ``agy`` / ``openrouter`` (comma/space separated, case-insensitive, de-duplicated). A provider left out is
    disabled; an unknown or empty list returns the default order plus an ``error`` message.
    """
    raw = _doctor_env_value(harness_project_root(workspace), REVIEW_PROVIDER_ORDER_ENV)
    if not raw:
        return list(DEFAULT_REVIEW_PROVIDER_ORDER), None
    order: list[str] = []
    for item in re.split(r"[,\s]+", raw.strip().lower()):
        if not item:
            continue
        if item not in REVIEW_PROVIDERS:
            return list(DEFAULT_REVIEW_PROVIDER_ORDER), f"{REVIEW_PROVIDER_ORDER_ENV} has unknown provider '{item}' (expected agy and/or openrouter, comma-separated)"
        if item not in order:
            order.append(item)
    if not order:
        return list(DEFAULT_REVIEW_PROVIDER_ORDER), f"{REVIEW_PROVIDER_ORDER_ENV} is empty (expected agy and/or openrouter, comma-separated)"
    return order, None


def _next_review_provider(workspace: Path, failed: str) -> Optional[str]:
    """Return the provider after ``failed`` in the configured order (the one to offer on ``exit 42``), or ``None``."""
    order, _ = resolve_review_provider_order(workspace)
    if failed in order:
        later = order[order.index(failed) + 1 :]
        return later[0] if later else None
    return order[0] if order else None


def _resolve_openrouter_model(workspace: Path, kind: str) -> str:
    """Return the OpenRouter model: ``HARNESS_OPENROUTER_MODEL_<KIND>``, else ``HARNESS_OPENROUTER_MODEL``, else the default."""
    return (
        _openrouter_env(workspace, REVIEW_PROFILES[kind]["openrouterEnv"])
        or _openrouter_env(workspace, "HARNESS_OPENROUTER_MODEL")
        or OPENROUTER_DEFAULT_MODEL
    )


def _openrouter_env(workspace: Path, name: str) -> str:
    """Return OpenRouter setting ``name`` from the process env, else the project settings ``env`` blocks (as the doctor does)."""
    return _doctor_env_value(harness_project_root(workspace), name)


def _openrouter_config_error(kind: str, workspace: Path) -> Optional[dict[str, Any]]:
    """Return an ``openrouter_unavailable`` payload when ``OPENROUTER_API_KEY`` is missing, or ``None`` when configured."""
    name = "OPENROUTER_API_KEY"
    if _openrouter_env(workspace, name):
        return None
    fallback = _next_review_provider(workspace, "openrouter")
    return {
        "status": "openrouter_unavailable",
        "kind": kind,
        "provider": "openrouter",
        "missingEnv": name,
        "fallback": fallback,
        "reason": f"{name} is not set; OpenRouter needs it in .claude/settings.local.json env (or the shell environment). The model defaults to {OPENROUTER_DEFAULT_MODEL}; override with {REVIEW_PROFILES[kind]['openrouterEnv']} or HARNESS_OPENROUTER_MODEL in .claude/settings.json env.",
    }


def run_openrouter_review(
    prompt: str, kind: str, timeout_sec: int, workspace: Path, oversized_files: Optional[list[str]] = None
) -> tuple[bool, str, str, Optional[dict[str, Any]], int]:
    """POST the review prompt to OpenRouter chat completions with the user-configured model; same tuple as the agy runner."""
    config_err = _openrouter_config_error(kind, workspace)
    if config_err is not None:
        return False, "openrouter", "", config_err, REVIEW_AGY_UNAVAILABLE_EXIT
    profile = REVIEW_PROFILES[kind]
    model = _resolve_openrouter_model(workspace, kind)
    api_key = _openrouter_env(workspace, "OPENROUTER_API_KEY")

    def _fail(reason: str) -> tuple[bool, str, str, Optional[dict[str, Any]], int]:
        reason = SECRET_REDACT_RE.sub("[REDACTED]", reason.replace(api_key, "[REDACTED]"))[:320]
        return (
            False,
            "openrouter",
            "",
            {"status": "openrouter_unavailable", "kind": kind, "provider": "openrouter", "model": model, "fallback": _next_review_provider(workspace, "openrouter"), "reason": reason},
            REVIEW_AGY_UNAVAILABLE_EXIT,
        )

    prompt_bytes = len(prompt.encode("utf-8"))
    if oversized_files:
        # A review that cannot see a file in scope fails closed rather than passing without it.
        return _fail(
            f"Inlined review file(s) over the {OPENROUTER_MAX_PROMPT_BYTES}-byte OpenRouter prompt limit: "
            f"{', '.join(oversized_files)[:120]}; "
            "narrow the review scope (--target / --allow-file) or use agy."
        )
    if prompt_bytes > OPENROUTER_MAX_PROMPT_BYTES:
        return _fail(
            f"Inlined review content is {prompt_bytes} bytes, over the {OPENROUTER_MAX_PROMPT_BYTES}-byte OpenRouter prompt limit; "
            "narrow the review scope (--target / --allow-file) or use agy."
        )

    base = (os.environ.get("HARNESS_OPENROUTER_BASE_URL", "").strip() or "https://openrouter.ai/api/v1").rstrip("/")
    body = json.dumps(
        {
            "model": model,
            "reasoning": {"effort": profile["openrouterEffort"]},
            "messages": [{"role": "user", "content": prompt}],
        }
    ).encode("utf-8")
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    # urllib.request honours HTTPS_PROXY/NO_PROXY (default ProxyHandler); redirects raise HTTPError.
    req = urllib.request.Request(base + "/chat/completions", data=body, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirectHandler).open(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        except (OSError, http.client.HTTPException):
            err_body = ""
        return _fail(f"OpenRouter HTTP {exc.code}: {err_body.strip()}")
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
        return _fail(f"OpenRouter request failed: {exc}")
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict) and error.get("message"):
        return _fail(f"OpenRouter error: {error['message']}")
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        content = None
    if isinstance(content, list):
        # Content-part arrays: keep the text parts.
        content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        return _fail("OpenRouter response has no message content.")
    return True, "openrouter", content.strip(), None, 0


def _invoke_external_review_cli(
    workspace: Path,
    kind: str,
    provider: str,
    use_model: str,
    use_effort: str,
    prompt_text: str,
    profile: dict[str, str],
    timeout_sec: int,
    oversized_files: Optional[list[str]] = None,
) -> tuple[bool, str, str, Optional[dict[str, Any]], int]:
    """Run ``agy -p`` read-only (or OpenRouter); return ``(ok, provider_label, report_text, err_payload, rc)``.

    agy failures return ``exit 42`` with ``fallback: openrouter`` so the orchestrator can ask the user.
    """
    if provider == "openrouter":
        return run_openrouter_review(prompt_text, kind, timeout_sec, workspace, oversized_files)

    clean_env = {k: v for k, v in os.environ.items() if k not in REVIEW_SCRUB_ENV_KEYS}

    def _agy_fail(reason: str, exit_code: Optional[int] = None) -> tuple[bool, str, str, Optional[dict[str, Any]], int]:
        payload: dict[str, Any] = {
            "status": "agy_unavailable",
            "kind": kind,
            "provider": "agy",
            "model": use_model,
            "reason": reason,
            "fallback": _next_review_provider(workspace, "agy"),
            "openrouterEnv": profile["openrouterEnv"],
        }
        if exit_code is not None:
            payload["exitCode"] = exit_code
        return False, "agy-cli", "", payload, REVIEW_AGY_UNAVAILABLE_EXIT

    agy_bin = _resolve_cli_binary("HARNESS_AGY_BIN", "agy")
    if not agy_bin:
        return _agy_fail("agy CLI binary not found in PATH.")
    cmd = [
        agy_bin,
        "--model",
        use_model,
        "--disable-slash-commands",
        "--output-format",
        "text",
    ]
    # ``--mode plan`` is inert while slash commands are disabled; read-only comes from the per-run settings.
    if _agy_supports_settings(agy_bin, clean_env):
        cmd.extend(["--settings", json.dumps(AGY_READ_ONLY_SETTINGS, separators=(",", ":"))])
    if use_effort:
        cmd.extend(["--effort", use_effort])
    cmd.append(f"--print={prompt_text}")
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            cwd=str(workspace),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return _agy_fail(f"agy -p timed out after {timeout_sec}s.")
    except OSError as exc:
        return _agy_fail(f"Failed to execute agy CLI: {exc}")

    if res.returncode != 0 or not (res.stdout or "").strip():
        summary = _summarize_cli_failure(res.returncode, res.stderr, res.stdout)
        if _is_agy_permission_denial(res.stderr, res.stdout):
            summary = f"agy headless permission denied (mcp/tool): {summary}"
        return _agy_fail(summary, res.returncode)
    return True, "agy-cli", res.stdout.strip(), None, 0
