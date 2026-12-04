"""Edit/Write gate: protected paths, main lock, route requirements."""
import json

from helpers import HarnessTestCase, git
from alps_harness import config


class EditGateTests(HarnessTestCase):
    def test_inactive_repo_allows(self):
        repo = self.make_repo()
        self.assertIsNone(self.edit(repo / "src/a.py", repo))

    def test_protected_settings_denied_even_inactive(self):
        repo = self.make_repo()
        self.assertDenied(self.edit(repo / ".claude/settings.json", repo), "protected path")

    def test_main_blocks_production(self):
        repo = self.active_repo("main")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "design docs")

    def test_main_allows_spec(self):
        repo = self.active_repo("main")
        self.assertIsNone(self.edit(repo / "docs/superpowers/specs/x.md", repo))

    def test_feature_branch_requires_route(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "no route recorded")

    def test_session_route_binds_to_branch(self):
        repo = self.active_repo("feat/a")
        self.put_session_route(repo, "s1", "quick_fix")
        self.assertIsNone(self.edit(repo / "src/a.py", repo))
        self.assertEqual(self.branch_route(repo)["route"], "quick_fix")

    def test_worktree_from_main_session(self):
        # As init leaves it: settings.json, settings.local.json and .githooks exist only
        # in the main worktree (uncommitted), so the linked worktree has none of them.
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.assertFalse((wt / ".claude").exists())
        self.put_branch_route(wt, "quick_fix")
        self.assertIsNone(self.edit(wt / "src/a.py", repo))

    def test_worktree_from_main_session_requires_route(self):
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.assertDenied(self.edit(wt / "src/a.py", repo), "no route recorded")

    def test_worktree_from_main_session_with_committed_settings(self):
        # settings.json and .githooks committed, settings.local.json gitignored: the
        # linked worktree lacks only settings.local.json.
        repo = self.active_repo("main")
        self.write(repo, ".gitignore", ".claude/settings.local.json\n")
        git(repo, "add", ".gitignore", ".claude/settings.json", ".githooks")
        git(repo, "commit", "-q", "--no-verify", "-m", "harness")
        wt = self.add_worktree(repo, "feat/w")
        self.assertFalse((wt / ".claude" / "settings.local.json").exists())
        self.assertDenied(self.edit(wt / "src/a.py", repo), "no route recorded")
        self.put_branch_route(wt, "quick_fix")
        self.assertIsNone(self.edit(wt / "src/a.py", repo))

    def test_sibling_session_without_settings_uses_target_settings(self):
        # Session started in a linked worktree that lacks the uncommitted settings:
        # its own status is inactive, so the main worktree's own settings govern.
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.assertFalse((wt / ".claude").exists())
        self.assertDenied(self.edit(repo / "src/a.py", wt), "design docs")
        self.assertIsNone(self.edit(wt / "src/a.py", wt))  # its own worktree: inactive

    def test_other_repo_uses_its_own_settings(self):
        session = self.active_repo("feat/a")
        other = self.make_repo("main")  # no harness: inactive
        self.assertIsNone(self.edit(other / "src/a.py", session))
        active = self.active_repo("main")
        self.assertDenied(self.edit(active / "src/a.py", session), "design docs")

    def test_main_root_readme_denied(self):
        repo = self.active_repo("main")
        self.assertDenied(self.edit(repo / "README.md", repo), "design docs")

    def test_detached_head_denied(self):
        repo = self.active_repo("feat/a")
        git(repo, "checkout", "-q", "--detach")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "detached")

    def test_entropy_sweep_denies_production(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "entropy_sweep")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "entropy_sweep")

    def test_pr_review_denies_production(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "pr_review")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "pr_review")

    def test_session_route_binds_only_once(self):
        repo = self.active_repo("feat/a")
        self.put_session_route(repo, "s1", "quick_fix")
        self.assertIsNone(self.edit(repo / "src/a.py", repo))
        git(repo, "checkout", "-q", "-b", "feat/b")
        self.assertDenied(self.edit(repo / "src/b.py", repo), "no route")

    def test_small_change_without_plan_denied(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "small_change")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "plan")

    def test_deleted_plan_does_not_satisfy_small_change(self):
        repo = self.active_repo("main")
        self.write(repo, "docs/superpowers/plans/old.md")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "--no-verify", "-m", "seed")
        git(repo, "checkout", "-q", "-b", "feat/d")
        git(repo, "rm", "-q", "docs/superpowers/plans/old.md")
        self.put_branch_route(repo, "small_change")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "plan")

    def test_spec_written_on_main_carries_to_branch(self):
        repo = self.active_repo("main")
        self.assertIsNone(self.edit(repo / "docs/superpowers/plans/p.md", repo))
        self.write(repo, "docs/superpowers/plans/p.md")
        git(repo, "switch", "-q", "-c", "feat/e")
        self.put_branch_route(repo, "small_change")
        self.assertIsNone(self.edit(repo / "src/a.py", repo))

    def test_nested_plan_does_not_count(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "small_change")
        self.write(repo, "docs/superpowers/plans/sub/p.md")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "plan")

    def test_missing_file_path_fails_closed(self):
        repo = self.active_repo("feat/a")
        out = self.hook("pre-tool-use", {"session_id": "s1", "cwd": str(repo),
                                         "tool_name": "Write", "tool_input": {}})
        self.assertDenied(out, "internal error")

    def test_notebook_edit_uses_notebook_path(self):
        repo = self.active_repo("main")
        out = self.hook("pre-tool-use", {
            "session_id": "s1", "cwd": str(repo), "tool_name": "NotebookEdit",
            "tool_input": {"notebook_path": str(repo / "src/n.ipynb")}})
        self.assertDenied(out, "design docs")

    def test_missing_session_id_fails_closed_when_route_needed(self):
        repo = self.active_repo("feat/a")
        out = self.hook("pre-tool-use", {"cwd": str(repo), "tool_name": "Write",
                                         "tool_input": {"file_path": str(repo / "src/a.py")}})
        self.assertDenied(out, "internal error")

    def test_full_project_needs_review_stamp(self):
        repo = self.active_repo("feat/b")
        self.put_branch_route(repo, "full_project")
        self.write(repo, "docs/superpowers/specs/s.md")
        self.write(repo, "docs/superpowers/plans/p.md")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "spec-plan review")
        self.put_branch_stamp(repo, "spec-plan-review.json", {"verdict": "FAIL"})
        self.assertDenied(self.edit(repo / "src/a.py", repo), "spec-plan review")
        self.put_branch_stamp(repo, "spec-plan-review.json", {"verdict": "PASS"})
        self.assertIsNone(self.edit(repo / "src/a.py", repo))

    def test_full_project_needs_spec_and_plan(self):
        repo = self.active_repo("feat/b")
        self.put_branch_route(repo, "full_project")
        self.put_branch_stamp(repo, "spec-plan-review.json", {"verdict": "PASS"})
        self.write(repo, "docs/superpowers/plans/p.md")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "full_project requires")

    def test_enforcement_off_denies_production_with_init_hint(self):
        repo = self.active_repo("feat/c")
        (repo / ".githooks/pre-commit").write_text("x")
        out = self.edit(repo / "src/a.py", repo)
        self.assertDenied(out, "enforcement off")
        self.assertDenied(out, "harness init")

    def test_outside_repo_allowed(self):
        self.assertIsNone(self.edit(self.tmp / "notes.md", self.tmp))

    def test_protected_config_root_denied_outside_repo(self):
        self.assertDenied(self.edit(self.config_dir / "key", self.tmp), "protected path")

    def test_unborn_main_blocks_production(self):
        repo = self.make_repo("main", commit=False)
        self.install_full_enforcement(repo)
        self.assertDenied(self.edit(repo / "src/a.py", repo), "design docs")

    def test_symlink_into_protected_denied(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "quick_fix")
        (repo / "link").symlink_to(repo / ".claude")
        self.assertDenied(self.edit(repo / "link/settings.json", repo), "protected path")


class DeniedEditKeepsSessionUnboundTests(HarnessTestCase):
    def test_denied_symlink_edit_does_not_burn_bind(self):
        repo = self.active_repo("feat/a")
        self.put_session_route(repo, "s1", "quick_fix")
        (repo / "link").symlink_to(repo / ".claude")
        self.assertDenied(self.edit(repo / "link/settings.json", repo), "protected path")
        self.assertIsNone(self.branch_route(repo))
        store = self._store(repo)
        self.assertIsNone(store.read(store.session_dir("s1"), "route.json").get("boundTo"))
        self.assertIsNone(self.edit(repo / "src/a.py", repo))
