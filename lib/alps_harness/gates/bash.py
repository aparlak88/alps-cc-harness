"""PreToolUse gate for Bash: protected-branch git mutations, hook bypass, unsafe git config.

Works on shellparse segments, so it catches carelessness rather than forming a
security boundary. Git option parsing is approximate: an unknown option is
taken as a flag, and a long option abbreviation of four or more characters
counts as every option it is a prefix of (git rejects ambiguous ones anyway).
"""
import fnmatch
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from .. import config, enforcement, gitinfo, hooks, shellparse
from ..hookio import Decision, HookInputError

_GIT_OR_GH = re.compile(r"\b(git|gh)\b")
_PROTECTED_FOLDED = frozenset(b.casefold() for b in config.PROTECTED_BRANCHES)
_GIT_ENV = re.compile(r"^GIT_(CONFIG\w*|DIR|WORK_TREE|EXEC_PATH|SSH\w*|HOOKS\w*)$")
_EXPORTERS = frozenset({"export", "declare", "typeset", "readonly", "local"})
_GIT_GLOBAL_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                                    "--config-env", "--super-prefix"})
_REPO_REDIRECTS = ("--git-dir", "--work-tree", "--exec-path=")
_DIAGNOSTICS = frozenset({"doctor", "status"})
_UNSAFE_EXTRA = ("extensions.worktreeconfig",)
_CONFIG_READ_MODES = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch",
                                "--get-color", "--get-colorbool", "--list", "-l",
                                "--unset", "--unset-all", "--remove-section"})
_CONFIG_READ_SUBCOMMANDS = frozenset({"get", "list", "unset", "remove-section"})
_MERGE_FAMILY = frozenset({"merge", "rebase", "cherry-pick", "am", "revert"})
_SEQUENCE_EXITS = frozenset({"--abort", "--quit", "--show-current-patch"})


def _complex(reason: str) -> Decision:
    return Decision.ask(f"command too complex to verify ({reason}); confirm it does not "
                        "commit, push, merge, or rewrite a protected branch")


def _is_protected(name: str) -> bool:
    if name.startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    elif name.startswith("heads/"):
        name = name[len("heads/"):]
    if "*" in name:
        return any(fnmatch.fnmatchcase(b, name) or fnmatch.fnmatchcase(b, name.casefold())
                   for b in config.PROTECTED_BRANCHES)
    return name in config.PROTECTED_BRANCHES or name.casefold() in _PROTECTED_FOLDED


# ---- option scanning --------------------------------------------------------

@dataclass
class _Args:
    opts: List[Tuple[str, Optional[str]]] = field(default_factory=list)
    pos: List[str] = field(default_factory=list)       # positionals before `--`
    after_dd: List[str] = field(default_factory=list)  # everything after `--`
    dd: bool = False

    def has(self, *names: str) -> bool:
        return any(_matches(o, n) for o, _ in self.opts for n in names)

    def values(self, *names: str) -> List[Optional[str]]:
        return [v for o, v in self.opts if any(_matches(o, n) for n in names)]

    @property
    def positionals(self) -> List[str]:
        return self.pos + self.after_dd


def _matches(opt: str, name: str) -> bool:
    if not name.startswith("--"):
        return opt == name
    return opt == name or (len(opt) >= 4 and opt.startswith("--") and name.startswith(opt))


def _scan(args: List[str], short_val: str = "", long_val: frozenset = frozenset(),
          short_opt: str = "") -> _Args:
    """Split git subcommand args into options (with values) and positionals.

    short_val/long_val take a value (attached or the next word); short_opt
    letters take an optional attached value only.
    """
    out = _Args()
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            out.dd = True
            out.after_dd = list(args[i:])
            break
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if eq:
                out.opts.append((name, value))
            elif name in long_val:
                out.opts.append((name, args[i] if i < len(args) else None))
                i += 1
            else:
                out.opts.append((name, None))
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], start=2):
                if ch in short_val:
                    if a[j:]:
                        out.opts.append(("-" + ch, a[j:]))
                    else:
                        out.opts.append(("-" + ch, args[i] if i < len(args) else None))
                        i += 1
                    break
                if ch in short_opt:
                    out.opts.append(("-" + ch, a[j:] or None))
                    break
                out.opts.append(("-" + ch, None))
        else:
            out.pos.append(a)
    return out


def _git_subcommand(argv) -> Tuple[Optional[str], List[str], Optional[Path], List[str]]:
    """(subcommand, its args, accumulated `-C` directory, `-c`/`--config-env` values)."""
    cdir: Optional[Path] = None
    cvals: List[str] = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in _GIT_GLOBAL_WITH_VALUE:
            if i + 1 >= len(argv):
                return None, [], cdir, cvals
            value = argv[i + 1]
            if a == "-C":
                cdir = (cdir if cdir is not None else Path()) / value
            elif a in ("-c", "--config-env"):
                cvals.append(value)
            i += 2
            continue
        if a.startswith("--config-env="):
            cvals.append(a.split("=", 1)[1])
        elif not a.startswith("-"):
            return a, list(argv[i + 1:]), cdir, cvals
        i += 1
    return None, [], cdir, cvals


# ---- repository of a segment -------------------------------------------------

class _Repo:
    """The repo a git segment acts on, resolved lazily (GitError propagates)."""

    def __init__(self, cwd: Path, cdir: Optional[Path]):
        d = Path(cwd)
        if cdir is not None:
            d = d / os.path.expanduser(str(cdir))
        self.dir = d
        self._ctx = None
        self._loaded = False

    @property
    def ctx(self) -> Optional[gitinfo.RepoContext]:
        if not self._loaded:
            self._ctx = gitinfo.repo_context(self.dir)
            self._loaded = True
        return self._ctx


def _on_protected(repo: _Repo, what: str, fix: str) -> Optional[Decision]:
    ctx = repo.ctx
    if ctx is not None and ctx.branch is not None and _is_protected(ctx.branch):
        return Decision.deny(f"{what} on protected branch '{ctx.branch}' is not allowed; {fix}")
    return None


_FEATURE_FIX = "create a feature branch or worktree first"


# ---- git subcommands -----------------------------------------------------------

def _no_verify(sub: str) -> Decision:
    return Decision.deny(f"git {sub} --no-verify bypasses git hooks; run it without --no-verify")


def _commit(args, repo):
    a = _scan(args, "mFcCt", frozenset({
        "--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash",
        "--author", "--date", "--template", "--cleanup", "--trailer", "--pathspec-from-file"}),
        short_opt="uS")
    if a.has("--no-verify", "-n"):
        return _no_verify("commit")
    ctx = repo.ctx
    if ctx is not None and gitinfo.is_detached(ctx):
        return Decision.deny("git commit on a detached HEAD is not allowed; "
                             "switch to a feature branch first")
    return _on_protected(repo, "git commit", _FEATURE_FIX)


def _merge_family(sub):
    def check(args, repo):
        a = _scan(args, "msX" if sub == "merge" else "", frozenset({
            "--message", "--file", "--strategy", "--strategy-option", "--cleanup",
            "--into-name"}), short_opt="S")
        if sub == "merge" and a.has("--no-verify"):
            return _no_verify("merge")
        if _SEQUENCE_EXITS.intersection(o for o, _ in a.opts):
            return None
        return _on_protected(repo, f"git {sub}", "do it on a feature branch and merge through a PR")
    return check


def _reset(args, repo):
    a = _scan(args, "", frozenset({"--pathspec-from-file"}))
    if a.dd and a.after_dd:
        return None  # path-only reset leaves the branch where it is
    return _on_protected(repo, "git reset", _FEATURE_FIX)


def _force_create(letter: str):
    def check(args, repo):
        a = _scan(args, letter.lower() + letter, frozenset({
            "--create", "--force-create", "--orphan", "--pathspec-from-file"}))
        for value in a.values("-" + letter, "--force-create"):
            if value is None:
                continue
            if "$" in value:
                return _complex("shell variable in branch name")
            if _is_protected(value):
                return Decision.deny(f"force-creating protected branch '{value}' would reset it; "
                                     "use a feature branch name")
        return None
    return check


def _fetch(args, repo):
    a = _scan(args, "jo", frozenset({
        "--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--jobs", "--refmap",
        "--server-option", "--negotiation-tip", "--upload-pack", "--filter",
        "--recurse-submodules-default", "--submodule-prefix"}))
    if a.has("--multiple", "--all"):
        return None  # every positional names a remote
    for spec in a.positionals[1:]:
        if "$" in spec:
            return _complex("shell variable in fetch refspec")
        if spec.startswith("+"):
            return Decision.deny(f"force fetch refspec '{spec}' can rewrite local branches; "
                                 "drop the leading '+'")
        _, sep, dst = spec.partition(":")
        if sep and _is_protected(dst):
            return Decision.deny(f"fetching into protected branch '{dst}' is not allowed; "
                                 "fetch into a remote-tracking ref instead")
    return None


def _push(args, repo):
    a = _scan(args, "o", frozenset({"--repo", "--receive-pack", "--exec", "--push-option"}))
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
        return _push_current(repo)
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


def _push_current(repo):
    ctx = repo.ctx
    if ctx is None:
        return None
    if gitinfo.is_detached(ctx):
        return Decision.deny("git push from a detached HEAD is not allowed; "
                             "name the feature branch to push")
    if _is_protected(ctx.branch):
        return Decision.deny(f"push to protected branch '{ctx.branch}' is not allowed; "
                             "push a feature branch and open a PR")
    return None


def _branch(args, repo):
    a = _scan(args, "u", frozenset({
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
        return _on_protected(repo, "renaming the current branch", "work on a feature branch")
    return None


def _update_ref(args, repo):
    a = _scan(args, "m")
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


def _key_decision(key: str, from_dash_c: bool) -> Optional[Decision]:
    k = key.lower()
    if k == "core.hookspath":
        return Decision.deny("changing core.hooksPath disables the harness git hooks; "
                             "leave it as .githooks")
    if from_dash_c and k.startswith("alias."):
        return Decision.deny("git aliases via -c are not allowed; run the git command directly")
    if k in _UNSAFE_EXTRA or any(fnmatch.fnmatchcase(k, p) for p in gitinfo.UNSAFE_CONFIG_PATTERNS):
        return Decision.deny(f"this git config key can run commands outside the sandbox ({k}); "
                             "do not set it")
    return None


def _unsafe_section(section: str) -> bool:
    s = section.lower()
    return any(fnmatch.fnmatchcase(s, p.rsplit(".", 1)[0])
               for p in gitinfo.UNSAFE_CONFIG_PATTERNS + _UNSAFE_EXTRA + ("core.hookspath",))


def _config(args, repo):
    a = _scan(args, "f", frozenset({"--file", "--blob", "--type", "--default", "--comment",
                                    "--value"}))
    pos = a.positionals
    if a.has("--edit", "-e") or pos[:1] == ["edit"]:
        return Decision.deny("editing git config in an editor is not allowed: a key set there "
                             "could run commands outside the sandbox; "
                             "set keys with git config <key> <value>")
    if a.has("--rename-section") or pos[:1] == ["rename-section"]:
        new = pos[-1] if pos else ""
        if _unsafe_section(new):
            return Decision.deny("this git config key can run commands outside the sandbox "
                                 f"(section {new}); do not rename into it")
        return None
    if pos[:1] == ["set"]:
        keys = pos[1:]
    elif pos[:1] and pos[0] in _CONFIG_READ_SUBCOMMANDS:
        return None
    elif any(o in _CONFIG_READ_MODES for o, _ in a.opts):
        return None
    elif len(pos) >= 2 or a.has("--add", "--replace-all"):
        keys = pos
    else:
        return None  # `git config <key>` reads
    for k in keys:
        if "$" in k:
            return _complex("shell variable in git config key")
        d = _key_decision(k, from_dash_c=False)
        if d is not None:
            return d
    return None


_SUBCOMMANDS = {
    "commit": _commit,
    "reset": _reset,
    "checkout": _force_create("B"),
    "switch": _force_create("C"),
    "fetch": _fetch,
    "push": _push,
    "branch": _branch,
    "update-ref": _update_ref,
    "config": _config,
    **{sub: _merge_family(sub) for sub in _MERGE_FAMILY},
}


def _git(seg: shellparse.Segment) -> Optional[Decision]:
    sub, rest, cdir, cvals = _git_subcommand(seg.argv)
    globals_ = seg.argv[1:len(seg.argv) - len(rest) - (1 if sub is not None else 0)]
    if any(g.startswith(_REPO_REDIRECTS) for g in globals_):
        return Decision.deny("--git-dir/--work-tree/--exec-path are not allowed: the target "
                             "repository cannot be verified; use git -C <dir> instead")
    for value in cvals:
        if "$" in value:
            return _complex("shell variable in git -c")
        d = _key_decision(value.split("=", 1)[0], from_dash_c=True)
        if d is not None:
            return d
    if sub is None:
        return None
    if "$" in sub or (cdir is not None and "$" in str(cdir)):
        return _complex("shell variable in git command")
    handler = _SUBCOMMANDS.get(sub)
    if handler is None:
        return None
    return handler(rest, _Repo(seg.cwd, cdir))


def _gh(argv) -> Optional[Decision]:
    words = list(argv[1:])
    if not words or words[0] != "pr":
        return None
    i = 1
    while i < len(words):
        w = words[i]
        if w in ("-R", "--repo"):
            i += 2
            continue
        if w.startswith("-"):
            i += 1
            continue
        if w == "merge":
            return Decision.deny("merges go through the harness merge gate with user approval "
                                 "(Phase C); merge manually for now")
        return None
    return None


def _git_env_override(seg: shellparse.Segment) -> Optional[Decision]:
    names = list(seg.env)
    if seg.argv and seg.argv[0] in _EXPORTERS:
        names += [a.split("=", 1)[0] for a in seg.argv[1:]]
    if any(_GIT_ENV.match(n) for n in names):
        return Decision.deny("overriding git environment is not allowed (GIT_DIR, GIT_CONFIG_*, "
                             "GIT_SSH*, ...); run git without these variables")
    return None


def _segment(seg: shellparse.Segment) -> Decision:
    d = _git_env_override(seg)
    if d is None and seg.argv:
        if seg.argv[0] == "git":
            d = _git(seg)
        elif seg.argv[0] == "gh":
            d = _gh(seg.argv)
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
        return Decision.allow()
    status = enforcement.check(ctx)
    if status.state == "inactive":
        return Decision.allow()
    parsed = shellparse.parse(command, cwd)
    if status.state == "off":
        if _is_harness_diagnostic(command, parsed):
            return Decision.allow()
        init = enforcement.plugin_root() / "bin" / "harness"
        return Decision.deny("enforcement off: " + "; ".join(status.problems)
                             + f". Ask the user to run: python3 {init} init")

    decisions = [_segment(seg) for seg in parsed.segments]
    if parsed.always_ask or (parsed.opaque and _GIT_OR_GH.search(command)):
        decisions.append(_complex(parsed.opaque_reason))
    return hooks.merge(decisions)  # a visible violation denies even when the rest is opaque
