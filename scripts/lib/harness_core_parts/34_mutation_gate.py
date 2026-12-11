# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

MAX_MUTATION_ROUNDS = 2
MAX_MUTATION_CONSECUTIVE_ERRORS = 3
MIN_MUTATION_THRESHOLD = 70
MUTATION_STAMP_FILE = "mutation.json"
MUTATION_ROUNDS_FILE = "mutation-rounds.json"
METRICS_FILENAME = "metrics.jsonl"
MAX_METRIC_SURVIVED = 20


def append_metric(workspace: Path, record: dict[str, Any]) -> None:
    """Append one JSON line to ``.harness/metrics.jsonl`` (git-excluded). Best effort: never raises."""
    try:
        get_state_dir(workspace)  # also ensures .harness is git-excluded
        harness_dir = workspace / ".harness"
        line = json.dumps({**record, "ts": utc_now_iso()}, ensure_ascii=False, sort_keys=True)
        with locked_state_file(harness_dir, "metrics"):
            with open(harness_dir / METRICS_FILENAME, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:  # noqa: BLE001 - telemetry must never fail a gate
        pass


def read_metrics(workspace: Path) -> list[dict[str, Any]]:
    """Return parsed metric records, skipping blank or malformed lines."""
    path = workspace / ".harness" / METRICS_FILENAME
    records: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return records
    for raw in text.splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def _mutation_rounds_state(state_dir: Path) -> dict[str, Any]:
    rounds_path = state_dir / MUTATION_ROUNDS_FILE
    exists_on_disk = os.path.exists(rounds_path) or os.path.islink(rounds_path)
    raw = read_json_file(rounds_path)
    if exists_on_disk and not isinstance(raw, dict):
        return {
            "completedRounds": MAX_MUTATION_ROUNDS,
            "consecutiveErrors": MAX_MUTATION_CONSECUTIVE_ERRORS,
            "circuitBreakerTripped": True,
        }
    raw = raw or {}

    def _nn(key: str) -> int:
        val = raw.get(key)
        return val if type(val) is int and val >= 0 else 0

    return {
        "completedRounds": _nn("completedRounds"),
        "consecutiveErrors": _nn("consecutiveErrors"),
        "circuitBreakerTripped": raw.get("circuitBreakerTripped") is True,
    }


def _write_mutation_rounds(state_dir: Path, branch: str, st: dict[str, Any], last_status: str) -> None:
    payload = {
        "branch": branch,
        "maxRounds": MAX_MUTATION_ROUNDS,
        "completedRounds": st["completedRounds"],
        "consecutiveErrors": st["consecutiveErrors"],
        "circuitBreakerTripped": st["circuitBreakerTripped"],
        "latestStatus": last_status,
        "timestamp": utc_now_iso(),
    }
    atomic_write_json(state_dir, MUTATION_ROUNDS_FILE, payload)


def _run_mutation_tool(
    workspace: Path, base: str, threshold: str, llm_report: str, dry_run: bool = False
) -> tuple[dict[str, Any], int]:
    """Invoke ``scripts/lib/mutation/run.py``; return ``(result_json, exit_code)``."""
    runner = PLUGIN_ROOT / "scripts" / "lib" / "mutation" / "run.py"
    cmd = [sys.executable, "-B", str(runner), "--workspace", str(workspace), "--base", base, "--threshold", threshold]
    cmd += ["--llm-report", llm_report] if llm_report else ["--llm-fallback"]
    if dry_run:
        cmd.append("--dry-run")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "error", "reason": "mutation runner timed out"}, 2
    except OSError as exc:
        return {"status": "error", "reason": f"cannot run mutation runner: {exc}"}, 2
    try:
        res = json.loads(proc.stdout)
    except ValueError:
        res = None
    if not isinstance(res, dict) or res.get("status") not in (
        "pass", "fail", "skipped", "needs_llm", "error", "dry_run"
    ):
        reason = (proc.stderr or proc.stdout or "mutation runner produced no valid result").strip()[:300]
        return {"status": "error", "reason": reason}, 2
    return res, proc.returncode


def mutation_gate_run(
    workspace: Path,
    auto_stamp: bool = False,
    threshold: str = "70",
    llm_report: str = "",
    reset_rounds: bool = False,
    dry_run: bool = False,
) -> tuple[int, str, str]:
    """Run the mutation gate; stamp ``mutation.json`` on pass/skipped; enforce the 2-round circuit breaker.

    Returns ``(exit_code, stdout_text, stderr_text)``. Exit: 0 pass/skipped/needs_llm/exempt,
    1 fail (fix round remains), 2 error, 43 circuit breaker.
    """
    try:
        float(threshold)
    except ValueError:
        return 1, "", f"Error: mutation --threshold must be a number (got '{threshold}')"
    if llm_report and not Path(llm_report).is_absolute():
        llm_report = str((workspace / llm_report).resolve())

    if dry_run:
        # Read-only: validates config and prints groups/units/commands/cwd. Touches no stamp, round
        # counter, consecutive-error counter or metrics, and starts no mutation tool.
        res, rc = _run_mutation_tool(workspace, _resolve_base_branch(workspace) or "main", threshold, "", dry_run=True)
        return (0 if res.get("status") == "dry_run" else (rc or 2)), json.dumps(res, indent=2, ensure_ascii=False), ""

    live_head = get_head_oid(workspace)
    if live_head == "UNBORN":
        return 1, "", "Error: mutation failed: repository HEAD is UNBORN (no commits found)"

    branch = get_branch_name(workspace)
    state_dir = get_state_dir(workspace)

    if reset_rounds:
        with locked_state_file(state_dir, "mutation"):
            _write_mutation_rounds(
                state_dir, branch, {"completedRounds": 0, "consecutiveErrors": 0, "circuitBreakerTripped": False}, "reset"
            )
        return 0, "", "Mutation circuit breaker rounds reset."

    if get_branch_track(workspace) == "quick_fix":
        return 0, "", "Mutation gate exempt: quick_fix track (no mutation stamp required)."

    if _has_dirty_code_working_tree(workspace):
        dirty_reason = "working tree has uncommitted changes; commit before running mutation gate"
        out = {"status": "error", "mode": "error", "reason": dirty_reason, "stamped": False}
        return 2, json.dumps(out, indent=2, ensure_ascii=False), f"Error: {dirty_reason}"

    with locked_state_file(state_dir, "mutation"):
        st = _mutation_rounds_state(state_dir)
        if st["circuitBreakerTripped"]:
            return (
                REVIEW_CIRCUIT_BREAKER_EXIT,
                "",
                f"Mutation circuit breaker tripped (completedRounds={st['completedRounds']}/{MAX_MUTATION_ROUNDS}, "
                f"consecutiveErrors={st['consecutiveErrors']}/{MAX_MUTATION_CONSECUTIVE_ERRORS}). "
                "Escalate to the user; manual review required.",
            )
        round_num = st["completedRounds"] + 1
        base = _resolve_base_branch(workspace) or "main"
        head_before = get_head_oid(workspace)
        res, _ = _run_mutation_tool(workspace, base, threshold, llm_report)
        status = str(res.get("status"))
        if status in ("pass", "skipped") and (
            _has_dirty_code_working_tree(workspace) or get_head_oid(workspace) != head_before
        ):
            status = "error"
            res = dict(res)
            res["status"] = "error"
            res["reason"] = "working tree became dirty or HEAD moved during mutation run; refusing to stamp"
        tree_sha = compute_code_tree_sha(workspace)
        survived = res.get("survived") if isinstance(res.get("survived"), list) else []
        stamped = False
        rc = 0
        notice = ""

        if status in ("pass", "skipped"):
            st.update(completedRounds=0, consecutiveErrors=0)
            if auto_stamp:
                atomic_write_json(
                    state_dir,
                    MUTATION_STAMP_FILE,
                    {
                        "status": status,
                        "codeTreeSha": tree_sha,
                        "score": res.get("score"),
                        "threshold": res.get("threshold"),
                        "tool": res.get("tool"),
                        "mode": res.get("mode"),
                        "reason": str(res.get("reason") or ""),
                        "survivedCount": len(survived),
                        "branch": branch,
                        "timestamp": utc_now_iso(),
                    },
                )
                stamped = True
        elif status == "fail":
            st["completedRounds"] += 1
            st["consecutiveErrors"] = 0
            if st["completedRounds"] >= MAX_MUTATION_ROUNDS:
                st["circuitBreakerTripped"] = True
                rc = REVIEW_CIRCUIT_BREAKER_EXIT
                notice = (
                    f"Mutation circuit breaker tripped after round {st['completedRounds']}/{MAX_MUTATION_ROUNDS} FAIL. "
                    "Escalate to the user."
                )
            else:
                rc = 1
                notice = "Mutation gate FAIL: strengthen tests for survived mutants (one fix round remains)."
        elif status == "error" and res.get("errorKind") == "config":
            # Validation problem (bad override, unmatched glob, solution context...) found before the
            # tool ran: the user is still tuning the setup, so no counter is consumed.
            rc = 2
            notice = "Mutation configuration error (not counted towards the circuit breaker): fix .harness/mutation.json."
        elif status == "error":
            st["consecutiveErrors"] += 1
            rc = 2
            if st["consecutiveErrors"] >= MAX_MUTATION_CONSECUTIVE_ERRORS:
                st["circuitBreakerTripped"] = True
                rc = REVIEW_CIRCUIT_BREAKER_EXIT
                notice = f"Mutation circuit breaker tripped after {st['consecutiveErrors']} consecutive errors."
        # needs_llm: no counters change, never stamps.
        _write_mutation_rounds(state_dir, branch, st, status)

    append_metric(
        workspace,
        {
            "gate": "mutation",
            "verdict": status,
            "round": round_num,
            "score": res.get("score"),
            "threshold": res.get("threshold"),
            "changedFiles": list(res.get("changedFiles") or []),
            "survivedCount": len(survived),
            "survived": [
                {k: s.get(k) for k in ("file", "line", "mutator")} for s in survived[:MAX_METRIC_SURVIVED] if isinstance(s, dict)
            ],
            "tool": res.get("tool"),
            "mode": res.get("mode"),
            "branch": branch,
            "circuitBreakerTripped": st["circuitBreakerTripped"],
        },
    )
    out = dict(res)
    out.update(stamped=stamped, round=round_num, circuitBreakerTripped=st["circuitBreakerTripped"])
    return rc, json.dumps(out, indent=2, ensure_ascii=False), notice


def _validate_mutation_stamp_data(mut_file: Path, expected_sha: str, prefix: str) -> tuple[bool, str]:
    """Validate ``mutation.json``: status pass (score >= threshold >= 70), or skipped with reason, bound to ``codeTreeSha``."""
    if not mut_file.is_file():
        return (
            False,
            f"{prefix}: missing mutation stamp ({mut_file}); run \"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" mutation --auto-stamp",
        )
    data = read_json_file(mut_file) or {}
    status = str(data.get("status", ""))
    if status not in ("pass", "skipped"):
        return False, f"{prefix}: mutation.json status is '{status}' (expected pass or skipped)"
    if status == "skipped" and not str(data.get("reason") or "").strip():
        return False, f"{prefix}: mutation.json skipped stamp has no reason"
    if status == "pass":
        thresh = data.get("threshold")
        score = data.get("score")
        if not (isinstance(thresh, (int, float)) and not isinstance(thresh, bool) and thresh >= MIN_MUTATION_THRESHOLD):
            return (
                False,
                f"{prefix}: mutation.json threshold ({thresh}) must be numeric and >= {MIN_MUTATION_THRESHOLD}",
            )
        if not (isinstance(score, (int, float)) and not isinstance(score, bool) and score >= thresh):
            return False, f"{prefix}: mutation.json score ({score}) must be numeric and >= threshold ({thresh})"
    sha = str(data.get("codeTreeSha", ""))
    if sha != expected_sha:
        return (
            False,
            f"{prefix}: mutation.json codeTreeSha ({sha}) does not match current HEAD codeTreeSha ({expected_sha})",
        )
    return True, ""


def lessons_suggest(workspace: Path) -> list[str]:
    """Return PROPOSED lessons.md lines derived from metrics. Never writes any file."""
    records = read_metrics(workspace)
    if not records:
        return ["No metrics found (.harness/metrics.jsonl is empty or missing); nothing to propose."]
    survived_by_file: dict[str, dict[str, Any]] = {}
    pre_pr_fails: dict[str, int] = {}
    mutation_fails = 0
    for rec in records:
        gate = rec.get("gate")
        if gate == "mutation":
            if rec.get("verdict") == "fail":
                mutation_fails += 1
            for s in rec.get("survived") or []:
                if not isinstance(s, dict) or not s.get("file"):
                    continue
                ent = survived_by_file.setdefault(str(s["file"]), {"mutators": {}, "lines": set()})
                mut = str(s.get("mutator") or "unknown")
                ent["mutators"][mut] = ent["mutators"].get(mut, 0) + 1
                if isinstance(s.get("line"), int):
                    ent["lines"].add(s["line"])
        elif gate == "pre-pr" and str(rec.get("verdict")).upper() == "FAIL":
            br = str(rec.get("branch") or "unknown")
            pre_pr_fails[br] = pre_pr_fails.get(br, 0) + 1
    lines = ["PROPOSED lessons.md lines (stdout only; NOT written - human approval required):"]
    for fpath in sorted(survived_by_file):
        ent = survived_by_file[fpath]
        muts = ", ".join(f"{m} x{n}" for m, n in sorted(ent["mutators"].items()))
        at = ",".join(str(n) for n in sorted(ent["lines"])[:10])
        lines.append(
            f"- [mutation] {fpath}: survived mutants ({muts}" + (f"; lines {at}" if at else "") + ") "
            "- add assertions on exact values/boundaries for this code before relying on its tests."
        )
    if mutation_fails and not survived_by_file:
        lines.append(f"- [mutation] {mutation_fails} mutation gate FAIL(s) without survivor details - tests are too weak.")
    for br in sorted(pre_pr_fails):
        lines.append(
            f"- [pre-pr] Branch {br}: {pre_pr_fails[br]} Pre-PR review FAIL(s) - "
            "review recurring findings and add the missed check to the TDD step."
        )
    lines.extend(mutant_memory_hints(records))
    if len(lines) == 1:
        lines.append("(no recurring failures found in metrics)")
    return lines
