"""Faz 5: self-hosting end-to-end lifecycle and v2.0.0 acceptance certification.

Every hook call goes through the exact `hooks/hooks.json` command line (`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"
hook <event>`) of a self-hosted plugin copy, so the activated wiring itself is under test. Providers are local fakes
(`agy` / `gh` on PATH); nothing touches the network. Run with: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json, os, re, shutil, subprocess, sys, tempfile, time, unittest  # noqa: E401
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from harness_lib import state as state_mod  # noqa: E402

SID = "00000000-0000-4000-8000-0000000000e2"
GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}
HOOK_EVENTS = {"SessionStart": "session-start", "PreToolUse": "pre-tool", "PostToolUse": "post-tool", "PostToolUseFailure": "post-tool-failure", "Stop": "stop"}
FAKE_AGY = """#!{exe}
import os, sys
if "--help" in sys.argv:
    print("usage: agy [--model M] [--settings JSON] [--effort E] --print=PROMPT"); sys.exit(0)
with open(os.environ["E2E_AGY_LOG"], "a", encoding="utf-8") as fh:
    fh.write(" ".join(a for a in sys.argv[1:] if not a.startswith("--print")) + "\\n")
sys.stdout.write(open(os.environ["E2E_AGY_REPLY"], encoding="utf-8").read())
"""
FAKE_GH = """#!{exe}
import sys
if sys.argv[1:3] == ["pr", "create"]:
    print("https://github.com/o/r/pull/9")
"""
SEED_RULES = "\n".join((
    "- [AGR-001] [review] Legacy stale rule with zero hits across six merges.",
    "- [AGR-002] [review] Keep helper calls aligned with `scripts/legacy_probe.py`.",
    "- [AGR-003] [review] Validate every hook payload at the adapter boundary.",
))


def _verdict(verdict: str = "PASS", crit: int = 0) -> str:
    findings = [{"id": "F1", "severity": "Critical", "file": "scripts/harness_lib/e2e_probe.py", "line": 1, "message": "probe defect", "ruleId": "AGR-003"}] if crit else []
    return "Review notes\nVERDICT_JSON: " + json.dumps({"verdict": verdict, "criticalCount": crit, "importantCount": 0, "summary": "e2e", "findings": findings})


class _SelfHostCase(unittest.TestCase):
    """A self-hosted copy of this plugin (root on `main` + bare origin) with a `.worktrees/feat-e2e` linked worktree."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ach-e2e-")
        self.tmp = Path(os.path.realpath(self._tmp.name))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("HARNESS_", "GIT_CONFIG_", "CLAUDE_")) and k not in ("GH_REPO", "GH_HOST", "OPENROUTER_API_KEY")}
        self.env.update(GIT_ENV)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in (("agy", FAKE_AGY), ("gh", FAKE_GH)):
            (self.bin / name).write_text(body.format(exe=sys.executable), encoding="utf-8")
            (self.bin / name).chmod(0o755)
        self.agy_log, self.agy_reply = self.tmp / "agy.log", self.tmp / "agy-reply.txt"
        self.env.update({"PATH": f"{self.bin}{os.pathsep}{self.env.get('PATH', '')}", "E2E_AGY_LOG": str(self.agy_log), "E2E_AGY_REPLY": str(self.agy_reply)})
        self.root = self.tmp / "alps-cc-harness"
        tracked = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z"], capture_output=True, text=True, check=True).stdout.split("\0")
        for rel in filter(None, tracked):
            src = REPO_ROOT / rel
            if src.is_file():
                (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, self.root / rel)
        bare = self.tmp / "origin.git"
        self.git(self.tmp, "init", "-q", "--bare", "-b", "main", str(bare))
        self.git(self.root, "init", "-q", "-b", "main")
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-q", "-m", "chore: seed self-hosted plugin")
        self.git(self.root, "remote", "add", "origin", str(bare))
        fix = subprocess.run([sys.executable, str(self.root / "scripts" / "harness.py"), "doctor", "--fix", "--only", "gitignore"], cwd=str(self.root), capture_output=True, text=True, env=self.env)
        self.assertIn("/AGENTS.md", (self.root / ".gitignore").read_text(encoding="utf-8"), fix.stdout)
        self.git(self.root, "commit", "-q", "-am", "chore: ignore self-hosted root AGENTS.md")
        self.git(self.root, "push", "-q", "-u", "origin", "main")
        (self.root / "AGENTS.md").write_text(state_mod.render_agents_md("# AGENTS.md\n\n## Proje Temel Kuralları\n- Preserve this team rule untouched.", SEED_RULES), encoding="utf-8")
        self.wt = self.root / ".worktrees" / "feat-e2e"
        self.git(self.root, "worktree", "add", "-q", "-b", "feat/e2e", str(self.wt), "main")
        self.hooks = json.loads((self.wt / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, cwd: Path, *args: str) -> str:
        res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(res.returncode, 0, f"git {' '.join(args)}: {res.stderr}")
        return res.stdout.strip()

    def cli(self, *args: str, cwd: "Path | None" = None, rc: "int | None" = 0) -> str:
        res = subprocess.run([sys.executable, str(self.wt / "scripts" / "harness.py"), *args], cwd=str(cwd or self.wt), capture_output=True, text=True, env=self.env)
        if rc is not None:
            self.assertEqual(res.returncode, rc, f"harness {' '.join(args)} -> {res.returncode}\n{res.stdout}\n{res.stderr}")
        return res.stdout

    def hook(self, event: str, cwd: "Path | None" = None, **payload: object) -> dict:
        """Run the activated hooks.json command for `event` exactly as Claude Code would (sh -c, stdin JSON)."""
        cwd = cwd or self.wt
        cmds = [h["command"] for grp in self.hooks[event] for h in grp["hooks"]]
        self.assertEqual(len(cmds), 1)
        body = json.dumps({"session_id": SID, "transcript_path": "<t>", "cwd": str(cwd), "permission_mode": "default", "hook_event_name": event, **payload})
        res = subprocess.run(["/bin/sh", "-c", cmds[0]], cwd=str(cwd), input=body, capture_output=True, text=True,
                             env={**self.env, "CLAUDE_PLUGIN_ROOT": str(self.wt), "CLAUDE_PROJECT_DIR": str(cwd)})
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout or "{}")

    def pre(self, tool: str, tool_input: dict, cwd: "Path | None" = None) -> dict:
        return self.hook("PreToolUse", cwd=cwd, tool_name=tool, tool_use_id="toolu_e2e", tool_input=tool_input)

    @staticmethod
    def hso(out: dict) -> dict:
        return out.get("hookSpecificOutput") or {}

    def state(self, name: str, branch: str = "feat-e2e") -> dict:
        return state_mod.read_json_file(self.root / ".harness" / "state" / branch / name) or {}

    def metrics(self, kind: str) -> list:
        return [m for m in state_mod.read_metrics(self.root) if m.get("kind") == kind]


class ActivationManifestTest(unittest.TestCase):
    """Görev 1: v2 engine wired into every Claude Code event; the v1 bash/daemon tree and its CI are gone."""

    def test_hooks_mcp_ci_and_v1_tree_removal(self) -> None:
        hooks = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(set(hooks), set(HOOK_EVENTS))
        for event, arg in HOOK_EVENTS.items():
            cmds = [h["command"] for grp in hooks[event] for h in grp["hooks"]]
            self.assertEqual(cmds, [f'python3 "${{CLAUDE_PLUGIN_ROOT}}/scripts/harness.py" hook {arg}'], event)
        matcher = hooks["PreToolUse"][0]["matcher"]
        for tool in ("Bash", "Read", "Grep", "Write", "Edit", "MultiEdit", "NotebookEdit", "Agent", "Workflow"):
            self.assertRegex(tool, f"^(?:{matcher})$")
        self.assertNotRegex("mcp__plugin_x_y__z", f"^(?:{matcher})$")
        servers = json.loads((REPO_ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        self.assertNotIn("graphify", servers)
        self.assertEqual(servers["alps-jev"], {"command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/scripts/run-jev-mcp.py"]})
        for gone in ("sidecars", "scripts/hooks", "scripts/lib"):
            self.assertFalse((REPO_ROOT / gone).exists(), gone)
        self.assertEqual(sorted(REPO_ROOT.glob("scripts/*.sh")) + sorted(REPO_ROOT.glob("tests/*.sh")), [])
        ci = (REPO_ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        self.assertNotIn("shellcheck", ci)
        self.assertNotIn("run-all.sh", ci)
        self.assertEqual(re.findall(r"^  ([\w-]+):$", ci.split("\njobs:\n", 1)[1], flags=re.M), ["test", "test-macos"], "CI job-set contract {test, test-macos}")
        self.assertEqual(ci.count("python3 -m unittest discover -s tests -v"), 2)


class SelfHostingLifecycleTest(_SelfHostCase):
    """Görev 2: one continuous self-development lifecycle through the activated hooks and the CLI."""

    def test_full_lifecycle_from_bootstrap_to_evolve_rollback(self) -> None:
        # 1. Bootstrap: AGENTS.md doctor fix, SessionStart installs the ref lock, doctor turns OK (placeholder key, see CHANGELOG).
        (self.root / ".harness").mkdir(exist_ok=True)
        (self.root / ".harness" / "secrets.env").write_text("OPENROUTER_API_KEY=dummy\n", encoding="utf-8")
        self.cli("doctor", "--fix", "--only", "agents-md", rc=None)
        self.assertIn("Preserve this team rule untouched.", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        ss = self.hook("SessionStart", source="startup", model="claude-sonnet-5-5")
        self.assertIn("branch=feat/e2e", ss["systemMessage"])
        self.assertIn(f"cli=python3 {self.wt / 'scripts' / 'harness.py'}", self.hso(ss)["additionalContext"])
        self.assertTrue(state_mod.is_reference_transaction_installed(self.root))
        self.assertTrue(self.cli("doctor").startswith("OK doctor"))
        for idx in range(5):  # merge history so evolve can judge rule staleness (zero hits across six merges)
            state_mod.append_metric(self.root, "lifecycle_closed", {"branch": f"old-{idx}", "mode": "local", "escapeCount": 0})

        # 2. JIT platform contract once per conversation; denied calls never consume it.
        self.assertEqual(self.hso(self.pre("Write", {"file_path": str(self.root / ".harness" / "config.json"), "content": "{}"}))["permissionDecision"], "deny")
        jit = self.hso(self.pre("Write", {"file_path": str(self.wt / "src" / "App.cs"), "content": "class A {}"}))
        self.assertIn("[JIT:dotnet]", jit["additionalContext"])
        self.assertEqual(self.pre("Write", {"file_path": str(self.wt / "src" / "B.cs"), "content": "class B {}"}), {})

        # 3. autoQuiet wraps test runners once; the wrapped second pass is not re-wrapped.
        quiet = self.hso(self.pre("Bash", {"command": "pytest -q", "description": "Run tests"}))
        self.assertEqual((quiet["permissionDecision"], quiet["permissionDecisionReason"]), ("allow", "auto-quiet"))
        self.assertTrue(quiet["updatedInput"]["command"].endswith("quiet test -- pytest -q"))
        self.assertEqual(self.pre("Bash", {"command": quiet["updatedInput"]["command"]}), {})

        # 4. HARNESS_EVOLVED sha256 lock and ref-movement barriers (hook level and the git reference-transaction hook).
        agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        lock = self.pre("Edit", {"file_path": str(self.root / "AGENTS.md"), "old_string": "AGR-001", "new_string": "AGR-009"})
        self.assertIn("sha256-locked", self.hso(lock)["permissionDecisionReason"])
        user_edit = self.pre("Edit", {"file_path": str(self.root / "AGENTS.md"), "old_string": "Preserve this team rule", "new_string": "Keep this team rule"})
        self.assertIn("on protected branch 'main'", self.hso(user_edit)["permissionDecisionReason"])
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), agents, "hooks decide, they never write")
        for cmd in ("git push origin HEAD:main", "git update-ref refs/heads/main HEAD", "git -c core.hooksPath=/dev/null commit -m x"):
            self.assertEqual(self.hso(self.pre("Bash", {"command": cmd}))["permissionDecision"], "deny", cmd)
        orphan = self.git(self.root, "commit-tree", "-m", "orphan", self.git(self.root, "rev-parse", "HEAD^{tree}"))
        res = subprocess.run(["git", "-C", str(self.root), "update-ref", "refs/heads/main", orphan], capture_output=True, text=True, env=self.env)
        self.assertNotEqual(res.returncode, 0, "reference-transaction must reject a non fast-forward main move")

        # 5. Feature work in the worktree; review rounds are parametric (1/2/3) and the provider chain locks mid-cycle.
        (self.wt / "scripts" / "harness_lib" / "e2e_probe.py").write_text("def probe() -> int:\n    return 1\n", encoding="utf-8")
        self.git(self.wt, "add", "-A")
        self.git(self.wt, "commit", "-q", "-m", "feat: add e2e probe")
        self.cli("track", "--class", "small_change")
        self.agy_reply.write_text(_verdict("FAIL", crit=1), encoding="utf-8")
        for cap in (1, 2, 3):
            self.cli("review", "--kind", "pre-pr", "--reset-rounds")
            for rnd in range(1, cap + 1):
                out = self.cli("review", "--kind", "pre-pr", *(["--max-rounds", str(cap)] if rnd == 1 else []), rc=43 if rnd == cap else 1)
                self.assertIn(f"round={rnd}/{cap} verdict=FAIL", out)
                if rnd == 1 and cap == 3:
                    for flag, what in ((("--effort", "low"), "effort"), (("--provider", "openrouter"), "providers"), (("--max-rounds", "5"), "max-rounds")):
                        self.assertIn(f"{what}-locked-mid-cycle:use-reset-rounds", self.cli("review", "--kind", "pre-pr", *flag, rc=1))
            rounds = self.state("review-rounds-pre-pr.json")
            self.assertEqual((rounds["maxRoundsLocked"], rounds["currentRound"]), (cap, cap))
            self.assertEqual([p["provider"] for p in rounds["providersLocked"]], ["agy_cli", "openrouter"])
        self.assertEqual(len(self.agy_log.read_text(encoding="utf-8").splitlines()), 6)
        self.assertEqual(self.hso(self.pre("Bash", {"command": f"python3 {self.wt / 'scripts' / 'harness.py'} review --kind pre-pr --reset-rounds"}))["permissionDecision"], "ask")

        # 6. pre-pr-run: review PASS stamps, mutation needs the LLM report, then every gate is green.
        self.cli("review", "--kind", "pre-pr", "--reset-rounds")
        self.agy_reply.write_text(_verdict(), encoding="utf-8")
        self.assertIn("missing-or-stale-mutation-stamp", self.cli("pre-pr-run", rc=1))
        report = self.root / ".harness" / "llm-mutation.json"
        report.write_text(json.dumps({"killed": 9, "survived": [{"file": "scripts/harness_lib/e2e_probe.py", "line": 2, "mutator": "return"}]}), encoding="utf-8")
        self.assertIn("stamped=True", self.cli("mutation", "--auto-stamp", "--llm-report", str(report)))
        self.assertTrue(self.cli("pre-pr-run").startswith("OK pre-pr-run all-gates-passed (branch=feat/e2e track=small_change"))
        self.assertEqual(self.hso(self.pre("Bash", {"command": "gh pr create --fill", "run_in_background": True}))["permissionDecision"], "deny")

        # 7. Remote PR: gh pr create -> pr-audit-pending; Stop blocks at most twice; clear-pr-audit records escaped dims.
        self.assertEqual(self.pre("Bash", {"command": "gh pr create --fill"}), {})
        self.assertEqual(self.state("pr-create-intent.json")["mode"], "remote")
        resp = {"stdout": "https://github.com/o/r/pull/9\n", "stderr": "", "interrupted": False, "isImage": False, "noOutputExpected": False}
        self.assertEqual(self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "gh pr create --fill"}, tool_response=resp), {})
        self.assertEqual(self.state("pr-audit-pending.json")["prUrl"], "https://github.com/o/r/pull/9")
        stop = {"stop_hook_active": False, "last_assistant_message": "done"}
        self.assertEqual(self.hook("Stop", **stop)["decision"], "block")
        self.assertEqual(self.hook("Stop", **{**stop, "stop_hook_active": True})["decision"], "block")
        self.assertEqual(self.hook("Stop", **{**stop, "stop_hook_active": True}), {})
        self.assertIn("invalid-dimension:d9", self.cli("clear-pr-audit", "--dimensions", "d9", rc=1))
        self.assertIn("cleared branch=feat/e2e escapedDims=d2", self.cli("clear-pr-audit", "--dimensions", "d2"))
        self.assertFalse((self.root / ".harness" / "state" / "feat-e2e" / "pr-audit-pending.json").exists())

        # 8. Local --ff-only merge: pinned to the stamped head, pending audit, Stop lock, clear closes the lifecycle.
        head = self.git(self.wt, "rev-parse", "HEAD")
        pinned = self.hso(self.pre("Bash", {"command": "git merge --ff-only feat/e2e"}, cwd=self.root))["updatedInput"]["command"]
        self.assertEqual(pinned, f"git merge --ff-only {head}")
        self.git(self.root, "merge", "-q", "--ff-only", head)
        resp = {"stdout": "Fast-forward", "stderr": "", "interrupted": False, "isImage": False, "noOutputExpected": False}
        self.assertEqual(self.hook("PostToolUse", cwd=self.root, tool_name="Bash", tool_input={"command": pinned}, tool_response=resp), {})
        self.assertEqual((self.state("pr-audit-pending.json")["mode"], self.state("pr-lifecycle.json")["status"]), ("local", "open"))
        self.assertEqual(self.hook("Stop", cwd=self.root, **stop)["decision"], "block")
        self.assertIn("escapedDims=d6", self.cli("clear-pr-audit", "--dimensions", "d6", "--branch", "feat/e2e", cwd=self.root))
        self.assertEqual(self.hook("Stop", cwd=self.root, **stop), {})
        self.assertEqual(self.state("pr-lifecycle.json")["status"], "closed")
        closed = [m for m in self.metrics("lifecycle_closed") if m.get("branch") == "feat/e2e"]
        self.assertEqual((len(closed), closed[0]["nanoFileCount"]), (1, 1))
        self.assertEqual({tuple(m["escapedDimensions"]) for m in self.metrics("escapeCount")}, {("d2",), ("d6",)})
        ratchet = (state_mod.read_json_file(self.root / ".harness" / "config.json") or {})["review"]["prAuditorFullDimensions"]
        self.assertTrue({2, 6} <= set(ratchet), f"escaped dimensions ratchet into full audits: {ratchet}")

        # 9. evolve: rule additions/removals, AGENTS.md ratchet via commit, then --rollback restores the original block.
        self.assertIn("triggered", self.cli("--json", "evolve", "--check", cwd=self.root))
        prop = json.loads(self.cli("--json", "evolve", "--propose", cwd=self.root))["data"]
        agents_prop = next(p for p in prop["proposals"] if p["target"] == "AGENTS.md")
        self.assertTrue(agents_prop["addedRules"])
        self.assertTrue({"AGR-001", "AGR-002"} <= {r["ruleId"] for r in agents_prop["removedRules"]})
        main_before = self.git(self.root, "rev-parse", "HEAD")
        applied = json.loads(self.cli("--json", "evolve", "--apply", agents_prop["proposalId"], cwd=self.root))["data"]
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), main_before, "self-hosted /AGENTS.md is git-ignored: evolve never commits on main")
        evolved = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue("Preserve this team rule untouched." in evolved and "AGR-003" in evolved and "AGR-001" not in evolved)
        self.assertTrue(self.cli("doctor", cwd=self.root).startswith("OK doctor"))
        self.cli("evolve", "--rollback", applied["evolutionId"], cwd=self.root)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), agents)
        self.assertEqual(self.git(self.root, "status", "--porcelain"), "")


_AUDIT: dict = {"on": False, "writes": []}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_PATH_EVENTS = ("os.rename", "os.replace", "os.remove", "os.rmdir", "os.mkdir", "os.symlink", "os.link", "os.truncate", "os.chmod", "os.utime", "shutil.rmtree", "shutil.move", "shutil.copyfile")


def _audit_hook(event: str, args: tuple) -> None:
    if not _AUDIT["on"]:
        return
    paths: list = []
    if event == "open" and len(args) >= 3 and isinstance(args[0], (str, bytes, os.PathLike)):
        mode, flags = args[1], args[2]
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (mode is None and isinstance(flags, int) and flags & _WRITE_FLAGS):
            paths.append(args[0])
    elif event in _PATH_EVENTS:
        paths.extend(a for a in args[:2] if isinstance(a, (str, bytes, os.PathLike)))
    _AUDIT["writes"].extend((event, os.fsdecode(p)) for p in paths)


class AcceptanceCertificationTest(_SelfHostCase):
    """Görev 3: AGY SPEC §11 adapted to Claude Code; numbers are recorded in CHANGELOG 2.0.0."""

    def test_spec_11_budgets_scope_and_daemonless_latency(self) -> None:
        from harness_lib import dispatch_command, doctor as doctor_mod, hooks as hooks_mod  # noqa: PLC0415
        manifest = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "2.1.0")
        self.assertIn("## 2.1.0", (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertLessEqual(len((REPO_ROOT / "rules" / "AGENTS.md").read_bytes()), 3072)
        plan = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "harness.py"), "validate-plan", "--plan", "PLAN.md", "--check-assets"], cwd=str(REPO_ROOT), capture_output=True, text=True, env=self.env)
        self.assertTrue(plan.stdout.startswith("OK validate-plan"), plan.stdout + plan.stderr)
        tracked = [REPO_ROOT / p for p in subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.splitlines()]
        line_counts = {p.relative_to(REPO_ROOT).as_posix(): len(p.read_bytes().splitlines()) for p in tracked if p.is_file()}
        self.assertLessEqual(sum(line_counts.values()), 17500)
        prod_py = {k: v for k, v in line_counts.items() if k.startswith("scripts/") and k.endswith(".py")}
        self.assertTrue(prod_py)
        self.assertEqual([k for k, v in prod_py.items() if v < 35], [], "nanoFileCount must be 0 in production code")

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            from test_review_mcp_and_ops import _bloated_jev_tools, _load_launcher  # noqa: PLC0415
        finally:
            sys.path.pop(0)
        listed = _load_launcher().compress_tools_list_response({"jsonrpc": "2.0", "id": 1, "result": {"tools": _bloated_jev_tools()}})
        self.assertLessEqual(len(json.dumps(listed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), 3500)

        (self.root / ".harness").mkdir(exist_ok=True)
        (self.root / ".harness" / "secrets.env").write_text("OPENROUTER_API_KEY=dummy\n", encoding="utf-8")
        sys.addaudithook(_audit_hook)
        _AUDIT.update(on=True, writes=[])
        timings: list = []
        try:
            ctx = state_mod.build_context(plugin_root=self.wt, cwd=self.wt, env={})
            self.assertEqual(ctx.scope_mode, "self_host_worktree")

            def call(event: str, **payload: object) -> dict:
                body = {"session_id": SID, "cwd": str(self.wt), "hook_event_name": event, **payload}
                t0 = time.perf_counter()
                res = hooks_mod.cmd_hook(type("A", (), {"event": HOOK_EVENTS[event], "hook_payload": body})(), ctx)
                timings.append((event, (time.perf_counter() - t0) * 1000.0))
                self.assertTrue(res.ok, res.summary)
                return json.loads(res.raw_stdout)

            call("SessionStart", source="startup")
            for idx in range(20):
                for tool, tin in (("Bash", {"command": f"git status && pytest -q tests/t{idx}.py"}), ("Write", {"file_path": str(self.wt / "src" / f"m{idx}.py"), "content": "x = 1\n"}),
                                  ("Read", {"file_path": str(self.wt / "README.md")}), ("Bash", {"command": "git push origin HEAD:main"})):
                    call("PreToolUse", tool_name=tool, tool_input=tin)
            call("PostToolUse", tool_name="Bash", tool_input={"command": "npm ci"}, tool_response={"stdout": "added 1 package\n" * 40, "stderr": ""})
            call("Stop", stop_hook_active=False)
            budget = doctor_mod.compute_fixed_context_budget(ctx)
            doc = dispatch_command("doctor", type("D", (), {"fix": False, "dry_run": False, "yes": False, "only": None, "json": False})(), ctx)
        finally:
            _AUDIT["on"] = False
        outside = sorted({p for _, p in _AUDIT["writes"] if p != os.devnull and not os.path.realpath(p).startswith(str(self.tmp) + os.sep)})
        self.assertEqual(outside, [], "no writes outside the project")
        self.assertTrue(_AUDIT["writes"], "the audit hook observed the run")
        self.assertLess(budget["estimatedTokens"], 8000)
        self.assertEqual(doc.data["fixedContextBudget"]["estimatedTokens"], budget["estimatedTokens"])
        pre = sorted(ms for ev, ms in timings if ev == "PreToolUse")
        p95 = pre[max(0, int(round(0.95 * len(pre))) - 1)]
        self.assertEqual(len(pre), 80)
        self.assertLessEqual(p95, 100.0, f"PreToolUse p95={p95:.1f} ms (daemonless, in-process handler)")


if __name__ == "__main__":
    unittest.main()
