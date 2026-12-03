"""UserPromptSubmit: record the latest user request, handle /harness-route."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config, enforcement, gitinfo, hooks, route
from .state import StateStore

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
