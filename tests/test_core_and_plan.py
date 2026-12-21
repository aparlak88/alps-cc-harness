"""Faz 0 unit tests: live Claude Code hook golden fixtures, frozen contracts, stamps and plan engine.

Run with: python3 -m unittest discover -s tests -v   (stdlib only)
"""
from __future__ import annotations

import copy
import json
import unittest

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


if __name__ == "__main__":
    unittest.main()
