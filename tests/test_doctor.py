import json
import os
import subprocess
import unittest
from pathlib import Path

from helpers import HarnessTestCase
from alps_harness import doctor, enforcement

SENTINEL = "SENTINEL-key-9f3a7c"


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def ok_run(argv, **kw):
    return FakeProc(0, "v20.11.1\n" if argv[0] == "node" else "")


def by_id(checks):
    return {c.id: c for c in checks}


class DoctorTests(HarnessTestCase):
    def test_missing_tools_fail(self):
        checks = doctor.run(None, which=lambda n: None, env={"HOME": str(self.tmp)},
                            run_cmd=lambda *a, **k: FakeProc(1))
        ids = {c.id: c.level for c in checks}
        self.assertEqual(ids["tool.gh"], "FAIL")
        self.assertEqual(ids["jev.key"], "FAIL")
        self.assertEqual(ids["tool.node"], "FAIL")
        self.assertEqual(ids["jev.configured"], "FAIL")
        self.assertNotIn("enforcement", ids)

    def test_required_plugins_pinned(self):
        self.assertEqual(enforcement.REQUIRED_PLUGINS, (
            "alps-cc-harness@alps-cc-harness", "superpowers@claude-plugins-official",
            "context7@claude-plugins-official"))

    def test_enforcement_off_reported(self):
        repo = self.active_repo("feat/a")
        (repo / ".githooks/pre-commit").write_text("x")
        c = by_id(doctor.run(repo))["enforcement"]
        self.assertEqual(c.level, "FAIL")
        self.assertIn("harness init", c.fix)

    def test_enforcement_inactive_warns_and_on_passes(self):
        repo = self.make_repo("main")
        c = by_id(doctor.run(repo, run_cmd=ok_run))["enforcement"]
        self.assertEqual(c.level, "WARN")
        self.assertIn("bin/harness init", c.fix)
        active = self.active_repo("feat/a")
        self.assertEqual(by_id(doctor.run(active, run_cmd=ok_run))["enforcement"].level, "PASS")

    def test_json_output_and_exit_code(self):
        r = self.run_harness("doctor", "--json", cwd=self.tmp)
        data = json.loads(r.stdout)
        self.assertIn("checks", data)
        self.assertEqual(r.returncode, 0 if data["ok"] else 1)

    def test_text_output_format(self):
        r = self.run_harness("doctor", cwd=self.tmp)
        self.assertRegex(r.stdout, r"(?m)^\[(PASS|WARN|FAIL|INFO)\] tool\.git — ")
        self.assertRegex(r.stdout, r"(?m)^\[INFO\] harness\.path — python3 /.*/bin/harness$")

    def test_jev_key_from_file(self):
        keyf = Path(os.environ["HOME"]) / ".config/typesafe/key"
        keyf.parent.mkdir(parents=True)
        keyf.write_text("k")
        c = by_id(doctor.run(None, env={"HOME": os.environ["HOME"]}, run_cmd=ok_run))["jev.key"]
        self.assertEqual(c.level, "PASS")

    def test_key_value_never_printed(self):
        keyf = self.home / ".config/typesafe/key"
        keyf.parent.mkdir(parents=True)
        keyf.write_text(SENTINEL)
        for args in (("doctor",), ("doctor", "--json")):
            r = self.run_harness(*args, cwd=self.tmp)
            self.assertNotIn(SENTINEL, r.stdout + r.stderr)
        r = self.run_harness("doctor", "--json", cwd=self.tmp, env={"TYPESAFE_API_KEY": SENTINEL})
        self.assertNotIn(SENTINEL, r.stdout + r.stderr)

    def test_disable_all_hooks_reported(self):
        repo = self.active_repo("feat/a")
        loc = repo / ".claude/settings.local.json"
        loc.write_text(json.dumps({**json.loads(loc.read_text()), "disableAllHooks": True}))
        c = by_id(doctor.run(repo, run_cmd=ok_run))["settings.overrides"]
        self.assertEqual(c.level, "FAIL")
        self.assertIn("settings.local.json", c.message)

    def test_user_settings_overrides_name_user_file(self):
        repo = self.active_repo("feat/a")
        self.write(self.home, ".claude/settings.json", json.dumps(
            {"sandbox": {"excludedCommands": ["git *"]}}))
        c = by_id(doctor.run(repo, run_cmd=ok_run))["settings.overrides"]
        self.assertEqual(c.level, "FAIL")
        self.assertIn("~/.claude/settings.json", c.message)

    def test_overrides_pass_when_clean(self):
        repo = self.active_repo("feat/a")
        self.assertEqual(by_id(doctor.run(repo, run_cmd=ok_run))["settings.overrides"].level, "PASS")

    def test_plugin_scope_missing(self):
        repo = self.active_repo("feat/a")
        p = repo / ".claude/settings.json"
        d = json.loads(p.read_text())
        del d["enabledPlugins"]["context7@claude-plugins-official"]
        p.write_text(json.dumps(d))
        c = by_id(doctor.run(repo, run_cmd=ok_run))["plugin.scope"]
        self.assertEqual(c.level, "FAIL")
        self.assertIn("context7@claude-plugins-official", c.message)
        self.assertIn("/plugin install context7@claude-plugins-official --scope project", c.fix)

    def test_run_cmd_failures_do_not_crash(self):
        for exc in (FileNotFoundError("x"), subprocess.TimeoutExpired("c", 5), OSError("y")):
            def boom(*a, **k):
                raise exc
            ids = by_id(doctor.run(None, which=lambda n: "/bin/" + n, run_cmd=boom))
            self.assertEqual(ids["gh.auth"].level, "FAIL")
            self.assertEqual(ids["tool.node"].level, "FAIL")

    def test_gh_auth_nonzero_fails(self):
        def run_cmd(argv, **k):
            return FakeProc(1 if argv[0] == "gh" else 0, "v20.1.0")
        c = by_id(doctor.run(None, which=lambda n: "/bin/" + n, run_cmd=run_cmd))["gh.auth"]
        self.assertEqual(c.level, "FAIL")

    def test_node_version_parsing(self):
        def with_out(out):
            return by_id(doctor.run(None, which=lambda n: "/bin/" + n,
                                    run_cmd=lambda a, **k: FakeProc(0, out)))["tool.node"].level
        self.assertEqual(with_out("v20.11.1\n"), "PASS")
        self.assertEqual(with_out("v18.19.0\n"), "FAIL")
        self.assertEqual(with_out("banana"), "FAIL")

    def _sandbox(self, platform, present):
        return by_id(doctor.run(None, which=lambda n: "/bin/" + n if n in present else None,
                                run_cmd=ok_run, platform=platform))["sandbox.deps"]

    def test_sandbox_deps_linux_pass_when_both_present(self):
        c = self._sandbox("linux", {"bwrap", "socat"})
        self.assertEqual(c.level, "PASS")

    def test_sandbox_deps_linux_fail_names_each_missing(self):
        c = self._sandbox("linux", {"socat"})
        self.assertEqual(c.level, "FAIL")
        self.assertIn("bubblewrap (bwrap)", c.message)
        self.assertNotIn("socat", c.message)
        self.assertIn("bubblewrap", c.fix)
        c = self._sandbox("linux", set())
        self.assertIn("bubblewrap (bwrap)", c.message)
        self.assertIn("socat", c.message)
        self.assertIn("apt-get install -y bubblewrap socat", c.fix)
        self.assertIn("dnf install -y bubblewrap socat", c.fix)

    def test_sandbox_deps_macos_needs_sandbox_exec(self):
        self.assertEqual(self._sandbox("darwin", {"sandbox-exec"}).level, "PASS")
        self.assertEqual(self._sandbox("darwin", set()).level, "FAIL")

    def test_sandbox_deps_unsupported_platform_fails(self):
        c = self._sandbox("win32", {"bwrap", "socat"})
        self.assertEqual(c.level, "FAIL")
        self.assertIn("WSL2", c.fix)

    def test_sandbox_deps_default_platform_is_sys_platform(self):
        import sys
        ids = by_id(doctor.run(None, which=lambda n: "/bin/" + n, run_cmd=ok_run))
        expect = "PASS" if sys.platform.startswith(("linux", "darwin")) else "FAIL"
        self.assertEqual(ids["sandbox.deps"].level, expect)

    def test_jev_configured_passes_with_npx(self):
        c = by_id(doctor.run(None, which=lambda n: "/bin/" + n, run_cmd=ok_run))["jev.configured"]
        self.assertEqual(c.level, "PASS")


if __name__ == "__main__":
    unittest.main()
