# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def validate_walkthrough(wt_text: str, diff_files: list[str]) -> tuple[bool, str]:
    """Validate walkthrough Mermaid count, placeholders, and 100% per-file Ne/Neden coverage."""
    if not wt_text:
        return False, "walkthrough file in docs/walkthroughs/*.md is empty."

    lines = [l.rstrip("\r") for l in wt_text.split("\n")]
    in_fence = False
    fence_len = 0
    mermaid_count = 0
    has_file_h2 = False
    in_file_h2 = False
    file_sec_lines: list[tuple[bool, str]] = []
    non_fence_lines: list[str] = []

    for line in lines:
        stripped = line.lstrip(" \t")
        if in_fence:
            m_close = re.match(r"^(`{3,})[ \t]*$", stripped)
            if m_close and len(m_close.group(1)) >= fence_len:
                in_fence = False
                fence_len = 0
            if in_file_h2:
                file_sec_lines.append((True, line))
            continue

        m_open = re.match(r"^(`{3,})(.*)$", stripped)
        if m_open:
            in_fence = True
            fence_len = len(m_open.group(1))
            info = m_open.group(2).strip().lower()
            if info == "mermaid" or info.startswith("mermaid "):
                mermaid_count += 1
            if in_file_h2:
                file_sec_lines.append((True, line))
            continue

        non_fence_lines.append(line)

        if line.startswith("## "):
            if WALKTHROUGH_H2_FILE_RE.match(line):
                has_file_h2 = True
                in_file_h2 = True
                continue
            if in_file_h2:
                in_file_h2 = False

        if in_file_h2:
            file_sec_lines.append((False, line))

    if mermaid_count < 2:
        return (
            False,
            f"walkthrough in docs/walkthroughs/*.md must contain at least 2 Mermaid diagrams (```mermaid); found {mermaid_count}.",
        )

    def strip_inline_code(s: str) -> str:
        return re.sub(r"`[^`]*`", "", s)

    for line in non_fence_lines:
        plain = strip_inline_code(line)
        if line.startswith("#") and "[Özellik / Düzeltme Başlığı]" in plain:
            return False, 'walkthrough contains unedited template placeholder "[Özellik / Düzeltme Başlığı]".'
        if line.startswith("###") and (
            "[ÜRETİLDİ | GÜNCELLENDİ | SİLİNDİ]" in plain
            or "`<dosya/tam/yolu>`" in line
            or "<dosya-yolu>" in plain
        ):
            return (
                False,
                'walkthrough contains unedited per-file template placeholder (e.g. "[ÜRETİLDİ | GÜNCELLENDİ | SİLİNDİ]" or "<dosya/tam/yolu>").',
            )
        for marker in (
            "[Gerçek problemi ve kök bağlamı açıklayın",
            "[Eklenen veya değiştirilen sınıfları, metod imzalarını",
            "[Bu dosyadaki değişikliği zorunlu kılan iş kuralını",
        ):
            if marker in plain:
                return False, f"walkthrough contains unedited template placeholder: {marker}..."

    if not has_file_h2:
        return (
            False,
            'walkthrough in docs/walkthroughs/*.md is missing mandatory "## Dosya Bazlı Değişiklik Analizi" (or "## File-by-File Change Analysis") section.',
        )

    required_files: list[str] = []
    seen: set[str] = set()
    for raw in diff_files:
        f = raw.strip()
        if not f or f.startswith("docs/walkthroughs/") or f == "docs/parking-lot.md":
            continue
        if f not in seen:
            seen.add(f)
            required_files.append(f)

    section_non_fence_text = "\n".join(l for is_f, l in file_sec_lines if not is_f)
    if not required_files:
        if len(re.sub(r"\s+", "", section_non_fence_text)) < 15:
            return False, 'walkthrough "## Dosya Bazlı Değişiklik Analizi" section cannot be empty.'
        return True, ""

    h3_blocks: list[tuple[str, list[tuple[bool, str]]]] = []
    cur_header: Optional[str] = None
    cur_lines: list[tuple[bool, str]] = []
    for is_f, l in file_sec_lines:
        if not is_f and re.match(r"^###[ \t]+", l):
            if cur_header is not None:
                h3_blocks.append((cur_header, cur_lines))
            cur_header = l
            cur_lines = []
        elif cur_header is not None:
            cur_lines.append((is_f, l))
    if cur_header is not None:
        h3_blocks.append((cur_header, cur_lines))

    section_full_text = "\n".join(l for _, l in file_sec_lines)
    missing_files: list[str] = []
    missing_h3_files: list[str] = []
    file_to_block: dict[str, tuple[str, list[tuple[bool, str]]]] = {}

    for rf in required_files:
        pat = re.compile(r"(?<![A-Za-z0-9_./-])" + re.escape(rf) + r"(?![A-Za-z0-9_./-])")
        matched_blocks = [(hdr, blines) for hdr, blines in h3_blocks if pat.search(hdr)]
        if matched_blocks:
            file_to_block[rf] = matched_blocks[0]
        elif not pat.search(section_full_text):
            missing_files.append(rf)
        else:
            missing_h3_files.append(rf)

    if missing_files:
        return (
            False,
            'walkthrough "## Dosya Bazlı Değişiklik Analizi" is missing per-file analysis for: '
            + ", ".join(missing_files)
            + ". Every created, modified, or deleted file in git diff must be documented.",
        )

    if missing_h3_files:
        return (
            False,
            'walkthrough "## Dosya Bazlı Değişiklik Analizi" is too shallow for: '
            + ", ".join(missing_h3_files)
            + '. Each file must have its own dedicated "### `<path>` — [ÜRETİLDİ|GÜNCELLENDİ|SİLİNDİ]" subsection instead of one-line summary bullets.',
        )

    what_label = (
        r"(?:Ne\s+(?:Değişti|Üretildi|Silindi|Eklendi)"
        r"(?:\s*/\s*(?:Ne\s+)?(?:Değişti|Üretildi|Silindi|Eklendi))*"
        r"|What\s+(?:Changed|Was\s+(?:Added|Created|Updated|Removed|Deleted)))"
    )
    why_label = (
        r"(?:Neden\s+(?:Değişti|Üretildi|Silindi|Eklendi)"
        r"(?:\s*/\s*(?:Neden\s+)?(?:Değişti|Üretildi|Silindi|Eklendi))*"
        r"|Why\s+(?:It\s+)?(?:Changed|Was\s+(?:Added|Created|Updated|Removed|Deleted)|Added|Created|Removed|Deleted)|Why)"
    )
    what_re = re.compile(
        r"^[ \t]*(?:[-*+]|\d+\.|#{4,6})?[ \t]*\*{0,2}" + what_label + r"[ \t]*\??[ \t]*\*{0,2}[ \t]*:?[ \t]*\*{0,2}",
        re.IGNORECASE | re.MULTILINE,
    )
    why_re = re.compile(
        r"^[ \t]*(?:[-*+]|\d+\.|#{4,6})?[ \t]*\*{0,2}" + why_label + r"[ \t]*\??[ \t]*\*{0,2}[ \t]*:?[ \t]*\*{0,2}",
        re.IGNORECASE | re.MULTILINE,
    )

    shallow_files: list[str] = []
    for rf in required_files:
        _, blines = file_to_block[rf]
        masked_block = "\n".join((" " * len(l) if is_f else l) for is_f, l in blines)
        w_matches = list(what_re.finditer(masked_block))
        y_matches = list(why_re.finditer(masked_block))
        if not w_matches or not y_matches:
            shallow_files.append(f"{rf} (missing Ne/What or Neden/Why label)")
            continue

        bounds = sorted(
            set([len(masked_block)] + [m.start() for m in w_matches] + [m.start() for m in y_matches])
        )

        def next_bound(pos: int) -> int:
            for b in bounds:
                if b > pos:
                    return b
            return len(masked_block)

        w_body = masked_block[w_matches[0].end() : next_bound(w_matches[0].start())]
        y_body = masked_block[y_matches[0].end() : next_bound(y_matches[0].start())]
        w_clean = re.sub(r"[`*_>#\-\s]+", " ", w_body).strip()
        y_clean = re.sub(r"[`*_>#\-\s]+", " ", y_body).strip()
        if len(w_clean) < 25 or len(y_clean) < 25:
            shallow_files.append(f"{rf} (stub/one-word prose < 25 chars)")

    if shallow_files:
        return (
            False,
            'walkthrough "## Dosya Bazlı Değişiklik Analizi" has shallow per-file documentation for: '
            + ", ".join(shallow_files)
            + '. Provide concrete multi-sentence "Ne Değişti / Ne Üretildi" and "Neden Değişti / Neden Üretildi" explanations.',
        )
    return True, ""


def build_doc_validation_cache(workspace: Path, existing_cache: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Pre-validate README and docs/*.md glossary status keyed by file mtimeNs and size."""
    prev_docs = existing_cache.get("docs", {}) if isinstance(existing_cache, dict) else {}
    docs_map: dict[str, Any] = {}

    candidates: list[tuple[str, Path]] = []
    readme = workspace / "README.md"
    if readme.is_file():
        candidates.append(("README.md", readme))
    docs_root = workspace / "docs"
    if docs_root.is_dir():
        for p in sorted(docs_root.rglob("*.md")):
            if not p.is_file():
                continue
            rel = p.relative_to(workspace).as_posix()
            if rel in ("docs/canon/glossary.md", "docs/parking-lot.md"):
                continue
            candidates.append((rel, p))

    base_ref = _resolve_base_branch(workspace)
    head_oid = get_head_oid(workspace)
    merge_base = ""
    diff_key = ""
    all_diff: list[str] = []
    if base_ref and head_oid != "UNBORN":
        mb_res = _run_git(workspace, ["merge-base", base_ref, "HEAD"])
        merge_base = mb_res.stdout.strip() if mb_res.returncode == 0 else base_ref
        candidate_diff_key = f"{merge_base}..{head_oid}"
        diff_res = _run_git(workspace, ["diff", "--name-only", candidate_diff_key])
        if diff_res.returncode == 0:
            diff_key = candidate_diff_key
            all_diff = [line for line in diff_res.stdout.splitlines() if line.strip()]

    for rel, path in candidates:
        try:
            st = path.stat()
        except OSError:
            continue
        mtime_ns = st.st_mtime_ns
        size = st.st_size
        prev = prev_docs.get(rel)
        is_wt = rel.startswith("docs/walkthroughs/")
        if (
            isinstance(prev, dict)
            and prev.get("mtimeNs") == mtime_ns
            and prev.get("size") == size
            and (not is_wt or prev.get("diffKey") == diff_key)
        ):
            docs_map[rel] = prev
            continue

        content = path.read_text(encoding="utf-8", errors="ignore")
        entry: dict[str, Any] = {
            "mtimeNs": mtime_ns,
            "size": size,
            "hasGlossary": has_glossary_section(content),
        }
        if is_wt and diff_key:
            wt_ok, wt_err = validate_walkthrough(content, all_diff)
            entry["diffKey"] = diff_key
            entry["walkthroughValid"] = wt_ok
            entry["walkthroughError"] = wt_err
        docs_map[rel] = entry

    return {
        "schemaVersion": CACHE_SCHEMA_VERSION,
        "updatedAt": utc_now_iso(),
        "docs": docs_map,
    }


def _is_zero_int(val: Any) -> bool:
    """Return True strictly when ``val`` is an integer equal to 0 (rejecting booleans)."""
    return type(val) is int and val == 0


def _evaluate_stamp_status(
    stamp_data: Optional[dict[str, Any]],
    current_sha: str,
    require_zero_findings: bool = False,
    sha_field: str = "codeTreeSha",
) -> tuple[str, str]:
    """Return ``(status, stamp_sha)`` where status is ``fresh|stale|fail|missing``."""
    if not isinstance(stamp_data, dict):
        return "missing", ""
    verdict = str(stamp_data.get("verdict", ""))
    stamp_sha = str(stamp_data.get(sha_field, ""))
    if verdict != "PASS":
        return "fail", stamp_sha
    if require_zero_findings and (not _is_zero_int(stamp_data.get("criticalCount")) or not _is_zero_int(stamp_data.get("importantCount"))):
        return "fail", stamp_sha
    if not stamp_sha or current_sha == "UNBORN" or stamp_sha != current_sha:
        return "stale", stamp_sha
    return "fresh", stamp_sha


def _evaluate_ui_stamp_status(stamp_data: Optional[dict[str, Any]], current_sha: str) -> tuple[str, str]:
    """Return ``(status, stamp_sha)`` for ``ui-pass.json`` (``fresh|stale|fail|missing``)."""
    if not isinstance(stamp_data, dict):
        return "missing", ""
    verdict = str(stamp_data.get("verdict", ""))
    stamp_sha = str(stamp_data.get("codeTreeSha", ""))
    if verdict != "PASS":
        return "fail", stamp_sha
    if (
        not _is_zero_int(stamp_data.get("p0Count"))
        or not _is_zero_int(stamp_data.get("p1Count"))
        or not _is_zero_int(stamp_data.get("detectorFindings", 0))
    ):
        return "fail", stamp_sha
    if current_sha == "UNBORN" or stamp_sha != current_sha:
        return "stale", stamp_sha
    return "fresh", stamp_sha


def _validate_pr_review_stamp_data(pr_file: Path, expected_sha: str, prefix: str) -> tuple[bool, str, dict[str, Any]]:
    """Validate ``pr-review-pass.json`` verdict, zero counts, and ``codeTreeSha``."""
    if not pr_file.is_file():
        return False, f"{prefix}: missing pr-review stamp ({pr_file})", {}
    pr_data = read_json_file(pr_file) or {}
    pr_verdict = str(pr_data.get("verdict", ""))
    pr_sha = str(pr_data.get("codeTreeSha", ""))
    if pr_verdict != "PASS":
        return False, f"{prefix}: pr-review-pass.json verdict is '{pr_verdict}' (expected PASS)", pr_data
    if not _is_zero_int(pr_data.get("criticalCount")) or not _is_zero_int(pr_data.get("importantCount")):
        return False, f"{prefix}: pr-review-pass.json has non-zero criticalCount or importantCount", pr_data
    if pr_sha != expected_sha:
        return (
            False,
            f"{prefix}: pr-review-pass.json codeTreeSha ({pr_sha}) does not match current HEAD codeTreeSha ({expected_sha})",
            pr_data,
        )
    return True, "", pr_data


def _validate_ui_stamp_data(
    ui_file: Path,
    expected_sha: str,
    req_web: list[str],
    prefix: str,
) -> tuple[bool, str]:
    """Validate conditional ``ui-pass.json`` verdict, zero counts, ``codeTreeSha``, and ``scannedWebFiles``."""
    if not ui_file.is_file():
        return (
            False,
            f"{prefix}: missing ui stamp ({ui_file}) required because UI/Frontend files changed and Impeccable is installed",
        )
    ui_data = read_json_file(ui_file) or {}
    ui_verdict = str(ui_data.get("verdict", ""))
    ui_sha = str(ui_data.get("codeTreeSha", ""))
    if ui_verdict != "PASS":
        return False, f"{prefix}: ui-pass.json verdict is '{ui_verdict}' (expected PASS)"
    if (
        not _is_zero_int(ui_data.get("p0Count"))
        or not _is_zero_int(ui_data.get("p1Count"))
        or not _is_zero_int(ui_data.get("detectorFindings", 0))
    ):
        return False, f"{prefix}: ui-pass.json has non-zero p0Count, p1Count, or detectorFindings"
    if ui_sha != expected_sha:
        return (
            False,
            f"{prefix}: ui-pass.json codeTreeSha ({ui_sha}) does not match current HEAD codeTreeSha ({expected_sha})",
        )
    raw_scanned = ui_data.get("scannedWebFiles")
    scanned_web = {str(p) for p in raw_scanned if isinstance(p, str)} if isinstance(raw_scanned, list) else set()
    missing_web = [f for f in req_web if f not in scanned_web]
    if missing_web:
        return False, f"{prefix}: ui-pass.json scannedWebFiles omits changed Web UI file(s): {', '.join(missing_web)}"
    return True, ""


def _check_allowed_files_scope(
    diff_paths: list[str],
    pr_data: dict[str, Any],
    block_prefix: str,
) -> Optional[dict[str, Any]]:
    """Deny when ``pr-review-pass.json`` specifies non-empty ``allowedFiles`` and a non-doc file falls outside it."""
    allowed_files = pr_data.get("allowedFiles")
    if not isinstance(allowed_files, list) or len(allowed_files) == 0:
        return None
    allowed_set = {_normalize_rel_path(str(x)) for x in allowed_files if _normalize_rel_path(str(x))}
    for raw_f in diff_paths:
        f = _normalize_rel_path(raw_f)
        if not f:
            continue
        if (
            f.startswith("docs/superpowers/")
            or f.startswith("docs/canon/")
            or f.startswith("docs/walkthroughs/")
            or f == "docs/parking-lot.md"
            or f in ("PRODUCT.md", "DESIGN.md")
            or f.startswith(".impeccable/")
        ):
            continue
        if f not in allowed_set:
            return {
                "decision": "deny",
                "reason": f"{block_prefix}: file '{f}' is not in allowedFiles list in pr-review-pass.json and not an allowed documentation path.",
            }
    return None


def compute_tree_and_stamp_state(workspace: Path, existing_cache: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Compute branch, HEAD OID, codeTreeSha, securityTreeSha, track, circuit breaker, and PR stamp freshness.

    Reuses ``existing_cache["codeTreeSha"]`` and ``existing_cache["securityTreeSha"]``
    strictly when ``existing_cache`` was computed for the exact same live ``headOid``.
    """
    branch = get_branch_name(workspace)
    slug = get_branch_slug(workspace)
    head_oid = get_head_oid(workspace)

    if (
        isinstance(existing_cache, dict)
        and existing_cache.get("headOid") == head_oid
        and isinstance(existing_cache.get("codeTreeSha"), str)
        and existing_cache.get("codeTreeSha")
    ):
        code_sha = existing_cache["codeTreeSha"]
    else:
        code_sha = compute_code_tree_sha(workspace)

    if (
        isinstance(existing_cache, dict)
        and existing_cache.get("headOid") == head_oid
        and isinstance(existing_cache.get("securityTreeSha"), str)
        and existing_cache.get("securityTreeSha")
    ):
        security_sha = existing_cache["securityTreeSha"]
    else:
        security_sha = compute_security_tree_sha(workspace)

    state_dir = workspace / ".harness" / "state" / slug
    pr_review_data = read_json_file(state_dir / "pr-review-pass.json")
    pre_pr_data = read_json_file(state_dir / "pre-pr-review.json")
    ui_data = read_json_file(state_dir / "ui-pass.json")
    pending_data = read_json_file(state_dir / "pr-audit-pending.json")

    pr_review_status, pr_review_sha = _evaluate_stamp_status(
        pr_review_data, code_sha, require_zero_findings=True, sha_field="codeTreeSha"
    )
    ui_status, ui_sha = _evaluate_ui_stamp_status(ui_data, code_sha)
    mut_file = state_dir / MUTATION_STAMP_FILE
    mut_data = read_json_file(mut_file)
    mut_sha = str(mut_data.get("codeTreeSha") or "") if isinstance(mut_data, dict) else ""
    if not isinstance(mut_data, dict):
        mut_status = "missing"
    else:
        mut_ok, _ = _validate_mutation_stamp_data(mut_file, code_sha, "mutation")
        if mut_ok:
            mut_status = "fresh"
        else:
            sha_ok, _ = _validate_mutation_stamp_data(mut_file, mut_sha, "mutation") if mut_sha else (False, "")
            mut_status = "stale" if sha_ok else "fail"
    active_track = get_branch_track(workspace, state_dir=state_dir) if state_dir.is_dir() else ""
    pre_pr_tripped = (
        pre_pr_data.get("circuitBreakerTripped") is True if isinstance(pre_pr_data, dict) else False
    )

    return {
        "schemaVersion": CACHE_SCHEMA_VERSION,
        "computedAt": utc_now_iso(),
        "headOid": head_oid,
        "branch": branch,
        "slug": slug,
        "codeTreeSha": code_sha,
        "securityTreeSha": security_sha,
        "track": active_track,
        "prReviewStampStatus": pr_review_status,
        "prReviewStampValid": pr_review_status == "fresh",
        "prReviewStampSha": pr_review_sha,
        "prePrCircuitBreakerTripped": pre_pr_tripped,
        "uiStampStatus": ui_status,
        "uiStampValid": ui_status == "fresh",
        "uiStampSha": ui_sha,
        "mutationStampStatus": mut_status,
        "mutationStampValid": mut_status == "fresh",
        "mutationStampSha": mut_sha,
        "prAuditPending": isinstance(pending_data, dict),
        "prAuditConversationId": str(pending_data.get("conversationId") or "") if isinstance(pending_data, dict) else "",
    }
