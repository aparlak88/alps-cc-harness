"""Shared test helpers: isolated environment, temp git repos, CLI runner."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
