import json
import re
import subprocess
import sys
import unittest

from helpers import ROOT, HarnessTestCase

from alps_harness import config, hooks

MANIFEST = ROOT / "hooks" / "hooks.json"
EVENT_NAMES = {"SessionStart": "session-start", "UserPromptSubmit": "user-prompt-submit",
               "PreToolUse": "pre-tool-use", "PostToolUse": "post-tool-use"}


def _load():
    return json.loads(MANIFEST.read_text())


def _groups(data, event):
    return data["hooks"][event]


def _registered():
    """Registered (event, pattern) pairs, read in a fresh interpreter so that tests
    which patch the in-process registry cannot affect the result."""
    code = ("import importlib, json, sys\n"
            "sys.path.insert(0, %r)\n"
            "from alps_harness import hooks\n"
            "[importlib.import_module(n) for n in hooks.HANDLER_MODULES]\n"
            "print(json.dumps([[e, p.pattern if p is not None else None]"
            " for e, p, _ in hooks._HANDLERS]))\n" % str(ROOT / "lib"))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True).stdout
    return [tuple(x) for x in json.loads(out)]


class HooksManifestTests(HarnessTestCase):
    def test_valid_json_and_known_events(self):
        data = _load()
        self.assertEqual(set(data["hooks"]), set(EVENT_NAMES))

    def test_every_command_targets_known_event(self):
        data = _load()
        for event, groups in data["hooks"].items():
            for g in groups:
                for h in g["hooks"]:
                    self.assertRegex(
                        h["command"],
                        r'bin/harness" hook (session-start|user-prompt-submit|pre-tool-use|post-tool-use)$')
                    self.assertTrue(h["command"].endswith("hook " + EVENT_NAMES[event]), h["command"])

    def test_every_command_uses_plugin_root(self):
        for groups in _load()["hooks"].values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertEqual(h["type"], "command")
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}", h["command"])

    def test_posttool_matcher_is_jev_classify_tool(self):
        groups = _groups(_load(), "PostToolUse")
        self.assertEqual([g["matcher"] for g in groups], [config.JEV_CLASSIFY_TOOL])

    def test_pretool_matchers_equal_registered_patterns(self):
        registered = {p for ev, p in _registered() if ev == "pre-tool-use"}
        manifest = {g["matcher"] for g in _groups(_load(), "PreToolUse")}
        self.assertEqual(manifest, registered)

    def test_matchers_fullmatch_expected_tools(self):
        pre = [g["matcher"] for g in _groups(_load(), "PreToolUse")]
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"):
            self.assertTrue(any(re.fullmatch(m, tool) for m in pre), tool)
        for m in pre:
            self.assertIsNone(re.fullmatch(m, "Read"), m)
        post = _groups(_load(), "PostToolUse")[0]["matcher"]
        self.assertTrue(re.fullmatch(post, config.JEV_CLASSIFY_TOOL))
        self.assertIsNone(re.fullmatch(post, "Read"))


if __name__ == "__main__":
    unittest.main()
