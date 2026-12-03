import dataclasses
import os
import unittest
from pathlib import Path
from unittest import mock

from helpers import HarnessTestCase
from alps_harness import gitinfo, paths
from alps_harness.hookio import HookInputError


class PathsTest(HarnessTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "ALPS_HARNESS_STATE_DIR": str(self.state_dir),
            "ALPS_HARNESS_CONFIG_DIR": str(self.config_dir),
        })
        p.start()
        self.addCleanup(p.stop)

    def test_production_and_docs(self):
        repo = self.make_repo()
        p = lambda rel: paths.is_production(paths.resolve_target(rel, repo))
        self.assertTrue(p("src/app.py"))
        self.assertTrue(p("tests/test_app.py"))
        self.assertTrue(p("sub/README.md"))
        self.assertFalse(p("docs/superpowers/specs/x.md"))
        self.assertFalse(p("README.md"))
        self.assertFalse(p(".impeccable/x.json"))
        self.assertFalse(p(".harness/notes.json"))

    def test_protected(self):
        repo = self.make_repo()
        prot = lambda rel: paths.is_protected(paths.resolve_target(rel, repo))
        self.assertIsNotNone(prot(".claude/settings.json"))
        self.assertIsNotNone(prot(".claude"))
        self.assertIsNotNone(prot(".harness/attestations/feat__x.json"))
        self.assertIsNotNone(prot(".github/workflows/harness-gates.yml"))
        self.assertIsNone(prot(".github/workflows/ci.yml"))
        self.assertIsNotNone(prot(str(Path(os.environ["ALPS_HARNESS_STATE_DIR"]) / "x.json")))
        self.assertIsNotNone(prot(str(self.config_dir / "key")))
        self.assertIsNotNone(prot(str(self.home / ".config/typesafe/key")))
        self.assertIsNone(prot(str(self.home / ".config/other/key")))
        self.assertIsNotNone(prot(".mcp.json"))
        self.assertIsNotNone(prot(".claude/agents/x.md"))
        self.assertIsNotNone(prot(".Claude/Settings.json"))
        self.assertIsNotNone(prot(".GITHOOKS/pre-commit"))
        self.assertIsNone(prot("src/app.py"))

    def test_git_dir_protected(self):
        repo = self.make_repo()
        for rel in (".git/config", ".git/hooks/pre-commit"):
            t = paths.resolve_target(str(repo / rel), repo)
            self.assertIsNotNone(paths.is_protected(t), rel)

    def test_linked_worktree_git_file_protected(self):
        repo = self.make_repo()
        wt = self.tmp / "wt"
        from helpers import git
        git(repo, "worktree", "add", "-q", "-b", "feat/x", str(wt))
        t = paths.resolve_target(str(wt / ".git"), wt)
        self.assertEqual(t.rel, ".git")
        self.assertIsNotNone(paths.is_protected(t))

    def test_symlink_out_of_repo_still_in_repo(self):
        repo = self.make_repo()
        os.symlink(self.tmp / "outside.py", repo / "link.py")
        lex, res = paths.resolve_both("link.py", repo)
        self.assertIsNotNone(lex.ctx)
        self.assertTrue(paths.is_production(lex))
        self.assertIsNone(res.ctx)
        self.assertFalse(paths.is_production(res))

    def test_empty_path_rejected(self):
        for bad in ("", "   ", None, 5):
            with self.assertRaises(HookInputError):
                paths.resolve_target(bad, self.tmp)
            with self.assertRaises(HookInputError):
                paths.resolve_both(bad, self.tmp)

    def test_symlink_into_protected(self):
        repo = self.make_repo()
        (repo / ".claude").mkdir()
        (repo / ".claude/settings.json").write_text("{}")
        os.symlink(repo / ".claude/settings.json", repo / "link.json")
        self.assertIsNotNone(paths.is_protected(paths.resolve_target("link.json", repo)))
        lex, res = paths.resolve_both("link.json", repo)
        self.assertIsNone(paths.is_protected(lex))
        self.assertIsNotNone(paths.is_protected(res))

    def test_outside_repo_not_production(self):
        t = paths.resolve_target(str(self.tmp / "notes.md"), self.tmp)
        self.assertIsNone(t.ctx)
        self.assertIsNone(t.rel)
        self.assertFalse(paths.is_production(t))

    def test_sibling_worktree_file_uses_own_branch(self):
        from helpers import git
        repo = self.make_repo()
        wt = self.tmp / "wt"
        git(repo, "worktree", "add", "-q", "-b", "feat/x", str(wt))
        t = paths.resolve_target(str(wt / "src/a.py"), repo)
        self.assertEqual(t.ctx.branch, "feat/x")
        self.assertEqual(t.rel, "src/a.py")

    def test_relative_to_cwd_and_posix_rel(self):
        repo = self.make_repo()
        (repo / "src").mkdir()
        t = paths.resolve_target("a.py", repo / "src")
        self.assertEqual(t.rel, "src/a.py")

    def test_git_error_propagates(self):
        repo = self.make_repo()
        (repo / ".git/HEAD").write_text("garbage\n")
        with self.assertRaises(gitinfo.GitError):
            paths.resolve_target("src/a.py", repo)

    def _case_variant_target(self, repo, rel):
        real = gitinfo.repo_context(repo)
        ctx = dataclasses.replace(real, root=Path(str(real.root).swapcase()))
        with mock.patch.object(gitinfo, "repo_context", return_value=ctx):
            return paths.resolve_target(str(repo / rel), repo)

    def test_case_variant_repo_root_still_relates(self):
        repo = self.make_repo()
        t = self._case_variant_target(repo, ".claude/x")
        self.assertEqual(t.rel, ".claude/x")
        self.assertIsNotNone(paths.is_protected(t))
        self.assertTrue(paths.is_production(self._case_variant_target(repo, "src/a.py")))

    def test_ctx_without_rel_fails_closed(self):
        repo = self.make_repo()
        ctx = gitinfo.repo_context(repo)
        t = paths.FileTarget(abs_path=self.tmp / "elsewhere/x.py", ctx=ctx, rel=None)
        self.assertIn("cannot relate", paths.is_protected(t))
        self.assertTrue(paths.is_production(t))

    def test_roots_case_insensitive(self):
        repo = self.make_repo()
        variant = str(self.state_dir).swapcase() + "/x.json"
        self.assertIsNotNone(paths.is_protected(paths.resolve_target(variant, repo)))
        variant = str(self.config_dir / "KEY")
        self.assertIsNotNone(paths.is_protected(paths.resolve_target(variant, repo)))

    def test_harness_workflow_yaml_protected(self):
        repo = self.make_repo()
        t = paths.resolve_target(".github/workflows/harness-gates.yaml", repo)
        self.assertIsNotNone(paths.is_protected(t))

    def test_main_allowed_docs(self):
        self.assertIn("docs/canon/", paths.MAIN_ALLOWED_DOCS)
        self.assertNotIn("README.md", paths.MAIN_ALLOWED_DOCS)


if __name__ == "__main__":
    unittest.main()
