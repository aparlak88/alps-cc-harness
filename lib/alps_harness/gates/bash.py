"""PreToolUse gate for Bash: protected-branch git mutations, hook bypass, unsafe git config.

Works on shellparse segments, so it catches carelessness rather than forming a
security boundary. Segments run in order: a segment that changes the
checked-out branch (checkout, switch, symbolic-ref, worktree add, ...) changes
the branch later segments in that worktree are judged against. When the new
branch cannot be read literally, later branch-dependent segments ask.
"""
import dataclasses
import fnmatch
import os
import re
import shlex
from pathlib import Path
from typing import Dict, Optional, Tuple

from .. import config, enforcement, gitinfo, hooks, shellparse
from ..gitargs import git_subcommand, scan
from ..hookio import Decision, HookInputError

_GIT_OR_GH = re.compile(r"\b(git|gh)\b")
_PROTECTED_FOLDED = frozenset(b.casefold() for b in config.PROTECTED_BRANCHES)
_GIT_ENV = re.compile(r"^GIT_(CONFIG\w*|DIR|WORK_TREE|EXEC_PATH|SSH\w*|HOOKS\w*)$")
_EXPORTERS = frozenset({"export", "declare", "typeset", "readonly", "local"})
_REPO_REDIRECTS = ("--git-dir", "--work-tree", "--exec-path=")
_DIAGNOSTICS = frozenset({"doctor", "status"})
_UNSAFE_EXTRA = ("extensions.worktreeconfig",)
# Keys that change where a push goes or which program talks to the remote.
_REDIRECT_KEYS = ("remote.*.push", "remote.*.mirror", "push.default", "remote.*.uploadpack",
                  "remote.*.receivepack", "core.alternaterefscommand", "core.worktree")
_CONFIG_READ_MODES = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch",
                                "--get-color", "--get-colorbool", "--list", "-l",
                                "--unset", "--unset-all", "--remove-section"})
_CONFIG_UNSET_MODES = frozenset({"--unset", "--unset-all"})
_CONFIG_READ_SUBCOMMANDS = frozenset({"get", "list", "unset", "remove-section"})
_MERGE_FAMILY = frozenset({"merge", "rebase", "cherry-pick", "am", "revert"})
_SEQUENCE_EXITS = frozenset({"--abort", "--quit", "--show-current-patch"})
_FETCH_VALUES = frozenset({
    "--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--jobs", "--refmap",
    "--server-option", "--negotiation-tip", "--upload-pack", "--filter",
    "--recurse-submodules-default", "--submodule-prefix"})
_MERGE_VALUES = frozenset({"--message", "--file", "--strategy", "--strategy-option", "--cleanup",
                           "--into-name"})
_FEATURE_FIX = "create a feature branch or worktree first"
_GLOB_CHARS = "*?["
_REF_SUBCOMMANDS = frozenset({"push", "send-pack", "fetch", "pull", "checkout", "switch", "merge",
                              "rebase", "reset", "branch", "worktree", "update-ref",
                              "symbolic-ref"})
_UNKNOWN_HEAD_MSG = ("command changes the checked-out branch; "
                     "confirm it does not touch a protected branch")


class _UnknownType:
    def __repr__(self) -> str:
        return "UNKNOWN"


UNKNOWN = _UnknownType()  # simulated HEAD that cannot be read literally


class _Unverifiable(Exception):
    """An earlier segment may have created the directory this segment runs in."""


def _complex(reason: str) -> Decision:
    return Decision.ask(f"command too complex to verify ({reason}); confirm it does not "
                        "commit, push, merge, or rewrite a protected branch")


def _is_protected(name: str) -> bool:
    full = name
    if name.startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    elif name.startswith("heads/"):
        name = name[len("heads/"):]
    if any(c in name for c in _GLOB_CHARS):
        # a pattern is protected when it can match a protected branch, bare or as a ref
        patterns = {name, name.casefold(), full, full.casefold()}
        return any(fnmatch.fnmatchcase(cand, p) for b in config.PROTECTED_BRANCHES
                   for cand in (b, "refs/heads/" + b) for p in patterns)
    return name in config.PROTECTED_BRANCHES or name.casefold() in _PROTECTED_FOLDED


def _glob_refs(sub: str, args) -> Optional[Decision]:
    """Unquoted globs in ref arguments of a branch-sensitive subcommand (bash expands
    them against files, which the agent can create): deny if one can match a
    protected branch, ask otherwise. Pathspecs after `--` are left alone."""
    globs = []
    for w in args:
        if w == "--":
            break
        if not shellparse.is_glob(w):
            continue
        value = w.split("=", 1)[1] if w.startswith("-") and "=" in w else w
        src, sep, dst = value.lstrip("+^").partition(":")
        if sub in ("fetch", "pull"):
            # only the destination is written; an expansion keeps the `:` and the
            # destination pattern, so a safe destination pattern stays safe. Without
            # a `:` the expansion may add one (`HEA*` -> `HEAD:master`): ask.
            if not sep:
                globs.append(w)
            elif dst and _is_protected(dst):
                return Decision.deny(f"git {sub} argument '{w}' is a glob that can fetch into "
                                     "a protected branch; name the branch literally")
            continue
        if any(x and _is_protected(x) for x in (src, dst)):
            return Decision.deny(f"git {sub} argument '{w}' is a glob that can match a "
                                 "protected branch; name the branch literally")
        globs.append(w)
    if globs:
        return _complex(f"glob in git {sub} ref argument: {globs[0]}")
    return None


def _unreadable_ref(name: str) -> bool:
    """A ref expression whose branch cannot be read literally."""
    return "$" in name or name == "-" or "@{" in name or name.startswith("-")


# ---- simulated repository state ------------------------------------------------

class _Sim:
    """Possible HEADs as earlier segments of the same command may leave them.

    A branch change replaces the set only while every connector from the
    changing segment to the judged one is `&&`; at the first other connector
    (`;`, `||`, `|`, `&`, newline, ...) the change may have failed, so the
    pre-change set is merged back in (`chain_break`).
    """

    def __init__(self) -> None:
        self.heads: Dict[Path, frozenset] = {}    # worktree root -> {branch | None | UNKNOWN}
        self.created: Dict[Path, frozenset] = {}  # worktree path added by an earlier segment
        self._pending: Dict[Tuple[str, Path], frozenset] = {}  # pre-change sets in an && chain

    def _store(self, kind: str) -> Dict[Path, frozenset]:
        return self.heads if kind == "root" else self.created

    def change(self, kind: str, key: Path, old: frozenset, value) -> None:
        self._pending[(kind, key)] = self._pending.get((kind, key), frozenset()) | old
        self._store(kind)[key] = frozenset({value})

    def chain_break(self) -> None:
        for (kind, key), old in self._pending.items():
            store = self._store(kind)
            store[key] = store.get(key, frozenset()) | old
        self._pending.clear()


class _Repo:
    """The worktree a git segment acts on, resolved lazily (GitError propagates)."""

    def __init__(self, cwd: Path, cdir: Optional[Path], sim: _Sim, later: bool):
        d = Path(cwd)
        if cdir is not None:
            d = d / os.path.expanduser(str(cdir))
        self.dir = Path(os.path.realpath(d))
        self.sim = sim
        self.later = later
        self._ctx = None
        self._loaded = False

    def created_key(self) -> Optional[Path]:
        for p in self.sim.created:
            if self.dir == p or p in self.dir.parents:
                return p
        return None

    @property
    def ctx(self) -> Optional[gitinfo.RepoContext]:
        if not self._loaded:
            if self.later and not self.dir.exists():
                raise _Unverifiable(str(self.dir))
            self._ctx = gitinfo.repo_context(self.dir)
            self._loaded = True
        return self._ctx

    def heads(self) -> frozenset:
        """Possible HEADs: branch names, None (detached), UNKNOWN; empty when not a repo."""
        key = self.created_key()
        if key is not None:
            return self.sim.created[key]
        ctx = self.ctx
        if ctx is None:
            return frozenset()
        return self.sim.heads.get(ctx.root, frozenset({ctx.branch}))

    def in_repo(self) -> bool:
        return self.created_key() is not None or self.ctx is not None

    def set_head(self, value) -> None:
        if not self.in_repo():
            return
        old = self.heads()
        key = self.created_key()
        if key is not None:
            self.sim.change("created", key, old, value)
        else:
            self.sim.change("root", self.ctx.root, old, value)

    def literal_branch(self, name: str):
        """Branch a checkout of `name` lands on, or UNKNOWN (tag, commit, path, remote DWIM)."""
        if _unreadable_ref(name):
            return UNKNOWN
        if _is_protected(name):
            return name  # a protected name is a branch (or becomes one by remote DWIM)
        if self.created_key() is not None or self.ctx is None:
            return UNKNOWN
        return name if gitinfo.local_branch_exists(self.ctx, name) else UNKNOWN


def _protected_head(heads: frozenset) -> Optional[str]:
    names = sorted(h for h in heads if isinstance(h, str) and _is_protected(h))
    return names[0] if names else None


def _on_protected(repo: _Repo, what: str, fix: str) -> Optional[Decision]:
    heads = repo.heads()
    branch = _protected_head(heads)
    if branch is not None:
        return Decision.deny(f"{what} on protected branch '{branch}' is not allowed; {fix}")
    if UNKNOWN in heads:
        return Decision.ask(_UNKNOWN_HEAD_MSG)
    return None


# ---- git subcommands -----------------------------------------------------------

def _no_verify(sub: str) -> Decision:
    return Decision.deny(f"git {sub} --no-verify bypasses git hooks; run it without --no-verify")


def _commit(args, repo):
    a = scan(args, "mFcCt", frozenset({
        "--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash",
        "--author", "--date", "--template", "--cleanup", "--trailer", "--pathspec-from-file"}),
        short_opt="uS")
    if a.has("--no-verify", "-n"):
        return _no_verify("commit")
    if None in repo.heads():
        return Decision.deny("git commit on a detached HEAD is not allowed; "
                             "switch to a feature branch first")
    return _on_protected(repo, "git commit", _FEATURE_FIX)


def _merge_family(sub):
    def check(args, repo):
        a = scan(args, "msX" if sub == "merge" else "", _MERGE_VALUES, short_opt="S")
        if sub == "merge" and a.has("--no-verify"):
            return _no_verify("merge")
        if _SEQUENCE_EXITS & a.names():
            return None
        return _on_protected(repo, f"git {sub}", "do it on a feature branch and merge through a PR")
    return check


def _rebase(args, repo):
    a = scan(args, "sXx", _MERGE_VALUES | {"--onto", "--exec"})
    if _SEQUENCE_EXITS & a.names():
        return None
    pos = a.positionals
    target = (pos[0] if pos else None) if a.has("--root") else (pos[1] if len(pos) >= 2 else None)
    if target is None:
        return _on_protected(repo, "git rebase", "do it on a feature branch and merge through a PR")
    if "$" in target:
        return _complex("shell variable in rebase branch")
    if _is_protected(target):
        return Decision.deny(f"git rebase on protected branch '{target}' is not allowed; "
                             "rebase a feature branch instead")
    repo.set_head(repo.literal_branch(target))  # rebase checks the branch out first
    return None


def _pull(args, repo):
    a = scan(args, "sXjo", _MERGE_VALUES | _FETCH_VALUES)
    if a.has("--no-verify"):
        return _no_verify("pull")
    d = _refspec_targets(a.positionals[1:], "fetch")
    if d is not None:
        return d
    if "--ff-only" in a.names():
        return None
    return _on_protected(repo, "git pull", "use git pull --ff-only, or merge on a feature branch")


def _reset(args, repo):
    a = scan(args, "", frozenset({"--pathspec-from-file"}))
    if a.dd and a.after_dd:
        return None  # path-only reset leaves the branch where it is
    return _on_protected(repo, "git reset", _FEATURE_FIX)


def _force_created(a, letter: str) -> Optional[Decision]:
    for value in a.values("-" + letter, "--force-create"):
        if value is None:
            continue
        if "$" in value:
            return _complex("shell variable in branch name")
        if _is_protected(value):
            return Decision.deny(f"force-creating protected branch '{value}' would reset it; "
                                 "use a feature branch name")
    return None


def _new_branch(a, *names: str):
    """Branch named by a create option, UNKNOWN if not literal, None when absent."""
    values = [v for v in a.values(*names) if v is not None]
    if not values:
        return None
    return UNKNOWN if "$" in values[-1] else values[-1]


_CREATE_VALUES = frozenset({"--create", "--force-create", "--orphan", "--pathspec-from-file"})


def _checkout(args, repo):
    a = scan(args, "bB", _CREATE_VALUES)
    d = _force_created(a, "B")
    if d is not None:
        return d
    new = _new_branch(a, "-b", "-B", "--orphan")
    if new is not None:
        repo.set_head(new)
    elif a.has("--detach"):
        repo.set_head(UNKNOWN)
    elif (a.dd and a.after_dd) or not a.pos:
        return None  # `checkout [<tree-ish>] -- <paths>` keeps HEAD
    elif len(a.pos) > 1:
        repo.set_head(UNKNOWN)
    else:
        repo.set_head(repo.literal_branch(a.pos[0]))
    return None


def _switch(args, repo):
    a = scan(args, "cC", _CREATE_VALUES)
    d = _force_created(a, "C")
    if d is not None:
        return d
    new = _new_branch(a, "-c", "-C", "--create", "--force-create", "--orphan")
    pos = a.positionals
    if new is not None:
        repo.set_head(new)
    elif a.has("--detach", "-d"):
        repo.set_head(UNKNOWN)
    elif pos:
        repo.set_head(repo.literal_branch(pos[0]))
    return None


def _symbolic_ref(args, repo):
    a = scan(args, "m")
    pos = a.positionals
    if not pos or pos[0] != "HEAD":
        return None
    if a.has("--delete", "-d"):
        repo.set_head(UNKNOWN)
    elif len(pos) >= 2:
        ref = pos[1]
        literal = ref.startswith("refs/heads/") and "$" not in ref
        repo.set_head(ref[len("refs/heads/"):] if literal else UNKNOWN)
    return None


def _worktree(args, repo):
    if not args or args[0] != "add":
        return None
    a = scan(args[1:], "bB", frozenset({"--reason"}))
    d = _force_created(a, "B")
    if d is not None:
        return d
    pos = a.positionals
    if not pos:
        return None
    path = pos[0]
    if "$" in path:
        return _complex("shell variable in worktree path")
    new = _new_branch(a, "-b", "-B")
    if new is not None:
        head = new
    elif a.has("--detach", "-d"):
        head = UNKNOWN
    elif len(pos) >= 2:
        head = repo.literal_branch(pos[1])
    else:
        head = os.path.basename(path.rstrip("/"))  # git names the new branch after the path
    target = Path(os.path.realpath(repo.dir / os.path.expanduser(path)))
    repo.sim.created[target] = frozenset({head})
    return None


def _bisect(args, repo):
    repo.set_head(UNKNOWN)
    return None


def _refspec_targets(refspecs, verb: str) -> Optional[Decision]:
    """fetch/pull refspec rule: no `+`, no protected local destination."""
    for spec in refspecs:
        if "$" in spec:
            return _complex(f"shell variable in {verb} refspec")
        if spec.startswith("+"):
            return Decision.deny(f"force {verb} refspec '{spec}' can rewrite local branches; "
                                 "drop the leading '+'")
        _, sep, dst = spec.partition(":")
        if sep and _is_protected(dst):
            return Decision.deny(f"{verb} into protected branch '{dst}' is not allowed; "
                                 "fetch into a remote-tracking ref instead")
    return None


def _fetch(args, repo):
    a = scan(args, "jo", _FETCH_VALUES)
    if a.has("--multiple", "--all"):
        return None  # every positional names a remote
    return _refspec_targets(a.positionals[1:], "fetch")


def _push(args, repo):
    a = scan(args, "o", frozenset({"--repo", "--receive-pack", "--exec", "--push-option"}))
    if a.has("--no-verify"):
        return _no_verify("push")
    if a.has("--force", "-f", "--force-with-lease"):
        return Decision.deny("force push is not allowed; push new commits instead")
    if a.has("--all", "--mirror"):
        return Decision.deny("git push --all/--mirror can push protected branches; "
                             "push your feature branch by name")
    if a.has("--delete", "-d", "--prune"):
        return Decision.deny("deleting remote branches with git push is not allowed; "
                             "ask the user to do it")
    pos = a.positionals
    if any("$" in p for p in pos):
        return _complex("shell variable in push arguments")
    refspecs = pos[1:]
    if not refspecs:
        return _push_current(repo) or _push_redirect(repo, pos[0] if pos else None)
    for spec in refspecs:
        if spec.startswith("+"):
            return Decision.deny(f"force push refspec '{spec}' is not allowed; drop the leading '+'")
        if spec.startswith("^"):
            continue  # negative refspec excludes refs
        src, sep, dst = spec.partition(":")
        if sep and not src:
            return Decision.deny(f"push refspec '{spec}' deletes a remote branch; "
                                 "ask the user to do it")
        target = dst if sep and dst else src
        if target in ("HEAD", "@"):
            d = _push_current(repo)
            if d is not None:
                return d
        elif _is_protected(target):
            return Decision.deny(f"push to protected branch '{target}' is not allowed; "
                                 "push a feature branch and open a PR")
    return None


def _send_pack(args, repo):
    """Plumbing push: the push rules apply; refs it cannot name ask."""
    a = scan(args, "", frozenset({"--receive-pack", "--exec", "--push-option"}))
    if a.has("--stdin"):
        return _complex("git send-pack --stdin reads its refs from stdin")
    d = _push(args, repo)
    if d is not None:
        return d
    if len(a.positionals) < 2:
        # without refs send-pack updates every ref both sides have, protected ones too
        return _complex("git send-pack without refs")
    return None


def _push_current(repo) -> Optional[Decision]:
    heads = repo.heads()
    branch = _protected_head(heads)
    if branch is not None:
        return Decision.deny(f"push to protected branch '{branch}' is not allowed; "
                             "push a feature branch and open a PR")
    if None in heads:
        return Decision.deny("git push from a detached HEAD is not allowed; "
                             "name the feature branch to push")
    if UNKNOWN in heads:
        return Decision.ask(_UNKNOWN_HEAD_MSG)
    return None


def _push_redirect(repo, remote) -> Optional[Decision]:
    if repo.created_key() is not None or repo.ctx is None:
        return None
    key = gitinfo.push_redirect(repo.ctx, remote)
    if key is None:
        return None
    return Decision.deny(f"git config {key} lets a push without a refspec choose its own "
                         "destination; name the branch: git push <remote> <feature-branch>")


def _branch(args, repo):
    a = scan(args, "u", frozenset({
        "--set-upstream-to", "--contains", "--no-contains", "--merged", "--no-merged",
        "--points-at", "--sort", "--format"}))
    if not a.has("-f", "--force", "-d", "-D", "--delete", "-m", "-M", "--move",
                 "-c", "-C", "--copy"):
        return None
    pos = a.positionals
    if any("$" in p for p in pos):
        return _complex("shell variable in branch name")
    for p in pos:
        if _is_protected(p):
            return Decision.deny(f"changing protected branch '{p}' with git branch is not "
                                 "allowed; work on a feature branch")
    if a.has("-m", "-M", "--move") and len(pos) == 1:
        d = _on_protected(repo, "renaming the current branch", "work on a feature branch")
        if d is None:
            repo.set_head(pos[0])
        return d
    return None


def _update_ref(args, repo):
    a = scan(args, "m")
    if a.has("--stdin"):
        return _complex("git update-ref --stdin")
    pos = a.positionals
    if not pos:
        return None
    ref = pos[0]
    if "$" in ref:
        return _complex("shell variable in ref name")
    if ref == "HEAD" and not a.has("--no-deref"):
        return _on_protected(repo, "git update-ref HEAD", _FEATURE_FIX)
    if ref.startswith("refs/heads/") and _is_protected(ref):
        return Decision.deny(f"git update-ref on protected branch '{ref}' is not allowed; "
                             "work on a feature branch")
    return None


def _key_decision(key: str) -> Optional[Decision]:
    """Decision for writing config `key` (via git config or git -c)."""
    k = key.lower()
    if k == "core.hookspath":
        return Decision.deny("changing core.hooksPath disables the harness git hooks; "
                             "leave it as .githooks")
    if k.startswith("alias."):
        return Decision.deny("git aliases are not allowed (they hide the real command); "
                             "run the git command directly")
    if any(fnmatch.fnmatchcase(k, p) for p in _REDIRECT_KEYS):
        return Decision.deny(f"this git config key can redirect pushes or run commands ({k}); "
                             "not allowed")
    if k in _UNSAFE_EXTRA or any(fnmatch.fnmatchcase(k, p) for p in gitinfo.UNSAFE_CONFIG_PATTERNS):
        return Decision.deny(f"this git config key can run commands outside the sandbox ({k}); "
                             "do not set it")
    return None


def _unsafe_section(section: str) -> bool:
    s = section.lower()
    patterns = gitinfo.UNSAFE_CONFIG_PATTERNS + _UNSAFE_EXTRA + _REDIRECT_KEYS + (
        "core.hookspath", "alias.x")
    return any(fnmatch.fnmatchcase(s, p.rsplit(".", 1)[0]) for p in patterns)


def _section_source_decision(a, pos, rename: bool) -> Optional[Decision]:
    """Removing or renaming away core, alias, remote.*, ... drops keys the harness relies on."""
    values = [v for v in a.values("--rename-section" if rename else "--remove-section")
              if v is not None]
    rest = pos[1:] if pos[:1] in (["rename-section"], ["remove-section"]) else pos
    source = values[0] if values else (rest[0] if rest else "")
    if "$" in source:
        return _complex("shell variable in git config section")
    if source.lower() == "core":
        return _key_decision("core.hookspath")
    if _unsafe_section(source):
        verb = "rename" if rename else "remove"
        return Decision.deny(f"this git config section guards pushes or command execution "
                             f"(section {source}); do not {verb} it")
    return None


def _config(args, repo):
    a = scan(args, "f", frozenset({"--file", "--blob", "--type", "--default", "--comment",
                                   "--value"}))
    pos = a.positionals
    if a.has("--edit", "-e") or pos[:1] == ["edit"]:
        return Decision.deny("editing git config in an editor is not allowed: a key set there "
                             "could run commands outside the sandbox; "
                             "set keys with git config <key> <value>")
    rename = a.has("--rename-section") or pos[:1] == ["rename-section"]
    if rename or a.has("--remove-section") or pos[:1] == ["remove-section"]:
        d = _section_source_decision(a, pos, rename)
        if d is not None or not rename:
            return d
        new = pos[-1] if pos else ""
        if _unsafe_section(new):
            return Decision.deny("this git config key can run commands outside the sandbox "
                                 f"(section {new}); do not rename into it")
        return None
    if a.names() & _CONFIG_UNSET_MODES or pos[:1] == ["unset"]:
        if any(p.lower() == "core.hookspath" for p in pos):
            return _key_decision("core.hookspath")
        return None
    if pos[:1] == ["set"]:
        keys = pos[1:]
    elif pos[:1] and pos[0] in _CONFIG_READ_SUBCOMMANDS:
        return None
    elif a.names() & _CONFIG_READ_MODES:
        return None
    elif len(pos) >= 2 or a.has("--add", "--replace-all"):
        keys = pos
    else:
        return None  # `git config <key>` reads
    for k in keys:
        if "$" in k:
            return _complex("shell variable in git config key")
        d = _key_decision(k)
        if d is not None:
            return d
    return None


_SUBCOMMANDS = {
    "commit": _commit,
    "reset": _reset,
    "checkout": _checkout,
    "switch": _switch,
    "symbolic-ref": _symbolic_ref,
    "worktree": _worktree,
    "bisect": _bisect,
    "fetch": _fetch,
    "pull": _pull,
    "push": _push,
    "send-pack": _send_pack,
    "branch": _branch,
    "update-ref": _update_ref,
    "config": _config,
    **{sub: _merge_family(sub) for sub in _MERGE_FAMILY - {"rebase"}},
    "rebase": _rebase,
}


def _repo_redirect(seg: shellparse.Segment) -> Optional[Decision]:
    """Deny git global options that point git at an unverifiable repository."""
    if seg.argv[:1] != ("git",):
        return None
    sub, rest, _, _ = git_subcommand(seg.argv)
    globals_ = seg.argv[1:len(seg.argv) - len(rest) - (1 if sub is not None else 0)]
    if any(g.startswith(_REPO_REDIRECTS) for g in globals_):
        return Decision.deny("--git-dir/--work-tree/--exec-path are not allowed: the target "
                             "repository cannot be verified; use git -C <dir> instead")
    return None


def _git(seg: shellparse.Segment, sim: _Sim, later: bool) -> Optional[Decision]:
    sub, rest, cdir, cvals = git_subcommand(seg.argv)
    d = _repo_redirect(seg)
    if d is not None:
        return d
    for value in cvals:
        if "$" in value:
            return _complex("shell variable in git -c")
        d = _key_decision(value.split("=", 1)[0])
        if d is not None:
            return d
    if sub is None:
        return None
    if "$" in sub or (cdir is not None and "$" in str(cdir)):
        return _complex("shell variable in git command")
    if sub in _REF_SUBCOMMANDS or (sub == "tag" and scan(rest).has("-f", "--force")):
        d = _glob_refs(sub, rest)
        if d is not None:
            return d
    handler = _SUBCOMMANDS.get(sub)
    if handler is None:
        return None
    return handler(rest, _Repo(seg.cwd, cdir, sim, later))


def _gh(seg: shellparse.Segment, sim: _Sim, later: bool) -> Optional[Decision]:
    words = []
    args = list(seg.argv[1:])
    i = 0
    while i < len(args) and len(words) < 2:
        w = args[i]
        if w in ("-R", "--repo"):
            i += 2
            continue
        if not w.startswith("-"):
            words.append(w)
        i += 1
    if words == ["pr", "merge"]:
        return Decision.deny("merges go through the harness merge gate with user approval "
                             "(Phase C); merge manually for now")
    if words == ["pr", "checkout"]:
        _Repo(seg.cwd, None, sim, later).set_head(UNKNOWN)
    return None


def _git_env_override(seg: shellparse.Segment) -> Optional[Decision]:
    names = list(seg.env)
    if seg.argv and seg.argv[0] in _EXPORTERS:
        names += [a.split("=", 1)[0] for a in seg.argv[1:]]
    if any(_GIT_ENV.match(n) for n in names):
        return Decision.deny("overriding git environment is not allowed (GIT_DIR, GIT_CONFIG_*, "
                             "GIT_SSH*, ...); run git without these variables")
    return None


def _segment(seg: shellparse.Segment, sim: _Sim, later: bool) -> Decision:
    d = _git_env_override(seg)
    try:
        if d is None and seg.argv:
            if seg.argv[0] == "git":
                d = _git(seg, sim, later)
            elif seg.argv[0] == "gh":
                d = _gh(seg, sim, later)
    except _Unverifiable as exc:
        d = _complex(f"git runs in {exc}, which an earlier command may create")
    return d if d is not None else Decision.allow()


# ---- entry point ---------------------------------------------------------------

def _is_harness_diagnostic(command: str, parsed: shellparse.ParseResult) -> bool:
    """`[python3|python] <abs plugin_root>/bin/harness doctor|status [...]` and nothing else."""
    if parsed.opaque or len(parsed.segments) != 1:
        return False
    seg = parsed.segments[0]
    if seg.env:
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words or os.path.basename(words[0]) != seg.argv[0] or words[1:] != list(seg.argv[1:]):
        return False  # redirections or other words the parser dropped
    if words[0] in ("python3", "python"):
        words = words[1:]
    harness = enforcement.plugin_root() / "bin" / "harness"
    return (len(words) >= 2 and os.path.isabs(words[0])
            and os.path.realpath(words[0]) == os.path.realpath(harness)
            and words[1] in _DIAGNOSTICS)


def _off_deny(status: enforcement.Status) -> Decision:
    init = enforcement.plugin_root() / "bin" / "harness"
    return Decision.deny("enforcement off: " + "; ".join(status.problems)
                         + f". Ask the user to run: python3 {init} init")


_ON = enforcement.Status("on")


class _Targets:
    """Enforcement of the repo each segment acts on, for a session cwd outside any repo."""

    def __init__(self) -> None:
        self._by_root: Dict[Path, enforcement.Status] = {}

    def status(self, ctx: Optional[gitinfo.RepoContext]) -> Optional[enforcement.Status]:
        if ctx is None:
            return None
        if ctx.root not in self._by_root:
            self._by_root[ctx.root] = enforcement.check(ctx)
        return self._by_root[ctx.root]

    def of_segment(self, seg: shellparse.Segment, sim: _Sim,
                   later: bool) -> Optional[enforcement.Status]:
        """Status of the repo a git/gh segment acts on; None when it acts on none.

        Raises _Unverifiable when that repo may be created by an earlier segment.
        """
        if seg.argv[:1] == ("git",):
            cdir = git_subcommand(seg.argv)[2]
        elif seg.argv[:1] == ("gh",):
            cdir = None
        else:
            return None
        if cdir is not None and "$" in str(cdir):
            return _ON  # unknown target: the normal rules ask
        repo = _Repo(seg.cwd, cdir, sim, later)
        if repo.created_key() is not None:
            return _ON  # added by an earlier segment that was judged under "on"
        return self.status(repo.ctx)


def _judge_all(parsed: shellparse.ParseResult, judge) -> list:
    """Judge each segment in every cwd it may run in (an earlier cd may have failed)."""
    sim = _Sim()
    decisions = []
    alt_cwds: set = set()      # cwds possible because an earlier cd may have failed
    pending_cwds: set = set()  # pre-cd cwds while the && chain after the cd holds
    for i, seg in enumerate(parsed.segments):
        cwds = {seg.cwd} | alt_cwds
        for c in sorted(cwds, key=str):  # judge in every possible cwd; worst wins
            s = seg if c == seg.cwd else dataclasses.replace(seg, cwd=c)
            decisions.append(judge(s, sim, i > 0))
        if seg.argv[:1] == ("cd",):
            pending_cwds |= cwds
        if seg.connector != "&&":
            sim.chain_break()
            alt_cwds |= pending_cwds
            pending_cwds = set()
    return decisions


def _evaluate_outside_repo(command: str, cwd: Path) -> Decision:
    """Session cwd in no repo: judge each git/gh segment by the repo it targets."""
    parsed = shellparse.parse(command, cwd)
    targets = _Targets()

    def judge(seg: shellparse.Segment, sim: _Sim, later: bool) -> Decision:
        # Redirects make the target unknowable, so they deny whatever -C or the cwd say.
        d = _git_env_override(seg) or _repo_redirect(seg)
        if d is not None:
            return d
        try:
            status = targets.of_segment(seg, sim, later)
        except _Unverifiable as exc:
            return _complex(f"git runs in {exc}, which an earlier command may create")
        if status is None or status.state == "inactive":
            return Decision.allow()
        if status.state == "off":
            return _off_deny(status)
        return _segment(seg, sim, later)

    decisions = _judge_all(parsed, judge)
    # Opaque git/gh text may target any repo, and always_ask syntax (a glob command
    # word, sudo, ...) may hide git whatever the text says.
    if parsed.always_ask or (parsed.opaque and _GIT_OR_GH.search(command)):
        decisions.append(_complex(parsed.opaque_reason))
    return hooks.merge(decisions)


def _evaluate_inactive_session(command: str, cwd: Path,
                               session: gitinfo.RepoContext) -> Decision:
    """Session worktree without harness settings (inactive).

    Its status says nothing about the other worktrees of the same repository, so a
    git segment aimed at one of them is judged with that worktree's own settings.
    Everything else is allowed, as in any inactive repository.
    """
    if not _GIT_OR_GH.search(command):
        return Decision.allow()
    parsed = shellparse.parse(command, cwd)
    targets = _Targets()

    def judge(seg: shellparse.Segment, sim: _Sim, later: bool) -> Decision:
        if seg.argv[:1] != ("git",):
            return Decision.allow()
        cdir = git_subcommand(seg.argv)[2]
        if cdir is not None and "$" in str(cdir):
            return Decision.allow()
        repo = _Repo(seg.cwd, cdir, sim, later)
        if repo.created_key() is not None:
            return Decision.allow()
        try:
            ctx = repo.ctx
        except _Unverifiable:
            return Decision.allow()
        if ctx is None or ctx.common_dir != session.common_dir or ctx.root == session.root:
            return Decision.allow()
        status = targets.status(ctx)
        if status.state == "inactive":
            return Decision.allow()
        if status.state == "off":
            return _off_deny(status)
        return _segment(seg, sim, later)

    return hooks.merge(_judge_all(parsed, judge))


@hooks.register("pre-tool-use", r"Bash")
def evaluate(payload: dict) -> Decision:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        raise HookInputError("tool_input must be an object")
    command = tool_input.get("command")
    if not isinstance(command, str):
        raise HookInputError("tool_input.command must be a string")
    cwd = payload.get("cwd")
    cwd = Path(cwd) if isinstance(cwd, str) and cwd else Path(os.getcwd())

    ctx = gitinfo.repo_context(cwd)
    if ctx is None:
        return _evaluate_outside_repo(command, cwd)
    status = enforcement.check(ctx)
    if status.state == "inactive":
        return _evaluate_inactive_session(command, cwd, ctx)
    parsed = shellparse.parse(command, cwd)
    if status.state == "off":
        if _is_harness_diagnostic(command, parsed):
            return Decision.allow()
        return _off_deny(status)

    decisions = _judge_all(parsed, _segment)
    if parsed.always_ask or (parsed.opaque and _GIT_OR_GH.search(command)):
        decisions.append(_complex(parsed.opaque_reason))
    return hooks.merge(decisions)  # a visible violation denies even when the rest is opaque
