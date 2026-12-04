"""Shared test helpers: isolated environment, temp git repos, CLI runner."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "lib"))
HARNESS = ROOT / "bin" / "harness"


def git(cwd, *args) -> str:
    """Run git in cwd; raise on failure; return stripped stdout."""
    r = subprocess.run(
        ["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True,
        env=_git_env(),
    )
    return r.stdout.strip()


def _git_env() -> dict:
    """Hermetic git environment: no system/global config, no inherited GIT_* vars."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    return env


class HarnessTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="alps-harness-test-")))
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)
        self.home = self.tmp / "home"
        self.state_dir = self.tmp / "state"
        self.config_dir = self.tmp / "config"
        for d in (self.home, self.state_dir, self.config_dir):
            d.mkdir()
        self.env = dict(os.environ)
        self.env.update({
            "HOME": str(self.home),
            "ALPS_HARNESS_STATE_DIR": str(self.state_dir),
            "ALPS_HARNESS_CONFIG_DIR": str(self.config_dir),
            "XDG_STATE_HOME": str(self.tmp / "xdg-state"),
            "GIT_CONFIG_NOSYSTEM": "1",
        })
        self.env.pop("XDG_CONFIG_HOME", None)
        # In-process code (config roots, Path.home) sees the same isolated environment.
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("XDG_CONFIG_HOME", None)
        self._repo_count = 0

    def make_repo(self, branch: str = "main", commit: bool = True) -> Path:
        self._repo_count += 1
        repo = self.tmp / f"repo{self._repo_count}"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", branch], cwd=str(repo), check=True,
                       env=self.env)
        git_env = self.env
        for k, v in (("user.name", "Test"), ("user.email", "test@example.com"),
                     ("commit.gpgsign", "false")):
            subprocess.run(["git", "config", k, v], cwd=str(repo), check=True, env=git_env)
        if commit:
            (repo / "README.md").write_text("# test\n")
            subprocess.run(["git", "add", "README.md"], cwd=str(repo), check=True, env=git_env)
            subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=str(repo),
                           check=True, env=git_env)
        return repo

    def write(self, repo, rel: str, text: str = "x") -> Path:
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def run_harness(self, *args, stdin=None, cwd=None, env=None):
        if isinstance(stdin, dict):
            stdin = json.dumps(stdin)
        run_env = dict(self.env)
        if env:
            run_env.update(env)
        return subprocess.run(
            [sys.executable, str(HARNESS), *args],
            input=stdin if stdin is not None else "",
            cwd=str(cwd) if cwd else None,
            env=run_env, capture_output=True, text=True,
        )

    def hook(self, event: str, payload: dict):
        r = self.run_harness("hook", event, stdin=payload)
        out = r.stdout.strip()
        return json.loads(out) if out else None

    def write_settings(self, repo, data: dict, local: dict = None) -> None:
        """Write .claude/settings.json (and settings.local.json when local is given)."""
        d = Path(repo) / ".claude"
        d.mkdir(parents=True, exist_ok=True)
        (d / "settings.json").write_text(json.dumps(data), encoding="utf-8")
        if local is not None:
            (d / "settings.local.json").write_text(json.dumps(local), encoding="utf-8")

    def install_full_enforcement(self, repo) -> None:
        """Write everything harness init will write, without using init."""
        from alps_harness import config, enforcement
        repo = Path(repo)
        self.write_settings(
            repo,
            {"sandbox": {"enabled": True, "allowUnsandboxedCommands": False},
             "permissions": {"deny": list(enforcement.REQUIRED_DENY_RULES)},
             "enabledPlugins": {p: True for p in enforcement.REQUIRED_PLUGINS}},
            enforcement.required_local([config.state_root(), config.config_root()]),
        )
        hook = repo / ".githooks" / "pre-commit"
        hook.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(enforcement.plugin_root() / "templates" / "githooks" / "pre-commit", hook)
        hook.chmod(0o755)
        subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=str(repo),
                       check=True, env=self.env)

    def active_repo(self, branch: str) -> Path:
        """Repo with full enforcement installed, checked out on branch (main always exists)."""
        repo = self.make_repo("main")
        if branch != "main":
            git(repo, "checkout", "-q", "-b", branch)
        self.install_full_enforcement(repo)
        return repo

    # ---- gate-test helpers -------------------------------------------------
    def edit(self, path, cwd, session: str = "s1"):
        return self.hook("pre-tool-use", {
            "session_id": session, "cwd": str(cwd), "hook_event_name": "PreToolUse",
            "tool_name": "Write", "tool_input": {"file_path": str(path), "content": "x"}})

    def bash(self, cmd: str, cwd, session: str = "s1"):
        return self.hook("pre-tool-use", {
            "session_id": session, "cwd": str(cwd), "hook_event_name": "PreToolUse",
            "tool_name": "Bash", "tool_input": {"command": cmd}})

    def assertDenied(self, out, substring: str) -> None:
        self.assertIsNotNone(out, "expected a deny decision, got allow")
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny", spec)
        self.assertIn(substring, spec["permissionDecisionReason"])

    def assertAsk(self, out) -> None:
        self.assertIsNotNone(out, "expected an ask decision, got allow")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")

    def _store(self, repo):
        from alps_harness import gitinfo, state
        return state.StateStore(gitinfo.repo_context(Path(repo)))

    def put_session_route(self, repo, session: str, route: str) -> None:
        store = self._store(repo)
        store.write(store.session_dir(session), "route.json", {
            "route": route, "confidence": 0.9, "state": "q",
            "recordedAt": "2026-01-01T00:00:00Z", "source": "jev", "pendingDowngrade": None})

    def put_branch_route(self, repo, route: str) -> None:
        store = self._store(repo)
        store.write(store.branch_dir(), "route.json", {
            "route": route, "confidence": 0.9, "state": "q",
            "recordedAt": "2026-01-01T00:00:00Z", "source": "jev", "pendingDowngrade": None})

    def branch_route(self, repo):
        store = self._store(repo)
        return store.read(store.branch_dir(), "route.json")

    def prompt(self, repo, text, session="s1"):
        return self.hook("user-prompt-submit",
                         {"session_id": session, "cwd": str(repo), "prompt": text})

    @staticmethod
    def jev_response(choice, conf, none_option="none"):
        """A jev-mcp 0.5.1 jev_classify result: text block plus structuredContent."""
        payload = {"choice": choice, "confidence": conf,
                   "probabilities": {choice: conf} if isinstance(choice, str) else {},
                   "none_option": none_option,
                   "action": "act" if isinstance(conf, (int, float)) and conf >= 0.8 else "review",
                   "thresholds": {"act_above": 0.8, "review_above": 0.5},
                   "model": "test-model", "usage": {"input_tokens": 1, "output_tokens": 1},
                   "latency_ms": 5}
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload}

    def jev(self, repo, state, cls, conf, session="s1", response=None, drop=(), **overrides):
        """Post a canonical jev_classify call; overrides replace input fields, drop removes them."""
        from alps_harness.config import JEV_CLASSIFY_TOOL, JEV_OPTIONS, JEV_QUESTION
        if response is None:
            response = self.jev_response(cls, conf)
        tool_input = {"state": state, "question": JEV_QUESTION,
                      "options": dict(JEV_OPTIONS), "act_above": 0.8}
        tool_input.update(overrides)
        for key in drop:
            tool_input.pop(key, None)
        return self.hook("post-tool-use", {
            "session_id": session, "cwd": str(repo), "tool_name": JEV_CLASSIFY_TOOL,
            "tool_input": tool_input, "tool_response": response})

    def put_branch_stamp(self, repo, name: str, data: dict) -> None:
        store = self._store(repo)
        store.write(store.branch_dir(), name, data)

    def add_worktree(self, repo, branch: str, checkout=None) -> Path:
        wt = Path(repo).parent / (Path(repo).name + "-wt-" + branch.replace("/", "_"))
        if checkout is not None:
            git(repo, "worktree", "add", "-q", str(wt), checkout)
        else:
            git(repo, "worktree", "add", "-q", "-b", branch, str(wt))
        return Path(os.path.realpath(wt))
