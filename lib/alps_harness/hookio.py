"""Hook input parsing and output formatting for Claude Code hook events."""
import json
import sys
from dataclasses import dataclass
from typing import Literal

EVENT_NAMES = {
    "session-start": "SessionStart",
    "user-prompt-submit": "UserPromptSubmit",
    "pre-tool-use": "PreToolUse",
    "post-tool-use": "PostToolUse",
}

MAX_CONTEXT_CHARS = 9500
_TRUNCATED_SUFFIX = "\n[truncated]"


class HookInputError(Exception):
    """Raised when hook stdin is empty, not valid JSON, or not a JSON object."""


@dataclass(frozen=True)
class Decision:
    kind: Literal["allow", "deny", "ask"]
    reason: str = ""

    @classmethod
    def allow(cls) -> "Decision":
        return cls("allow")

    @classmethod
    def deny(cls, reason: str) -> "Decision":
        return cls("deny", reason)

    @classmethod
    def ask(cls, reason: str) -> "Decision":
        return cls("ask", reason)


def read_input(stream=None) -> dict:
    """Read and parse the hook payload; raise HookInputError if unusable."""
    if stream is None:
        stream = sys.stdin
    raw = stream.read()
    if not raw or not raw.strip():
        raise HookInputError("empty hook input")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise HookInputError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise HookInputError("hook input is not a JSON object")
    return data


def emit_pretool(decision: Decision) -> str:
    """Serialize a PreToolUse decision; allow is empty so user rules stay in force."""
    if decision.kind == "allow":
        return ""
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision.kind,
        "permissionDecisionReason": "alps-cc-harness: " + decision.reason,
    }})


def emit_context(event: str, text: str) -> str:
    """Serialize additionalContext for a CLI event name (kebab-case)."""
    if not text:
        return ""
    if len(text) > MAX_CONTEXT_CHARS:
        text = text[:MAX_CONTEXT_CHARS] + _TRUNCATED_SUFFIX
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": EVENT_NAMES[event],
        "additionalContext": text,
    }})
