# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

_DRIFT_MODULE: Any = None


def _drift_module() -> Any:
    """Lazy-load ``scripts/lib/mutation/drift.py`` (shared with the mutation runner)."""
    global _DRIFT_MODULE
    if _DRIFT_MODULE is None:
        import importlib.util

        path = PLUGIN_ROOT / "scripts" / "lib" / "mutation" / "drift.py"
        spec = importlib.util.spec_from_file_location("alps_stamp_drift", str(path))
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        _DRIFT_MODULE = mod
    return _DRIFT_MODULE


def _classify_since(workspace: Path, base_head: str) -> dict[str, Any]:
    """Classify ``base_head..HEAD`` with the project's test patterns. Never raises."""
    try:
        drift = _drift_module()
        return drift.classify(str(workspace), base_head, drift.test_patterns_for(str(workspace)))
    except Exception as exc:  # noqa: BLE001 - classification must never crash a gate
        return {"state": "unknown", "reason": f"classification failed: {exc}", "prodAdded": [], "prodModified": [],
                "prodDeleted": [], "testAdded": [], "testModified": [], "testDeleted": [], "docChanged": [],
                "configChanged": []}


def _stamp_chain_intact(workspace: Path, head_oid: str, stamp_sha: str) -> bool:
    """A stamp's ``codeTreeSha`` must be the tree digest of the commit it records (headOid)."""
    return bool(head_oid) and head_oid != "UNBORN" and compute_code_tree_sha(workspace, head_oid) == stamp_sha


def _assess_stamp(workspace: Path, kind: str, stamp_file: Path, current_sha: str, prefix: str) -> tuple[str, str]:
    """Judge ``mutation.json`` (kind ``mutation``) or ``pr-review-pass.json`` (kind ``pre-pr``).

    Returns ``(state, message)``; state is ``fresh`` (exact codeTreeSha), ``valid-drift``
    (``message`` is an informational note: only test files were added/modified since the stamp)
    or ``stale`` (``message`` is the actionable error). Stricter than the mutation gate: a
    Pre-PR approval also goes stale on documentation changes and on deleted tests.
    """
    if kind == "mutation":
        ok, err = _validate_mutation_stamp_data(stamp_file, current_sha, prefix)
        file_label, rerun = "mutation.json", f'run "{PLUGIN_ROOT}/scripts/stamp-gate.sh" mutation --auto-stamp'
        what = "mutation stamp"
    else:
        ok, err, _ = _validate_pr_review_stamp_data(stamp_file, current_sha, prefix)
        file_label = "pr-review-pass.json"
        rerun = f'run "{PLUGIN_ROOT}/scripts/stamp-gate.sh" review --kind pre-pr --auto-stamp'
        what = "Pre-PR approval"
    if ok:
        return "fresh", ""
    data = read_json_file(stamp_file) if stamp_file.is_file() else None
    if not isinstance(data, dict):
        return "stale", err
    own_sha = str(data.get("codeTreeSha", ""))
    # Only a pure codeTreeSha mismatch of an otherwise valid stamp is classified; anything else is final.
    if kind == "mutation":
        own_ok, _ = _validate_mutation_stamp_data(stamp_file, own_sha, prefix)
    else:
        own_ok, _, _ = _validate_pr_review_stamp_data(stamp_file, own_sha, prefix)
    if not own_ok or own_sha == current_sha:
        return "stale", err
    head = str(data.get("headOid") or "")
    if not _stamp_chain_intact(workspace, head, own_sha):
        return "stale", f"{err}; the stamp has no verifiable commit (legacy stamp?): {rerun}"
    cls = _classify_since(workspace, head)
    drift = _drift_module()
    state = cls.get("state")
    harmless_docs = kind == "mutation" or not cls.get("docChanged")
    if state in ("test-only", "unchanged") and harmless_docs:
        note = f"{file_label}: {drift.summarize(cls)} since the {what} - {what} still valid (stamped at {own_sha[:12]})"
        return "valid-drift", note
    if state in ("test-only", "unchanged"):  # Pre-PR + documentation changes
        return "stale", f"{err}: documentation changed since the {what} ({', '.join(cls['docChanged'][:8])}); {rerun}"
    if state == "production":
        extra = " (regression mode over the changed files)" if kind == "pre-pr" else " (incremental: only changed files re-run)"
        return "stale", f"{err}: {drift.summarize(cls)}; {rerun}{extra}"
    if state == "test-removed":
        extra = "" if kind == "pre-pr" else " (affected groups re-run)"
        return "stale", f"{err}: {drift.summarize(cls)}; {rerun}{extra}"
    return "stale", f"{err}: {drift.summarize(cls)}; {rerun}"
