import json
import unittest
from pathlib import Path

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

    def _wrapper_env(self, extra):
        import os, subprocess, tempfile
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        npx = d / "npx"
        npx.write_text('#!/usr/bin/env bash\necho "NUEP=${NODE_USE_ENV_PROXY:-unset}"\n')
        npx.chmod(0o755)
        env = {k: v for k, v in os.environ.items()
               if k.lower() not in ("https_proxy", "node_use_env_proxy")}
        env.update(PATH=f"{d}:{env['PATH']}", TYPESAFE_API_KEY="dummy", HOME=str(d), **extra)
        r = subprocess.run([str(ROOT / "bin/run-jev-mcp.sh")], env=env,
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_jev_wrapper_enables_node_proxy_when_proxy_set(self):
        self.assertEqual(self._wrapper_env({"HTTPS_PROXY": "http://p:1"}), "NUEP=1")
        self.assertEqual(self._wrapper_env({"https_proxy": "http://p:1"}), "NUEP=1")

    def test_jev_wrapper_leaves_node_proxy_alone(self):
        self.assertEqual(self._wrapper_env({}), "NUEP=unset")
        self.assertEqual(self._wrapper_env({"HTTPS_PROXY": "http://p:1",
                                            "NODE_USE_ENV_PROXY": "0"}), "NUEP=0")


if __name__ == "__main__":
    unittest.main()
