import json
import unittest

from tests.helpers import HarnessTestCase
from alps_harness import hookio, hooks
from alps_harness.hookio import Decision


class HookIoTests(HarnessTestCase):
    def test_pretool_invalid_json_fails_closed(self):
        r = self.run_harness("hook", "pre-tool-use", stdin="not json")
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("internal error", out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(r.returncode, 0)

    def test_pretool_empty_input_fails_closed(self):
        r = self.run_harness("hook", "pre-tool-use", stdin="")
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(r.returncode, 0)

    def test_pretool_valid_no_handlers_allows_silently(self):
        r = self.run_harness("hook", "pre-tool-use", stdin={"tool_name": "Edit"})
        self.assertEqual(r.stdout, "")
        self.assertEqual(r.returncode, 0)

    def test_session_start_invalid_json_is_silent(self):
        r = self.run_harness("hook", "session-start", stdin="")
        self.assertEqual(r.stdout, "")
        self.assertEqual(r.returncode, 0)
        self.assertIn("HookInputError", r.stderr)

    def test_emit_context_uses_pascal_case(self):
        out = json.loads(hookio.emit_context("session-start", "hi"))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_emit_context_empty_and_truncation(self):
        self.assertEqual(hookio.emit_context("post-tool-use", ""), "")
        out = json.loads(hookio.emit_context("post-tool-use", "x" * 20000))
        text = out["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(text.endswith("\n[truncated]"))
        self.assertEqual(len(text), 9500 + len("\n[truncated]"))

    def test_emit_allow_is_empty(self):
        self.assertEqual(hookio.emit_pretool(Decision.allow()), "")

    def test_emit_ask_and_deny(self):
        for d in (Decision.ask("a"), Decision.deny("a")):
            out = json.loads(hookio.emit_pretool(d))["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], d.kind)
            self.assertEqual(out["permissionDecisionReason"], "alps-cc-harness: a")

    def test_merge_precedence(self):
        self.assertEqual(hooks.merge([Decision.allow(), Decision.ask("a"), Decision.deny("d")]).kind, "deny")
        self.assertEqual(hooks.merge([Decision.allow(), Decision.ask("a")]).kind, "ask")
        self.assertEqual(hooks.merge([]).kind, "allow")

    def test_unknown_event_exit_2(self):
        r = self.run_harness("hook", "bogus", stdin={})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")


class DispatchTests(HarnessTestCase):
    def setUp(self):
        super().setUp()
        saved = list(hooks._HANDLERS)
        self.addCleanup(lambda: hooks._HANDLERS.__setitem__(slice(None), saved))

    def _run(self, event, payload):
        import io
        import sys
        old_in, old_out, old_err = sys.stdin, sys.stdout, sys.stderr
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
        try:
            code = hooks.main(event)
            return code, sys.stdout.getvalue(), sys.stderr.getvalue()
        finally:
            sys.stdin, sys.stdout, sys.stderr = old_in, old_out, old_err

    def test_handler_exception_denies(self):
        @hooks.register("pre-tool-use")
        def boom(payload):
            raise KeyError("x")
        code, out, _ = self._run("pre-tool-use", {"tool_name": "Edit"})
        self.assertEqual(code, 0)
        o = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIn("internal error: KeyError", o["permissionDecisionReason"])

    def test_tool_pattern_fullmatch(self):
        @hooks.register("pre-tool-use", r"Edit|Write")
        def deny_all(payload):
            return Decision.deny("no")
        self.assertEqual(self._run("pre-tool-use", {"tool_name": "Edit"})[1] != "", True)
        self.assertEqual(self._run("pre-tool-use", {"tool_name": "MultiEdit"})[1], "")
        self.assertEqual(self._run("pre-tool-use", {})[1], "")

    def test_first_deny_stops(self):
        calls = []

        @hooks.register("pre-tool-use")
        def a(payload):
            calls.append("a")
            return Decision.deny("a")

        @hooks.register("pre-tool-use")
        def b(payload):
            calls.append("b")
            return Decision.allow()
        self._run("pre-tool-use", {"tool_name": "X"})
        self.assertEqual(calls, ["a"])

    def test_context_handlers_joined_and_exception_silent(self):
        @hooks.register("user-prompt-submit")
        def a(payload):
            return "one"

        @hooks.register("user-prompt-submit")
        def b(payload):
            return None

        @hooks.register("user-prompt-submit")
        def c(payload):
            return "two"
        code, out, _ = self._run("user-prompt-submit", {})
        ctx = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(ctx["hookEventName"], "UserPromptSubmit")
        self.assertEqual(ctx["additionalContext"], "one\n\ntwo")

        @hooks.register("post-tool-use")
        def d(payload):
            raise ValueError("bad")
        code, out, err = self._run("post-tool-use", {})
        self.assertEqual((code, out), (0, ""))
        self.assertIn("alps-cc-harness: ValueError: bad", err)


if __name__ == "__main__":
    unittest.main()
