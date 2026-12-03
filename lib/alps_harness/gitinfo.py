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


def _git_raw(cwd: Path, *args: str) -> Optional[bytes]:
    """Raw stdout for -z output, or None on failure."""
    r = _run(cwd, *args)
    return r.stdout if r.returncode == 0 else None


def repo_id(common_dir: Path) -> str:
    return hashlib.sha256(str(Path(common_dir).resolve()).encode("utf-8")).hexdigest()[:16]


def _nearest_existing_dir(path: Path) -> Optional[Path]:
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    while True:
        if p.is_dir():
            return p
        if p.parent == p:
            return None
        p = p.parent


def repo_context(path: Path) -> Optional[RepoContext]:
    start = _nearest_existing_dir(path)
    if start is None:
        return None
    r = _git(start, "rev-parse", "--show-toplevel", "--git-common-dir")
    if r.returncode != 0:
        return None
    lines = r.stdout.splitlines()
    if len(lines) < 2:
        return None
    root = Path(lines[0]).resolve()
    common = Path(lines[1])
    if not common.is_absolute():
        common = start / common
    common = common.resolve()
    b = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    branch = b.stdout.strip() if b.returncode == 0 and b.stdout.strip() else None
    h = _git(root, "rev-parse", "--verify", "-q", "HEAD")
    head = h.stdout.strip() if h.returncode == 0 and h.stdout.strip() else None
    return RepoContext(root=root, common_dir=common, branch=branch, head=head,
                       repo_id=repo_id(common))


def is_detached(ctx: RepoContext) -> bool:
    return ctx.branch is None


def branch_slug(ctx: RepoContext) -> str:
    if ctx.branch is None:
        return f"detached-{ctx.head[:7]}" if ctx.head else "detached-unborn"
    slug = re.sub(r"[^A-Za-z0-9._-]", "-", ctx.branch.replace("/", "__"))
    if slug != ctx.branch:
        slug += "-" + hashlib.sha256(ctx.branch.encode("utf-8")).hexdigest()[:6]
    return slug


def _config_records(cwd: Path, *scope: str) -> list:
    out = _git_raw(cwd, "config", *scope, "--list", "-z")
    if out is None:
        return []
    records = []
    for rec in out.decode("utf-8", "replace").split("\0"):
        if not rec:
            continue
        key, sep, value = rec.partition("\n")
        records.append((key.lower(), value if sep else ""))
    return records


def unsafe_local_config(ctx: RepoContext) -> tuple:
    records = _config_records(ctx.root, "--local")
    if any(k == "extensions.worktreeconfig" and v.strip().lower() in ("true", "1", "yes", "on")
           for k, v in records):
        records += _config_records(ctx.root, "--worktree")
    found = []
    for key, value in records:
        if value.strip().lower() in _HARMLESS_VALUES:
            continue
        if any(fnmatch.fnmatchcase(key, pat) for pat in UNSAFE_CONFIG_PATTERNS):
            if key not in found:
                found.append(key)
    return tuple(found)


def base_ref(ctx: RepoContext) -> Optional[str]:
    r = _git(ctx.root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    candidates = []
    if r.returncode == 0 and r.stdout.strip():
        candidates.append(r.stdout.strip())
    candidates += ["main", "master", "trunk"]
    for cand in candidates:
        if _git(ctx.root, "rev-parse", "--verify", "-q", cand + "^{commit}").returncode == 0:
            return cand
    return None


def _split_z(out: Optional[bytes]) -> set:
    if not out:
        return set()
    return {p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p}


def changed_files(ctx: RepoContext, base: Optional[str]) -> set:
    files: set = set()
    if base:
        mb = _git(ctx.root, "merge-base", base, "HEAD")
        if mb.returncode == 0 and mb.stdout.strip():
            files |= _split_z(_git_raw(ctx.root, "diff", "-z", "--name-only",
                                       "--diff-filter=d", mb.stdout.strip() + "...HEAD"))
    if ctx.head:
        files |= _split_z(_git_raw(ctx.root, "diff", "-z", "--name-only",
                                   "--diff-filter=d", "HEAD"))
    files |= _split_z(_git_raw(ctx.root, "ls-files", "-z", "--others", "--exclude-standard"))
    return files
