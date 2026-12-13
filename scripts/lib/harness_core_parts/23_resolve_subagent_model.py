# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

ROUTING_TABLE = {
    # tier: (opus / fable / custom, sonnet, opusplan, haiku / unset)
    "trivial_lookup": ("haiku", "haiku", "haiku", "haiku"),
    "bounded_execution": ("opus", "inherit", "inherit", "sonnet"),
    "multi_module_integration": ("inherit", "opus", "opus", "opus"),
    "critical_architecture_or_audit": ("inherit", "opus", "opus", "opus"),
}
ROUTING_PROFILE_ENV = "HARNESS_ROUTING_PROFILE"
ROUTING_PROFILES = ("quality", "economy")
DEFAULT_ROUTING_PROFILE = "quality"
# economy overrides exactly one cell of ROUTING_TABLE: (tier, column) -> model. Everything else is the quality table.
ECONOMY_OVERRIDES = {("bounded_execution", 0): "sonnet"}
ROUTING_COLUMN = {"opus": 0, "fable": 0, "custom": 0, "sonnet": 1, "opusplan": 2, "haiku": 3, "unset": 3}


def read_routing_profile(workspace: Path, hook_input: Optional[dict[str, Any]] = None) -> tuple[str, str, str]:
    """Return ``(profile, source, error)`` for ``HARNESS_ROUTING_PROFILE`` (forwarded/process env, else settings ``env`` blocks).

    An unset value yields ``quality``. An invalid value yields ``quality`` plus a non-empty ``error`` so callers never swallow it.
    """
    raw = _session_env(hook_input or {}, ROUTING_PROFILE_ENV)
    source = "env" if raw else ""
    if not raw:
        for path in _claude_settings_files(harness_project_root(workspace)):
            block = (read_json_file(path) or {}).get("env")
            value = str(block.get(ROUTING_PROFILE_ENV) or "").strip() if isinstance(block, dict) else ""
            if value:
                raw, source = value, path.name
                break
    if not raw:
        return DEFAULT_ROUTING_PROFILE, "default", ""
    value = raw.lower()
    if value not in ROUTING_PROFILES:
        return (
            DEFAULT_ROUTING_PROFILE,
            source,
            f"invalid {ROUTING_PROFILE_ENV} '{raw}' (from {source}); expected {'|'.join(ROUTING_PROFILES)}; using {DEFAULT_ROUTING_PROFILE}",
        )
    return value, source, ""


def resolve_subagent_model(parent_model: str, tier: str, parent_effort: str = "", profile: str = DEFAULT_ROUTING_PROFILE) -> str:
    """Resolve the parent-aware Claude Code ``Agent`` model: inherit|haiku|sonnet|opus."""
    if tier not in ROUTING_TABLE:
        raise ValueError(f"Unknown subagent dispatch tier: {tier}")
    family = classify_parent_model(parent_model)
    column = ROUTING_COLUMN[family]
    if family == "opus" and parent_effort == "LOW":
        column = ROUTING_COLUMN["sonnet"]
    model = ROUTING_TABLE[tier][column]
    if profile == "economy":
        model = ECONOMY_OVERRIDES.get((tier, column), model)
    return "opus" if model == "inherit" and family == "fable" else model


def dispatch_register(
    workspace: Path,
    role: str,
    type_name: str,
    tier: str,
    model: str,
    effort: str,
    timestamp: Optional[str] = None,
    session_id: str = "",
    routing_profile: str = DEFAULT_ROUTING_PROFILE,
) -> None:
    """Atomically register a subagent dispatch entry in ``subagent-dispatch.json`` under ``flock``."""
    state_dir = get_state_dir(workspace)
    ts = timestamp or utc_now_iso()
    norm_conv = (session_id or "").strip()
    with locked_state_file(state_dir, "subagent-dispatch"):
        dispatch_path = state_dir / "subagent-dispatch.json"
        existing = read_json_file(dispatch_path)
        if not isinstance(existing, dict):
            existing = {}
        raw_entries = existing.get("entries")
        entries: dict[str, Any] = dict(raw_entries) if isinstance(raw_entries, dict) else {}
        raw_queues = existing.get("pendingQueues")
        pending_queues: dict[str, Any] = dict(raw_queues) if isinstance(raw_queues, dict) else {}

        entry: dict[str, Any] = {
            "typeName": type_name,
            "tier": tier,
            "model": model,
            "effortProfile": effort,
            "routingProfile": routing_profile,
            "consumed": False,
            "timestamp": ts,
        }
        if norm_conv:
            entry["sessionId"] = norm_conv

        if role not in pending_queues or not isinstance(pending_queues.get(role), list):
            prev_entry = entries.get(role)
            if isinstance(prev_entry, dict) and prev_entry.get("consumed") is False:
                queue: list[dict[str, Any]] = [dict(prev_entry)]
            else:
                queue = []
        else:
            queue = [dict(item) for item in pending_queues[role] if isinstance(item, dict)]

        queue.append(dict(entry))
        consumed_indices = [idx for idx, item in enumerate(queue) if item.get("consumed") is True]
        if len(consumed_indices) > 20:
            drop_set = set(consumed_indices[:-20])
            queue = [item for idx, item in enumerate(queue) if idx not in drop_set]

        pending_queues[role] = queue
        entries[role] = dict(entry)
        existing["entries"] = entries
        existing["pendingQueues"] = pending_queues
        atomic_write_json(state_dir, "subagent-dispatch.json", existing)


def context7_register(
    workspace: Path,
    pkg: str,
    ver: str,
    src: str,
    timestamp: Optional[str] = None,
) -> None:
    """Atomically register a verified Context7 package entry under ``flock``."""
    state_dir = get_state_dir(workspace)
    ts = timestamp or utc_now_iso()
    with locked_state_file(state_dir, "context7-verified"):
        c7_path = state_dir / "context7-verified.json"
        existing = read_json_file(c7_path)
        if not isinstance(existing, dict) or not isinstance(existing.get("packages"), dict):
            existing = {"packages": {}}
        pkgs = dict(existing["packages"])
        pkgs[pkg] = {"version": ver, "source": src, "timestamp": ts}
        existing["packages"] = pkgs
        atomic_write_json(state_dir, "context7-verified.json", existing)


def _ordered_candidate_worktrees(workspace: Path, prompt_text: str = "") -> list[Path]:
    """Return ``[workspace]`` followed by prompt-mentioned siblings and remaining linked worktrees."""
    try:
        real_ws = Path(os.path.realpath(str(workspace)))
    except OSError:
        real_ws = workspace
    real_ws_str = str(real_ws)

    siblings: list[tuple[Path, str, str]] = []
    seen_real: set[str] = {real_ws_str}
    for wt in list_linked_worktrees(workspace):
        wt_real = wt.get("path") or ""
        wt_raw = wt.get("rawPath") or wt_real
        if not wt_real or wt_real in seen_real:
            continue
        wt_path = Path(wt_real)
        if not wt_path.is_dir() or is_harness_ignored(wt_path):
            continue
        seen_real.add(wt_real)
        siblings.append((wt_path, wt_real, wt_raw))

    if not siblings:
        return [real_ws]

    mentioned_rank: dict[str, tuple[int, int]] = {}
    if prompt_text:
        for idx, (wt_path, wt_real, wt_raw) in enumerate(siblings):
            best_pos: Optional[int] = None
            for cand in dict.fromkeys((wt_real, wt_raw)):
                if not cand:
                    continue
                m = re.search(re.escape(cand) + r"(?=/|[^A-Za-z0-9_.-]|$)", prompt_text)
                if m is not None and (best_pos is None or m.start() < best_pos):
                    best_pos = m.start()
            if best_pos is not None:
                mentioned_rank[wt_real] = (best_pos, -len(wt_real))

        for m in PROMPT_ABS_PATH_RE.finditer(prompt_text):
            raw_tok = m.group(1)
            tok_pos = m.start(1)
            cand_dir = _nearest_existing_dir(Path(raw_tok))
            if cand_dir is None:
                continue
            try:
                real_tok = os.path.realpath(str(cand_dir))
            except OSError:
                real_tok = str(cand_dir)
            for wt_path, wt_real, _ in siblings:
                if real_tok == wt_real or real_tok.startswith(wt_real + "/"):
                    prev = mentioned_rank.get(wt_real)
                    cand_rank = (tok_pos, -len(wt_real))
                    if prev is None or cand_rank < prev:
                        mentioned_rank[wt_real] = cand_rank

    mentioned = [wt for wt, wt_real, _ in siblings if wt_real in mentioned_rank]
    mentioned.sort(key=lambda p: mentioned_rank[str(p)])
    unmentioned = [wt for wt, wt_real, _ in siblings if wt_real not in mentioned_rank]
    return [real_ws, *mentioned, *unmentioned]


def _conversation_matches(record: dict[str, Any], current_conv_id: str) -> tuple[bool, bool]:
    """Return ``(is_compatible, is_exact_match)`` comparing optional ``sessionId`` fields."""
    rec_conv = str(record.get("sessionId") or "").strip()
    cur_conv = current_conv_id.strip()
    if rec_conv and cur_conv:
        matched = rec_conv == cur_conv
        return matched, matched
    return True, False


def _existing_state_dir(wt: Path) -> Optional[Path]:
    """Return ``wt/.harness/state/<slug>`` only if it already exists on disk."""
    state_dir = wt / ".harness" / "state" / get_branch_slug(wt)
    return state_dir if state_dir.is_dir() else None


def mark_pr_audit_dispatched(
    workspace: Path,
    hook_input: dict[str, Any],
    preferred_ws: Optional[Path] = None,
) -> None:
    """Atomically set ``auditDispatched = True`` on matching ``pr-audit-pending.json``."""
    prompt_text = str(hook_tool_input(hook_input).get("prompt") or "")
    cur_conv = hook_session_id(hook_input)

    ordered: list[Path] = []
    seen: set[str] = set()
    if preferred_ws is not None:
        try:
            real_pref = Path(os.path.realpath(str(preferred_ws)))
        except OSError:
            real_pref = preferred_ws
        ordered.append(real_pref)
        seen.add(str(real_pref))
    for wt in _ordered_candidate_worktrees(workspace, prompt_text):
        key = str(wt)
        if key not in seen:
            seen.add(key)
            ordered.append(wt)

    passes = (True, False) if cur_conv else (False,)
    for require_exact in passes:
        for wt in ordered:
            state_dir = _existing_state_dir(wt)
            if state_dir is None:
                continue
            pending_file = state_dir / "pr-audit-pending.json"
            if not pending_file.is_file():
                continue
            with locked_state_file(state_dir, "pr-audit-pending"):
                data = read_json_file(pending_file)
                if not isinstance(data, dict) or bool(data.get("auditDispatched", False)) is True:
                    continue
                matches, exact = _conversation_matches(data, cur_conv)
                if not matches:
                    continue
                if require_exact and not exact:
                    continue
                data["auditDispatched"] = True
                atomic_write_json(state_dir, "pr-audit-pending.json", data)
                return


def _sync_legacy_dispatch_entry(
    entries: dict[str, Any],
    queue: Optional[list[dict[str, Any]]],
    role: str,
    consumed_item: dict[str, Any],
) -> None:
    """Keep ``entries[role]`` synchronized with remaining unconsumed queue items or consumed state."""
    if queue is not None:
        next_unconsumed = next(
            (item for item in queue if isinstance(item, dict) and item.get("consumed") is False),
            None,
        )
        if next_unconsumed is not None:
            entries[role] = dict(next_unconsumed)
            return
    entries[role] = dict(consumed_item)


def subagent_base_name(type_name: str) -> str:
    """Return the agent name of a ``subagent_type``, dropping only this plugin's ``alps-cc-harness:`` prefix."""
    prefix = HARNESS_PLUGIN_KEY.split("@", 1)[0] + ":"
    return type_name[len(prefix):] if type_name.startswith(prefix) else type_name


def _consume_dispatch_entry(
    candidates: list[Path],
    role: str,
    *,
    expected_type: Optional[str] = None,
    cur_conv: str = "",
    require_valid_model_effort: bool = False,
) -> tuple[Optional[dict[str, Any]], Optional[Path], dict[str, Any]]:
    """Consume oldest compatible (or conversation-exact) unconsumed dispatch entry via FIFO queue."""
    diagnostics: dict[str, Any] = {
        "mismatch_type": "",
        "invalid_entry": False,
        "saw_consumed": False,
    }
    if not role:
        return None, None, diagnostics

    norm_conv = cur_conv.strip()
    passes = (True, False) if norm_conv else (False,)
    for require_exact in passes:
        for wt in candidates:
            state_dir = _existing_state_dir(wt)
            if state_dir is None:
                continue
            dispatch_file = state_dir / "subagent-dispatch.json"
            if not dispatch_file.is_file():
                continue
            with locked_state_file(state_dir, "subagent-dispatch"):
                data = read_json_file(dispatch_file)
                if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
                    continue
                entries = data["entries"]
                pending_queues = data.get("pendingQueues")
                queue: Optional[list[dict[str, Any]]] = None
                if isinstance(pending_queues, dict) and isinstance(pending_queues.get(role), list) and pending_queues[role]:
                    queue = pending_queues[role]
                    items = [item for item in queue if isinstance(item, dict)]
                else:
                    legacy_entry = entries.get(role)
                    items = [legacy_entry] if isinstance(legacy_entry, dict) else []

                if not items:
                    continue

                for entry in items:
                    matches, exact = _conversation_matches(entry, norm_conv)
                    if not matches:
                        continue
                    if require_exact and not exact:
                        continue
                    if entry.get("consumed") is not False:
                        diagnostics["saw_consumed"] = True
                        continue
                    if expected_type is not None:
                        entry_type = str(entry.get("typeName") or "").strip()
                        if entry_type and subagent_base_name(entry_type) != subagent_base_name(expected_type):
                            if not diagnostics["mismatch_type"]:
                                diagnostics["mismatch_type"] = entry_type
                            continue
                    if require_valid_model_effort:
                        model = str(entry.get("model") or "")
                        effort = str(entry.get("effortProfile") or "")
                        if model not in VALID_SUBAGENT_MODELS or not is_valid_effort_profile(effort):
                            diagnostics["invalid_entry"] = True
                            continue
                    entry["consumed"] = True
                    _sync_legacy_dispatch_entry(entries, queue, role, entry)
                    atomic_write_json(state_dir, "subagent-dispatch.json", data)
                    return dict(entry), wt, diagnostics
    return None, None, diagnostics


def _try_consume_optional_dispatch(
    candidates: list[Path],
    role: str,
    expected_type: Optional[str] = None,
    cur_conv: str = "",
) -> tuple[Optional[dict[str, Any]], Optional[Path]]:
    """Consume an unconsumed ``role`` entry across candidate worktrees if present."""
    entry, wt, _ = _consume_dispatch_entry(
        candidates,
        role,
        expected_type=expected_type,
        cur_conv=cur_conv,
        require_valid_model_effort=False,
    )
    return entry, wt


def _build_subagent_updated_input(
    tool_input: dict[str, Any], model: str, effort: str, orig_prompt: str, profile_note: str = ""
) -> dict[str, Any]:
    """Construct ``Agent`` PreToolUse allow+updatedInput locking model/effort and preserving prompt bytes."""
    header = EFFORT_PROFILE_HEADERS[effort]
    new_prompt = orig_prompt if orig_prompt.startswith("[EFFORT_PROFILE:") else f"{header}\n\n{orig_prompt}"
    updated = {k: v for k, v in tool_input.items() if k != "model"}
    updated.update({"effort": effort.lower(), "prompt": new_prompt})
    if model != "inherit":
        updated["model"] = model
    result: dict[str, Any] = {"decision": "allow", "updatedInput": updated}
    if profile_note:
        result["reason"] = profile_note
    return result
