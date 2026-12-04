"""Hook event dispatcher: handler registry and fail-closed execution."""
import importlib
import re
import sys

from . import hookio
from .hookio import Decision

EVENTS = {"session-start", "user-prompt-submit", "pre-tool-use", "post-tool-use"}

# Modules whose import registers handlers; later tasks append here. They are
# imported inside main()'s fail-closed boundary, never at import time.
HANDLER_MODULES: tuple = ("alps_harness.gates.edit", "alps_harness.gates.bash",
                          "alps_harness.route", "alps_harness.session")

_HANDLERS: list = []  # (event, compiled tool pattern or None, function)


def register(event: str, tool_pattern=None):
    """Decorator registering a handler for a hook event (optionally tool-filtered)."""
    if event not in EVENTS:
        raise ValueError(f"unknown hook event: {event}")
    compiled = re.compile(tool_pattern) if tool_pattern is not None else None

    def deco(fn):
        _HANDLERS.append((event, compiled, fn))
        return fn
    return deco


def merge(decisions: list) -> Decision:
    """Combine decisions with precedence deny > ask > allow."""
    for kind in ("deny", "ask"):
        for d in decisions:
            if d.kind == kind:
                return d
    return Decision.allow()


def _matching(event: str, payload: dict) -> list:
    tool = payload.get("tool_name")
    out = []
    for ev, pattern, fn in _HANDLERS:
        if ev != event:
            continue
        if pattern is not None and not (
                isinstance(tool, str) and pattern.fullmatch(tool)):
            continue
        out.append(fn)
    return out


def _run_pretool(payload: dict) -> str:
    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool:
        raise hookio.HookInputError("missing or invalid tool_name")
    decisions = []
    for fn in _matching("pre-tool-use", payload):
        d = fn(payload)
        if not isinstance(d, Decision) or d.kind not in ("allow", "deny", "ask"):
            raise TypeError(f"invalid decision from {getattr(fn, '__name__', fn)}")
        decisions.append(d)
        if d.kind == "deny":
            break
    return hookio.emit_pretool(merge(decisions))


def _run_context(event: str, payload: dict) -> str:
    texts = []
    for fn in _matching(event, payload):
        text = fn(payload)
        if text:
            texts.append(text)
    return hookio.emit_context(event, "\n\n".join(texts))


def main(event: str) -> int:
    """Run one hook event; return the process exit code."""
    if event not in EVENTS:
        sys.stderr.write(f"alps-cc-harness: unknown hook event: {event}\n")
        return 2
    pretool = event == "pre-tool-use"
    try:
        for name in HANDLER_MODULES:
            importlib.import_module(name)
        payload = hookio.read_input()
        if event == "pre-tool-use":
            out = _run_pretool(payload)
        else:
            out = _run_context(event, payload)
    except BaseException as exc:  # noqa: BLE001 - fail-closed boundary
        if pretool:
            out = hookio.emit_pretool(
                Decision.deny(f"internal error: {type(exc).__name__}"))
        elif isinstance(exc, Exception):
            sys.stderr.write(f"alps-cc-harness: {type(exc).__name__}: {exc}\n")
            return 0
        else:
            raise
    if out:
        sys.stdout.write(out + "\n")
    return 0
