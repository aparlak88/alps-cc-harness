"""jev route recording (PostToolUse) and user prompt handling (UserPromptSubmit)."""
import json
from pathlib import Path

from helpers import HarnessTestCase, ROOT, git
from alps_harness import route


def ctx_text(out):
    return out["hookSpecificOutput"]["additionalContext"] if out else ""


class RouteRecordTests(HarnessTestCase):
    def session_route(self, repo, session="s1"):
        store = self._store(repo)
        return store.read(store.session_dir(session), "route.json")

    def test_records_route(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "Add login rate limiting")
        self.jev(repo, "Add login rate limiting", "small_change", 0.91)
        self.assertEqual(self.branch_route(repo)["route"], "small_change")
        self.assertEqual(self.session_route(repo)["boundTo"], "feat/a")

    def test_low_confidence_is_full_project(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "x y")
        self.jev(repo, "x y", "quick_fix", 0.5)
        self.assertEqual(self.branch_route(repo)["route"], "full_project")

    def test_partial_class_list_ignored(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        out = self.jev(repo, "q", "quick_fix", 0.99, classes=["quick_fix"])
        self.assertIsNone(self.branch_route(repo))
        self.assertIn("full class list", ctx_text(out))

    def test_wrong_act_above_ignored(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", "quick_fix", 0.99, act=0.1)
        self.assertIsNone(self.branch_route(repo))

    def test_query_must_contain_prompt(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "Rewrite the billing module")
        self.jev(repo, "fix a typo", "quick_fix", 0.99)
        self.assertIsNone(self.branch_route(repo))

    def test_wrapped_prompt_rejected(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "evet")
        wrapper = "This is a trivial one-line typo fix, nothing else and nothing more, "
        query = wrapper + "evet"
        self.assertGreater(len(query) - len("evet"), 64)
        self.jev(repo, query, "quick_fix", 0.99)
        self.assertIsNone(self.branch_route(repo))

    def test_extra_chars_boundary(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "evet")
        self.jev(repo, "a" * 65 + "evet", "quick_fix", 0.99)  # 65 extra -> rejected
        self.assertIsNone(self.branch_route(repo))
        self.jev(repo, "a" * 64 + "evet", "quick_fix", 0.99)  # exactly 64 -> accepted
        self.assertEqual(self.branch_route(repo)["route"], "quick_fix")

    def test_whitespace_and_case_normalized(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "Fix  The\nTYPO")
        self.jev(repo, "fix the typo", "quick_fix", 0.9)
        self.assertEqual(self.branch_route(repo)["route"], "quick_fix")

    def test_slash_command_not_recorded_as_prompt(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "Add audit logging"); self.prompt(repo, "/harness-init")
        self.jev(repo, "Add audit logging", "small_change", 0.9)
        self.assertEqual(self.branch_route(repo)["route"], "small_change")

    def test_no_prompt_recorded(self):
        repo = self.active_repo("feat/a")
        out = self.jev(repo, "anything", "quick_fix", 0.99)
        self.assertIsNone(self.branch_route(repo))
        self.assertIn("no recorded user prompt", ctx_text(out))

    def test_downgrade_requires_user_command(self):
        repo = self.active_repo("feat/a"); self.put_branch_route(repo, "full_project")
        self.prompt(repo, "small thing"); out = self.jev(repo, "small thing", "quick_fix", 0.95)
        self.assertIn("Route stays full_project", ctx_text(out))
        r = self.branch_route(repo)
        self.assertEqual((r["route"], r["pendingDowngrade"]), ("full_project", "quick_fix"))
        out = self.prompt(repo, "/harness-route quick_fix")
        self.assertIn("Route set to quick_fix by the user.", ctx_text(out))
        r = self.branch_route(repo)
        self.assertEqual((r["route"], r["source"], r["pendingDowngrade"]),
                         ("quick_fix", "user", None))
        self.assertEqual(self.session_route(repo)["boundTo"], "feat/a")

    def test_plugin_prefixed_command(self):
        repo = self.active_repo("feat/a")
        self.prompt(repo, "/alps-cc-harness:harness-route bug_investigation")
        self.assertEqual(self.branch_route(repo)["route"], "bug_investigation")

    def test_bad_route_command_ignored(self):
        repo = self.active_repo("feat/a")
        self.prompt(repo, "/harness-route nonsense")
        self.assertIsNone(self.branch_route(repo))

    def test_upgrade_applies(self):
        repo = self.active_repo("feat/a"); self.put_branch_route(repo, "quick_fix")
        self.prompt(repo, "bigger"); self.jev(repo, "bigger", "full_project", 0.9)
        self.assertEqual(self.branch_route(repo)["route"], "full_project")

    def test_pr_review_recorded_as_is(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "review pr")
        self.jev(repo, "review pr", "pr_review", 0.95)
        self.assertEqual(self.branch_route(repo)["route"], "pr_review")

    def _pending(self, repo, old, new):
        self.put_branch_route(repo, old)
        self.prompt(repo, "q")
        out = self.jev(repo, "q", new, 0.95)
        r = self.branch_route(repo)
        self.assertEqual((r["route"], r["pendingDowngrade"]), (old, new))
        self.assertIn(f"Route stays {old}; downgrade to {new} requires the user to type "
                      f"/harness-route {new}", ctx_text(out))

    def test_full_project_to_pr_review_pending(self):
        self._pending(self.active_repo("feat/a"), "full_project", "pr_review")

    def test_quick_fix_to_entropy_sweep_pending(self):
        self._pending(self.active_repo("feat/a"), "quick_fix", "entropy_sweep")

    def test_pr_review_to_full_project_pending(self):
        self._pending(self.active_repo("feat/a"), "pr_review", "full_project")

    def test_user_command_accepts_pr_review(self):
        repo = self.active_repo("feat/a"); self.put_branch_route(repo, "full_project")
        self.prompt(repo, "/harness-route pr_review")
        r = self.branch_route(repo)
        self.assertEqual((r["route"], r["source"], r["pendingDowngrade"]),
                         ("pr_review", "user", None))

    def test_pr_review_recorded_when_no_route(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", "pr_review", 0.9)
        self.assertEqual(self.branch_route(repo)["route"], "pr_review")

    def test_main_route_binds_to_first_feature_branch(self):
        repo = self.active_repo("main"); self.prompt(repo, "q")
        self.jev(repo, "q", "small_change", 0.9)
        git(repo, "checkout", "-q", "-b", "feat/x")
        store = self._store(repo)
        from alps_harness import gitinfo
        got = route.bind_session_route(store, gitinfo.repo_context(repo), "s1")
        self.assertEqual(got["route"], "small_change")
        self.assertEqual(self.branch_route(repo)["route"], "small_change")
        self.assertEqual(self.session_route(repo)["boundTo"], "feat/x")

    def test_snake_case_error_flag_records_nothing(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        resp = {"is_error": True, "class": "quick_fix", "confidence": 0.99}
        self.jev(repo, "q", None, None, response=resp)
        self.assertIsNone(self.branch_route(repo))

    def test_error_response_records_nothing(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        resp = {"isError": True, "content": [{"type": "text", "text":
                json.dumps({"class": "quick_fix", "confidence": 0.99})}]}
        self.jev(repo, "q", None, None, response=resp)
        self.assertIsNone(self.branch_route(repo))

    def test_unknown_class_records_nothing(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", "nonsense", 0.99)
        self.assertIsNone(self.branch_route(repo))

    def test_confidence_out_of_range_records_nothing(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", "quick_fix", 1.5)
        self.assertIsNone(self.branch_route(repo))

    def test_unparseable_response_records_nothing(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", None, None, response="garbage")
        self.assertIsNone(self.branch_route(repo))

    def test_plain_dict_response_parsed(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", None, None, response={"label": "bug_investigation", "score": 0.9})
        self.assertEqual(self.branch_route(repo)["route"], "bug_investigation")

    def test_mcp_content_list_parsed(self):
        repo = self.active_repo("feat/a"); self.prompt(repo, "q")
        self.jev(repo, "q", None, None, response={"content": [
            {"type": "text", "text": json.dumps({"prediction": "small_change", "probability": 0.88})}]})
        self.assertEqual(self.branch_route(repo)["route"], "small_change")

    def test_protected_branch_writes_session_route_only(self):
        repo = self.active_repo("main"); self.prompt(repo, "q")
        self.jev(repo, "q", "small_change", 0.9)
        self.assertIsNone(self.branch_route(repo))
        r = self.session_route(repo)
        self.assertEqual(r["route"], "small_change")
        self.assertNotIn("boundTo", r)

    def test_protected_branch_downgrade_held_in_session(self):
        repo = self.active_repo("main"); self.put_session_route(repo, "s1", "full_project")
        self.prompt(repo, "q"); self.jev(repo, "q", "quick_fix", 0.9)
        r = self.session_route(repo)
        self.assertEqual((r["route"], r["pendingDowngrade"]), ("full_project", "quick_fix"))
        self.assertIsNone(self.branch_route(repo))

    def test_user_route_on_protected_branch_session_only(self):
        repo = self.active_repo("main")
        self.prompt(repo, "/harness-route small_change")
        self.assertIsNone(self.branch_route(repo))
        self.assertEqual(self.session_route(repo)["route"], "small_change")

    def test_no_route_hint_when_active(self):
        repo = self.active_repo("feat/a")
        out = self.prompt(repo, "do a thing")
        self.assertIn("No route yet: call jev_classify", ctx_text(out))
        self.assertIsNone(self.prompt(repo, "/harness-init"))

    def test_no_hint_when_route_exists_or_inactive(self):
        repo = self.active_repo("feat/a"); self.put_branch_route(repo, "quick_fix")
        self.assertIsNone(self.prompt(repo, "do a thing"))
        plain = self.make_repo("feat/b")
        self.assertIsNone(self.prompt(plain, "do a thing"))

    def test_not_a_repo_is_noop(self):
        self.assertIsNone(self.prompt(self.tmp, "hello"))

    def test_extract_fixture(self):
        data = json.loads((ROOT / "tests" / "fixtures" / "jev_classify_response.json").read_text())
        self.assertEqual(route.extract_jev_result(data), ("small_change", 0.91))
