# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
# Self-improving loop (read-only): mutant memory hints and the retro report.
# Everything here reads .harness/metrics.jsonl and returns TEXT; nothing edits
# hooks.json, stamp-gate, guards, rules, skills or lessons.md.
from __future__ import annotations

MUTANT_MEMORY_MIN_REPEATS = 2
CALIBRATION_MIN_RUNS = 3
RETRO_DEFAULT_OUT = Path(".harness") / "state" / "retro-report.md"
_BUILTIN_PROFILE_EXTS = {
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".cs", ".kt", ".kts", ".java", ".swift",
    ".py", ".go", ".rs",
}

_MUTATOR_TDD_HINTS = (
    ("boundary", "write a failing test at the exact boundary values (n-1, n, n+1) before touching the code."),
    ("negat", "assert both the true and the false branch of each condition with distinct expected results."),
    ("conditional", "assert both the true and the false branch of each condition with distinct expected results."),
    ("arith", "assert exact computed values with inputs where +,-,*,/ give different results."),
    ("math", "assert exact computed values with inputs where +,-,*,/ give different results."),
    ("return", "assert the exact returned value, not just that something is returned."),
    ("void", "assert the observable side effect of the call (state change, emitted event, written data)."),
    ("increment", "assert the value after the step, with a loop/counter long enough to expose off-by-one."),
)


def _tdd_hint_for(mutator: str) -> str:
    low = mutator.lower()
    for key, hint in _MUTATOR_TDD_HINTS:
        if key in low:
            return hint
    return "write a failing test that pins the exact behaviour this mutant changes."


def _sanitize_retro_text(val: Any) -> str:
    """Strip CR, LF, and backticks from untrusted metric strings before rendering Markdown."""
    return re.sub(r"[\r\n`]+", "", str(val or "")).strip()


def _module_of(path: str) -> str:
    clean = _sanitize_retro_text(path)
    parent = clean.replace("\\", "/").rsplit("/", 1)[0] if "/" in clean else "."
    return parent or "."


def _survivor_stats(records: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Aggregate survived mutants into ``{(mutator, module): {count, files}}``."""
    stats: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in records:
        if rec.get("gate") != "mutation":
            continue
        for s in rec.get("survived") or []:
            if not isinstance(s, dict) or not s.get("file"):
                continue
            clean_file = _sanitize_retro_text(s["file"])
            if not clean_file:
                continue
            clean_mut = _sanitize_retro_text(s.get("mutator") or "unknown") or "unknown"
            key = (clean_mut, _module_of(clean_file))
            ent = stats.setdefault(key, {"count": 0, "files": set()})
            ent["count"] += 1
            ent["files"].add(clean_file)
    return stats


def mutant_memory_hints(records: list[dict[str, Any]]) -> list[str]:
    """PROPOSED TDD hints for (mutator, module) pairs that survive repeatedly. Text only."""
    stats = _survivor_stats(records)
    hints: list[str] = []
    for (mutator, module), ent in sorted(stats.items(), key=lambda kv: (-kv[1]["count"], kv[0])):
        if ent["count"] < MUTANT_MEMORY_MIN_REPEATS:
            continue
        hints.append(
            f"- PROPOSED TDD hint [{module}]: {mutator} mutants survived x{ent['count']} "
            f"across {len(ent['files'])} file(s) - {_tdd_hint_for(mutator)}"
        )
    return hints


def _pct(num: int, den: int) -> str:
    return f"{(100 * num / den):.0f}%" if den else "n/a"


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    return (s[mid - 1] + s[mid]) / 2.0 if n % 2 == 0 else s[mid]


def compute_threshold_calibration(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """Inspect scored mutation runs and return a human-approved calibration suggestion (never writes config)."""
    scored = [
        r for r in metrics
        if isinstance(r, dict)
        and r.get("gate") == "mutation"
        and _is_num(r.get("score"))
        and _is_num(r.get("threshold"))
    ]
    count = len(scored)
    if count < CALIBRATION_MIN_RUNS:
        return {
            "status": "insufficient_data",
            "count": count,
            "mean": None,
            "median": None,
            "min": None,
            "currentThreshold": None,
            "suggestedThreshold": None,
            "recommendation": f"Yeterli skorlu mutasyon koşusu yok ({count}/{CALIBRATION_MIN_RUNS}); eşik kalibrasyonu için en az {CALIBRATION_MIN_RUNS} skorlu koşu gerekli.",
        }
    scores = [float(r["score"]) for r in scored]
    thresholds = [float(r["threshold"]) for r in scored]
    mean_score = round(sum(scores) / count, 2)
    median_score = round(_median(scores), 2)
    min_score = round(min(scores), 2)
    current_threshold = round(_median(thresholds), 2)
    fail_count = sum(1 for r in scored if str(r.get("verdict") or "").lower() == "fail")
    breaker_count = sum(1 for r in scored if r.get("circuitBreakerTripped") is True)

    if mean_score >= current_threshold + 10 and min_score >= current_threshold:
        raw = int((mean_score + current_threshold) // 2)
        suggested = min(95, int(round(raw / 5.0) * 5))
        if suggested <= current_threshold:
            suggested = min(95, int(current_threshold) + 5)
        return {
            "status": "tighten",
            "count": count,
            "mean": mean_score,
            "median": median_score,
            "min": min_score,
            "currentThreshold": current_threshold,
            "suggestedThreshold": suggested,
            "recommendation": (
                f"PROPOSED threshold tightening: ortalama skor {mean_score:.1f} (medyan {median_score:.1f}, "
                f"min {min_score:.1f}) mevcut eşiğin ({current_threshold:g}) en az 10 puan üzerinde. "
                f"İnsan onayıyla eşiği {suggested} seviyesine yükseltmeyi değerlendirin."
            ),
        }
    if mean_score < current_threshold and (fail_count >= 2 or breaker_count >= 1):
        return {
            "status": "review",
            "count": count,
            "mean": mean_score,
            "median": median_score,
            "min": min_score,
            "currentThreshold": current_threshold,
            "suggestedThreshold": None,
            "recommendation": (
                f"PROPOSED threshold/test review: ortalama skor {mean_score:.1f} mevcut eşiğin ({current_threshold:g}) "
                f"altında ve tekrarlayan FAIL/devre kesici var ({fail_count} FAIL, {breaker_count} devre kesici). "
                "Önce zayıf testleri güçlendirin veya geçiş döneminde eşiği kademeli uygulayın."
            ),
        }
    return {
        "status": "calibrated",
        "count": count,
        "mean": mean_score,
        "median": median_score,
        "min": min_score,
        "currentThreshold": current_threshold,
        "suggestedThreshold": None,
        "recommendation": (
            f"Mevcut eşik ({current_threshold:g}) dengeli görünüyor "
            f"(ortalama {mean_score:.1f}, medyan {median_score:.1f}, min {min_score:.1f})."
        ),
    }


def _draft_profile_suggestions(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build text-only .harness/mutation.json draft suggestions from successful LLM mutation runs."""
    unknown_exts: dict[str, set[str]] = {}
    has_llm_tool_pass = False
    for rec in records:
        if rec.get("gate") != "mutation":
            continue
        if str(rec.get("verdict") or "").lower() != "pass":
            continue
        mode = str(rec.get("mode") or "").lower()
        tool = str(rec.get("tool") or "").lower()
        if mode != "llm" and tool != "llm":
            continue
        if tool == "llm":
            has_llm_tool_pass = True
        paths: list[str] = []
        for f in rec.get("changedFiles") or []:
            if isinstance(f, str) and f:
                paths.append(f)
        for s in rec.get("survived") or []:
            if isinstance(s, dict) and s.get("file"):
                paths.append(str(s["file"]))
        for p in paths:
            clean_p = _sanitize_retro_text(p)
            if not clean_p:
                continue
            base = clean_p.replace("\\", "/").rsplit("/", 1)[-1]
            if "." not in base:
                continue
            ext = "." + base.rsplit(".", 1)[-1].lower()
            if ext not in _BUILTIN_PROFILE_EXTS:
                unknown_exts.setdefault(ext, set()).add(clean_p)

    drafts: list[dict[str, Any]] = []
    for ext in sorted(unknown_exts):
        slug = re.sub(r"[^a-z0-9]+", "", ext.lstrip(".")) or "lang"
        drafts.append({
            "ext": ext,
            "files": sorted(unknown_exts[ext])[:5],
            "snippet": {
                "id": f"custom-{slug}",
                "detect": [f"*{ext}"],
                "check": "command -v <mutation-tool>",
                "run": "<mutation-tool> --mutate {changed_files}",
                "report": "reports/mutation.json",
                "parser": "stryker",
            },
        })
    if not drafts and has_llm_tool_pass:
        drafts.append({
            "ext": "(llm)",
            "files": [],
            "snippet": {
                "id": "custom-llm-migrated",
                "detect": ["<project-marker-file>"],
                "check": "command -v <mutation-tool>",
                "run": "<mutation-tool> --mutate {changed_files}",
                "report": "reports/mutation.json",
                "parser": "stryker",
            },
        })
    return drafts


def validate_retro_out_path(workspace: Path, raw_out: str) -> tuple[Optional[Path], str]:
    """Validate ``retro --out`` path using a strict allowlist: only ``.md`` files directly inside ``.harness/state/``."""
    out_path = Path(raw_out) if raw_out else RETRO_DEFAULT_OUT
    if not out_path.is_absolute():
        out_path = workspace / out_path
    if out_path.is_symlink():
        return None, f"Error: retro --out cannot target a symlink '{out_path}'"
    try:
        real_ws = Path(os.path.realpath(str(workspace)))
        allowed_dir = Path(os.path.realpath(str(real_ws / ".harness" / "state")))
        real_out = Path(os.path.realpath(str(out_path)))
    except OSError as exc:
        return None, f"Error: cannot resolve retro --out path: {exc}"
    if real_out.parent != allowed_dir:
        return None, (
            f"Error: retro --out must be a .md file directly inside '{allowed_dir}' (got '{out_path}')"
        )
    fname_lower = real_out.name.lower()
    if not fname_lower.endswith(".md"):
        return None, f"Error: retro --out must have a .md extension (got '{out_path}')"
    if fname_lower in PROTECTED_HARNESS_STATE_FILES:
        return None, f"Error: retro --out cannot overwrite protected state file '{out_path}'"
    return real_out, ""


def retro_report(workspace: Path, last: int = 0) -> str:
    """Build the Markdown retro report from metrics. Pure text; writes nothing."""
    records = read_metrics(workspace)
    if last > 0:
        records = records[-last:]
    per_gate: dict[str, dict[str, int]] = {}
    mut_modes = {"total": 0, "skipped": 0, "llm": 0}
    breaker = 0
    errors: dict[str, int] = {}
    for rec in records:
        gate = _sanitize_retro_text(rec.get("gate") or "unknown") or "unknown"
        verdict = _sanitize_retro_text(rec.get("verdict") or "").lower()
        g = per_gate.setdefault(gate, {"total": 0, "fail": 0})
        g["total"] += 1
        if verdict == "fail":
            g["fail"] += 1
        if rec.get("circuitBreakerTripped") is True:
            breaker += 1
        if verdict == "error":
            tool_s = _sanitize_retro_text(rec.get("tool") or "?") or "?"
            mode_s = _sanitize_retro_text(rec.get("mode") or "?") or "?"
            reason_s = _sanitize_retro_text(rec.get("reason") or "")
            label = f"{gate}/error ({tool_s}, {mode_s})" + (f" [{reason_s[:80]}]" if reason_s else "")
            errors[label] = errors.get(label, 0) + 1
        if gate == "mutation":
            mut_modes["total"] += 1
            mode = _sanitize_retro_text(rec.get("mode") or "")
            if verdict == "skipped" or mode == "skipped":
                mut_modes["skipped"] += 1
            elif verdict == "needs_llm" or mode == "llm":
                mut_modes["llm"] += 1
    # v1.0.6: full vs incremental vs carried (test-only) mutation runs; records without runKind are 1.0.5 full runs.
    kinds: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("gate") != "mutation" or str(rec.get("verdict") or "").lower() not in ("pass", "fail"):
            continue
        kind = _sanitize_retro_text(rec.get("runKind") or "full") or "full"
        k = kinds.setdefault(kind, {"n": 0, "secs": [], "rerun": 0, "carried": 0})
        k["n"] += 1
        if _is_num(rec.get("durationSec")):
            k["secs"].append(float(rec["durationSec"]))
        if _is_num(rec.get("rerunFileCount")):
            k["rerun"] += int(rec["rerunFileCount"])
        if _is_num(rec.get("carriedFileCount")):
            k["carried"] += int(rec["carriedFileCount"])
    stats = _survivor_stats(records)
    by_mutator: dict[str, int] = {}
    for (mutator, _mod), ent in stats.items():
        by_mutator[mutator] = by_mutator.get(mutator, 0) + ent["count"]

    out = ["# Harness Retro", "", f"Kayıt sayısı: {len(records)}", "", "## Gate FAIL oranları", ""]
    if per_gate:
        out += ["| Kapı | Toplam | FAIL | Oran |", "|---|---|---|---|"]
        for gate in sorted(per_gate):
            g = per_gate[gate]
            out.append(f"| {gate} | {g['total']} | {g['fail']} | {_pct(g['fail'], g['total'])} |")
    else:
        out.append("(metrik yok)")
    out += ["", "## En çok başarısız olan kapılar", ""]
    failing = sorted(((g, v["fail"]) for g, v in per_gate.items() if v["fail"]), key=lambda kv: (-kv[1], kv[0]))
    out += [f"- {g}: {n} FAIL" for g, n in failing[:5]] or ["- (FAIL yok)"]
    out += ["", f"Devre kesici (exit 43): {breaker}", ""]
    out += [
        "## Mutasyon modu dağılımı",
        "",
        f"- Toplam mutasyon koşusu: {mut_modes['total']}",
        f"- skipped/llm payı: {_pct(mut_modes['skipped'] + mut_modes['llm'], mut_modes['total'])} "
        f"(skipped {mut_modes['skipped']}, llm {mut_modes['llm']})",
        "",
        "## Mutasyon koşu türleri (tam / artımlı / taşınan)",
        "",
    ]
    if kinds:
        out += ["| Tür | Koşu | Ort. süre (sn) | Toplam süre (sn) | Yeniden koşan dosya | Taşınan dosya |", "|---|---|---|---|---|---|"]
        for kind in sorted(kinds):
            k = kinds[kind]
            avg = f"{sum(k['secs']) / len(k['secs']):.0f}" if k["secs"] else "n/a"
            out.append(f"| {kind} | {k['n']} | {avg} | {sum(k['secs']):.0f} | {k['rerun']} | {k['carried']} |")
        full_secs, inc_secs = kinds.get("full", {}).get("secs", []), kinds.get("incremental", {}).get("secs", [])
        if full_secs and inc_secs:
            out += ["", f"- Artımlı koşu ortalaması tam koşunun {_pct(int(sum(inc_secs) / len(inc_secs)), int(sum(full_secs) / len(full_secs)))} kadarı."]
    else:
        out.append("(mutasyon koşusu yok)")
    out += [
        "",
        "## En çok hayatta kalan mutatörler",
        "",
    ]
    out += [f"- {m}: {n}" for m, n in sorted(by_mutator.items(), key=lambda kv: (-kv[1], kv[0]))[:5]] or ["- (yok)"]
    out += ["", "## Tekrarlayan hata sınıfları", ""]
    rep = sorted(((k, n) for k, n in errors.items() if n >= 2), key=lambda kv: (-kv[1], kv[0]))
    out += [f"- {k}: {n}" for k, n in rep] or ["- (tekrarlayan hata yok)"]

    out += ["", "## PROPOSED harness changes", "",
            "> Yalnızca öneridir; otomatik uygulanmaz. Onay sonrası normal feature dalı + PR ile, tüm kapılardan geçerek uygulanır.", ""]
    props: list[str] = list(mutant_memory_hints(records))
    if breaker:
        props.append(f"- Devre kesici {breaker} kez tetiklendi: ilgili kapının fix-round yönergesini ve test stratejisini gözden geçirin.")
    if mut_modes["total"] and (mut_modes["skipped"] + mut_modes["llm"]) * 2 > mut_modes["total"]:
        props.append(
            "- Mutasyon koşularının yarısından fazlası skipped/llm: proje için uygun yerleşik profili "
            "(Stryker/PIT/Muter/mutmut/go-mutesting/cargo-mutants) veya `.harness/mutation.json` yapılandırmasını değerlendirin."
        )
    for k, n in rep:
        props.append(f"- Tekrarlayan hata sınıfı {k} (x{n}): kök nedeni araştırın (araç kurulumu, zaman aşımı, sağlayıcı).")
    for g, n in failing:
        if g == "pre-pr" and n >= 2:
            props.append("- Pre-PR sık FAIL veriyor: tekrar eden bulguları TDD adımına kontrol olarak ekleyin.")
    out += props or ["- (öneri yok)"]

    cal = compute_threshold_calibration(records)
    out += [
        "",
        "## Eşik kalibrasyonu önerisi",
        "",
        "> Yalnızca öneridir; `.harness/mutation.json`, kural veya hook dosyaları asla otomatik değiştirilmez.",
        "",
    ]
    if cal["count"] >= CALIBRATION_MIN_RUNS:
        out.append(
            f"- Skorlu koşu: {cal['count']} | Ortalama: {cal['mean']:.1f} | "
            f"Medyan: {cal['median']:.1f} | Min: {cal['min']:.1f} | Mevcut eşik: {cal['currentThreshold']:g}"
        )
    out.append(f"- {cal['recommendation']}")

    drafts = _draft_profile_suggestions(records)
    if drafts:
        out += [
            "",
            "## Taslak mutasyon profili önerisi",
            "",
            "> Yalnızca inceleme taslağıdır; `.harness/mutation.json` dosyası otomatik oluşturulmaz. Onay sonrası ekleyin.",
            "",
        ]
        for d in drafts:
            sample = f" (ör. {', '.join(d['files'])})" if d["files"] else ""
            out.append(f"- `mode: llm` başarılı koşular tespit edildi (`{d['ext']}`{sample}); `.harness/mutation.json` taslağı:")
            out.append("```json")
            out.append(json.dumps(d["snippet"], indent=2, ensure_ascii=False))
            out.append("```")
    return "\n".join(out) + "\n"
