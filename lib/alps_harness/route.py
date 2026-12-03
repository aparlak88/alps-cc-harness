"""Route records (route.json): session and branch scope, binding, ordering."""
from datetime import datetime, timezone
from typing import Optional

from . import config, gitinfo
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
