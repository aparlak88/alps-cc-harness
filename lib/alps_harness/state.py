"""Private per-user state store: atomic JSON files, flock-based locking."""
import contextlib
import fcntl
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

from . import config, gitinfo

_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


def _ensure_private_dir(path: Path) -> None:
    """Create path and any missing parents with mode 0o700, regardless of umask."""
    missing = []
    p = Path(path)
    while not p.exists():
        missing.append(p)
        if p.parent == p:
            break
        p = p.parent
    for d in reversed(missing):
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            pass
        os.chmod(d, 0o700)


def _check_name(name: str) -> None:
    if (not isinstance(name, str) or not name or "/" in name or "\\" in name
            or name in (".", "..") or "\0" in name):
        raise ValueError(f"invalid state file name: {name!r}")


class StateStore:
    def __init__(self, ctx: gitinfo.RepoContext):
        self.ctx = ctx

    def _repo_dir(self) -> Path:
        return config.state_root() / self.ctx.repo_id

    def branch_dir(self) -> Path:
        return self._repo_dir() / gitinfo.branch_slug(self.ctx)

    def session_dir(self, session_id: str) -> Path:
        if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
            raise ValueError(f"invalid session id: {session_id!r}")
        return self._repo_dir() / "_sessions" / session_id

    def read(self, scope: Path, name: str) -> Optional[dict]:
        _check_name(name)
        try:
            with open(Path(scope) / name, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def write(self, scope: Path, name: str, data: dict) -> None:
        _check_name(name)
        scope = Path(scope)
        _ensure_private_dir(scope)
        fd, tmp = tempfile.mkstemp(dir=str(scope), prefix=f".{name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, scope / name)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    @contextlib.contextmanager
    def locked(self, scope: Path):
        scope = Path(scope)
        _ensure_private_dir(scope)
        fd = os.open(str(scope / ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
