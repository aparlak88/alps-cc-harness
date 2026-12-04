"""`harness doctor`: environment, enforcement and settings diagnostics. Never prints key values."""
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Optional

from . import enforcement, gitinfo

_TIMEOUT = 5


@dataclass(frozen=True)
class Check:
    id: str
    level: Literal["PASS", "WARN", "FAIL", "INFO"]
    message: str
    fix: str = ""


def _run(argv, timeout=_TIMEOUT, stdin=subprocess.DEVNULL):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=stdin)


def init_command() -> str:
    return f"python3 {enforcement.plugin_root() / 'bin' / 'harness'} init"


def _exec(run_cmd, argv):
    """(proc | None, error | None); command failures never raise."""
    try:
        return run_cmd(argv, timeout=_TIMEOUT, stdin=subprocess.DEVNULL), None
    except (OSError, subprocess.SubprocessError) as exc:
        return None, type(exc).__name__


def _tool_checks(which, run_cmd) -> list:
    out = []
    for name in ("git", "gh", "jq"):
        if which(name):
            out.append(Check(f"tool.{name}", "PASS", f"{name} found"))
        else:
            out.append(Check(f"tool.{name}", "FAIL", f"{name} not found on PATH",
                             f"install {name}"))
    if not which("node"):
        out.append(Check("tool.node", "FAIL", "node not found on PATH", "install Node.js >= 20"))
    else:
        proc, err = _exec(run_cmd, ["node", "--version"])
        m = re.match(r"^v?(\d+)\.\d+\.\d+", (proc.stdout or "").strip()) if proc else None
        if m is None:
            out.append(Check("tool.node", "FAIL",
                             f"could not determine node version{f' ({err})' if err else ''}",
                             "install Node.js >= 20"))
        elif int(m.group(1)) < 20:
            out.append(Check("tool.node", "FAIL", f"node {proc.stdout.strip()} is older than 20",
                             "install Node.js >= 20"))
        else:
            out.append(Check("tool.node", "PASS", f"node {proc.stdout.strip()}"))
    v = sys.version_info
    if v >= (3, 10):
        out.append(Check("tool.python", "PASS", f"python {v.major}.{v.minor}.{v.micro}"))
    else:
        out.append(Check("tool.python", "FAIL", f"python {v.major}.{v.minor} is older than 3.10",
                         "install Python >= 3.10"))
    return out


def _gh_auth(which, run_cmd) -> Check:
    fix = "run: gh auth login"
    if not which("gh"):
        return Check("gh.auth", "FAIL", "gh is not installed", fix)
    proc, err = _exec(run_cmd, ["gh", "auth", "status"])
    if proc is None:
        return Check("gh.auth", "FAIL", f"gh auth status failed ({err})", fix)
    if proc.returncode != 0:
        return Check("gh.auth", "FAIL", "gh is not authenticated", fix)
    return Check("gh.auth", "PASS", "gh is authenticated")


def _sandbox_deps(which, platform: str) -> Check:
    """Claude Code silently runs Bash unsandboxed when its sandbox backend is missing."""
    if platform.startswith("darwin"):
        if which("sandbox-exec"):
            return Check("sandbox.deps", "PASS", "sandbox-exec found")
        return Check("sandbox.deps", "FAIL",
                     "sandbox-exec not found; Claude Code would run Bash without a sandbox",
                     "restore macOS /usr/bin/sandbox-exec")
    if platform.startswith("linux"):  # includes WSL2
        missing = [label for name, label in (("bwrap", "bubblewrap (bwrap)"), ("socat", "socat"))
                   if not which(name)]
        if not missing:
            return Check("sandbox.deps", "PASS", "bubblewrap and socat found")
        return Check("sandbox.deps", "FAIL",
                     "missing " + ", ".join(missing)
                     + "; Claude Code would run Bash without a sandbox",
                     "sudo apt-get install -y bubblewrap socat  "
                     "or: sudo dnf install -y bubblewrap socat")
    return Check("sandbox.deps", "FAIL",
                 f"Claude Code's sandbox is not supported on {platform}",
                 "use macOS, Linux or WSL2")


def _enforcement_check(repo_root: Path, env) -> Check:
    try:
        ctx = gitinfo.repo_context(repo_root)
        if ctx is None:
            return Check("enforcement", "FAIL", "not a git repository", init_command())
        st = enforcement.check(ctx, user_settings=Path(env["HOME"]) / ".claude" / "settings.json")
    except gitinfo.GitError as exc:
        return Check("enforcement", "FAIL", f"git error: {exc}")
    if st.state == "on":
        return Check("enforcement", "PASS", "enforcement is on")
    if st.state == "inactive":
        return Check("enforcement", "WARN", "harness is not enabled in this project",
                     init_command())
    return Check("enforcement", "FAIL", "enforcement is off: " + "; ".join(st.problems),
                 init_command())


def _jev_configured(which) -> Check:
    root = enforcement.plugin_root()
    fix = "reinstall the alps-cc-harness plugin"
    mcp, err = enforcement._load(root / ".mcp.json")
    if err or not mcp:
        return Check("jev.configured", "FAIL", f".mcp.json is missing or invalid ({err or 'missing'})", fix)
    if not isinstance(enforcement._get(mcp, "mcpServers", "jev"), dict):
        return Check("jev.configured", "FAIL", ".mcp.json has no jev server entry", fix)
    script = root / "bin" / "run-jev-mcp.sh"
    if not (script.is_file() and os.access(script, os.X_OK)):
        return Check("jev.configured", "FAIL", "bin/run-jev-mcp.sh is missing or not executable",
                     f"chmod +x {script}")
    if not which("npx"):
        return Check("jev.configured", "FAIL", "npx not found on PATH", "install Node.js >= 20")
    return Check("jev.configured", "PASS", "jev MCP server configured")


def _jev_key(env) -> Check:
    if env.get("TYPESAFE_API_KEY"):
        return Check("jev.key", "PASS", "TYPESAFE_API_KEY is set")
    keyf = Path(env["HOME"]) / ".config" / "typesafe" / "key"
    try:
        present = keyf.is_file() and keyf.stat().st_size > 0
    except OSError:
        present = False
    if present:
        return Check("jev.key", "PASS", "~/.config/typesafe/key exists")
    return Check("jev.key", "FAIL", "no TYPESAFE_API_KEY in the environment and no ~/.config/typesafe/key",
                 "set TYPESAFE_API_KEY or write the key to ~/.config/typesafe/key")


def _plugin_scope(repo_root: Path) -> Check:
    data, err = enforcement._load(repo_root / ".claude" / "settings.json")
    if err:
        return Check("plugin.scope", "FAIL", f".claude/settings.json: {err}", init_command())
    plugins = enforcement._get(data, "enabledPlugins")
    missing = [p for p in enforcement.REQUIRED_PLUGINS
               if not (isinstance(plugins, dict) and plugins.get(p) is True)]
    if not missing:
        return Check("plugin.scope", "PASS", "required plugins enabled at project scope")
    fix = f"{init_command()}  or: " + "; ".join(f"/plugin install {p} --scope project"
                                                  for p in missing)
    return Check("plugin.scope", "FAIL",
                 "plugins missing from .claude/settings.json enabledPlugins: " + ", ".join(missing),
                 fix)


def _settings_overrides(repo_root: Path, env) -> Check:
    sources = (("~/.claude/settings.json", Path(env["HOME"]) / ".claude" / "settings.json"),
               (".claude/settings.local.json", repo_root / ".claude" / "settings.local.json"),
               (".claude/settings.json", repo_root / ".claude" / "settings.json"))
    problems = []
    for label, path in sources:
        data, err = enforcement._load(path)
        if err:
            problems.append(f"{label}: {err}")
            continue
        if data.get("disableAllHooks") is True:
            problems.append(f"disableAllHooks is true in {label}")
        if enforcement._get(data, "enabledPlugins", enforcement.HARNESS_PLUGIN) is False:
            problems.append(f"harness plugin is disabled in {label}")
        for entry in enforcement._list(enforcement._get(data, "sandbox", "excludedCommands")):
            exempted = enforcement.excluded_command_exempts(entry)
            if exempted:
                problems.append(f"sandbox.excludedCommands exempts {exempted} in {label}")
    if not problems:
        return Check("settings.overrides", "PASS", "no overriding settings found")
    return Check("settings.overrides", "FAIL", "; ".join(problems),
                 "remove the listed settings from the named file(s)")


def run(repo_root: Optional[Path], which=shutil.which, env=os.environ, run_cmd=_run,
        platform: str = sys.platform) -> list:
    checks = _tool_checks(which, run_cmd)
    checks.append(_gh_auth(which, run_cmd))
    checks.append(_sandbox_deps(which, platform))
    if repo_root is not None:
        checks.append(_enforcement_check(repo_root, env))
    checks.append(_jev_configured(which))
    checks.append(_jev_key(env))
    if repo_root is not None:
        checks.append(_plugin_scope(repo_root))
        checks.append(_settings_overrides(repo_root, env))
    checks.append(Check("harness.path", "INFO",
                        f"python3 {enforcement.plugin_root() / 'bin' / 'harness'}"))
    return checks


def format_text(checks: list) -> str:
    lines = []
    for c in checks:
        lines.append(f"[{c.level}] {c.id} — {c.message}")
        if c.fix:
            lines.append(f"    fix: {c.fix}")
    return "\n".join(lines)


def main(cwd: Path, as_json: bool) -> int:
    try:
        ctx = gitinfo.repo_context(cwd)
    except gitinfo.GitError as exc:
        sys.stderr.write(f"alps-cc-harness doctor: git error: {exc}\n")
        return 1
    checks = run(ctx.root if ctx else None)
    ok = not any(c.level == "FAIL" for c in checks)
    if as_json:
        print(json.dumps({"checks": [asdict(c) for c in checks], "ok": ok}, indent=2))
    else:
        print(format_text(checks))
    return 0 if ok else 1
