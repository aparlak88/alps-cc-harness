"""Repository, branch, worktree and diff helpers. All git calls go through _git."""
import fnmatch
import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SAFE_GIT_ARGS: tuple = (
    "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
    "-c", "core.sshCommand=false", "-c", "diff.external=", "-c", "core.pager=cat",
    "-c", "protocol.ext.allow=never", "--no-pager",
)

UNSAFE_CONFIG_PATTERNS: tuple = (
    "core.fsmonitor", "core.sshcommand", "core.pager", "core.editor", "core.askpass",
    "core.gitproxy", "diff.external", "diff.*.command", "diff.*.textconv",
    "filter.*.clean", "filter.*.smudge", "filter.*.process", "merge.*.driver",
    "include.path", "includeif.*.path", "credential.helper", "credential.*.helper",
    "gpg.program", "gpg.*.program", "sequence.editor", "uploadpack.packobjectshook",
)

_DIFF_LIKE = ("diff", "log", "show")
_HARMLESS_VALUES = ("false", "0", "")
# Only these keys may be ignored when set to a harmless value; every other
# pattern (include.path, filter.*, ...) is unsafe whenever present.
_HARMLESS_OK_PATTERNS: tuple = (
    "core.fsmonitor", "core.pager", "core.sshcommand", "core.editor", "core.askpass",
    "sequence.editor", "diff.external",
)


class GitError(Exception):
    """git failed unexpectedly (not a plain "not a repo" / "absent" answer)."""


@dataclass(frozen=True)
class RepoContext:
    root: Path
    common_dir: Path
    branch: Optional[str]
    head: Optional[str]
    repo_id: str


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git with SAFE_GIT_ARGS, a scrubbed environment and raw (bytes) output."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    argv = list(args)
    if argv and argv[0] in _DIFF_LIKE:
        argv[1:1] = ["--no-ext-diff", "--no-textconv"]
    try:
        return subprocess.run(
            ["git", *SAFE_GIT_ARGS, *argv], cwd=str(cwd), check=False,
            capture_output=True, timeout=10, env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(argv, 127, b"", str(exc).encode())


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git; stdout/stderr decoded as text."""
    r = _run(cwd, *args)
    return subprocess.CompletedProcess(
        r.args, r.returncode, r.stdout.decode("utf-8", "surrogateescape"),
        r.stderr.decode("utf-8", "replace"))


def _check_raw(r: subprocess.CompletedProcess, what: str) -> None:
    if r.returncode != 0:
        raise GitError(f"git {what} failed (rc={r.returncode}): "
                       f"{r.stderr.decode('utf-8', 'replace').strip()[:200]}")


def _git_raw(cwd: Path, *args: str) -> bytes:
    """Raw stdout for -z output; raises GitError on failure."""
    r = _run(cwd, *args)
    _check_raw(r, " ".join(args[:2]))
    return r.stdout


def repo_id(common_dir: Path) -> str:
    return hashlib.sha256(str(Path(common_dir).resolve()).encode("utf-8")).hexdigest()[:16]


def _nearest_existing_dir(path: Path) -> Optional[Path]:
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    # A path inside .git is resolved from the directory that holds .git.
    parts = p.parts
    for i, part in enumerate(parts):
        if part.casefold() == ".git" and i > 0:
            p = Path(*parts[:i])
            break
    while True:
        if p.is_dir():
            return p
        if p.parent == p:
            return None
        p = p.parent


def _check(r: subprocess.CompletedProcess, what: str) -> None:
    if r.returncode != 0:
        raise GitError(f"git {what} failed (rc={r.returncode}): {r.stderr.strip()[:200]}")


def _one_line(out: str) -> str:
    return out[:-1] if out.endswith("\n") else out


def repo_context(path: Path) -> Optional[RepoContext]:
    """Context for the repo containing path; None only if positively not a repo.

    Raises GitError on any other git failure so callers can fail closed.
    """
    start = _nearest_existing_dir(path)
    if start is None:
        return None
    r = _git(start, "rev-parse", "--show-toplevel")
    if r.returncode != 0 and "not a git repository" in r.stderr.lower():
        # git says this for a corrupt .git too: an ancestor holding .git is not "no repo".
        if any((d / ".git").exists() or (d / ".git").is_symlink()
               for d in (start, *start.parents)):
            raise GitError("git rejected a directory that contains .git: "
                           + r.stderr.strip()[:200])
        return None
    _check(r, "rev-parse --show-toplevel")
    root = Path(_one_line(r.stdout)).resolve()
    c = _git(start, "rev-parse", "--git-common-dir")
    _check(c, "rev-parse --git-common-dir")
    common = Path(_one_line(c.stdout))
    if not common.is_absolute():
        common = start / common
    common = common.resolve()
    b = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    if b.returncode == 0:
        branch = _one_line(b.stdout) or None
    elif b.returncode == 1:
        branch = None
    else:
        _check(b, "symbolic-ref")
    h = _git(root, "rev-parse", "--verify", "-q", "HEAD")
    if h.returncode == 0:
        head = _one_line(h.stdout) or None
    elif h.returncode == 1:
        head = None
    else:
        _check(h, "rev-parse HEAD")
    return RepoContext(root=root, common_dir=common, branch=branch, head=head,
                       repo_id=repo_id(common))


def is_detached(ctx: RepoContext) -> bool:
    return ctx.branch is None


def branch_slug(ctx: RepoContext) -> str:
    """State directory name for the checked-out branch.

    Branches live under `b-<sanitized>-<sha6(branch)>`, always hashed, so no branch
    name can reach another branch's directory, `_sessions` or `detached-*`.
    """
    if ctx.branch is None:
        return f"detached-{ctx.head[:7]}" if ctx.head else "detached-unborn"
    slug = re.sub(r"[^A-Za-z0-9._-]", "-", ctx.branch.replace("/", "__"))
    return f"b-{slug}-" + hashlib.sha256(ctx.branch.encode("utf-8")).hexdigest()[:6]


def _config_records(cwd: Path, *scope: str) -> list:
    r = _run(cwd, "config", *scope, "--list", "-z")
    if r.returncode == 1:
        return []  # git config exits 1 when the scope's file does not exist
    if r.returncode == 128 and b"No such file or directory" in r.stderr:
        return []  # newer git: missing config.worktree is fatal for --list
    _check_raw(r, "config --list")
    records = []
    for rec in r.stdout.decode("utf-8", "replace").split("\0"):
        if not rec:
            continue
        key, sep, value = rec.partition("\n")
        records.append((key.lower(), value if sep else ""))
    return records


def unsafe_local_config(ctx: RepoContext) -> tuple:
    records = _config_records(ctx.root, "--local")
    if worktree_config_enabled(ctx):
        records += _config_records(ctx.root, "--worktree")
    found = []
    for key, value in records:
        if (value.strip().lower() in _HARMLESS_VALUES
                and any(fnmatch.fnmatchcase(key, pat) for pat in _HARMLESS_OK_PATTERNS)):
            continue
        if any(fnmatch.fnmatchcase(key, pat) for pat in UNSAFE_CONFIG_PATTERNS):
            if key not in found:
                found.append(key)
    return tuple(found)


def local_config_get(ctx: RepoContext, key: str) -> Optional[str]:
    """Value of key in the repo-local config file only; None when unset."""
    r = _git(ctx.root, "config", "--local", "--get", key)
    if r.returncode == 1:
        return None
    _check(r, "config --local --get")
    return _one_line(r.stdout)


def set_local_config(ctx: RepoContext, key: str, value: str) -> None:
    """Set key in the repo-local config file; raises GitError on failure."""
    _check(_git(ctx.root, "config", "--local", key, value), "config --local")


def worktree_config_enabled(ctx: RepoContext) -> bool:
    """True unless git reads extensions.worktreeConfig in the local config as false or unset.

    git parses the key as a bool (`2`, `On` and a bare key are true); anything git
    rejects or answers unexpectedly counts as enabled, so config.worktree is scanned.
    """
    r = _git(ctx.root, "config", "--local", "--type=bool", "--get", "extensions.worktreeConfig")
    if r.returncode == 1:
        return False
    if r.returncode == 0 and _one_line(r.stdout) == "false":
        return False
    return True


def worktree_config_get(ctx: RepoContext, key: str) -> Optional[str]:
    """Value of key in config.worktree only; None when unset."""
    r = _git(ctx.root, "config", "--worktree", "--get", key)
    if r.returncode == 1:
        return None
    _check(r, "config --worktree --get")
    return _one_line(r.stdout)


def base_ref(ctx: RepoContext) -> Optional[str]:
    candidates = []
    r = _git(ctx.root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if r.returncode == 0 and r.stdout.strip():
        candidates.append(r.stdout.strip())
    elif r.returncode != 1:
        _check(r, "symbolic-ref origin/HEAD")
    candidates += ["main", "master", "trunk"]
    for cand in candidates:
        v = _git(ctx.root, "rev-parse", "--verify", "-q", cand + "^{commit}")
        if v.returncode == 0:
            return cand
        if v.returncode != 1:
            _check(v, "rev-parse " + cand)
    return None


def _split_z(out: bytes) -> set:
    if not out:
        return set()
    return {p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p}


def changed_files(ctx: RepoContext, base: Optional[str]) -> set:
    files: set = set()
    if base:
        mb = _git(ctx.root, "merge-base", base, "HEAD")
        if mb.returncode not in (0, 1):
            _check(mb, "merge-base")
        if mb.returncode == 0 and mb.stdout.strip():
            files |= _split_z(_git_raw(ctx.root, "diff", "-z", "--name-only",
                                       "--diff-filter=d", mb.stdout.strip() + "...HEAD"))
    if ctx.head:
        files |= _split_z(_git_raw(ctx.root, "diff", "-z", "--name-only",
                                   "--diff-filter=d", "HEAD"))
    files |= _split_z(_git_raw(ctx.root, "ls-files", "-z", "--others", "--exclude-standard"))
    return files


def local_branch_exists(ctx: RepoContext, name: str) -> bool:
    """True when refs/heads/<name> exists."""
    r = _git(ctx.root, "rev-parse", "--verify", "-q", "refs/heads/" + name)
    if r.returncode == 1:
        return False
    _check(r, "rev-parse refs/heads")
    return True


_TRUTHY = ("true", "yes", "on", "1", "")
_PUSH_DEFAULT_REDIRECTS = ("upstream", "tracking", "matching")


def push_redirect(ctx: RepoContext, remote: Optional[str]) -> Optional[str]:
    """The config key that makes a refspec-less push choose its own destination, if any.

    Looks at every config scope git reads (system excluded, as in all harness calls):
    push.default=upstream/tracking/matching, remote.<remote>.push, or a true
    remote.<remote>.mirror (any remote when None).
    """
    for key, value in _config_records(ctx.root):
        if key == "push.default" and value.strip().lower() in _PUSH_DEFAULT_REDIRECTS:
            return "push.default"
        for suffix in (".push", ".mirror"):
            if key.startswith("remote.") and key.endswith(suffix):
                name = key[len("remote."):-len(suffix)]
                if suffix == ".mirror" and value.strip().lower() not in _TRUTHY:
                    continue
                if remote is None or name == remote.lower():
                    return key
    return None
