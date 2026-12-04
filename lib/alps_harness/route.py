"""Route records (route.json): session and branch scope, binding, ordering."""
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config, gitinfo, hooks
from .state import StateStore

ROUTE_FILE = "route.json"


def heavier(a: str, b: str) -> str:
    """The heavier of two routes by ROUTE_ORDER."""
    return a if config.ROUTE_ORDER.index(a) >= config.ROUTE_ORDER.index(b) else b


def _stamped(data: dict) -> dict:
    out = dict(data)
    if not out.get("recordedAt"):
        out["recordedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def save_session(store: StateStore, session_id: str, data: dict) -> None:
    store.write(store.session_dir(session_id), ROUTE_FILE, _stamped(data))


def save_branch(store: StateStore, data: dict) -> None:
    store.write(store.branch_dir(), ROUTE_FILE, _stamped(data))


def read_effective(store: StateStore, ctx: gitinfo.RepoContext,
                   session_id: str) -> Optional[dict]:
    """Branch route, else the session route if not yet bound to a branch. Writes nothing."""
    branch = store.read(store.branch_dir(), ROUTE_FILE)
    if branch is not None:
        return branch
    session = store.read(store.session_dir(session_id), ROUTE_FILE)
    if session is not None and session.get("boundTo") is None:
        return session
    return None


def bind_session_route(store: StateStore, ctx: gitinfo.RepoContext,
                       session_id: str) -> Optional[dict]:
    """Like read_effective, but binds an unbound session route to a feature branch.

    Lock order (fixed; route recording must use the same order): session
    directory lock first, then branch directory lock. The session lock makes
    bind-once hold across concurrent hooks of one session on different branches.
    """
    sdir = store.session_dir(session_id)
    bdir = store.branch_dir()
    with store.locked(sdir), store.locked(bdir):
        branch = store.read(bdir, ROUTE_FILE)
        if branch is not None:
            return branch
        if gitinfo.is_detached(ctx) or ctx.branch in config.PROTECTED_BRANCHES:
            return None
        session = store.read(sdir, ROUTE_FILE)
        if session is None or session.get("boundTo") is not None:
            return None
        bound = {k: v for k, v in session.items() if k != "boundTo"}
        # Session record first: a crash between the writes cannot leave it re-bindable.
        store.write(sdir, ROUTE_FILE, dict(session, boundTo=ctx.branch))
        store.write(bdir, ROUTE_FILE, _stamped(bound))
        return bound


# ---- jev classification recording (PostToolUse) --------------------------------

PROMPT_FILE = "last_prompt.json"
_MAX_EXTRA_STATE_CHARS = 64
_DEFAULT_NONE_OPTION = "none"


def normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def canonical_call() -> str:
    """The jev_classify call the harness records, as shown to the agent."""
    options = json.dumps(config.JEV_OPTIONS, separators=(",", ":"))
    return ("state = the user's latest request verbatim, "
            f"question = {json.dumps(config.JEV_QUESTION)}, options = {options}, "
            f"act_above {config.JEV_ACT_ABOVE:.1f}")


def _find_result(obj, depth: int = 0) -> Optional[dict]:
    """The jev_classify result object (has a str choice and a numeric confidence)."""
    if depth > 6:
        return None
    if isinstance(obj, str):
        try:
            return _find_result(json.loads(obj), depth + 1)
        except (ValueError, RecursionError):
            return None
    if isinstance(obj, list):
        for item in obj:
            found = _find_result(item, depth + 1)
            if found is not None:
                return found
        return None
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("choice"), str) and _is_number(obj.get("confidence")):
        return obj
    for key in ("structuredContent", "content", "text"):
        if key in obj:
            found = _find_result(obj[key], depth + 1)
            if found is not None:
                return found
    return None


def extract_jev_result(tool_response) -> Optional[dict]:
    """The jev_classify result object (choice, confidence, none_option, ...).

    Accepts the MCP result dict (structuredContent and/or content), a bare content
    list, JSON text, or the result object itself.
    """
    return _find_result(tool_response)


def _is_none_choice(result: dict) -> bool:
    none_option = result.get("none_option", _DEFAULT_NONE_OPTION)
    return isinstance(none_option, str) and result["choice"] == none_option


def _reports_error(tool_response) -> bool:
    return isinstance(tool_response, dict) and (
        tool_response.get("isError") is True or tool_response.get("is_error") is True)


def _ignored(reason: str) -> str:
    return f"jev_classify ignored: {reason}"


def _options_are_canonical(options) -> bool:
    return (isinstance(options, dict) and set(options) == set(config.JEV_CLASSES)
            and all(options[k] == config.JEV_OPTIONS[k] for k in config.JEV_CLASSES))


def _validate_request(tool_input, last_prompt: Optional[dict]) -> Optional[str]:
    """Reason to ignore the call, or None when it is acceptable.

    question and the option descriptions steer the classifier, so they must be the
    harness's own text, exactly as canonical_call() shows it.
    """
    ti = tool_input if isinstance(tool_input, dict) else {}
    if not _options_are_canonical(ti.get("options")):
        return _ignored("options must be the six harness routes with their exact "
                        "descriptions (use the jev_classify call the harness shows)")
    if ti.get("question") != config.JEV_QUESTION:
        return _ignored("question must be the harness question verbatim "
                        "(use the jev_classify call the harness shows)")
    if "act_above" in ti:
        act = ti["act_above"]
        if not _is_number(act) or not math.isclose(act, config.JEV_ACT_ABOVE, abs_tol=1e-9):
            return _ignored("act_above must be 0.8 or omitted")
    if "add_none" in ti and not isinstance(ti["add_none"], bool):
        return _ignored("add_none must be a boolean or omitted")
    prompt = last_prompt.get("prompt") if last_prompt else None
    if not isinstance(prompt, str):
        return _ignored("no recorded user prompt in this session")
    state = ti.get("state")
    wanted = normalize(prompt)[:4000]
    if (not isinstance(state, str) or wanted not in normalize(state)
            or len(normalize(state)) > len(normalize(prompt)) + _MAX_EXTRA_STATE_CHARS):
        return _ignored("state must be the user's latest request verbatim as a string "
                        f"(at most {_MAX_EXTRA_STATE_CHARS} extra characters)")
    return None


def _current_route(store: StateStore, ctx: gitinfo.RepoContext, sdir: Path,
                   bdir: Path, feature: bool):
    """(record, scope) of the effective route; caller holds both locks."""
    if feature:
        branch = store.read(bdir, ROUTE_FILE)
        if branch is not None:
            return branch, "branch"
    session = store.read(sdir, ROUTE_FILE)
    if session is not None and session.get("boundTo") is None:
        return session, "session"
    return None, None


def is_feature_branch(ctx: gitinfo.RepoContext) -> bool:
    return not gitinfo.is_detached(ctx) and ctx.branch not in config.PROTECTED_BRANCHES


def apply_user_route(store: StateStore, ctx: gitinfo.RepoContext, session_id: str,
                     new_route: str) -> None:
    """Set the route as the user's decision (clears any pending downgrade)."""
    sdir, bdir = store.session_dir(session_id), store.branch_dir()
    record = {"route": new_route, "confidence": None, "state": None,
              "source": "user", "pendingDowngrade": None}
    with store.locked(sdir), store.locked(bdir):
        if is_feature_branch(ctx):
            store.write(sdir, ROUTE_FILE, _stamped(dict(record, boundTo=ctx.branch)))
            store.write(bdir, ROUTE_FILE, _stamped(record))
        else:
            store.write(sdir, ROUTE_FILE, _stamped(record))


@hooks.register("post-tool-use", re.escape(config.JEV_CLASSIFY_TOOL))
def on_jev(payload: dict) -> Optional[str]:
    ctx = gitinfo.repo_context(Path(payload.get("cwd") or "."))
    if ctx is None:
        return None
    store = StateStore(ctx)
    session_id = payload.get("session_id")
    sdir = store.session_dir(session_id)
    problem = _validate_request(payload.get("tool_input"),
                                store.read(sdir, PROMPT_FILE))
    if problem:
        return problem
    response = payload.get("tool_response")
    if _reports_error(response):
        return _ignored("jev reported an error")
    result = extract_jev_result(response)
    if result is None:
        return _ignored("could not read choice and confidence from the response")
    cls = result["choice"]
    try:
        conf = float(result["confidence"])
    except OverflowError:
        return _ignored("confidence outside [0, 1]")
    if not 0.0 <= conf <= 1.0 or math.isnan(conf):
        return _ignored(f"confidence {conf} outside [0, 1]")
    no_fit = _is_none_choice(result)
    if no_fit:
        cls = "full_project"  # the safe, heaviest route
    elif cls not in config.JEV_CLASSES:
        return _ignored(f"unknown choice {cls!r}")
    # action (act/review/abstain) is informational; the harness gates on confidence.
    if conf < config.JEV_ACT_ABOVE:
        cls = "full_project"
    record = {"route": cls, "confidence": conf, "state": payload["tool_input"]["state"],
              "source": "jev", "pendingDowngrade": None}

    bdir = store.branch_dir()
    feature = is_feature_branch(ctx)
    with store.locked(sdir), store.locked(bdir):
        current, scope = _current_route(store, ctx, sdir, bdir, feature)
        old = current.get("route") if current else None
        # Extra classes (pr_review, entropy_sweep) are incomparable with the ordered
        # routes: any change to or from one needs the user's command, like a downgrade.
        incomparable = old not in config.ROUTE_ORDER or cls not in config.ROUTE_ORDER
        if old is not None and old != cls and (incomparable or heavier(old, cls) == old):
            held = dict(current, pendingDowngrade=cls)
            if scope == "branch":
                store.write(bdir, ROUTE_FILE, _stamped(held))
            else:
                store.write(sdir, ROUTE_FILE, _stamped(held))
            return (f"Route stays {old}; downgrade to {cls} requires the user to "
                    f"type /harness-route {cls}")
        if feature:
            # Session record first: a crash between the writes cannot leave it re-bindable.
            store.write(sdir, ROUTE_FILE, _stamped(dict(record, boundTo=ctx.branch)))
            store.write(bdir, ROUTE_FILE, _stamped(record))
        else:
            store.write(sdir, ROUTE_FILE, _stamped(record))
    if no_fit:
        return "jev found no fitting route; recorded full_project"
    return f"Route recorded: {cls} (confidence {conf:.2f})"
