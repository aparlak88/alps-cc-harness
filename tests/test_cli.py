import json
import re
import unittest

from helpers import ROOT, HarnessTestCase


class CliTests(HarnessTestCase):
    def test_version(self):
        r = self.run_harness("--version")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "alps-cc-harness 0.1.0")

    def test_manifest_valid(self):
        m = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(m["name"], "alps-cc-harness")
        self.assertEqual(m["version"], "0.1.0")
        mk = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual(mk["plugins"][0]["name"], "alps-cc-harness")
        self.assertEqual(mk["plugins"][0]["source"], "./")

    def test_jev_bundled(self):
        mcp = json.loads((ROOT / ".mcp.json").read_text())
        self.assertEqual(mcp["mcpServers"]["jev"]["command"],
                         "${CLAUDE_PLUGIN_ROOT}/bin/run-jev-mcp.sh")
        body = (ROOT / "bin/run-jev-mcp.sh").read_text()
        self.assertRegex(body, r"npx -y jev-mcp@\d+\.\d+\.\d+")  # version pinned
        self.assertIn(".config/typesafe/key", body)

    def test_unimplemented_subcommands_exit_2(self):
        for args in (("hook", "PreToolUse"), ("init",), ("doctor",), ("doctor", "--json"),
                     ("status",), ("status", "--json")):
            with self.subTest(args=args):
                r = self.run_harness(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn("not implemented", r.stderr)


if __name__ == "__main__":
    unittest.main()
