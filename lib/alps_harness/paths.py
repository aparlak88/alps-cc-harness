"""Path classification: production code, documentation, protected files."""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import config, gitinfo
from .gitinfo import RepoContext
from .hookio import HookInputError

MAIN_ALLOWED_DOCS: tuple = ("docs/superpowers/", "docs/canon/", "docs/parking-lot.md")

# "dir/**" means the directory itself and everything under it.
_PROTECTED_TREES: tuple = (".harness/attestations", ".githooks", ".claude", ".git")
_PROTECTED_FILES: tuple = (".mcp.json",)
_NON_PRODUCTION_TREES: tuple = ("docs", ".impeccable", ".harness")


@dataclass(frozen=True)
class FileTarget:
    abs_path: Path
    ctx: Optional[RepoContext]
    rel: Optional[str]


def _target(path: str) -> FileTarget:
    p = Path(path)
    ctx = gitinfo.repo_context(p)  # GitError propagates: callers fail closed
    rel = None
    if ctx is not None:
        try:
            rel = p.relative_to(ctx.root).as_posix()
        except ValueError:
            rel = None
    return FileTarget(abs_path=p, ctx=ctx, rel=rel)


def _check_input(file_path) -> None:
    if not isinstance(file_path, str) or not file_path.strip():
        raise HookInputError("file_path must be a non-empty string")


def _lexical(file_path: str, cwd: Path) -> str:
    return os.path.abspath(os.path.join(str(cwd), file_path))


def resolve_target(file_path: str, cwd: Path) -> FileTarget:
    """Target with symlinks resolved (realpath)."""
    _check_input(file_path)
    return _target(os.path.realpath(_lexical(file_path, cwd)))


def resolve_both(file_path: str, cwd: Path) -> tuple:
    """(lexical target, resolved target); gates apply the most restrictive decision."""
    _check_input(file_path)
    lex = _lexical(file_path, cwd)
    return _target(lex), _target(os.path.realpath(lex))


def _under(path: str, root: Path) -> bool:
    for r in {str(root), os.path.realpath(str(root))}:
        if path == r or path.startswith(r.rstrip(os.sep) + os.sep):
            return True
    return False


def _in_tree(rel: str, tree: str) -> bool:
    return rel == tree or rel.startswith(tree + "/")


def is_protected(t: FileTarget) -> Optional[str]:
    """Reason string if the target is protected, else None."""
    roots = (config.state_root(), config.config_root(),
             Path.home() / ".config" / "typesafe")
    candidates = {str(t.abs_path), os.path.realpath(str(t.abs_path))}
    for root in roots:
        if any(_under(c, root) for c in candidates):
            return f"path is inside protected harness/key directory {root}"
    if t.rel is not None:
        rel = t.rel.casefold()
        if rel in _PROTECTED_FILES:
            return f"{t.rel} is a protected harness file"
        if any(_in_tree(rel, tree) for tree in _PROTECTED_TREES):
            return f"{t.rel} is a protected harness path"
        if (rel.startswith(".github/workflows/harness-") and rel.endswith(".yml")
                and rel.count("/") == 2):
            return f"{t.rel} is a protected harness workflow"
    return None


def is_production(t: FileTarget) -> bool:
    if t.ctx is None or t.rel is None:
        return False
    if any(_in_tree(t.rel, tree) for tree in _NON_PRODUCTION_TREES):
        return False
    if "/" not in t.rel and t.rel.endswith(".md"):
        return False
    return True
