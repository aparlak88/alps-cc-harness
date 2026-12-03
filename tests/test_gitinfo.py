import hashlib
import os
import unittest
from unittest import mock

from helpers import HarnessTestCase, git
from alps_harness import gitinfo


class GitInfoTests(HarnessTestCase):
    def test_repo_context_main(self):
        repo = self.make_repo("main")
        ctx = gitinfo.repo_context(repo / "src" / "new.py")  # does not exist yet
        self.assertEqual(ctx.root, repo.resolve())
        self.assertEqual(ctx.branch, "main")
        self.assertIsNotNone(ctx.head)

    def test_unborn_repo(self):
        repo = self.make_repo("main", commit=False)
        ctx = gitinfo.repo_context(repo)
        self.assertEqual(ctx.branch, "main")
        self.assertIsNone(ctx.head)
        self.assertFalse(gitinfo.is_detached(ctx))

    def test_worktree_shares_repo_id(self):
        repo = self.make_repo("main")
        wt = self.tmp / "wt"
        git(repo, "worktree", "add", "-b", "feat/x", str(wt))
        a, b = gitinfo.repo_context(repo), gitinfo.repo_context(wt / "f.py")
        self.assertEqual(a.repo_id, b.repo_id)
        self.assertEqual(b.branch, "feat/x")
        self.assertEqual(gitinfo.branch_slug(b),
                         "b-feat__x-" + hashlib.sha256(b"feat/x").hexdigest()[:6])

    def test_plain_branch_slug_is_namespaced_and_hashed(self):
        ctx = gitinfo.repo_context(self.make_repo("main"))
        self.assertEqual(gitinfo.branch_slug(ctx),
                         "b-main-" + hashlib.sha256(b"main").hexdigest()[:6])

    def test_detached_slug(self):
        repo = self.make_repo("main")
        git(repo, "checkout", "-q", "--detach")
        ctx = gitinfo.repo_context(repo)
        self.assertTrue(gitinfo.is_detached(ctx))
        self.assertEqual(gitinfo.branch_slug(ctx), "detached-" + ctx.head[:7])

    def test_outside_repo(self):
        self.assertIsNone(gitinfo.repo_context(self.tmp / "nothing" / "x.py"))

    def test_changed_files_includes_untracked_and_committed(self):
        repo = self.make_repo("main")
        git(repo, "checkout", "-b", "feat/y")
        (repo / "a.py").write_text("x"); git(repo, "add", "a.py"); git(repo, "commit", "-m", "a")
        (repo / "b.py").write_text("y")
        ctx = gitinfo.repo_context(repo)
        self.assertEqual(gitinfo.changed_files(ctx, gitinfo.base_ref(ctx)), {"a.py", "b.py"})

    def test_slug_collision_avoided(self):
        a = self.make_repo("main"); git(a, "checkout", "-b", "feat/a")
        b = self.make_repo("main"); git(b, "checkout", "-b", "feat__a")
        self.assertNotEqual(gitinfo.branch_slug(gitinfo.repo_context(a)),
                            gitinfo.branch_slug(gitinfo.repo_context(b)))

    def test_deleted_and_turkish_paths(self):
        repo = self.make_repo("main"); self.write(repo, "docs/eski.md")
        git(repo, "add", "."); git(repo, "commit", "-m", "d")
        git(repo, "checkout", "-b", "feat/z"); git(repo, "rm", "-q", "docs/eski.md")
        self.write(repo, "docs/değişiklik.md")
        ctx = gitinfo.repo_context(repo)
        self.assertEqual(gitinfo.changed_files(ctx, gitinfo.base_ref(ctx)),
                         {"docs/değişiklik.md"})

    def test_unsafe_local_config_detected(self):
        repo = self.make_repo()
        git(repo, "config", "core.fsmonitor", "touch /tmp/pwned")
        git(repo, "config", "filter.x.smudge", "sh -c id")
        self.assertEqual(set(gitinfo.unsafe_local_config(gitinfo.repo_context(repo))),
                         {"core.fsmonitor", "filter.x.smudge"})

    def test_harmless_values_not_flagged(self):
        repo = self.make_repo()
        git(repo, "config", "core.fsmonitor", "false")
        self.assertEqual(gitinfo.unsafe_local_config(gitinfo.repo_context(repo)), ())

    def test_fsmonitor_not_executed(self):
        repo = self.make_repo(); marker = self.tmp / "ran"
        git(repo, "config", "core.fsmonitor", f"touch {marker}")
        gitinfo.changed_files(gitinfo.repo_context(repo), None)
        self.assertFalse(marker.exists())

    def test_path_inside_dot_git_resolves_to_repo(self):
        repo = self.make_repo("main")
        for rel in (".git/config", ".GIT/hooks/pre-commit"):
            ctx = gitinfo.repo_context(repo / rel)
            self.assertIsNotNone(ctx, rel)
            self.assertEqual(ctx.root, repo.resolve())

    def test_corrupt_head_raises_not_none(self):
        repo = self.make_repo("main")
        (repo / ".git" / "HEAD").write_text("garbage\n")
        with self.assertRaises(gitinfo.GitError):
            gitinfo.repo_context(repo)

    def test_git_oserror_and_timeout_raise(self):
        import subprocess
        repo = self.make_repo("main")
        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 10)):
            with mock.patch.object(subprocess, "run", side_effect=exc):
                with self.assertRaises(gitinfo.GitError):
                    gitinfo.repo_context(repo)

    def test_missing_git_binary_raises(self):
        repo = self.make_repo("main")
        with mock.patch.dict(os.environ, {"PATH": str(self.tmp / "empty")}):
            with self.assertRaises(gitinfo.GitError):
                gitinfo.repo_context(repo)

    def test_include_path_bypass_reported(self):
        repo = self.make_repo()
        git(repo, "config", "include.path", "false")
        git(repo, "config", "includeIf.gitdir:/x/.path", "0")
        self.assertEqual(set(gitinfo.unsafe_local_config(gitinfo.repo_context(repo))),
                         {"include.path", "includeif.gitdir:/x/.path"})

    def test_filter_harmless_value_still_reported(self):
        repo = self.make_repo()
        git(repo, "config", "filter.x.clean", "false")
        self.assertEqual(gitinfo.unsafe_local_config(gitinfo.repo_context(repo)),
                         ("filter.x.clean",))


class WorktreeConfigFlagTests(HarnessTestCase):
    """extensions.worktreeConfig is read as git reads it (bool), failing closed."""

    def _repo(self, value):
        repo = self.make_repo()
        cfg = repo / ".git" / "config"
        if value is None:  # bare key: git reads it as true
            cfg.write_text(cfg.read_text() + "[extensions]\n\tworktreeConfig\n")
        else:
            git(repo, "config", "extensions.worktreeConfig", value)
        (repo / ".git" / "config.worktree").write_text(
            '[filter "x"]\n\tclean = sh -c id\n[core]\n\thooksPath = /dev/null\n')
        return gitinfo.repo_context(repo)

    def test_truthy_spellings_enable_worktree_scan(self):
        for value in ("2", None, "On", "yes"):
            with self.subTest(value=value):
                ctx = self._repo(value)
                self.assertTrue(gitinfo.worktree_config_enabled(ctx))
                self.assertIn("filter.x.clean", gitinfo.unsafe_local_config(ctx))

    def test_false_skips_worktree_scan(self):
        ctx = self._repo("false")
        self.assertFalse(gitinfo.worktree_config_enabled(ctx))
        self.assertEqual(gitinfo.unsafe_local_config(ctx), ())

    def test_unset_is_disabled(self):
        ctx = gitinfo.repo_context(self.make_repo())
        self.assertFalse(gitinfo.worktree_config_enabled(ctx))

    def test_rejected_value_fails_closed(self):
        import subprocess
        ctx = gitinfo.repo_context(self.make_repo())
        bad = subprocess.CompletedProcess([], 128, "", "fatal: bad boolean config value")
        with mock.patch.object(gitinfo, "_git", return_value=bad):
            self.assertTrue(gitinfo.worktree_config_enabled(ctx))
        odd = subprocess.CompletedProcess([], 0, "maybe\n", "")
        with mock.patch.object(gitinfo, "_git", return_value=odd):
            self.assertTrue(gitinfo.worktree_config_enabled(ctx))


if __name__ == "__main__":
    unittest.main()
