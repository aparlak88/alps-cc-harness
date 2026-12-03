"""Activation marker and enforcement verification for a repository."""
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

from . import config, gitinfo

MARKER_RULE = "Edit(.harness/attestations/**)"
REQUIRED_DENY_RULES: tuple = (
    MARKER_RULE,
    "Edit(.githooks/**)",
    "Edit(.claude/**)",
    "Edit(.mcp.json)",
    "Edit(.github/workflows/harness-*.yml)",
    "Read(~/.config/alps-cc-harness/**)",
    "Read(~/.config/typesafe/**)",
    "Bash(dangerouslyDisableSandbox:true)",
)
HARNESS_PLUGIN = "alps-cc-harness@alps-cc-harness"
REQUIRED_PLUGINS: tuple = (
    HARNESS_PLUGIN,
    "superpowers@claude-plugins-official",
    "context7@claude-plugins-official",
)
_EXCLUDED_FIRST_WORDS = frozenset({"git", "gh", "bash", "sh", "zsh", "env"})
_WRAPPER_WORDS = frozenset({"sudo", "command", "exec", "nohup", "time"})


@dataclass(frozen=True)
class Status:
    state: Literal["inactive", "on", "off"]
    problems: tuple = ()


def plugin_root() -> Path:
    """Directory containing bin/ and lib/."""
    return Path(__file__).resolve().parents[2]


def _uniq(items) -> list:
    return list(dict.fromkeys(items))


def required_local(roots: list) -> dict:
    """Absolute rules that must be present in .claude/settings.local.json."""
    def variants(p: Path) -> list:
        p = Path(p)
        return _uniq([str(p.absolute()), os.path.realpath(p)])

    deny_write = _uniq(v for r in roots for v in variants(r))
    deny_read = _uniq(v for r in (config.config_root(), Path.home() / ".config" / "typesafe")
                      for v in variants(r))
    rules = ([f"Edit(/{p}/**)" for p in deny_write] + [f"Read(/{p}/**)" for p in deny_read])
    return {"sandbox": {"filesystem": {"denyWrite": deny_write, "denyRead": deny_read}},
            "permissions": {"deny": _uniq(rules)}}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif isinstance(v, list) and isinstance(out.get(k), list):
            out[k] = out[k] + v
        else:
            out[k] = v
    return out


def _load(path: Path):
    """(dict | None, problem | None); an absent file is ({}, None)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None, "invalid JSON"
    if not isinstance(data, dict):
        return None, "invalid JSON"
    return data, None


def _get(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _list(v) -> list:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _read_proc_version() -> str:
    try:
        return Path("/proc/version").read_text(errors="replace")
    except OSError:
        return ""


def _sha256(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def excluded_command_exempts(entry: str) -> Optional[str]:
    """First word of a sandbox.excludedCommands entry that exempts git/gh/a shell, else None."""
    first = re.split(r"[\s:]+", entry.strip(), maxsplit=1)[0]
    if (os.path.basename(first) in _EXCLUDED_FIRST_WORDS | _WRAPPER_WORDS
            or "*" in first or "?" in first or re.match(r"^\w+=", first)):
        return first
    return None


def check(ctx: gitinfo.RepoContext, platform: str = sys.platform,
          proc_version: Optional[str] = None, user_settings: Optional[Path] = None,
          settings_root: Optional[Path] = None) -> Status:
    """Enforcement state of ctx.

    settings_root (default ctx.root) is the worktree whose init-written files
    (.claude/settings*.json, .githooks/pre-commit) are read: the session's
    worktree when ctx is a sibling worktree of the same repository. Git config
    checks always read ctx.
    """
    files_root = Path(settings_root) if settings_root is not None else ctx.root
    claude = files_root / ".claude"
    project, perr = _load(claude / "settings.json")
    if perr:
        # Cannot tell whether the marker is present: fail closed.
        return Status("off", (f".claude/settings.json: {perr}",))
    if MARKER_RULE not in _list(_get(project, "permissions", "deny")):
        return Status("inactive", ())

    problems: list = []
    local, lerr = _load(claude / "settings.local.json")
    if lerr:
        problems.append(f".claude/settings.local.json: {lerr}")
    user_path = user_settings if user_settings is not None else Path.home() / ".claude" / "settings.json"
    user, uerr = _load(user_path)
    if uerr:
        problems.append(f"{user_path.name}: {uerr}")
    project, local, user = project or {}, local or {}, user or {}
    merged = _merge(project, local)

    if platform not in ("darwin", "linux"):
        problems.append(f"unsupported platform: {platform}")
    if _get(merged, "sandbox", "enabled") is not True:
        problems.append("sandbox.enabled is not true")
    if _get(merged, "sandbox", "allowUnsandboxedCommands") is not False:
        problems.append("sandbox.allowUnsandboxedCommands is not false")
    deny = _list(_get(merged, "permissions", "deny"))
    for rule in REQUIRED_DENY_RULES:
        if rule not in deny:
            problems.append(f"missing permissions.deny rule: {rule}")

    if gitinfo.local_config_get(ctx, "core.hooksPath") != ".githooks":
        problems.append("core.hooksPath is not .githooks")
    if gitinfo.worktree_config_enabled(ctx):
        wt = gitinfo.worktree_config_get(ctx, "core.hooksPath")
        if wt is not None and wt != ".githooks":
            problems.append("core.hooksPath overridden in worktree config")
    template_sha = _sha256(plugin_root() / "templates" / "githooks" / "pre-commit")
    hook_sha = _sha256(files_root / ".githooks" / "pre-commit")
    if hook_sha is None or hook_sha != template_sha:
        problems.append(".githooks/pre-commit is missing or differs from the template")
    elif not os.access(files_root / ".githooks" / "pre-commit", os.X_OK):
        problems.append(".githooks/pre-commit is not executable")

    if platform == "linux":
        pv = proc_version if proc_version is not None else _read_proc_version()
        low = pv.lower()
        if "microsoft" in low and "microsoft-standard" not in low:
            problems.append("WSL1 is not supported")

    need = required_local([config.state_root(), config.config_root()])
    for path in (("sandbox", "filesystem", "denyWrite"), ("sandbox", "filesystem", "denyRead"),
                 ("permissions", "deny")):
        have = _list(_get(merged, *path))
        for item in _get(need, *path):
            if item not in have:
                problems.append(f"missing {'.'.join(path)} entry: {item}")

    for key in gitinfo.unsafe_local_config(ctx):
        problems.append(f"unsafe git config: {key}")

    plugins = _get(project, "enabledPlugins")
    for plugin in REQUIRED_PLUGINS:
        if not (isinstance(plugins, dict) and plugins.get(plugin) is True):
            problems.append(f"plugin not enabled in project settings: {plugin}")

    for name, data in (("user", user), ("project", project), ("local", local)):
        if data.get("disableAllHooks") is True:
            problems.append(f"disableAllHooks is true in {name} settings")
    for name, data in (("local", local), ("user", user)):
        if _get(data, "enabledPlugins", HARNESS_PLUGIN) is False:
            problems.append(f"harness plugin is disabled in {name} settings")
    for name, data in (("user", user), ("project", project), ("local", local)):
        for entry in _list(_get(data, "sandbox", "excludedCommands")):
            exempted = excluded_command_exempts(entry)
            if exempted:
                problems.append(f"sandbox.excludedCommands exempts {exempted} in {name} settings")

    return Status("off" if problems else "on", tuple(problems))
