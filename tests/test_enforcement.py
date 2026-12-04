import json
import os
from pathlib import Path

from helpers import HarnessTestCase, git
from alps_harness import config, enforcement, gitinfo

WSL2 = "Linux version 5.15.0-microsoft-standard-WSL2"


class EnforcementTest(HarnessTestCase):
    def ctx(self, repo):
        return gitinfo.repo_context(repo)

    def test_inactive_without_marker(self):
        repo = self.make_repo()
        self.assertEqual(enforcement.check(self.ctx(repo)).state, "inactive")

    def test_inactive_when_settings_lack_marker(self):
        repo = self.make_repo()
        self.write_settings(repo, {"permissions": {"deny": ["Edit(x)"]}})
        self.assertEqual(enforcement.check(self.ctx(repo)).state, "inactive")

    def test_invalid_project_settings_is_off(self):
        repo = self.make_repo()
        self.write(repo, ".claude/settings.json", "{nope")
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")
        self.assertIn(".claude/settings.json: invalid JSON", st.problems)

    def test_invalid_local_settings_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        self.write(repo, ".claude/settings.local.json", "[1]")
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")
        self.assertIn(".claude/settings.local.json: invalid JSON", st.problems)

    def test_invalid_user_settings_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        us = self.tmp / "us.json"; us.write_text("{")
        st = enforcement.check(self.ctx(repo), "linux", user_settings=us)
        self.assertEqual(st.state, "off")

    def test_on_when_complete(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin"),
                         enforcement.Status("on", ()))
        self.assertEqual(enforcement.check(self.ctx(repo), "linux", WSL2),
                         enforcement.Status("on", ()))
        self.assertEqual(enforcement.check(self.ctx(repo), "linux"),
                         enforcement.Status("on", ()))

    def test_off_lists_problems(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        self.write_settings(repo, {"permissions": {"deny": [enforcement.MARKER_RULE]},
                                   "sandbox": {"enabled": False}})
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")
        self.assertIn("sandbox.enabled is not true", st.problems)
        self.assertIn("sandbox.allowUnsandboxedCommands is not false", st.problems)
        self.assertIn("missing permissions.deny rule: Edit(.githooks/**)", st.problems)

    def test_tampered_githook_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        (repo / ".githooks/pre-commit").write_text("#!/bin/sh\nexit 0\n")
        self.assertEqual(enforcement.check(self.ctx(repo), "linux").state, "off")

    def test_missing_githook_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        (repo / ".githooks/pre-commit").unlink()
        self.assertEqual(enforcement.check(self.ctx(repo), "linux").state, "off")

    def test_hooks_path_wrong_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        git(repo, "config", "core.hooksPath", "elsewhere")
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")

    def test_wsl1_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        st = enforcement.check(self.ctx(repo), "linux",
                               proc_version="Linux version 4.4.0-19041-Microsoft")
        self.assertEqual(st.state, "off")

    def test_missing_local_settings_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        (repo / ".claude/settings.local.json").unlink()
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin").state, "off")

    def test_excluded_git_and_disabled_hooks_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        us = self.tmp / "user-settings.json"
        us.write_text(json.dumps({"sandbox": {"excludedCommands": ["git push *"]}}))
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin", user_settings=us).state, "off")
        us.write_text(json.dumps({"disableAllHooks": True}))
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin", user_settings=us).state, "off")
        us.write_text(json.dumps({"sandbox": {"excludedCommands": ["docker *"]}}))
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin", user_settings=us).state, "on")

    def test_plugin_disabled_in_user_settings_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        us = self.tmp / "us.json"
        us.write_text(json.dumps({"enabledPlugins": {"alps-cc-harness@alps-cc-harness": False}}))
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin", user_settings=us).state, "off")

    def test_disable_all_hooks_in_project_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        s = json.loads((repo / ".claude/settings.json").read_text())
        s["disableAllHooks"] = True
        (repo / ".claude/settings.json").write_text(json.dumps(s))
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin").state, "off")

    def test_plugin_not_enabled_at_project_scope_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        s = json.loads((repo / ".claude/settings.json").read_text()); s.pop("enabledPlugins")
        (repo / ".claude/settings.json").write_text(json.dumps(s))
        self.assertEqual(enforcement.check(self.ctx(repo), "darwin").state, "off")

    def test_windows_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        self.assertEqual(enforcement.check(self.ctx(repo), "win32").state, "off")

    def test_unsafe_git_config_problem(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        git(repo, "config", "core.fsmonitor", "/bin/evil")
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")
        self.assertIn("unsafe git config: core.fsmonitor", st.problems)

    def test_required_local_rules(self):
        rl = enforcement.required_local([config.state_root(), config.config_root()])
        dw = rl["sandbox"]["filesystem"]["denyWrite"]
        self.assertIn(str(config.state_root()), dw)
        self.assertIn(str(config.config_root().resolve()), dw)
        dr = rl["sandbox"]["filesystem"]["denyRead"]
        self.assertIn(str(Path.home() / ".config" / "typesafe"), dr)
        self.assertIn("Edit(/" + str(config.state_root()) + "/**)", rl["permissions"]["deny"])
        self.assertIn("Read(/" + str(config.config_root()) + "/**)", rl["permissions"]["deny"])
        self.assertEqual(len(dw), len(set(dw)))

    def test_plugin_root_has_template(self):
        self.assertTrue((enforcement.plugin_root() / "templates/githooks/pre-commit").is_file())

    def test_githook_blocks_protected_branch(self):
        repo = self.active_repo("main")
        self.write(repo, "a.txt")
        git(repo, "add", "a.txt")
        import subprocess
        r = subprocess.run(["git", "commit", "-q", "-m", "x"], cwd=str(repo), env=self.env,
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("blocked", r.stderr)
        git(repo, "checkout", "-q", "-b", "feat/x")
        r = subprocess.run(["git", "commit", "-q", "-m", "x"], cwd=str(repo), env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_worktree_config_hooks_path_bypass_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        git(repo, "config", "extensions.worktreeConfig", "true")
        git(repo, "config", "--worktree", "core.hooksPath", "/tmp/evil")
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")
        self.assertIn("core.hooksPath overridden in worktree config", st.problems)

    def test_settings_root_reads_settings_from_session_worktree(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        wt = self.add_worktree(repo, "feat/w")
        self.assertEqual(enforcement.check(self.ctx(wt), "linux").state, "inactive")
        self.assertEqual(
            enforcement.check(self.ctx(wt), "linux", settings_root=repo).state, "on")
        # git-level checks still read the target worktree
        git(repo, "config", "extensions.worktreeConfig", "true")
        git(wt, "config", "--worktree", "core.hooksPath", "/dev/null")
        st = enforcement.check(self.ctx(wt), "linux", settings_root=repo)
        self.assertIn("core.hooksPath overridden in worktree config", st.problems)
        self.assertEqual(enforcement.check(self.ctx(repo), "linux").state, "on")

    def test_worktree_config_non_literal_true_still_checked(self):
        for value in ("2", "On"):
            with self.subTest(value=value):
                repo = self.make_repo(); self.install_full_enforcement(repo)
                git(repo, "config", "extensions.worktreeConfig", value)
                (repo / ".git" / "config.worktree").write_text("[core]\n\thooksPath = /dev/null\n")
                st = enforcement.check(self.ctx(repo), "linux")
                self.assertEqual(st.state, "off")
                self.assertIn("core.hooksPath overridden in worktree config", st.problems)

    def test_worktree_config_enabled_without_override_is_on(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        git(repo, "config", "extensions.worktreeConfig", "true")
        self.assertEqual(enforcement.check(self.ctx(repo), "linux").state, "on")

    def test_excluded_commands_variants_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        for entry in ("*", "git*", "g?t", "sudo git push", "FOO=1 git", "/usr/bin/git",
                      " git status", "command git", "nohup git", "time git", "exec git"):
            us = self.tmp / "us.json"
            us.write_text(json.dumps({"sandbox": {"excludedCommands": [entry]}}))
            self.assertEqual(
                enforcement.check(self.ctx(repo), "darwin", user_settings=us).state, "off", entry)

    def test_non_executable_githook_is_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        (repo / ".githooks/pre-commit").chmod(0o644)
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")
        self.assertIn(".githooks/pre-commit is not executable", st.problems)

    def test_deeply_nested_json_is_invalid_not_crash(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        self.write(repo, ".claude/settings.local.json", "[" * 100000)
        st = enforcement.check(self.ctx(repo), "linux")
        self.assertEqual(st.state, "off")

    def test_odd_types_are_off(self):
        repo = self.make_repo(); self.install_full_enforcement(repo)
        s = json.loads((repo / ".claude/settings.json").read_text())
        s["sandbox"]["enabled"] = "true"
        (repo / ".claude/settings.json").write_text(json.dumps(s))
        self.assertEqual(enforcement.check(self.ctx(repo), "linux").state, "off")
        s["sandbox"]["enabled"] = True
        s["permissions"]["deny"] = enforcement.MARKER_RULE
        (repo / ".claude/settings.json").write_text(json.dumps(s))
        self.assertEqual(enforcement.check(self.ctx(repo), "linux").state, "inactive")


class LocalConfigGetTest(HarnessTestCase):
    def test_returns_real_hooks_path_despite_safe_args(self):
        repo = self.make_repo()
        git(repo, "config", "core.hooksPath", ".githooks")
        self.assertEqual(gitinfo.local_config_get(gitinfo.repo_context(repo), "core.hooksPath"),
                         ".githooks")

    def test_absent_is_none(self):
        repo = self.make_repo()
        self.assertIsNone(gitinfo.local_config_get(gitinfo.repo_context(repo), "core.hooksPath"))
