# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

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
) -> str:
    """Build a concise (<4 KB) read-only Round 1 Full or Round 2 Regression Pre-PR review prompt."""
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

    if round_num >= 2:
        r1_str = str(round1_report_path) if round1_report_path else "(round 1 report unavailable)"
        fix_str = str(fix_diff_patch_path) if fix_diff_patch_path else "(fix diff unavailable)"
        return (
            "You are performing a read-only Unified Pre-PR Review in REGRESSION-ONLY MODE (Round 2 of 2).\n"
            f"Workspace: {workspace}\n"
            f"{plan_line}"
            f"{allowed_block}"
            f"{target_block}"
            f"Round 1 findings report (Read this first): {r1_str}\n"
            f"Fix diff since Round 1 (Read this first): {fix_str}\n"
            f"Full branch diff for context (Read only if needed): {patch_str}\n\n"
            "Use your read-only tools (Read, Grep, Glob) to inspect the Round 1 report, the fix diff, and touched files.\n"
            "Evaluate STRICTLY under Regression-Only rules:\n"
            "1. Closure Check: Verify whether every Critical and Important blocking finding from Round 1 is resolved.\n"
            "2. Fix Regression Check: Verify whether the fix diff introduces any NEW Critical or Important security, correctness, scope (`allowedFiles`), or test-regression defect.\n"
            "3. STRICTLY PROHIBITED: Do NOT invent new style preferences, speculative abstractions, or unrelated edge-case test requests on untouched code.\n\n"
            f"{verdict_footer}"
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
        "Use your read-only tools (Read, Grep, Glob) to inspect the branch diff patch and changed workspace files.\n"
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


def _invoke_external_review_cli(
    workspace: Path,
    kind: str,
    provider: str,
    use_model: str,
    use_effort: str,
    prompt_text: str,
    profile: dict[str, str],
    timeout_sec: int,
) -> tuple[bool, str, str, Optional[dict[str, Any]], int]:
    """Execute ``claude -p`` or ``agy -p`` in read-only mode; return ``(ok, provider_label, report_text, err_payload, rc)``."""
    fallback_choices = {
        "agyClaudeModel": profile["agyClaudeModel"],
        "agyDefaultModel": profile["agyDefaultModel"],
        "timeoutSeconds": 30,
    }
    clean_env = {k: v for k, v in os.environ.items() if k not in REVIEW_SCRUB_ENV_KEYS}

    if provider == "claude":
        claude_bin = _resolve_cli_binary("HARNESS_CLAUDE_BIN", "claude")
        if not claude_bin:
            return (
                False,
                "claude-cli",
                "",
                {
                    "status": "claude_unavailable",
                    "kind": kind,
                    "provider": "claude",
                    "model": use_model,
                    "effort": use_effort,
                    "reason": "claude CLI binary not found in PATH.",
                    "fallbackChoices": fallback_choices,
                },
                REVIEW_CLAUDE_UNAVAILABLE_EXIT,
            )
        cmd = [
            claude_bin,
            "-p",
            "--model",
            use_model,
            "--effort",
            use_effort,
            "--permission-mode",
            "plan",
            "--no-session-persistence",
            "--tools",
            "Read,Grep,Glob",
            "--output-format",
            "text",
        ]
        try:
            res = subprocess.run(
                cmd,
                input=prompt_text,
                cwd=str(workspace),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired:
            return (
                False,
                "claude-cli",
                "",
                {
                    "status": "claude_unavailable",
                    "kind": kind,
                    "provider": "claude",
                    "model": use_model,
                    "effort": use_effort,
                    "reason": f"claude -p timed out after {timeout_sec}s.",
                    "fallbackChoices": fallback_choices,
                },
                REVIEW_CLAUDE_UNAVAILABLE_EXIT,
            )
        except OSError as exc:
            return (
                False,
                "claude-cli",
                "",
                {
                    "status": "claude_unavailable",
                    "kind": kind,
                    "provider": "claude",
                    "model": use_model,
                    "effort": use_effort,
                    "reason": f"Failed to execute claude CLI: {exc}",
                    "fallbackChoices": fallback_choices,
                },
                REVIEW_CLAUDE_UNAVAILABLE_EXIT,
            )

        if res.returncode != 0 or not (res.stdout or "").strip():
            return (
                False,
                "claude-cli",
                "",
                {
                    "status": "claude_unavailable",
                    "kind": kind,
                    "provider": "claude",
                    "model": use_model,
                    "effort": use_effort,
                    "exitCode": res.returncode,
                    "reason": _summarize_cli_failure(res.returncode, res.stderr, res.stdout),
                    "fallbackChoices": fallback_choices,
                },
                REVIEW_CLAUDE_UNAVAILABLE_EXIT,
            )
        return True, "claude-cli", res.stdout.strip(), None, 0

    agy_bin = _resolve_cli_binary("HARNESS_AGY_BIN", "agy")
    if not agy_bin:
        return (
            False,
            "agy-cli",
            "",
            {
                "status": "agy_error",
                "kind": kind,
                "provider": "agy",
                "model": use_model,
                "reason": "agy CLI binary not found in PATH.",
            },
            1,
        )
    cmd = [
        agy_bin,
        "--model",
        use_model,
        "--mode",
        "plan",
        "--disable-slash-commands",
        "--output-format",
        "text",
    ]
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
        return (
            False,
            "agy-cli",
            "",
            {
                "status": "agy_error",
                "kind": kind,
                "provider": "agy",
                "model": use_model,
                "reason": f"agy -p timed out after {timeout_sec}s.",
            },
            1,
        )
    except OSError as exc:
        return (
            False,
            "agy-cli",
            "",
            {
                "status": "agy_error",
                "kind": kind,
                "provider": "agy",
                "model": use_model,
                "reason": f"Failed to execute agy CLI: {exc}",
            },
            1,
        )

    if res.returncode != 0 or not (res.stdout or "").strip():
        return (
            False,
            "agy-cli",
            "",
            {
                "status": "agy_error",
                "kind": kind,
                "provider": "agy",
                "model": use_model,
                "exitCode": res.returncode,
                "reason": _summarize_cli_failure(res.returncode, res.stderr, res.stdout),
            },
            1,
        )
    return True, "agy-cli", res.stdout.strip(), None, 0
