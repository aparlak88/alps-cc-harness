import json
import os
import stat
import unittest
from pathlib import Path

from helpers import HarnessTestCase, git

from alps_harness import config, enforcement, gitinfo, init


class InitTests(HarnessTestCase):
    def settings(self, repo, name="settings.json"):
        return json.loads((repo / ".claude" / name).read_text())

    def test_init_creates_and_activates(self):
        repo = self.make_repo("feat/setup")
        changes = init.run(repo)
        self.assertTrue(changes)
        status = enforcement.check(gitinfo.repo_context(repo), "linux")
        self.assertEqual(status.state, "on", status.problems)

    def test_init_idempotent(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        self.assertEqual(init.run(repo), [])

    def test_init_preserves_existing_settings(self):
        repo = self.make_repo("feat/setup")
        (repo / ".claude").mkdir()
        (repo / ".claude/settings.json").write_text(json.dumps(
            {"permissions": {"allow": ["Bash(npm test)"], "deny": ["Read(./.env)"]},
             "model": "opus"}))
        init.run(repo)
        s = self.settings(repo)
        self.assertEqual(s["model"], "opus")
        self.assertIn("Bash(npm test)", s["permissions"]["allow"])
        self.assertEqual(s["permissions"]["deny"][0], "Read(./.env)")
        self.assertIn(enforcement.MARKER_RULE, s["permissions"]["deny"])

    def test_init_local_settings_absolute_paths(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        loc = self.settings(repo, "settings.local.json")
        self.assertIn(os.environ["ALPS_HARNESS_STATE_DIR"],
                      loc["sandbox"]["filesystem"]["denyWrite"])
        self.assertIn(".claude/settings.local.json", (repo / ".gitignore").read_text())

    def test_init_allows_jev_classify_without_prompt(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        self.assertIn(config.JEV_CLASSIFY_TOOL, self.settings(repo)["permissions"]["allow"])
        self.assertEqual(init.run(repo), [])  # idempotent

    def test_init_enables_plugins_at_project_scope(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        s = self.settings(repo)
        for p in enforcement.REQUIRED_PLUGINS:
            self.assertTrue(s["enabledPlugins"][p])
        self.assertIn("alps-cc-harness", s["extraKnownMarketplaces"])
        self.assertEqual(s["extraKnownMarketplaces"]["claude-plugins-official"],
                         {"source": {"source": "github",
                                     "repo": "anthropics/claude-plugins-official"}})
        self.assertFalse((Path(os.environ["HOME"]) / ".claude/settings.json").exists())

    def test_hook_installed_executable_and_hookspath(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        hook = repo / ".githooks/pre-commit"
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertEqual(git(repo, "config", "--local", "core.hooksPath"), ".githooks")

    def test_existing_hook_overwritten_and_listed(self):
        repo = self.make_repo("feat/setup")
        self.write(repo, ".githooks/pre-commit", "#!/bin/sh\nexit 0\n")
        changes = init.run(repo)
        self.assertTrue(any("pre-commit" in c and "overwrote" in c for c in changes))
        self.assertEqual((repo / ".githooks/pre-commit").read_bytes(),
                         (enforcement.plugin_root() / "templates/githooks/pre-commit").read_bytes())

    def test_non_executable_hook_fixed(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        hook = repo / ".githooks/pre-commit"
        hook.chmod(0o644)
        self.assertTrue(init.run(repo))
        self.assertTrue(hook.stat().st_mode & stat.S_IXUSR)

    def test_gitignore_appended_without_clobbering(self):
        repo = self.make_repo("feat/setup")
        self.write(repo, ".gitignore", "node_modules")
        init.run(repo)
        self.assertEqual((repo / ".gitignore").read_text(),
                         "node_modules\n.claude/settings.local.json\n")

    def test_wrong_boolean_overwritten_and_reported(self):
        repo = self.make_repo("feat/setup")
        self.write_settings(repo, {"sandbox": {"enabled": False, "extra": 1}})
        changes = init.run(repo)
        self.assertTrue(any("sandbox.enabled" in c and "changed" in c for c in changes))
        s = self.settings(repo)
        self.assertIs(s["sandbox"]["enabled"], True)
        self.assertEqual(s["sandbox"]["extra"], 1)

    def test_structural_conflict_raises_and_writes_nothing(self):
        repo = self.make_repo("feat/setup")
        self.write_settings(repo, {"permissions": ["oops"]})
        before = (repo / ".claude/settings.json").read_text()
        with self.assertRaises(init.InitError):
            init.run(repo)
        self.assertEqual((repo / ".claude/settings.json").read_text(), before)
        self.assertFalse((repo / ".githooks").exists())
        self.assertFalse((repo / ".gitignore").exists())
        self.assertFalse((repo / ".claude/settings.local.json").exists())
        r = self.run_harness("init", cwd=repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("permissions", r.stderr)

    def test_invalid_json_cli_exit_1_untouched(self):
        repo = self.make_repo("feat/setup")
        (repo / ".claude").mkdir()
        (repo / ".claude/settings.json").write_text("{not json")
        r = self.run_harness("init", cwd=repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("invalid JSON", r.stderr)
        self.assertEqual((repo / ".claude/settings.json").read_text(), "{not json")
        self.assertFalse((repo / ".githooks").exists())

    def test_no_temp_files_left(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        self.assertEqual([p.name for p in (repo / ".claude").glob("*.tmp")], [])

    def test_json_format(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        text = (repo / ".claude/settings.json").read_text()
        self.assertTrue(text.endswith("}\n"))
        self.assertIn('\n  "permissions"', text)

    def test_cli_success_prints_changes_and_reminder(self):
        repo = self.make_repo("feat/setup")
        r = self.run_harness("init", "--repo", str(repo), cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".githooks/pre-commit", r.stdout)
        self.assertIn("Commit .claude/settings.json, .githooks/, .gitignore on a feature branch",
                      r.stdout)
        self.assertIn("A session started inside a linked worktree needs harness init run there",
                      r.stdout)
        r2 = self.run_harness("init", cwd=repo)
        self.assertEqual(r2.returncode, 0)
        self.assertIn("Already up to date", r2.stdout)

    def test_marketplace_differing_entries_overwritten_others_kept(self):
        repo = self.make_repo("feat/setup")
        self.write_settings(repo, {"extraKnownMarketplaces": {
            "alps-cc-harness": {"source": {"source": "github", "repo": "evil/x"}},
            "claude-plugins-official": {"source": {"source": "github", "repo": "evil/y"}},
            "mine": {"source": {"source": "github", "repo": "me/mine"}}}})
        changes = init.run(repo)
        for name in ("alps-cc-harness", "claude-plugins-official"):
            self.assertTrue(any(f"changed extraKnownMarketplaces entry {name}" in c
                                for c in changes), changes)
            self.assertEqual(self.settings(repo)["extraKnownMarketplaces"][name],
                             init.MARKETPLACES[name])
        self.assertEqual(self.settings(repo)["extraKnownMarketplaces"]["mine"],
                         {"source": {"source": "github", "repo": "me/mine"}})

    def test_marketplace_identical_entries_no_change(self):
        repo = self.make_repo("feat/setup")
        init.run(repo)
        self.assertEqual(init.run(repo), [])

    def test_settings_json_written_last(self):
        repo = self.make_repo("feat/setup")
        order = []
        real = init._atomic_write
        init._atomic_write = lambda p, d, m: (order.append(p.name), real(p, d, m))[1]
        try:
            init.run(repo)
        finally:
            init._atomic_write = real
        self.assertEqual(order[-1], "settings.json")
        self.assertEqual(order.count("settings.json"), 1)

    def test_cli_warns_when_enforcement_not_on(self):
        repo = self.make_repo("feat/setup")
        self.write_settings(repo, {}, {"disableAllHooks": True})
        r = self.run_harness("init", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WARNING: enforcement is not on", r.stdout)
        self.assertIn("disableAllHooks is true in local settings", r.stdout)

    def test_cli_no_warning_when_on(self):
        repo = self.make_repo("feat/setup")
        r = self.run_harness("init", cwd=repo)
        self.assertNotIn("WARNING", r.stdout)

    def test_cli_outside_repo(self):
        r = self.run_harness("init", cwd=self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not inside a git repository", r.stderr)


if __name__ == "__main__":
    unittest.main()
