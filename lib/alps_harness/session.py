"""UserPromptSubmit: record the latest user request, handle /harness-route."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config, enforcement, gitinfo, hooks, route
from .state import StateStore

_RULES_FILE = "session-rules.md"

_ROUTE_CMD = re.compile(
    r"/(?:alps-cc-harness:)?harness-route\s+(quick_fix|bug_investigation|small_change|full_project|pr_review|entropy_sweep)\s*")


@hooks.register("user-prompt-submit")
def on_user_prompt(payload: dict) -> Optional[str]:
    ctx = gitinfo.repo_context(Path(payload.get("cwd") or "."))
    if ctx is None:
        return None
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        return None
    store = StateStore(ctx)
    session_id = payload.get("session_id")
    text = prompt.strip()

    if not text.startswith("/"):
        sdir = store.session_dir(session_id)
        with store.locked(sdir):
            store.write(sdir, route.PROMPT_FILE, {
                "prompt": prompt,
                "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        if (enforcement.check(ctx).state == "on"
                and route.read_effective(store, ctx, session_id) is None):
            return ("No route yet: call jev_classify with the user's request verbatim, "
                    f"classes {json.dumps(list(config.JEV_CLASSES))}, act_above 0.8.")
        return None

    m = _ROUTE_CMD.fullmatch(text)
    if m:
        route.apply_user_route(store, ctx, session_id, m.group(1))
        return f"Route set to {m.group(1)} by the user."
    return None


# ---- status / SessionStart context -------------------------------------------------


def _init_command() -> str:
    return f"python3 {enforcement.plugin_root() / 'bin' / 'harness'} init"


def _locked_branch(ctx: gitinfo.RepoContext) -> bool:
    return gitinfo.is_detached(ctx) or ctx.branch in config.PROTECTED_BRANCHES


def status_dict(ctx: gitinfo.RepoContext, session_id: Optional[str]) -> dict:
    """Read-only snapshot; never writes state or binds a session route."""
    status = enforcement.check(ctx)
    store = StateStore(ctx)
    if session_id:
        record = route.read_effective(store, ctx, session_id)
    else:
        record = store.read(store.branch_dir(), route.ROUTE_FILE)
    record = record if isinstance(record, dict) else {}
    return {"enforcement": status.state,
            "problems": list(status.problems),
            "branch": ctx.branch if ctx.branch else "(detached)",
            "route": record.get("route"),
            "pendingDowngrade": record.get("pendingDowngrade")}


def _status_lines(ctx: gitinfo.RepoContext, data: dict) -> list:
    if data["enforcement"] == "inactive":
        return ["alps-cc-harness is installed but not initialized in this repo. "
                "Ask the user to run in their own terminal: " + _init_command()]
    lines = [f"Enforcement: {data['enforcement']}"]
    if data["enforcement"] == "off":
        lines.append("Problems:")
        lines.extend(f"- {p}" for p in data["problems"])
        lines.append("Ask the user to run in their own terminal: " + _init_command())
    branch = f"Branch: {data['branch']}"
    if _locked_branch(ctx):
        branch += " (production edits blocked; create a feature branch or worktree)"
    lines.append(branch)
    route_line = f"Route: {data['route'] or 'none'}"
    pending = data["pendingDowngrade"]
    if pending:
        route_line += (f" (pending downgrade to {pending}: stays until the user types "
                       f"/harness-route {pending})")
    lines.append(route_line)
    return lines


def status_text(ctx: gitinfo.RepoContext, session_id: Optional[str]) -> str:
    return "\n".join(_status_lines(ctx, status_dict(ctx, session_id)))


@hooks.register("session-start")
def on_session_start(payload: dict) -> Optional[str]:
    ctx = gitinfo.repo_context(Path(payload.get("cwd") or "."))
    if ctx is None:
        return None
    data = status_dict(ctx, payload.get("session_id"))
    lines = _status_lines(ctx, data)
    if data["enforcement"] == "inactive":
        return "\n".join(lines)
    rules = (enforcement.plugin_root() / "hooks" / "context" / _RULES_FILE
             ).read_text(encoding="utf-8")
    return "## alps-cc-harness\n" + "\n".join(lines) + "\n\n" + rules.strip()
