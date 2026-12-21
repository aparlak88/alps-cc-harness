"""JSON-block parallel plan validator, anti-bloat gate, asset verifier, and zero-discovery worktree/capsule builder."""
from __future__ import annotations

from dataclasses import dataclass
import json, os, re  # noqa: E401
from pathlib import Path
from typing import Any, Optional

from harness_lib import (
    GateResult, HarnessContext, PLATFORM_IDS, PROTECTED_REF_BYPASS_SURFACES, TOOL_NAMES,
    extract_jit_block, normalize_rel_path, state as state_mod, validate_stamp_payload,
)

PHASE_BRIEF_MAX_BYTES, RULES_AGENTS_MAX_BYTES, SKILL_DESC_MAX_CHARS = 6144, 3072, 140

SUBPHASE_HEADING_RE = re.compile(r"^#{1,6}\s+.*(?:\b(?:Faz|Phase)\s+\d+\s*[A-Za-z]\b|\b(?:Faz|Phase)\s+\d+[.-]\d+\b|\b(?:Faz|Phase)\s+\d+-[A-Za-z]\b|\bAlt[- ]Faz\b|\bSub[- ]?Phase\b)", re.IGNORECASE)
PHASE_H2_RE = re.compile(r"^##\s+Faz\s+(\d+)\s*:\s*(.+?)\s*$")
TASK_H3_RE = re.compile(r"^###\s+Görev\s+(\d+)\s*:\s*(.+?)\s*$")
DEEP_TASK_RE = re.compile(r"^#{4,6}\s+(?:Görev|Alt\s+Görev|Task|Subtask)\b", re.IGNORECASE)
BLOAT_HELPER_RE = re.compile(r"(?:helper|helpers|util|utils|wrapper|wrappers)$", re.IGNORECASE)
BLOAT_SPLIT_RE = re.compile(r"(?:(?:^|[_-])(?:part\d+|bridge)(?:$|[_-])|[A-Za-z]part[1-9]\d*$)", re.IGNORECASE)
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
BRIEF_META_RE = re.compile(r"^- `?(codeTreeSha|planSha256)`?:\s*`([^`]+)`", re.MULTILINE)

@dataclass
class TaskPointer:
    number: int
    title: str
    start_line: int
    end_line: int

@dataclass
class PhaseSpec:
    phase: int
    title: str
    slug: str
    depends_on: list[int]
    parallel_with: list[int]
    max_new_files: int
    max_net_loc: int
    modify_files: list[str]
    create_files: list[str]
    start_line: int
    end_line: int
    tasks: list[TaskPointer]

    @property
    def branch_name(self) -> str: return f"faz-{self.phase}-{self.slug}"
def resolve_plan_path(ctx: HarnessContext, raw_plan: str) -> Optional[Path]:
    """Resolve PLAN.md strictly inside --git-common-dir main_project_root (worktree shadows & external paths rejected)."""
    cand = Path(raw_plan)
    resolved = cand.resolve() if cand.is_absolute() else (ctx.main_project_root / cand).resolve()
    if not state_mod.is_path_within(ctx.main_project_root, resolved):
        return None
    return resolved if resolved.is_file() else None
def _strip_ticks(cell: str) -> str:
    val = cell.strip()
    return val[1:-1].strip() if (val.startswith("`") and val.endswith("`") and len(val) >= 2) else val
def _parse_phase_section(phase_num: int, title: str, lines: list[str], start_line: int, end_line: int) -> tuple[Optional[PhaseSpec], list[str]]:
    errors: list[str] = []
    in_fence, fence_lang = False, ""
    json_blocks: list[str] = []
    cur_json: list[str] = []
    table_rows: list[list[str]] = []
    task_starts: list[tuple[int, str, int]] = []

    for offset, raw in enumerate(lines[start_line - 1 : end_line]):
        lineno, stripped = start_line + offset, raw.strip()
        if stripped.startswith("```"):
            if not in_fence:
                in_fence, fence_lang, cur_json = True, stripped[3:].strip().lower(), []
            else:
                if fence_lang == "json":
                    json_blocks.append("\n".join(cur_json))
                in_fence, fence_lang = False, ""
            continue
        if in_fence:
            if fence_lang == "json":
                cur_json.append(raw)
            continue
        if DEEP_TASK_RE.match(stripped):
            errors.append(f"L{lineno}: nested 4th-level task heading forbidden in Faz {phase_num}")
        m_task = TASK_H3_RE.match(stripped)
        if m_task:
            task_starts.append((int(m_task.group(1)), m_task.group(2).strip(), lineno))
        elif stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) >= 3 and not all(re.fullmatch(r"[:\-\s]+", c) for c in cells if c):
                table_rows.append(cells)

    if len(json_blocks) != 1:
        return None, errors + [f"Faz {phase_num}: expected exactly 1 ```json metadata block, found {len(json_blocks)}"]
    try:
        meta = json.loads(json_blocks[0])
    except Exception as exc:
        return None, [f"Faz {phase_num}: invalid JSON metadata block: {exc}"]
    if not isinstance(meta, dict):
        return None, [f"Faz {phase_num}: JSON metadata block must be an object"]

    req = ("phase", "slug", "dependsOn", "parallelWith", "maxNewFiles", "maxNetLoc", "modifyFiles", "createFiles")
    missing = [k for k in req if k not in meta]
    if missing:
        return None, [f"Faz {phase_num}: JSON block missing keys: {', '.join(missing)}"]
    if meta["phase"] != phase_num:
        errors.append(f"Faz {phase_num}: JSON phase={meta['phase']} mismatch")

    try:
        if not all(isinstance(meta[k], list) for k in ("dependsOn", "parallelWith", "modifyFiles", "createFiles")):
            return None, [f"Faz {phase_num}: dependsOn/parallelWith/modifyFiles/createFiles must be JSON arrays"]
        if any(isinstance(meta[k], bool) or not isinstance(meta[k], int) for k in ("maxNewFiles", "maxNetLoc")):
            return None, [f"Faz {phase_num}: maxNewFiles/maxNetLoc must be integers"]
        deps = [int(x) for x in meta["dependsOn"] if not isinstance(x, bool)]
        pars = [int(x) for x in meta["parallelWith"] if not isinstance(x, bool)]
        if len(deps) != len(meta["dependsOn"]) or len(pars) != len(meta["parallelWith"]):
            return None, [f"Faz {phase_num}: dependsOn/parallelWith entries must be integers"]
        create_files = [normalize_rel_path(str(f)) for f in meta["createFiles"] if isinstance(f, str)]
        modify_files = [normalize_rel_path(str(f)) for f in meta["modifyFiles"] if isinstance(f, str)]
        if len(create_files) != len(meta["createFiles"]) or len(modify_files) != len(meta["modifyFiles"]):
            return None, [f"Faz {phase_num}: createFiles/modifyFiles entries must be strings"]
        max_new, max_loc = int(meta["maxNewFiles"]), int(meta["maxNetLoc"])
    except (TypeError, ValueError) as exc:
        return None, [f"Faz {phase_num}: malformed JSON field types: {exc}"]

    slug = str(meta["slug"]).strip()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        errors.append(f"Faz {phase_num}: invalid kebab-case slug '{slug}'")
    if len(create_files) > max_new or max_new < 0:
        errors.append(f"Faz {phase_num}: createFiles ({len(create_files)}) exceeds maxNewFiles ({max_new})")
    if max_loc <= 0:
        errors.append(f"Faz {phase_num}: maxNetLoc must be > 0")
    if len(set(create_files)) != len(create_files):
        errors.append(f"Faz {phase_num}: duplicate paths in createFiles")
    if set(create_files) & set(modify_files):
        errors.append(f"Faz {phase_num}: path(s) in both createFiles and modifyFiles")

    for cf in create_files:
        stem = Path(cf).stem
        if stem and stem != "__init__" and not cf.startswith("."):
            if BLOAT_HELPER_RE.search(stem):
                errors.append(f"Faz {phase_num}: single-use helper/utils/wrapper filename forbidden: '{cf}'")
            if BLOAT_SPLIT_RE.search(stem):
                errors.append(f"Faz {phase_num}: artificial parallel split/bridge filename forbidden: '{cf}'")

    if create_files:
        justifications: dict[str, tuple[str, str]] = {}
        for row in table_rows:
            c0 = normalize_rel_path(_strip_ticks(row[0]))
            if c0 in create_files:
                if c0 in justifications:
                    errors.append(f"Faz {phase_num}: duplicate justification row for '{c0}'")
                justifications[c0] = (row[1].strip(), row[2].strip())
        for cf in create_files:
            if cf not in justifications:
                errors.append(f"Faz {phase_num}: missing justification table row for createFiles entry '{cf}'")
            else:
                cand_col, why_col = justifications[cf]
                if not cand_col or cand_col in ("-", "TBD", "N/A"):
                    errors.append(f"Faz {phase_num}: empty inspected candidate column for '{cf}'")
                if len(why_col) < 12:
                    errors.append(f"Faz {phase_num}: shallow co-location justification for '{cf}'")

    if not task_starts:
        errors.append(f"Faz {phase_num}: must contain at least one '### Görev <K>:' section")

    tasks: list[TaskPointer] = []
    for idx, (t_num, t_title, t_start) in enumerate(task_starts):
        t_end = (task_starts[idx + 1][2] - 1) if (idx + 1 < len(task_starts)) else end_line
        while t_end > t_start and lines[t_end - 1].strip() in ("", "---"):
            t_end -= 1
        tasks.append(TaskPointer(t_num, t_title, t_start, t_end))

    return PhaseSpec(phase_num, title, slug, deps, pars, max_new, max_loc, modify_files, create_files, start_line, end_line, tasks), errors
def parse_and_validate_plan_text(plan_text: str) -> tuple[list[PhaseSpec], list[str]]:
    """Parse PLAN.md text, enforcing 3-tier hierarchy, anti-bloat gates, DAG acyclicity, and disjoint concurrent ownership."""
    lines = [ln.rstrip("\r") for ln in plan_text.split("\n")]
    errors: list[str] = []
    in_fence, has_adr = False, False
    phase_headers: list[tuple[int, str, int]] = []

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if SUBPHASE_HEADING_RE.match(stripped):
            errors.append(f"L{idx}: sub-phase heading strictly forbidden: '{stripped}'")
        if stripped.startswith("## ") and "ADR" in stripped:
            has_adr = True
        m_phase = PHASE_H2_RE.match(stripped)
        if m_phase:
            phase_headers.append((int(m_phase.group(1)), m_phase.group(2).strip(), idx))

    if has_adr and "Minimum-Footprint" not in plan_text:
        errors.append("ADR section must include at least one 'Minimum-Footprint' option")
    if not phase_headers:
        return [], errors + ["No '## Faz <N>: <Title>' sections found in plan"]

    phases: list[PhaseSpec] = []
    seen: set[int] = set()
    for idx, (p_num, p_title, p_start) in enumerate(phase_headers):
        p_end = (phase_headers[idx + 1][2] - 1) if (idx + 1 < len(phase_headers)) else len(lines)
        if p_num in seen:
            errors.append(f"Duplicate Faz {p_num} heading at L{p_start}")
        seen.add(p_num)
        spec, p_errs = _parse_phase_section(p_num, p_title, lines, p_start, p_end)
        errors.extend(p_errs)
        if spec is not None:
            phases.append(spec)

    if len(phases) > 1 and 0 not in seen:
        errors.append("Multi-phase plans must define 'Faz 0' before parallel phases")

    by_num = {p.phase: p for p in phases}
    for p in phases:
        for dep in p.depends_on:
            if dep not in by_num or dep == p.phase:
                errors.append(f"Faz {p.phase}: invalid dependsOn reference '{dep}'")
        for par in p.parallel_with:
            if par not in by_num or par == p.phase:
                errors.append(f"Faz {p.phase}: invalid parallelWith reference '{par}'")
            elif p.phase not in by_num[par].parallel_with:
                errors.append(f"Faz {p.phase}: asymmetric parallelWith declaration with Faz {par}")

    # Compute transitive dependency closure & detect cycles
    ancestors: dict[int, set[int]] = {}
    visiting: set[int] = set()

    def _collect_anc(n: int) -> set[int]:
        if n in ancestors:
            return ancestors[n]
        if n in visiting:
            errors.append(f"Faz {n}: cycle detected in dependsOn graph")
            return set()
        visiting.add(n)
        acc: set[int] = set()
        for d in by_num[n].depends_on:
            if d in by_num and d != n:
                acc.add(d)
                acc |= _collect_anc(d)
        visiting.remove(n)
        ancestors[n] = acc
        return acc

    for p in phases:
        _collect_anc(p.phase)

    # Disjoint ownership across ANY two phases unordered by dependsOn (plus explicit parallelWith)
    ordered_phases = sorted(phases, key=lambda x: x.phase)
    for i, pa in enumerate(ordered_phases):
        files_a = set(pa.create_files) | set(pa.modify_files)
        for pb in ordered_phases[i + 1 :]:
            unordered = (pa.phase not in ancestors.get(pb.phase, set())) and (pb.phase not in ancestors.get(pa.phase, set()))
            if unordered or (pb.phase in pa.parallel_with) or (pa.phase in pb.parallel_with):
                shared = sorted(files_a & (set(pb.create_files) | set(pb.modify_files)))
                if shared:
                    errors.append(f"Parallel ownership collision between Faz {pa.phase} and Faz {pb.phase}: {', '.join(shared)}")
    return phases, errors
def _collect_contract_index(main_project_root: Path) -> list[str]:
    targets = ("scripts/harness_lib/__init__.py", "scripts/harness_lib/config.py", "scripts/harness_lib/state.py", "scripts/harness_lib/stamps.py", "scripts/harness_lib/plan_guard.py", "scripts/harness.py")
    sym_re = re.compile(r"^(?:class|def)\s+([A-Za-z][A-Za-z0-9_]*)\b|^([A-Z][A-Z0-9_]{2,})\s*(?::[^=]+)?=")
    entries: list[str] = []
    for rel in targets:
        fpath = main_project_root / rel
        if fpath.is_file():
            syms = [f"{m.group(1) or m.group(2)}:L{lno}" for lno, raw in enumerate(fpath.read_text(encoding="utf-8", errors="replace").splitlines(), 1) for m in (sym_re.match(raw),) if m and not (m.group(1) or m.group(2)).startswith("_")]
            if syms:
                entries.append(f"- `{rel}` -> " + ", ".join(syms))
    return entries
def render_phase_brief(phase: PhaseSpec, main_project_root: Path, plan_rel_name: str, code_tree_sha: str, plan_sha256: str) -> tuple[str, int]:
    """Render deterministic <= 6 KB phase-brief.md capsule with task line pointers (zero silent truncation)."""
    mod_str = ", ".join(f"`{m}`" for m in phase.modify_files) if phase.modify_files else "*(none)*"
    create_lines = [f"  - `{cf}`" for cf in phase.create_files] or ["  - *(none)*"]
    task_lines = [f"- **Görev {t.number}:** {t.title} (`{plan_rel_name}:#L{t.start_line}-L{t.end_line}`)" for t in phase.tasks]
    contract_idx = _collect_contract_index(main_project_root)

    pmanifest = state_mod.read_json_file(main_project_root / ".claude-plugin" / "plugin.json") or {}
    is_self_host = pmanifest.get("name") == "alps-cc-harness"
    caps = state_mod.read_json_file(main_project_root / ".harness" / "state" / "runtime-capabilities.json") or {}
    agy_cli_flag = bool(caps.get("agyCliSupported", False))

    if is_self_host:
        spec_lines = [
            f"- **Intent (`{plan_rel_name}`):** Claude Code plugin port of the AGY minimum-footprint core; hooks stay on v1 until Faz 5 (Bootstrap Gate).",
            "- **Runtime:** Python >= 3.9 stdlib only (0 pip deps, 0 `.sh` wrappers, 0 daemons, 0 outside-project writes).",
        ]
        test_cmd = "python3 -m unittest discover -s tests -v"
        cli_rel = "scripts/harness.py"
    else:
        has_spec = (main_project_root / "SPEC.md").is_file()
        spec_lines = [
            f"- **Project Context:** Follow `{('SPEC.md' if has_spec else plan_rel_name)}` and root `AGENTS.md` architectural invariants within strict phase file/LOC budgets.",
            "- **Isolation:** Touch only declared `modifyFiles` and `createFiles`; commit per green task, open one PR/merge per completed Phase.",
        ]
        test_cmd = "run verified project test suite via harness quiet"
        cli_rel = "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"

    runtime_lines = [
        *contract_idx,
        f"- `TOOL_NAMES`: `{json.dumps(TOOL_NAMES, sort_keys=True)}`",
        f"- `runtime-capabilities`: `agyCliSupported={str(agy_cli_flag).lower()}`; auditor `agents/*.md` declare `tools` without `Write`/`Edit`/`NotebookEdit`.",
    ]
    if is_self_host:
        if phase.phase == 1:
            runtime_lines.append(f"- Frozen protected-ref bypass surfaces: `{','.join(PROTECTED_REF_BYPASS_SURFACES)}`.")

    sections = [
        f"# Phase Brief — Faz {phase.phase}: {phase.title}", "", "## Capsule Metadata",
        f"- `phase`: `{phase.phase}`", f"- `branch`: `{phase.branch_name}`", f"- `worktree`: `.worktrees/{phase.branch_name}`",
        f"- `codeTreeSha`: `{code_tree_sha}`", f"- `planSha256`: `{plan_sha256}`", f"- `budget`: `maxNewFiles={phase.max_new_files}`, `maxNetLoc={phase.max_net_loc}`", "",
        "## Spec Intent & Global Constraints", *spec_lines, "", "## Owned Files & Task Pointers",
        f"- `modifyFiles`: {mod_str}", "- `createFiles`:", *create_lines, *task_lines, "",
        "## Shared Contract Index & Runtime Capabilities", *runtime_lines, "", "## Verified Commands",
        f"- Unit tests: `{test_cmd}`", f"- Plan & asset check: `python3 {cli_rel} validate-plan --plan {plan_rel_name} --check-assets`",
    ]
    canon_dir = main_project_root / "docs" / "canon"
    if canon_dir.is_dir():
        present = sorted(p.name for p in canon_dir.glob("*.md") if p.is_file())
        if present:
            sections.extend(["", "## Domain Canon Pointers", "- Canon files: " + ", ".join(f"`docs/canon/{n}`" for n in present)])
    content = "\n".join(sections).rstrip() + "\n"
    return content, len(content.encode("utf-8"))
def _parse_frontmatter(md_text: str) -> tuple[Optional[dict[str, Any]], str]:
    lines = md_text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return None, "missing opening --- frontmatter"
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), -1)
    if end_idx < 0:
        return None, "unclosed --- frontmatter"
    data: dict[str, Any] = {}
    cur_k: Optional[str] = None
    buf: list[str] = []
    is_list = False
    for raw in lines[1:end_idx] + ["__END__: _"]:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.startswith((" ", "\t")) and cur_k is not None:
            s = raw.strip()
            if s.startswith("- "):
                is_list = True
                buf.append(s[2:].strip().strip("'\""))
            else:
                buf.append(s)
            continue
        if cur_k is not None:
            data[cur_k] = list(buf) if is_list else " ".join(s.strip() for s in buf if s.strip())
            cur_k, buf, is_list = None, [], False
        if raw == "__END__: _":
            break
        if ":" not in raw:
            return None, f"malformed frontmatter line: {raw}"
        k, v = [p.strip() for p in raw.split(":", 1)]
        if v in (">", ">-", "|", "|-") or not v:
            cur_k, buf, is_list = k, [], (not v)
        elif v.startswith("[") and v.endswith("]"):
            data[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        elif v.lower() in ("true", "false"):
            data[k] = v.lower() == "true"
        else:
            data[k] = v.strip("'\"")
    return data, ""
AUDITOR_FORBIDDEN_TOOLS = frozenset(("Write", "Edit", "NotebookEdit", "MultiEdit"))
def _frontmatter_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]
def validate_repository_assets(workspace: Path) -> list[str]:
    """Validate plugin manifests, rules/AGENTS.md cap, 4 JIT blocks, read-only auditor agents, and SKILL.md budgets/links."""
    errors: list[str] = []
    real_ws = workspace.resolve()
    manifest = real_ws / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        pdata = state_mod.read_json_file(manifest)
        if pdata is None or not str(pdata.get("name") or "").strip():
            errors.append(".claude-plugin/plugin.json invalid or missing 'name'")
    for rel in ("hooks/hooks.json", ".mcp.json"):
        if (real_ws / rel).is_file():
            data = state_mod.read_json_file(real_ws / rel)
            key = "hooks" if rel.startswith("hooks/") else "mcpServers"
            if data is None or not isinstance(data.get(key), dict):
                errors.append(f"{rel} invalid or missing '{key}' object")
    rules_md = real_ws / "rules" / "AGENTS.md"
    if rules_md.is_file() and len(rules_md.read_bytes()) > RULES_AGENTS_MAX_BYTES:
        errors.append(f"rules/AGENTS.md exceeds {RULES_AGENTS_MAX_BYTES} bytes")
    plat = real_ws / "skills" / "spec-governance" / "references" / "platform-contracts.md"
    if plat.is_file():
        ptxt = plat.read_text(encoding="utf-8", errors="replace")
        for pid in PLATFORM_IDS:
            if not extract_jit_block(ptxt, pid):
                errors.append(f"platform-contracts.md missing JIT block for '{pid}'")

    if (real_ws / "agents").is_dir():
        for amd in sorted((real_ws / "agents").glob("*.md")):
            rel, txt = amd.relative_to(real_ws), amd.read_text(encoding="utf-8", errors="replace")
            fm, err = _parse_frontmatter(txt)
            if fm is None:
                errors.append(f"{rel}: {err}")
                continue
            for req in ("name", "description", "tools"):
                if req not in fm:
                    errors.append(f"{rel}: missing '{req}'")
            granted = set(_frontmatter_list(fm.get("tools"))) & AUDITOR_FORBIDDEN_TOOLS
            if granted:
                errors.append(f"{rel}: auditor must not grant {', '.join(sorted(granted))}")

    if (real_ws / "skills").is_dir():
        for smd in sorted((real_ws / "skills").glob("*/SKILL.md")):
            rel, txt = smd.relative_to(real_ws), smd.read_text(encoding="utf-8", errors="replace")
            fm, err = _parse_frontmatter(txt)
            if fm is None:
                errors.append(f"{rel}: {err}")
                continue
            if fm.get("name") != smd.parent.name:
                errors.append(f"{rel}: name '{fm.get('name')}' != folder '{smd.parent.name}'")
            desc = str(fm.get("description") or "").strip()
            if not desc or len(desc) > SKILL_DESC_MAX_CHARS:
                errors.append(f"{rel}: description length ({len(desc)}) outside 1..{SKILL_DESC_MAX_CHARS}")
            for raw_link in MD_LINK_RE.findall(txt):
                lnk = raw_link.strip().split("#", 1)[0].strip()
                if not lnk or "://" in lnk or lnk.startswith(("mailto:", "<")):
                    continue
                if Path(lnk).is_absolute():
                    errors.append(f"{rel}: external/absolute link forbidden '{raw_link}'")
                    continue
                cand_norm = os.path.normpath(os.path.join(str(smd.parent), lnk))
                ws_str = str(real_ws)
                if not (cand_norm == ws_str or cand_norm.startswith(ws_str.rstrip(os.sep) + os.sep)):
                    errors.append(f"{rel}: link escapes workspace '{raw_link}'")
                elif not Path(cand_norm).exists():
                    errors.append(f"{rel}: broken relative link '{raw_link}'")
    return errors
def cmd_validate_plan(args: Any, ctx: HarnessContext) -> GateResult:
    raw_plan = str(getattr(args, "plan", "PLAN.md") or "PLAN.md")
    plan_path = resolve_plan_path(ctx, raw_plan)
    if plan_path is None:
        return GateResult(ok=False, gate="validate-plan", summary=f"plan-not-found-or-outside-project:{raw_plan}")
    plan_text = plan_path.read_text(encoding="utf-8", errors="replace")
    plan_sha, code_sha = state_mod.sha256_text(plan_text), state_mod.compute_code_tree_sha(ctx.main_project_root)
    phases, errors = parse_and_validate_plan_text(plan_text)
    rel_name = plan_path.relative_to(ctx.main_project_root).as_posix()

    cap_sizes: dict[int, int] = {}
    for p in phases:
        if p.phase >= 1:
            _, blen = render_phase_brief(p, ctx.main_project_root, rel_name, code_sha, plan_sha)
            cap_sizes[p.phase] = blen
            if blen > PHASE_BRIEF_MAX_BYTES:
                errors.append(f"Faz {p.phase}: phase-brief.md ({blen} bytes) exceeds {PHASE_BRIEF_MAX_BYTES} byte cap")
    if getattr(args, "check_assets", False):
        errors.extend(validate_repository_assets(ctx.workspace))
    if errors:
        return GateResult(ok=False, gate="validate-plan", summary=f"errors={len(errors)} plan={rel_name}", details=errors, data={"errors": errors, "capsuleBytes": cap_sizes})
    return GateResult(ok=True, gate="validate-plan", summary=f"phases={len(phases)} maxCapsuleBytes={max(cap_sizes.values(), default=0)}/{PHASE_BRIEF_MAX_BYTES}", data={"phases": [p.phase for p in phases], "capsuleBytes": cap_sizes, "planSha256": plan_sha})
def _write_phase_capsule_and_track(ctx: HarnessContext, phase: PhaseSpec, plan_rel_name: str, code_sha: str, plan_sha: str) -> tuple[Path, int]:
    sdir = ctx.state_root / state_mod.slugify_branch(phase.branch_name)
    t_payload = {
        "class": "full_project", "phase": phase.phase, "slug": phase.slug, "branch": phase.branch_name,
        "confidence": 1.0, "modifyFiles": phase.modify_files, "createFiles": phase.create_files,
        "maxNewFiles": phase.max_new_files, "maxNetLoc": phase.max_net_loc, "timestamp": state_mod.utc_now_iso(),
    }
    ok, err = validate_stamp_payload("track", t_payload)
    if not ok:
        raise ValueError(err)
    brief_text, blen = render_phase_brief(phase, ctx.main_project_root, plan_rel_name, code_sha, plan_sha)
    if blen > PHASE_BRIEF_MAX_BYTES:
        raise ValueError(f"Faz {phase.phase} phase-brief.md ({blen} bytes) exceeds {PHASE_BRIEF_MAX_BYTES} bytes")
    with state_mod.locked_state_file(sdir, "phase-capsule"):
        state_mod.atomic_write_json(sdir, "track.json", t_payload)
        return state_mod.atomic_write_text(sdir / "phase-brief.md", brief_text), blen
def _dependencies_merged_on_base(main_root: Path, base_ref: str, phase: PhaseSpec, by_num: dict[int, PhaseSpec]) -> bool:
    for dep_num in phase.depends_on:
        dep = by_num.get(dep_num)
        if dep is None:
            return False
        if not dep.create_files:
            b_check = state_mod.run_git(main_root, ["rev-parse", "--verify", "--quiet", f"refs/heads/{dep.branch_name}"])
            if b_check.returncode != 0 or state_mod.run_git(main_root, ["merge-base", "--is-ancestor", f"refs/heads/{dep.branch_name}", base_ref]).returncode != 0:
                return False
        for cf in dep.create_files:
            if state_mod.run_git(main_root, ["cat-file", "-e", f"{base_ref}:{cf}"]).returncode != 0:
                return False
    return True
def refresh_phase_brief_if_stale(ctx: HarnessContext, plan_path: Optional[Path] = None) -> bool:
    """Refresh active branch's phase-brief.md when codeTreeSha or planSha256 changed."""
    brief_file, track_file = ctx.branch_state_dir / "phase-brief.md", ctx.branch_state_dir / "track.json"
    resolved_plan = plan_path if (plan_path is not None and state_mod.is_path_within(ctx.main_project_root, plan_path) and plan_path.is_file()) else resolve_plan_path(ctx, "PLAN.md")
    if not brief_file.is_file() or not track_file.is_file() or resolved_plan is None:
        return False
    base_ref = state_mod.resolve_base_branch(ctx.main_project_root, str(ctx.config.get("baseBranch") or ""))
    if not base_ref:
        return False
    plan_text = resolved_plan.read_text(encoding="utf-8", errors="replace")
    plan_sha = state_mod.sha256_text(plan_text)
    code_sha = state_mod.compute_code_tree_sha(ctx.main_project_root, base_ref)
    meta = dict(BRIEF_META_RE.findall(brief_file.read_text(encoding="utf-8", errors="replace")))
    if meta.get("codeTreeSha") == code_sha and meta.get("planSha256") == plan_sha:
        return False
    phases, errs = parse_and_validate_plan_text(plan_text)
    phase_num = (state_mod.read_json_file(track_file) or {}).get("phase")
    matched = [p for p in phases if p.phase == phase_num or p.branch_name == ctx.branch] if not errs else []
    if not matched:
        return False
    rel_name = resolved_plan.relative_to(ctx.main_project_root).as_posix()
    _write_phase_capsule_and_track(ctx, matched[0], rel_name, code_sha, plan_sha)
    return True
def cmd_init_worktrees(args: Any, ctx: HarnessContext) -> GateResult:
    raw_plan = str(getattr(args, "plan", "PLAN.md") or "PLAN.md")
    plan_path = resolve_plan_path(ctx, raw_plan)
    if plan_path is None:
        return GateResult(ok=False, gate="init-worktrees", summary=f"plan-not-found-or-outside-project:{raw_plan}")
    val_res = cmd_validate_plan(args, ctx)
    if not val_res.ok:
        val_res.gate = "init-worktrees"
        return val_res

    plan_text = plan_path.read_text(encoding="utf-8", errors="replace")
    plan_sha = state_mod.sha256_text(plan_text)
    phases, _ = parse_and_validate_plan_text(plan_text)
    by_num = {p.phase: p for p in phases}
    base_ref = state_mod.resolve_base_branch(ctx.main_project_root, str(ctx.config.get("baseBranch") or ""))
    if not base_ref:
        return GateResult(ok=False, gate="init-worktrees", summary="missing-base-branch")
    code_sha = state_mod.compute_code_tree_sha(ctx.main_project_root, base_ref)
    if code_sha == "UNBORN":
        return GateResult(ok=False, gate="init-worktrees", summary="unborn-base-branch")

    exp_phase, is_refresh = getattr(args, "phase", None), bool(getattr(args, "refresh", False))
    wt_root = ctx.main_project_root / ".worktrees"
    if exp_phase is not None:
        if exp_phase not in by_num or exp_phase < 1:
            return GateResult(ok=False, gate="init-worktrees", summary=f"invalid-phase:{exp_phase}")
        if not _dependencies_merged_on_base(ctx.main_project_root, base_ref, by_num[exp_phase], by_num):
            return GateResult(ok=False, gate="init-worktrees", summary=f"dependencies-not-merged-on-{base_ref}:faz-{exp_phase}")
        selected = [by_num[exp_phase]]
    elif is_refresh:
        selected = [p for p in phases if p.phase >= 1 and ((wt_root / p.branch_name).is_dir() or (ctx.state_root / state_mod.slugify_branch(p.branch_name) / "phase-brief.md").is_file())]
    else:
        selected = [p for p in phases if p.phase >= 1 and _dependencies_merged_on_base(ctx.main_project_root, base_ref, p, by_num)]

    if not selected:
        return GateResult(ok=False, gate="init-worktrees", summary=f"no-eligible-phases-merged-on-{base_ref}")

    rel_name = plan_path.relative_to(ctx.main_project_root).as_posix()
    created_wts, capsules = [], {}
    for phase in selected:
        wt_dir = wt_root / phase.branch_name
        if not is_refresh and not wt_dir.exists():
            wt_root.mkdir(parents=True, exist_ok=True)
            b_exists = state_mod.run_git(ctx.main_project_root, ["rev-parse", "--verify", "--quiet", f"refs/heads/{phase.branch_name}"]).returncode == 0
            g_args = ["worktree", "add", str(wt_dir), phase.branch_name] if b_exists else ["worktree", "add", "-b", phase.branch_name, str(wt_dir), base_ref]
            ares = state_mod.run_git(ctx.main_project_root, g_args, timeout_sec=30)
            if ares.returncode != 0:
                return GateResult(ok=False, gate="init-worktrees", summary=f"git-worktree-add-failed:{phase.branch_name}", details=[ares.stderr.strip() or ares.stdout.strip()])
        created_wts.append(f".worktrees/{phase.branch_name}")
        _, bsize = _write_phase_capsule_and_track(ctx, phase, rel_name, code_sha, plan_sha)
        capsules[phase.branch_name] = bsize
    return GateResult(ok=True, gate="init-worktrees", summary=f"initialized={len(selected)} worktrees={','.join(p.branch_name for p in selected)}", data={"worktrees": created_wts, "capsuleBytes": capsules, "codeTreeSha": code_sha, "planSha256": plan_sha})
