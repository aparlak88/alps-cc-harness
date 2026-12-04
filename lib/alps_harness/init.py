"""`harness init`: write project-scope enforcement settings and the git hooks."""
import json
import os
import stat
import tempfile
from pathlib import Path

from . import config, enforcement, gitinfo

MARKETPLACES: dict = {
    "alps-cc-harness": {"source": {"source": "github", "repo": "aparlak88/alps-cc-harness"}},
    "claude-plugins-official": {"source": {"source": "github",
                                           "repo": "anthropics/claude-plugins-official"}},
}
SETTINGS_DENY_READ: tuple = ("~/.config/alps-cc-harness", "~/.config/typesafe")
GITIGNORE_LINE = ".claude/settings.local.json"
HOOKS_PATH = ".githooks"


class InitError(Exception):
    """init cannot proceed; nothing has been written."""


def _load(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as exc:
        raise InitError(f"{path}: cannot read ({exc.__class__.__name__}); left untouched")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise InitError(f"{path}: invalid JSON; fix or remove it and re-run (left untouched)")
    if not isinstance(data, dict):
        raise InitError(f"{path}: top-level JSON value is not an object (left untouched)")
    return data


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _existing_mode(path: Path, default: int) -> int:
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return default


def _merge_into(doc: dict, spec: dict, path: str, changes: list, label: str) -> None:
    """Merge spec into doc in place: dicts recurse, lists union, scalars are set.

    Never deletes. A structural type conflict raises InitError; a differing
    scalar is overwritten and reported.
    """
    for key, want in spec.items():
        here = f"{path}.{key}" if path else key
        if isinstance(want, dict):
            have = doc.get(key)
            if key not in doc:
                doc[key] = have = {}
            elif not isinstance(have, dict):
                raise InitError(f"{label}: {here} must be an object but is "
                                f"{type(have).__name__}; fix it by hand (nothing written)")
            _merge_into(have, want, here, changes, label)
        elif isinstance(want, list):
            have = doc.get(key)
            if key not in doc:
                doc[key] = have = []
            elif not isinstance(have, list):
                raise InitError(f"{label}: {here} must be a list but is "
                                f"{type(have).__name__}; fix it by hand (nothing written)")
            added = [x for x in dict.fromkeys(want) if x not in have]
            have.extend(added)
            for x in added:
                changes.append(f"{label}: added {here} entry {x}")
        else:
            if key not in doc:
                changes.append(f"{label}: set {here} = {json.dumps(want)}")
                doc[key] = want
            elif doc[key] != want or type(doc[key]) is not type(want):
                changes.append(f"{label}: changed {here} from {json.dumps(doc[key])} "
                               f"to {json.dumps(want)}")
                doc[key] = want


def _settings_spec() -> dict:
    return {
        "sandbox": {"enabled": True, "allowUnsandboxedCommands": False,
                    "filesystem": {"denyRead": list(SETTINGS_DENY_READ)}},
        # jev_classify only classifies the request; without this allow rule every call
        # prompts, and a declined prompt leaves the session without a route.
        "permissions": {"deny": list(enforcement.REQUIRED_DENY_RULES),
                        "allow": [config.JEV_CLASSIFY_TOOL]},
        "enabledPlugins": {p: True for p in enforcement.REQUIRED_PLUGINS},
    }


def _plan_json(path: Path, label: str, spec: dict, marketplaces: bool, changes: list):
    """Return (new_text | None); None when nothing changes."""
    doc = _load(path)
    mine: list = []
    _merge_into(doc, spec, "", mine, label)
    if marketplaces:
        have = doc.get("extraKnownMarketplaces")
        if "extraKnownMarketplaces" not in doc:
            doc["extraKnownMarketplaces"] = have = {}
        elif not isinstance(have, dict):
            raise InitError(f"{label}: extraKnownMarketplaces must be an object but is "
                            f"{type(have).__name__}; fix it by hand (nothing written)")
        for name, entry in MARKETPLACES.items():
            if name not in have:
                have[name] = entry
                mine.append(f"{label}: added extraKnownMarketplaces entry {name}")
            elif have[name] != entry:
                old = have[name]
                have[name] = entry
                mine.append(f"{label}: changed extraKnownMarketplaces entry {name} "
                            f"from {json.dumps(old)} to {json.dumps(entry)}")
    if not mine:
        return None
    changes.extend(mine)
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def _plan_gitignore(root: Path, changes: list):
    path = root / ".gitignore"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError) as exc:
        raise InitError(f"{path}: cannot read ({exc.__class__.__name__})")
    if any(line.strip() == GITIGNORE_LINE for line in text.splitlines()):
        return None
    if text and not text.endswith("\n"):
        text += "\n"
    changes.append(f".gitignore: added {GITIGNORE_LINE}")
    return text + GITIGNORE_LINE + "\n"


def run(repo_root: Path) -> list:
    """Apply init to the repo containing repo_root; return the list of changes made."""
    ctx = gitinfo.repo_context(Path(repo_root))
    if ctx is None:
        raise InitError(f"{repo_root} is not inside a git repository")
    root = ctx.root
    claude = root / ".claude"
    changes: list = []

    # Plan everything first so a conflict or invalid file leaves the repo untouched.
    writes = []  # (path, bytes, mode)
    settings = _plan_json(claude / "settings.json", ".claude/settings.json",
                          _settings_spec(), True, changes)
    local = _plan_json(claude / "settings.local.json", ".claude/settings.local.json",
                       enforcement.required_local([config.state_root(), config.config_root()]),
                       False, changes)
    if local is not None:
        p = claude / "settings.local.json"
        writes.append((p, local.encode("utf-8"), _existing_mode(p, 0o644)))

    template = (enforcement.plugin_root() / "templates" / "githooks" / "pre-commit").read_bytes()
    hook = root / ".githooks" / "pre-commit"
    try:
        current = hook.read_bytes()
    except OSError:
        current = None
    if current != template:
        verb = "wrote" if current is None else "overwrote (differed from template)"
        changes.append(f".githooks/pre-commit: {verb}")
        writes.append((hook, template, 0o755))
    elif not os.access(hook, os.X_OK):
        changes.append(".githooks/pre-commit: made executable")
        writes.append((hook, template, 0o755))

    gi = _plan_gitignore(root, changes)
    if gi is not None:
        p = root / ".gitignore"
        writes.append((p, gi.encode("utf-8"), _existing_mode(p, 0o644)))

    for path, data, mode in writes:
        _atomic_write(path, data, mode)

    if gitinfo.local_config_get(ctx, "core.hooksPath") != HOOKS_PATH:
        gitinfo.set_local_config(ctx, "core.hooksPath", HOOKS_PATH)
        changes.append(f"git config core.hooksPath = {HOOKS_PATH}")
    # settings.json holds the activation marker, so it is written last: a partial
    # run never leaves enforcement marked active without its other pieces.
    if settings is not None:
        p = claude / "settings.json"
        _atomic_write(p, settings.encode("utf-8"), _existing_mode(p, 0o644))
    return changes


def main(repo: Path) -> int:
    import sys
    try:
        changes = run(repo)
    except (InitError, gitinfo.GitError) as exc:
        sys.stderr.write(f"alps-cc-harness init: {exc}\n")
        return 1
    except OSError as exc:
        sys.stderr.write(f"alps-cc-harness init: {exc}\n")
        return 1
    if changes:
        print("Changes made:")
        for c in changes:
            print(f"  - {c}")
    else:
        print("Already up to date; no changes made.")
    print("Commit .claude/settings.json, .githooks/, .gitignore on a feature branch.")
    print("A session started inside a linked worktree needs harness init run there.")
    try:
        status = enforcement.check(gitinfo.repo_context(Path(repo)))
    except gitinfo.GitError as exc:
        sys.stderr.write(f"alps-cc-harness init: warning: could not verify enforcement: {exc}\n")
        return 0
    if status.state != "on":
        print(f"WARNING: enforcement is not on after init (state: {status.state}):")
        for problem in status.problems:
            print(f"  - {problem}")
    return 0
