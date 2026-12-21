"""Faz 0 unit tests: live Claude Code hook golden fixtures, frozen contracts, stamps and plan engine.

Run with: python3 -m unittest discover -s tests -v   (stdlib only)
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "scripts" / "harness.py"
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

# ---------------------------------------------------------------------------
# Görev 1 — live Go/No-Go matrix recorded with a throwaway probe plugin against
# Claude Code 2.1.353 on 2026-12-21. Payloads are sanitized: absolute paths are
# replaced with <project>/<plugin_root>, ids with fixed placeholders.
# ---------------------------------------------------------------------------

_COMMON = {
    "session_id": "00000000-0000-4000-8000-000000000000",
    "transcript_path": "<home>/.claude/projects/<slug>/<session>.jsonl",
    "cwd": "<project>",
    "permission_mode": "default",
    "effort": {"level": "medium"},
    "model": "<model-id>",
    "context_window": {"context_window_size": 1000000},
}


def _evt(name: str, **extra: object) -> dict:
    payload = copy.deepcopy(_COMMON)
    payload["hook_event_name"] = name
    payload.update(extra)
    return payload


GOLDEN_RUNTIME_FIXTURES: dict = {
    "claudeCodeVersion": "2.1.353",
    "hookEnv": {
        "CLAUDE_PLUGIN_ROOT": "<plugin_root>",
        "CLAUDE_PROJECT_DIR": "<project>",
        # Lives outside the project tree; the harness must never write there.
        "CLAUDE_PLUGIN_DATA": "<home>/.claude/plugins/data/<plugin>-inline",
        "processCwd": "<project>",
    },
    "inputs": {
        "SessionStart": {
            "session_id": _COMMON["session_id"], "transcript_path": _COMMON["transcript_path"],
            "cwd": "<project>", "hook_event_name": "SessionStart", "source": "startup",
        },
        "PreToolUse.Bash": _evt(
            "PreToolUse", tool_name="Bash", tool_use_id="toolu_fixture_1",
            tool_input={"command": "echo ORIGINAL", "description": "Echo ORIGINAL"},
        ),
        "PreToolUse.Read": _evt(
            "PreToolUse", tool_name="Read", tool_use_id="toolu_fixture_2",
            tool_input={"file_path": "<project>/sample.txt"},
        ),
        "PreToolUse.Write": _evt(
            "PreToolUse", tool_name="Write", tool_use_id="toolu_fixture_3",
            tool_input={"file_path": "<project>/denied.txt", "content": "x"},
        ),
        "PreToolUse.Agent": _evt(
            "PreToolUse", tool_name="Agent", tool_use_id="toolu_fixture_4",
            tool_input={
                "description": "Reply with PONG", "prompt": "Reply with the word PONG and nothing else.",
                "subagent_type": "general-purpose", "model": "sonnet", "run_in_background": False,
            },
        ),
        "PostToolUse.Bash": _evt(
            "PostToolUse", tool_name="Bash", tool_use_id="toolu_fixture_1", duration_ms=23,
            tool_input={"command": "echo REWRITTEN", "description": "Echo ORIGINAL"},
            tool_response={"stdout": "REWRITTEN", "stderr": "", "interrupted": False, "isImage": False, "noOutputExpected": False},
        ),
        "PostToolUseFailure.Bash": _evt(
            "PostToolUseFailure", tool_name="Bash", tool_use_id="toolu_fixture_5", duration_ms=8,
            tool_input={"command": "ls /nonexistent-dir-xyz", "description": "List a nonexistent directory"},
            error="Exit code 2\nls: cannot access '/nonexistent-dir-xyz': No such file or directory",
            is_interrupt=False,
        ),
        "Stop.first": _evt("Stop", stop_hook_active=False, last_assistant_message="<text>", background_tasks=[], session_crons=[]),
        "Stop.reentry": _evt("Stop", stop_hook_active=True, last_assistant_message="STOPBLOCKED", background_tasks=[], session_crons=[]),
    },
    # Envelopes Claude Code accepted, with the observed effect.
    "acceptedOutputs": {
        "PreToolUse.updatedInput.Bash": {
            "envelope": {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                                "updatedInput": {"command": "echo REWRITTEN", "description": "Echo ORIGINAL"}}},
            "observed": "tool ran the rewritten command; PostToolUse.tool_input shows the rewrite",
        },
        "PreToolUse.updatedInput.Agent": {
            "envelope": {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                                "updatedInput": {"model": "haiku", "prompt": "[EFFORT_PROFILE: LOW] ..."}}},
            "observed": "sub-agent ran with the rewritten model and prompt",
        },
        "PreToolUse.additionalContext.Read": {
            "envelope": {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "PROBE_JIT: ..."}},
            "observed": "model could quote the injected context",
        },
        "PreToolUse.deny": {
            "envelope": {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                "permissionDecisionReason": "PROBE_DENY Run: python3 cli quiet"}},
            "observed": "tool blocked; reason shown verbatim to the model",
        },
        "SessionStart.split": {
            "envelope": {"systemMessage": "PROBE_SYS_ONLY_FOR_USER",
                         "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "PROBE_CTX: ..."}},
            "observed": "systemMessage reaches the user only; additionalContext reaches the model only",
        },
        "Stop.block": {
            "envelope": {"decision": "block", "reason": "PROBE_STOP: ..."},
            "observed": "turn continued once; second Stop carried stop_hook_active=true",
        },
        "PostToolUse.updatedToolOutput.object": {
            "envelope": {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                "updatedToolOutput": {"stdout": "POSTOVERRIDE", "stderr": "", "interrupted": False,
                                                                      "isImage": False, "noOutputExpected": False}}},
            "observed": "model saw the replaced stdout",
        },
    },
    "rejectedOutputs": {
        "PostToolUse.updatedToolOutput.string": "updatedToolOutput must match the tool's output shape; a plain string is ignored",
    },
    "failureSemantics": {
        "hookExitNonZero": "fail-open (non-blocking error, tool still runs)",
        "hookTimeout": "fail-open (hook cancelled, tool still runs)",
        "postToolUseFiresOn": "success only; failures fire PostToolUseFailure with error='Exit code N\\n...'",
    },
}

# Go/No-Go matrix (PLAN.md Faz 0 Görev 1, items 1..9) and the mode each result selects.
GO_NO_GO_MATRIX: dict = {
    1: {"surface": "PreToolUse updatedInput (Bash)", "result": "PASS", "mode": "autoQuiet rewrites via updatedInput"},
    2: {"surface": "PreToolUse additionalContext (Read|Write|Edit)", "result": "PASS", "mode": "JIT platform contract via additionalContext"},
    3: {"surface": "SessionStart systemMessage vs additionalContext", "result": "PASS", "mode": "user banner + <=120 token model context"},
    4: {"surface": "Stop decision=block + stop_hook_active", "result": "PASS", "mode": "pending pr-audit blocks Stop, <=2 retries"},
    5: {"surface": "PostToolUse success detection + updatedToolOutput(object)", "result": "PASS", "mode": "success-only PostToolUse; failures via PostToolUseFailure"},
    6: {"surface": "non-zero exit / timeout", "result": "FAIL_OPEN", "mode": "watchdog < hook timeout, always exit 0 with deny envelope"},
    7: {"surface": "Agent updatedInput model/prompt", "result": "PASS", "mode": "model/effort lock kept from v1"},
    8: {"surface": "openrouter nemotron free VERDICT_JSON; agy -p", "result": "BLOCKED", "mode": "openrouter key expired (401); agy not installed -> ready=False"},
    9: {"surface": "plugin env + scope root", "result": "PASS", "mode": "scope from CLAUDE_PLUGIN_ROOT + CLAUDE_PROJECT_DIR; CLAUDE_PLUGIN_DATA unused"},
}

RUNTIME_CAPABILITIES: dict = {
    "schemaVersion": 1,
    "verifiedAt": "2026-12-21T07:08:00Z",
    "claudeCodeVersion": GOLDEN_RUNTIME_FIXTURES["claudeCodeVersion"],
    "agyCliSupported": False,
    "openrouterReachable": False,
    "toolNames": ["Bash", "Read", "Write", "Edit", "Agent", "Workflow"],
    "preToolUpdatedInput": True,
    "preToolAdditionalContext": True,
    "sessionStartSplit": True,
    "stopBlock": True,
    "postToolUpdatedOutputObject": True,
    "hookFailOpen": True,
}


class GoldenRuntimeFixtureTest(unittest.TestCase):
    """Görev 1: the recorded Claude Code hook contract stays internally consistent."""

    def test_every_tool_event_carries_common_keys(self) -> None:
        for name, payload in GOLDEN_RUNTIME_FIXTURES["inputs"].items():
            if name == "SessionStart":
                continue
            for key in ("session_id", "cwd", "hook_event_name", "permission_mode", "model", "transcript_path"):
                self.assertIn(key, payload, f"{name} missing {key}")

    def test_pretooluse_inputs_have_tool_name_input_and_id(self) -> None:
        for name, payload in GOLDEN_RUNTIME_FIXTURES["inputs"].items():
            if name.startswith("PreToolUse."):
                self.assertEqual(payload["tool_name"], name.split(".", 1)[1])
                self.assertIsInstance(payload["tool_input"], dict)
                self.assertTrue(payload["tool_use_id"].startswith("toolu_"))

    def test_post_tool_use_response_has_no_exit_code(self) -> None:
        resp = GOLDEN_RUNTIME_FIXTURES["inputs"]["PostToolUse.Bash"]["tool_response"]
        self.assertEqual(set(resp), {"stdout", "stderr", "interrupted", "isImage", "noOutputExpected"})
        fail = GOLDEN_RUNTIME_FIXTURES["inputs"]["PostToolUseFailure.Bash"]
        self.assertRegex(fail["error"], r"^Exit code \d+\n")
        self.assertFalse(fail["is_interrupt"])

    def test_stop_reentry_flag(self) -> None:
        self.assertFalse(GOLDEN_RUNTIME_FIXTURES["inputs"]["Stop.first"]["stop_hook_active"])
        self.assertTrue(GOLDEN_RUNTIME_FIXTURES["inputs"]["Stop.reentry"]["stop_hook_active"])

    def test_accepted_envelopes_are_json_serializable_and_well_formed(self) -> None:
        for name, spec in GOLDEN_RUNTIME_FIXTURES["acceptedOutputs"].items():
            env = json.loads(json.dumps(spec["envelope"]))
            hso = env.get("hookSpecificOutput")
            if hso is not None:
                self.assertEqual(hso["hookEventName"], name.split(".", 1)[0], name)
        deny = GOLDEN_RUNTIME_FIXTURES["acceptedOutputs"]["PreToolUse.deny"]["envelope"]["hookSpecificOutput"]
        self.assertEqual(deny["permissionDecision"], "deny")
        self.assertTrue(deny["permissionDecisionReason"])

    def test_updated_tool_output_must_be_object(self) -> None:
        upd = GOLDEN_RUNTIME_FIXTURES["acceptedOutputs"]["PostToolUse.updatedToolOutput.object"]["envelope"]
        self.assertIsInstance(upd["hookSpecificOutput"]["updatedToolOutput"], dict)
        self.assertIn("PostToolUse.updatedToolOutput.string", GOLDEN_RUNTIME_FIXTURES["rejectedOutputs"])

    def test_fixtures_are_sanitized(self) -> None:
        blob = json.dumps(GOLDEN_RUNTIME_FIXTURES)
        for leak in ("/tmp/", "/root/", "/home/", "@"):
            self.assertNotIn(leak, blob)

    def test_go_no_go_matrix_complete_and_capabilities_consistent(self) -> None:
        self.assertEqual(sorted(GO_NO_GO_MATRIX), list(range(1, 10)))
        self.assertEqual(GO_NO_GO_MATRIX[6]["result"], "FAIL_OPEN")
        self.assertTrue(RUNTIME_CAPABILITIES["hookFailOpen"])
        self.assertFalse(RUNTIME_CAPABILITIES["agyCliSupported"])
        self.assertEqual(GO_NO_GO_MATRIX[8]["result"] == "PASS", RUNTIME_CAPABILITIES["openrouterReachable"])


# ---------------------------------------------------------------------------
# Görev 3 — frozen contracts, config precedence, scope guard, ref lock, stamps, CLI router.
# Every git/CLI test runs inside a throwaway repository with isolated git config.
# ---------------------------------------------------------------------------

import harness_lib as hl  # noqa: E402
from harness_lib import config as config_mod, plan_guard as pg, state as state_mod, stamps as stamps_mod  # noqa: E402

_GIT_ENV_KEYS = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")


class _TempRepoCase(unittest.TestCase):
    """Base class: an isolated git repository on branch main with one commit."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve() / "proj"
        self.root.mkdir()
        gcfg = Path(self._tmp.name) / "gitconfig"
        gcfg.write_text("", encoding="utf-8")
        self._saved_env = {k: os.environ.get(k) for k in (*_GIT_ENV_KEYS, "CLAUDE_PROJECT_DIR")}
        os.environ.update({
            "GIT_CONFIG_GLOBAL": str(gcfg), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t.example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t.example.invalid",
        })
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        self.git("init", "-q", "-b", "main")
        self.write(".gitignore", ".harness/\n")
        self.write("app.py", "print('hi')\n")
        self.commit("init")

    def tearDown(self) -> None:
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        res = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True)
        if check and res.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {res.stderr}")
        return res

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def ctx(self, **env: str) -> "hl.HarnessContext":
        return state_mod.build_context(plugin_root=REPO_ROOT, cwd=self.root, env=env)

    def cli(self, *args: str, stdin: str = "", extra_env: dict | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), **(extra_env or {}))
        return subprocess.run([sys.executable, str(CLI), *args], input=stdin, capture_output=True, text=True, cwd=self.root, env=env, timeout=60)


class FrozenContractTest(unittest.TestCase):
    def test_commands_registry_matches_parser(self) -> None:
        import harness  # noqa: PLC0415
        parser = harness.build_arg_parser()
        sub = next(a for a in parser._actions if a.dest == "subcommand")
        self.assertEqual(set(sub.choices), set(hl.COMMANDS))
        self.assertEqual(len(hl.COMMANDS), 21)

    def test_claude_code_specific_contracts(self) -> None:
        self.assertEqual(hl.REVIEW_PROVIDERS, ("agy_cli", "openrouter"))
        self.assertFalse(hasattr(hl, "EXIT_AGENT_STEP_REQUIRED"))
        self.assertEqual((hl.EXIT_PROVIDER_UNAVAILABLE, hl.EXIT_CIRCUIT_BREAKER), (42, 43))
        self.assertEqual(sorted(hl.TOOL_NAMES.values()), sorted(RUNTIME_CAPABILITIES["toolNames"]))
        self.assertEqual(len(hl.STAMP_SCHEMAS), 11)
        self.assertNotIn("agent-step", hl.STAMP_SCHEMAS)

    def test_stamp_and_metric_validation(self) -> None:
        ok, _ = hl.validate_stamp_payload("track", {"class": "quick_fix", "confidence": 1, "maxNewFiles": 0, "maxNetLoc": 80, "timestamp": "t"})
        self.assertTrue(ok)
        self.assertFalse(hl.validate_stamp_payload("review-rounds-bogus", {"kind": "bogus"})[0])
        self.assertFalse(hl.validate_metric_payload("rule_hit", {"ruleId": "x"})[0])

    def test_jit_block_and_platform_detection(self) -> None:
        md = "x <!-- JIT_START:ios --> swift rules <!-- JIT_END:ios --> y"
        self.assertEqual(hl.extract_jit_block(md, "ios"), "swift rules")
        self.assertEqual(hl.detect_platform_for_path("App/View.swift"), "ios")
        self.assertIsNone(hl.detect_platform_for_path("README.md"))


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _cfg(self, env: dict | None = None, cli: dict | None = None, file_cfg: dict | None = None) -> dict:
        if file_cfg is not None:
            (self.root / ".harness").mkdir(exist_ok=True)
            (self.root / ".harness" / "config.json").write_text(json.dumps(file_cfg), encoding="utf-8")
        return config_mod.load_config(self.root, cli_overrides=cli, env=env or {})[0]

    def test_defaults_are_valid_and_cross_family(self) -> None:
        cfg = self._cfg()
        self.assertEqual(cfg["review"]["providers"], ["agy_cli", "openrouter"])
        self.assertEqual(cfg["budgets"]["quick_fix"], {"maxNewProdFiles": 0, "maxNetProdLoc": 80})
        self.assertIn("PLAN.md", cfg["budgets"]["budgetExcludeGlobs"])

    def test_v1_env_names_map_per_kind(self) -> None:
        cfg = self._cfg(env={"HARNESS_AGY_MODEL_PRE_PR": "gemini-x", "HARNESS_AGY_EFFORT_TDD": "high",
                             "HARNESS_OPENROUTER_MODEL_SPEC_PLAN": "vendor/model:free", "HARNESS_BASE_BRANCH": "release/v2"})
        rev = cfg["review"]
        self.assertEqual(rev["agyModels"]["pre-pr"], "gemini-x")
        self.assertEqual(rev["agyEfforts"]["tdd"], "high")
        self.assertEqual(config_mod.resolve_review_model(rev, "openrouter", "spec-plan"), "vendor/model:free")
        self.assertEqual(config_mod.resolve_review_model(rev, "openrouter", "pre-pr"), rev["openrouterModel"])
        self.assertEqual(cfg["baseBranch"], "release/v2")

    def test_env_rounds_only_lower(self) -> None:
        self.assertEqual(self._cfg(env={"HARNESS_MAX_REVIEW_ROUNDS": "1"})["review"]["maxReviewRounds"], 1)
        self.assertEqual(self._cfg(env={"HARNESS_MAX_REVIEW_ROUNDS": "5"})["review"]["maxReviewRounds"], 2)
        with self.assertRaises(config_mod.ConfigValidationError):
            self._cfg(env={"HARNESS_MAX_REVIEW_ROUNDS": "x"})

    def test_cli_precedence_and_validation(self) -> None:
        cfg = self._cfg(cli={"kind": "tdd", "provider": "agy_cli", "model": "gemini-y", "max_rounds": 4})
        self.assertEqual(cfg["review"]["providers"], ["agy_cli"])
        self.assertEqual(cfg["review"]["agyModels"]["tdd"], "gemini-y")
        self.assertEqual(cfg["review"]["maxReviewRounds"], 4)
        for bad in ({"review": {"providers": ["agy_opus"]}}, {"baseBranch": "-x"}, {"review": {"agyModels": {"pre-pr": "--evil"}}}):
            with self.assertRaises(config_mod.ConfigValidationError):
                self._cfg(file_cfg=bad)

    def test_provider_override_detection(self) -> None:
        self.assertEqual(config_mod.is_provider_override(self.root, env={}), (False, []))
        dev, reasons = config_mod.is_provider_override(self.root, cli_model="other", cli_max_rounds=3, env={"HARNESS_AGY_MODEL_PRE_PR": "z"})
        self.assertTrue(dev)
        self.assertEqual(reasons, ["HARNESS_AGY_MODEL_PRE_PR", "--model", "--max-rounds"])
        default_agy = config_mod.DEFAULT_CONFIG["review"]["agyModels"]["pre-pr"]
        self.assertFalse(config_mod.is_provider_override(self.root, cli_model=default_agy, env={})[0])

    def test_secrets_stay_in_memory_and_readiness_hides_values(self) -> None:
        (self.root / ".harness").mkdir()
        (self.root / ".harness" / "secrets.env").write_text("export OPENROUTER_API_KEY='sk-or-test-value'\n", encoding="utf-8")
        self.assertEqual(config_mod.load_secrets_env(self.root)["OPENROUTER_API_KEY"], "sk-or-test-value")
        self.assertNotEqual(os.environ.get("OPENROUTER_API_KEY"), "sk-or-test-value")
        ready = config_mod.provider_readiness(self.root, env={"PATH": ""})
        self.assertFalse(ready["agy_cli"]["ready"])
        self.assertTrue(ready["openrouter"]["ready"])
        self.assertNotIn("sk-or-test-value", json.dumps(ready))

    def test_install_scope_modes(self) -> None:
        plug = self.root / "plug"
        (plug / ".claude-plugin").mkdir(parents=True)
        (plug / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "alps-cc-harness"}), encoding="utf-8")
        proj = self.root / "proj"
        proj.mkdir()
        self.assertEqual(config_mod.validate_install_scope(plug, proj, proj, None)[1], "plugin_install")
        self.assertEqual(config_mod.validate_install_scope(plug, plug, plug, None)[1], "self_host_root")
        self.assertEqual(config_mod.validate_install_scope(plug, plug / "x", proj, None)[1], "invalid")
        self.assertEqual(config_mod.validate_install_scope(proj, proj, proj, None)[1], "invalid")


class StateAndRefLockTest(_TempRepoCase):
    def test_reference_transaction_blocks_direct_commit_and_allows_ff(self) -> None:
        self.assertEqual(state_mod.install_reference_transaction(self.root), "installed")
        self.assertTrue(state_mod.is_reference_transaction_installed(self.root))
        self.assertEqual(state_mod.install_reference_transaction(self.root), "unchanged")
        self.write("app.py", "print('direct')\n")
        self.git("add", "-A")
        res = self.git("commit", "-q", "-m", "direct", check=False)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Blocked", res.stderr)
        self.git("checkout", "-q", "-b", "feat")
        self.commit("feature")
        self.git("checkout", "-q", "main")
        self.assertEqual(self.git("merge", "--ff-only", "-q", "feat", check=False).returncode, 0)
        self.assertNotEqual(self.git("branch", "-D", "main", check=False).returncode, 0)

    def test_base_branch_prefers_configured_integration_branch(self) -> None:
        self.assertEqual(state_mod.resolve_base_branch(self.root), "main")
        self.git("branch", "release/v2")
        self.assertEqual(state_mod.resolve_base_branch(self.root, "release/v2"), "release/v2")
        self.assertEqual(state_mod.resolve_base_branch(self.root, "missing"), "main")

    def test_tree_shas_and_agents_md_split(self) -> None:
        code_sha = state_mod.compute_code_tree_sha(self.root)
        self.write("docs/walkthroughs/w.md", "x\n")
        self.commit("walkthrough")
        self.assertEqual(state_mod.compute_code_tree_sha(self.root), code_sha)
        doc = f"user\n\n{hl.HARNESS_EVOLVED_START}\nAGR-001\n{hl.HARNESS_EVOLVED_END}\n"
        split = state_mod.split_agents_md(doc)
        self.assertTrue(split.marker_valid)
        self.assertEqual(split.evolved_inner, "AGR-001")
        self.assertFalse(state_mod.split_agents_md(doc + hl.HARNESS_EVOLVED_END).marker_valid)

    def test_session_state_keyed_by_session_id(self) -> None:
        state_mod.update_conv_state(self.root, "abc/../x", lambda d: d.__setitem__("toolCalls", 3))
        self.assertTrue((self.root / ".harness" / "state" / "conv-abc-..-x.json").is_file())
        self.assertEqual(state_mod.load_conv_state(self.root, "abc/../x")["toolCalls"], 3)

    def test_context_uses_claude_project_dir(self) -> None:
        ctx = state_mod.build_context(plugin_root=REPO_ROOT, env={"CLAUDE_PROJECT_DIR": str(self.root)})
        self.assertEqual(ctx.main_project_root, self.root)
        self.assertEqual(ctx.scope_mode, "plugin_install")
        self.assertEqual(ctx.branch, "main")


class StampsTest(_TempRepoCase):
    def setUp(self) -> None:
        super().setUp()
        self.git("checkout", "-q", "-b", "feat")

    def _args(self, **kw: object) -> object:
        return type("A", (), kw)()

    def test_quick_fix_budget_is_enforced(self) -> None:
        ctx = self.ctx()
        self.assertTrue(stamps_mod.cmd_quick_fix(self._args(confidence=1.0), ctx).ok)
        self.write("app.py", "print('fix')\n")
        self.commit("fix")
        self.assertEqual(stamps_mod.verify_pr_stamps(ctx).status, hl.VERIFY_STATUS_OK)
        self.write("new_module.py", "x = 1\n")
        self.commit("new file")
        res = stamps_mod.verify_pr_stamps(self.ctx())
        self.assertEqual(res.status, hl.VERIFY_STATUS_STAMP_MISSING)
        self.assertIn("quick-fix-over-budget", res.summary)

    def test_reviewed_track_requires_fresh_stamps_then_budget(self) -> None:
        ctx = self.ctx()
        stamps_mod.cmd_track(self._args(track_class="small_change", confidence=0.9), ctx)
        for i in range(3):
            self.write(f"m{i}.py", "x = 1\n")
        self.commit("three files")
        ctx = self.ctx()
        self.assertIn("pr-review", stamps_mod.verify_pr_stamps(ctx).summary)
        code_sha = state_mod.compute_code_tree_sha(self.root)
        sdir = ctx.branch_state_dir
        state_mod.atomic_write_json(sdir, "pr-review-pass.json", {"verdict": "PASS", "criticalCount": 0, "importantCount": 0, "codeTreeSha": code_sha})
        state_mod.atomic_write_json(sdir, "mutation.json", {"verdict": "PASS", "codeTreeSha": code_sha, "score": 90, "threshold": 70})
        res = stamps_mod.verify_pr_stamps(ctx)
        self.assertEqual(res.status, hl.VERIFY_STATUS_BUDGET_EXCEEDED)
        self.assertIn("newFiles=3>2", res.summary)

    def test_pending_post_pr_audit_blocks_and_clears(self) -> None:
        ctx = self.ctx()
        stamps_mod.cmd_quick_fix(self._args(confidence=1.0), ctx)
        state_mod.atomic_write_json(ctx.branch_state_dir, "pr-audit-pending.json", {"branch": "feat", "headOid": state_mod.get_head_oid(self.root)})
        self.assertIn("pending-post-pr-audit", stamps_mod.verify_pr_stamps(ctx).summary)
        res = stamps_mod.cmd_clear_pr_audit(self._args(verdict="PASS", critical=0, important=0, dimensions="d1,d3", branch=""), ctx)
        self.assertTrue(res.ok, res.summary)
        self.assertEqual(len(state_mod.read_metrics(self.root)), 1)
        self.assertFalse((ctx.branch_state_dir / "pr-audit-pending.json").exists())

    def test_ui_and_security_stamps(self) -> None:
        ctx = self.ctx()
        self.assertFalse(stamps_mod.cmd_ui(self._args(verdict="PASS", p0=1, p1=0, target=[]), ctx).ok)
        self.assertTrue(stamps_mod.cmd_ui(self._args(verdict="PASS", p0=0, p1=0, target=["web/a.tsx"]), ctx).ok)
        self.assertTrue(stamps_mod.cmd_security(self._args(verdict="PASS", critical=0, important=0, audited_head=""), ctx).ok)
        self.assertTrue(stamps_mod.compute_security_scope(self.root, ctx.branch_state_dir)["stampFresh"])
        self.assertTrue(stamps_mod.is_ui_file("src/App.tsx"))
        self.assertFalse(stamps_mod.is_ui_file("src/App.test.tsx"))


_MISSING_MODULE = ("harness_lib._missing_for_contract_test", "cmd")


class CliRouterTest(_TempRepoCase):
    """Router behaviour with a guaranteed-missing handler module.

    Runs in-process with COMMANDS patched, so these contracts stay true after the
    parallel phases add review.py / hooks.py (which would otherwise answer).
    """

    def main_missing(self, *args: str, stdin: str = "", env: dict | None = None) -> tuple[int, str]:
        import harness  # noqa: PLC0415
        out = io.StringIO()
        patched = {name: _MISSING_MODULE for name in ("review", "hook")}
        with mock.patch.dict(hl.COMMANDS, patched), \
                mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.root), **(env or {})}), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = harness.main(list(args))
        return rc, out.getvalue()

    def test_missing_parallel_module_reports_module_not_loaded(self) -> None:
        self.assertEqual(self.main_missing("review", "--kind", "pre-pr"), (1, "FAIL review module-not-loaded\n"))

    def test_hook_without_hooks_module_fails_closed_with_exit_zero(self) -> None:
        payload = dict(GOLDEN_RUNTIME_FIXTURES["inputs"]["PreToolUse.Bash"], cwd=str(self.root))
        rc, out = self.main_missing("hook", "pre-tool", stdin=json.dumps(payload))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")
        rc, out = self.main_missing("hook", "session-start", stdin=json.dumps(GOLDEN_RUNTIME_FIXTURES["inputs"]["SessionStart"]))
        self.assertEqual(rc, 0)
        self.assertIn("systemMessage", json.loads(out))
        self.assertEqual(self.main_missing("hook", "stop", stdin="{}"), (0, "{}"))

    def test_stamp_commands_and_json_envelope(self) -> None:
        res = self.cli("track", "--class", "bug_investigation", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        env = json.loads(res.stdout)
        self.assertEqual((env["ok"], env["gate"], env["data"]["maxNetLoc"]), (True, "track", 120))
        bad = self.cli("track", "--class", "bug_investigation", extra_env={"HARNESS_MAX_REVIEW_ROUNDS": "nope"})
        self.assertEqual((bad.returncode, bad.stdout.split()[:2]), (1, ["FAIL", "config"]))


# ---------------------------------------------------------------------------
# Görev 4 — plan validator, phase capsules, asset gate and worktree builder.
# ---------------------------------------------------------------------------

def _phase(num: int, slug: str, deps: list, pars: list, create: list, modify: list | None = None,
           max_new: int = 2, max_loc: int = 100, rows: list | None = None, task: str = "### Görev 1: Do it") -> str:
    meta = {"phase": num, "slug": slug, "dependsOn": deps, "parallelWith": pars, "maxNewFiles": max_new,
            "maxNetLoc": max_loc, "modifyFiles": modify or [], "createFiles": create}
    if rows is None:
        rows = [f"| `{c}` | `src/existing.py` | Owns a distinct responsibility here |" for c in create]
    table = "\n".join(["| File | Candidate | Why |", "| :- | :- | :- |", *rows]) if rows else ""
    return f"## Faz {num}: Title {num}\n\n```json\n{json.dumps(meta)}\n```\n\n{table}\n\n{task}\n- work\n"


def _plan(*phases: str, adr: str = "## ADR\nMinimum-Footprint option chosen.\n") -> str:
    return "# Plan\n\n" + adr + "\n" + "\n".join(phases)


class PlanValidatorTest(unittest.TestCase):
    def test_repository_plan_is_valid_and_capsules_fit(self) -> None:
        text = (REPO_ROOT / "PLAN.md").read_text(encoding="utf-8")
        phases, errors = pg.parse_and_validate_plan_text(text)
        self.assertEqual(errors, [])
        self.assertEqual([p.phase for p in phases], [0, 1, 2, 3, 4, 5])
        by_num = {p.phase: p for p in phases}
        for n in (1, 2, 3, 4):
            self.assertEqual(by_num[n].depends_on, [0])
            self.assertEqual(sorted(by_num[n].parallel_with), sorted({1, 2, 3, 4} - {n}))
        for n in (1, 2, 3):
            self.assertEqual(by_num[n].modify_files, [], f"Faz {n} edits no existing file; contracts frozen in Faz 0")
        for p in phases[1:]:
            _, size = pg.render_phase_brief(p, REPO_ROOT, "PLAN.md", "0" * 40, "f" * 64)
            self.assertLessEqual(size, pg.PHASE_BRIEF_MAX_BYTES, p.branch_name)

    def test_valid_minimal_parallel_plan(self) -> None:
        text = _plan(_phase(0, "core", [], [], ["src/core.py"]),
                     _phase(1, "alpha", [0], [2], ["src/alpha.py"]),
                     _phase(2, "beta", [0], [1], ["src/beta.py"]))
        phases, errors = pg.parse_and_validate_plan_text(text)
        self.assertEqual(errors, [])
        self.assertEqual(phases[1].branch_name, "faz-1-alpha")

    def test_rejections(self) -> None:
        cases = {
            "maxNetLoc must be > 0": _plan(_phase(0, "core", [], [], ["src/core.py"], max_loc=0)),
            "helper/utils/wrapper": _plan(_phase(0, "core", [], [], ["src/stringHelper.py"])),
            "split/bridge": _plan(_phase(0, "core", [], [], ["src/core_part1.py"])),
            "missing justification": _plan(_phase(0, "core", [], [], ["src/core.py"], rows=[])),
            "shallow co-location": _plan(_phase(0, "core", [], [], ["src/core.py"], rows=["| `src/core.py` | `a.py` | short |"])),
            "empty inspected candidate": _plan(_phase(0, "core", [], [], ["src/core.py"], rows=["| `src/core.py` | TBD | Owns a distinct responsibility |"])),
            "asymmetric parallelWith": _plan(_phase(0, "core", [], [], ["a.py"]), _phase(1, "x", [0], [2], ["b.py"]), _phase(2, "y", [0], [], ["c.py"])),
            "ownership collision": _plan(_phase(0, "core", [], [], ["a.py"]), _phase(1, "x", [0], [], ["b.py"], modify=["shared.py"]), _phase(2, "y", [0], [], ["c.py"], modify=["shared.py"])),
            "cycle detected": _plan(_phase(0, "core", [], [], ["a.py"]), _phase(1, "x", [2], [], ["b.py"]), _phase(2, "y", [1], [], ["c.py"])),
            "must define 'Faz 0'": _plan(_phase(1, "x", [], [], ["b.py"]), _phase(2, "y", [1], [], ["c.py"])),
            "sub-phase heading": _plan(_phase(0, "core", [], [], ["a.py"]) + "\n### Faz 0.1 extra\n"),
            "nested 4th-level": _plan(_phase(0, "core", [], [], ["a.py"], task="### Görev 1: A\n#### Görev 2: B")),
            "exactly 1": _plan(_phase(0, "core", [], [], ["a.py"]) + "\n```json\n{}\n```\n"),
            "exceeds maxNewFiles": _plan(_phase(0, "core", [], [], ["a.py", "b.py"], max_new=1)),
            "Minimum-Footprint": _plan(_phase(0, "core", [], [], ["a.py"]), adr="## ADR\nOption A only.\n"),
        }
        for needle, text in cases.items():
            _, errors = pg.parse_and_validate_plan_text(text)
            self.assertTrue(any(needle in e for e in errors), f"{needle!r} not in {errors}")


class AssetGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _w(self, rel: str, text: str) -> None:
        (self.ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.ws / rel).write_text(text, encoding="utf-8")

    def test_clean_assets_pass(self) -> None:
        self._w(".claude-plugin/plugin.json", json.dumps({"name": "alps-cc-harness"}))
        self._w(".mcp.json", json.dumps({"mcpServers": {}}))
        self._w("agents/pr-auditor.md", "---\nname: pr-auditor\ndescription: \"Read-only auditor\"\ntools: Read, Grep, Bash\n---\nbody\n")
        self._w("skills/demo/SKILL.md", "---\nname: demo\ndescription: Short description\n---\nSee [ref](references/a.md)\n")
        self._w("skills/demo/references/a.md", "ok\n")
        self.assertEqual(pg.validate_repository_assets(self.ws), [])

    def test_bad_assets_fail(self) -> None:
        self._w("agents/x.md", "---\nname: x\ndescription: d\ntools: Read, Write\n---\n")
        self._w("skills/demo/SKILL.md", "---\nname: other\ndescription: " + "y" * 141 + "\n---\n[a](../../../outside.md) [b](missing.md)\n")
        self._w("rules/AGENTS.md", "x" * (pg.RULES_AGENTS_MAX_BYTES + 1))
        self._w(".mcp.json", "[]")
        errs = "\n".join(pg.validate_repository_assets(self.ws))
        for needle in ("must not grant Write", "!= folder", "description length (141)", "link escapes", "broken relative link", "rules/AGENTS.md exceeds", ".mcp.json invalid"):
            self.assertIn(needle, errs)


class InitWorktreesTest(_TempRepoCase):
    def test_capsules_open_only_after_dependencies_merge(self) -> None:
        plan = _plan(_phase(0, "core", [], [], ["src/core.py"]), _phase(1, "alpha", [0], [], ["src/alpha.py"]))
        self.write("PLAN.md", plan)
        self.commit("plan")
        ctx = self.ctx()
        args = type("A", (), {"plan": "PLAN.md", "phase": None, "refresh": False, "check_assets": False})()
        self.assertTrue(pg.cmd_validate_plan(args, ctx).ok)
        res = pg.cmd_init_worktrees(args, ctx)
        self.assertFalse(res.ok)
        self.assertIn("no-eligible-phases", res.summary)
        self.write("src/core.py", "X = 1\n")
        self.commit("faz 0")
        res = pg.cmd_init_worktrees(args, self.ctx())
        self.assertTrue(res.ok, res.summary)
        self.assertTrue((self.root / ".worktrees" / "faz-1-alpha" / "src" / "core.py").is_file())
        sdir = self.root / ".harness" / "state" / "faz-1-alpha"
        track = json.loads((sdir / "track.json").read_text(encoding="utf-8"))
        self.assertEqual((track["class"], track["maxNetLoc"], track["createFiles"]), ("full_project", 100, ["src/alpha.py"]))
        brief = (sdir / "phase-brief.md").read_text(encoding="utf-8")
        self.assertIn("PLAN.md:#L", brief)
        self.assertLessEqual(len(brief.encode("utf-8")), pg.PHASE_BRIEF_MAX_BYTES)

    def test_plan_outside_project_rejected(self) -> None:
        args = type("A", (), {"plan": "../../etc/passwd", "check_assets": False})()
        self.assertIn("plan-not-found-or-outside-project", pg.cmd_validate_plan(args, self.ctx()).summary)


# ---------------------------------------------------------------------------
# Bootstrap Gate review (OpenRouter z-ai/glm-5.3:free) regression vectors: F2, F3, F5, F6, F8.
# ---------------------------------------------------------------------------

class ReviewRegressionTest(_TempRepoCase):
    def test_hook_cwd_rejects_symlink_escape_and_foreign_paths(self) -> None:
        import harness  # noqa: PLC0415
        outside = Path(self._tmp.name).resolve() / "outside"
        outside.mkdir()
        (self.root / "link").symlink_to(outside, target_is_directory=True)
        (self.root / "sub").mkdir()
        self.assertEqual(harness._resolve_hook_cwd({"cwd": str(self.root / "link"), "session_id": "s"}, anchor_root=self.root), (None, "s"))
        self.assertEqual(harness._resolve_hook_cwd({"cwd": str(outside)}, anchor_root=self.root)[0], None)
        self.assertEqual(harness._resolve_hook_cwd({"cwd": "relative/dir"}, anchor_root=self.root)[0], None)
        self.assertEqual(harness._resolve_hook_cwd({"cwd": str(self.root / "sub")}, anchor_root=self.root)[0], self.root / "sub")

    def test_list_form_frontmatter_tools_cannot_hide_write(self) -> None:
        self.write("agents/a.md", "---\nname: a\ndescription: d\ntools:\n  - Read, Write\n---\n")
        self.write("agents/b.md", "---\nname: b\ndescription: d\ntools: [Read, Edit]\n---\n")
        errs = "\n".join(pg.validate_repository_assets(self.root))
        self.assertIn("agents/a.md: auditor must not grant Write", errs)
        self.assertIn("agents/b.md: auditor must not grant Edit", errs)

    def test_track_rejects_non_finite_confidence(self) -> None:
        for bad in (float("nan"), float("inf"), -0.1, 1.5):
            res = stamps_mod.cmd_track(type("A", (), {"track_class": "small_change", "confidence": bad})(), self.ctx())
            self.assertFalse(res.ok, bad)

    def test_security_scope_without_base_lists_all_tracked_files(self) -> None:
        self.git("branch", "-m", "main", "work")
        sc = stamps_mod.compute_security_scope(self.root, self.root / ".harness" / "state" / "work")
        self.assertEqual((sc["mode"], sc["baseRef"]), ("full", ""))
        self.assertIn("app.py", sc["changedFiles"])

    def test_watchdog_env_is_clamped_below_hook_timeout(self) -> None:
        import harness  # noqa: PLC0415
        self.assertLess(harness.WATCHDOG_MAX_SEC, 30)
        payload = json.dumps(dict(GOLDEN_RUNTIME_FIXTURES["inputs"]["PreToolUse.Bash"], cwd=str(self.root)))
        expected = {"999": harness.WATCHDOG_MAX_SEC, "-5": 1, "abc": harness.WATCHDOG_DEFAULT_SEC, "7": 7}
        for raw, want in expected.items():
            with mock.patch.object(harness.signal, "alarm") as alarm:
                rc, out = CliRouterTest.main_missing(self, "hook", "pre-tool", stdin=payload, env={"HARNESS_WATCHDOG_SEC": raw})
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertEqual(alarm.call_args_list[0], mock.call(want), raw)


if __name__ == "__main__":
    unittest.main()
