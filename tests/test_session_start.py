import json
import unittest

from helpers import ROOT, HarnessTestCase, git


class SessionStartTests(HarnessTestCase):
    def start(self, repo, session="s1"):
        out = self.hook("session-start",
                        {"session_id": session, "cwd": str(repo), "source": "startup"})
        return out["hookSpecificOutput"]["additionalContext"] if out else None

    def test_inactive_suggests_init(self):
        ctx = self.start(self.make_repo())
        self.assertIn("bin/harness init", ctx)
        self.assertIn("not initialized", ctx)

    def test_active_shows_branch_route_rules(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "small_change")
        ctx = self.start(repo)
        self.assertIn("Enforcement: on", ctx)
        self.assertIn("Route: small_change", ctx)
        self.assertIn("Branch: feat/a", ctx)
        self.assertIn("jev_classify", ctx)
        self.assertNotIn("production edits blocked", ctx)
        self.assertLess(len(ctx), 10000)

    def test_no_route_says_none(self):
        self.assertIn("Route: none", self.start(self.active_repo("feat/a")))

    def test_shows_canonical_jev_call(self):
        from alps_harness.config import JEV_OPTIONS, JEV_QUESTION
        ctx = self.start(self.active_repo("feat/a"))
        self.assertIn("jev_classify call:", ctx)
        self.assertIn(json.dumps(JEV_QUESTION), ctx)
        self.assertIn(json.dumps(JEV_OPTIONS, separators=(",", ":")), ctx)
        self.assertIn("act_above 0.8", ctx)
        self.assertNotIn("jev_classify call:", self.start(self.make_repo()))

    def test_protected_branch_notes_production_edits_blocked(self):
        ctx = self.start(self.active_repo("main"))
        self.assertIn("Branch: main", ctx)
        self.assertIn("production edits blocked", ctx)

    def test_detached_head_is_protected(self):
        repo = self.active_repo("main")
        git(repo, "checkout", "-q", "--detach")
        ctx = self.start(repo)
        self.assertIn("Branch: (detached)", ctx)
        self.assertIn("production edits blocked", ctx)

    def test_pending_downgrade_note(self):
        repo = self.active_repo("feat/a")
        store = self._store(repo)
        store.write(store.branch_dir(), "route.json", {
            "route": "full_project", "confidence": 0.9, "state": "q",
            "recordedAt": "2026-01-01T00:00:00Z", "source": "jev",
            "pendingDowngrade": "quick_fix"})
        ctx = self.start(repo)
        self.assertIn("Route: full_project", ctx)
        self.assertIn("pending downgrade to quick_fix", ctx)
        self.assertIn("/harness-route quick_fix", ctx)

    def test_user_route_with_null_confidence(self):
        repo = self.active_repo("feat/a")
        self.prompt(repo, "/harness-route pr_review")
        self.assertIn("Route: pr_review", self.start(repo))

    def test_enforcement_off_lists_problems_and_init(self):
        repo = self.active_repo("feat/a")
        (repo / ".githooks" / "pre-commit").unlink()
        ctx = self.start(repo)
        self.assertIn("Enforcement: off", ctx)
        self.assertIn(".githooks/pre-commit", ctx)
        self.assertIn("bin/harness init", ctx)

    def test_no_repo_silent(self):
        self.assertIsNone(self.hook(
            "session-start", {"session_id": "s1", "cwd": str(self.tmp), "source": "startup"}))

    def test_rules_file_size_and_content(self):
        text = (ROOT / "hooks" / "context" / "session-rules.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(text), 3000)
        for word in ("/harness-route", "jev_classify", "parking-lot", "git switch -c feat/"):
            self.assertIn(word, text)


class StatusCliTests(HarnessTestCase):
    def test_status_cli_is_read_only(self):
        repo = self.active_repo("feat/a")
        self.put_session_route(repo, "s1", "quick_fix")
        r = self.run_harness("status", "--json", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["enforcement"], "on")
        self.assertEqual(data["branch"], "feat/a")
        self.assertIsNone(data["route"])  # no session id: branch route only
        self.assertIsNone(self.branch_route(repo))

    def test_status_text_shows_branch_route(self):
        repo = self.active_repo("feat/a")
        self.put_branch_route(repo, "small_change")
        r = self.run_harness("status", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Route: small_change", r.stdout)
        self.assertIn("Enforcement: on", r.stdout)
        self.assertNotIn("Gates are physical", r.stdout)

    def test_status_inactive(self):
        r = self.run_harness("status", "--json", cwd=self.make_repo())
        self.assertEqual(json.loads(r.stdout)["enforcement"], "inactive")

    def test_status_no_repo(self):
        r = self.run_harness("status", cwd=self.tmp)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "alps-cc-harness: not inside a git repository")
        j = self.run_harness("status", "--json", cwd=self.tmp)
        self.assertEqual(j.returncode, 0)
        self.assertIsNone(json.loads(j.stdout)["repo"])


if __name__ == "__main__":
    unittest.main()
