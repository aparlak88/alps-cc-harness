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
        r = self.run_harness("hook", "pre-tool-use", stdin={"tool_name": "Read"})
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
        # Import the real handlers first (hooks.main does), so the snapshot holds them
        # and each test then sees only the handlers it registers itself.
        import importlib
        for name in hooks.HANDLER_MODULES:
            importlib.import_module(name)
        saved = list(hooks._HANDLERS)
        self.addCleanup(lambda: hooks._HANDLERS.__setitem__(slice(None), saved))
        hooks._HANDLERS.clear()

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
        # missing tool_name is rejected before handlers run (see tests below)
        self.assertIn("deny", self._run("pre-tool-use", {})[1])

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

    def _assert_denied(self, payload, expect):
        code, out, _ = self._run("pre-tool-use", payload)
        self.assertEqual(code, 0)
        o = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIn(expect, o["permissionDecisionReason"])

    def test_handler_module_import_failure_denies(self):
        old = hooks.HANDLER_MODULES
        hooks.HANDLER_MODULES = ("nonexistent_mod_xyz",)
        self.addCleanup(setattr, hooks, "HANDLER_MODULES", old)
        self._assert_denied({"tool_name": "Edit"}, "internal error: ModuleNotFoundError")

    def test_handler_systemexit_denies(self):
        @hooks.register("pre-tool-use")
        def bye(payload):
            raise SystemExit(0)
        self._assert_denied({"tool_name": "Edit"}, "internal error: SystemExit")

    def test_invalid_handler_return_denies(self):
        @hooks.register("pre-tool-use")
        def bad(payload):
            return None
        self._assert_denied({"tool_name": "Edit"}, "internal error")

    def test_invalid_decision_kind_denies(self):
        @hooks.register("pre-tool-use")
        def bad(payload):
            return Decision("maybe")
        self._assert_denied({"tool_name": "Edit"}, "internal error")

    def test_missing_or_bad_tool_name_denies(self):
        for payload in ({}, {"tool_name": ""}, {"tool_name": 5}):
            with self.subTest(payload=payload):
                self._assert_denied(payload, "internal error: HookInputError")


class BinGuardTests(HarnessTestCase):
    def _load_bin(self):
        from importlib.machinery import SourceFileLoader
        from importlib.util import module_from_spec, spec_from_loader
        from tests.helpers import HARNESS
        loader = SourceFileLoader("harness_bin", str(HARNESS))
        mod = module_from_spec(spec_from_loader("harness_bin", loader))
        loader.exec_module(mod)
        return mod

    def _guard(self, event, fn):
        import io
        import sys
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
        try:
            code = self._load_bin()._guarded_hook(event, fn)
            return code, sys.stdout.getvalue(), sys.stderr.getvalue()
        finally:
            sys.stdout, sys.stderr = old_out, old_err

    def test_pretool_failure_prints_deny(self):
        def boom(event):
            raise ImportError("x")
        code, out, _ = self._guard("pre-tool-use", boom)
        self.assertEqual(code, 0)
        o = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertEqual(o["permissionDecisionReason"],
                         "alps-cc-harness: internal error: ImportError")

    def test_other_event_failure_is_stderr_only(self):
        def boom(event):
            raise SyntaxError("x")
        code, out, err = self._guard("session-start", boom)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("SyntaxError", err)


class BinWithoutLibTests(HarnessTestCase):
    """bin/harness copied next to no lib/: hooks still fail closed, CLI exits 1."""

    def _run(self, *args, stdin=""):
        import shutil
        import subprocess
        import sys
        from tests.helpers import HARNESS
        bindir = self.tmp / "plugin" / "bin"
        bindir.mkdir(parents=True, exist_ok=True)
        shutil.copy(HARNESS, bindir / "harness")
        env = {k: v for k, v in self.env.items() if k != "PYTHONPATH"}
        return subprocess.run([sys.executable, "-I", str(bindir / "harness"), *args],
                              input=stdin, cwd=str(self.tmp), env=env,
                              capture_output=True, text=True)

    def test_pretool_hook_denies(self):
        r = self._run("hook", "pre-tool-use", stdin='{"tool_name": "Bash"}')
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIn("internal error", o["permissionDecisionReason"])

    def test_other_hook_is_one_stderr_line(self):
        r = self._run("hook", "session-start", stdin="{}")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)
        self.assertIn("alps-cc-harness", r.stderr)

    def test_cli_subcommand_exits_1_with_message(self):
        for args in (("doctor",), ("status",), ("--version",)):
            with self.subTest(args=args):
                r = self._run(*args)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn("alps-cc-harness", r.stderr)


if __name__ == "__main__":
    unittest.main()
