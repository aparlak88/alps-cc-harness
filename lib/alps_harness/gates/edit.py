"""PreToolUse gate for Edit/Write/MultiEdit/NotebookEdit."""
import fnmatch
import os
from pathlib import Path

from .. import config, enforcement, gitinfo, hooks, paths, route
from ..hookio import Decision, HookInputError
from ..state import StateStore

_PLANS = "docs/superpowers/plans/*.md"
_SPECS = "docs/superpowers/specs/*.md"
_REVIEW_STAMP = "spec-plan-review.json"


def _is_main_allowed(rel: str) -> bool:
    for allowed in paths.MAIN_ALLOWED_DOCS:
        if allowed.endswith("/"):
            if rel.startswith(allowed):
                return True
        elif rel == allowed:
            return True
    return False


def _has(files: set, pattern: str) -> bool:
    # fnmatch's "*" also matches "/", so require a direct child explicitly.
    prefix = pattern.rsplit("/", 1)[0] + "/"
    return any(f.startswith(prefix) and "/" not in f[len(prefix):]
               and fnmatch.fnmatchcase(f, pattern) for f in files)


def _route_decision(t: paths.FileTarget, payload: dict) -> Decision:
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise HookInputError("missing or invalid session_id")
    ctx = t.ctx
    store = StateStore(ctx)
    rec = route.bind_session_route(store, ctx, session_id)
    if rec is None:
        return Decision.deny(
            "no route recorded; call jev_classify with the user's request first")
    name = rec.get("route")
    if name not in config.JEV_CLASSES:
        return Decision.deny(
            "invalid route recorded; call jev_classify with the user's request first")
    if name in ("pr_review", "entropy_sweep"):
        return Decision.deny(f"{name} route does not permit production edits; "
                             "classify each fix as its own task")
    if name in ("small_change", "full_project"):
        files = gitinfo.changed_files(ctx, gitinfo.base_ref(ctx))
        if name == "small_change" and not _has(files, _PLANS):
            return Decision.deny("small_change requires a plan in docs/superpowers/plans/")
        if name == "full_project":
            stamp = store.read(store.branch_dir(), _REVIEW_STAMP)
            if not (_has(files, _SPECS) and _has(files, _PLANS)
                    and stamp is not None and stamp.get("verdict") == "PASS"):
                return Decision.deny("full_project requires spec, plan, and a passing "
                                     "cross-model spec-plan review")
    return Decision.allow()


def _precheck(t: paths.FileTarget, session_ctx):
    """Non-binding checks (steps 1-5). Returns a Decision, or None when a route is needed.

    A target in the session's repository (same git common dir) is judged with the
    settings of the session's worktree when the session is not inactive: a sibling
    worktree lacks the uncommitted or gitignored settings files. A session whose own
    worktree has no harness settings (inactive) says nothing about its siblings, so
    the target then uses its own settings, as does a target in another repository.
    """
    reason = paths.is_protected(t)
    if reason:
        return Decision.deny(f"protected path: {reason}")
    ctx = t.ctx
    if ctx is None:
        return Decision.allow()
    production = paths.is_production(t)
    same_repo = session_ctx is not None and session_ctx.common_dir == ctx.common_dir
    settings_root = None
    if same_repo and enforcement.check(session_ctx).state != "inactive":
        settings_root = session_ctx.root
    status = enforcement.check(ctx, settings_root=settings_root)
    if status.state == "inactive":
        return Decision.allow()
    if status.state == "off" and production:
        init = enforcement.plugin_root() / "bin" / "harness"
        return Decision.deny("enforcement off: " + "; ".join(status.problems)
                             + f". Run: python3 {init} init")
    if gitinfo.is_detached(ctx):
        if production:
            return Decision.deny("detached HEAD: switch to a feature branch first")
    elif ctx.branch in config.PROTECTED_BRANCHES and not _is_main_allowed(t.rel or ""):
        return Decision.deny(f"edits on '{ctx.branch}' are limited to design docs; "
                             "create a feature branch or worktree first")
    if not production:
        return Decision.allow()
    return None


@hooks.register("pre-tool-use", r"Edit|Write|MultiEdit|NotebookEdit")
def evaluate(payload: dict) -> Decision:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        raise HookInputError("tool_input must be an object")
    key = "notebook_path" if payload.get("tool_name") == "NotebookEdit" else "file_path"
    file_path = tool_input.get(key)
    cwd = payload.get("cwd")
    cwd = Path(cwd) if isinstance(cwd, str) and cwd else Path(os.getcwd())
    targets = paths.resolve_both(file_path, cwd)
    session_ctx = gitinfo.repo_context(cwd)  # GitError propagates: fail closed
    pre = [_precheck(t, session_ctx) for t in targets]
    decided = [d for d in pre if d is not None]
    if any(d.kind == "deny" for d in decided):
        return hooks.merge(decided)  # a denied edit must not consume the one-time bind
    decisions = list(decided)
    for t, d in zip(targets, pre):
        if d is None:
            decisions.append(_route_decision(t, payload))
    return hooks.merge(decisions)
