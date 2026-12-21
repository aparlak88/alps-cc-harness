#!/usr/bin/env python3
"""Single compact-output CLI and fail-closed lifecycle hook entrypoint for alps-cc-harness."""
from __future__ import annotations

import os, sys  # noqa: E401
from pathlib import Path

_PLUG = Path(__file__).resolve().parents[1]
_ENV_PROJECT = os.environ.get("CLAUDE_PROJECT_DIR", "").strip()
_CAND = Path(_ENV_PROJECT) if (_ENV_PROJECT and os.path.isabs(_ENV_PROJECT) and os.path.isdir(_ENV_PROJECT)) else (
    _PLUG if (_PLUG / ".claude-plugin" / "plugin.json").is_file() else None
)
_MAIN_ROOT = None
if _CAND is not None:
    _gm = _CAND / ".git"
    if _gm.is_dir():
        _MAIN_ROOT = _CAND
    elif _gm.is_file():
        try:
            _raw = _gm.read_text(encoding="utf-8", errors="replace").strip()
            if _raw.startswith("gitdir:"):
                _gd = Path(_raw[7:].strip())
                _gd = _gd.resolve() if _gd.is_absolute() else (_CAND / _gd).resolve()
                _MAIN_ROOT = _gd.parents[2] if (_gd.parent.name == "worktrees" and _gd.parents[1].name == ".git") else _CAND
        except OSError:
            _MAIN_ROOT = _CAND
if _MAIN_ROOT is not None:
    sys.pycache_prefix = str(_MAIN_ROOT / ".harness" / "cache" / "pycache")
else:
    sys.dont_write_bytecode = True
if str(_PLUG / "scripts") not in sys.path:
    sys.path.insert(0, str(_PLUG / "scripts"))

import argparse, json, signal, traceback  # noqa: E401, E402
from typing import Any, Optional, Sequence  # noqa: E402
from harness_lib import (  # noqa: E402
    EXIT_FAIL, EXIT_OK, GateResult, REVIEW_KINDS, REVIEW_PROVIDERS, TRACK_CLASSES,
    config as config_mod, dispatch_command, format_gate_result, state as state_mod,
)

HOOK_EVENTS: tuple[str, ...] = ("session-start", "pre-tool", "post-tool", "post-tool-failure", "stop")
# Claude Code treats a hook timeout or a non-zero exit (other than 2) as a non-blocking error and runs the
# tool anyway (fail-open, verified live in Faz 0 Görev 1). The watchdog therefore fires well before the
# hooks.json timeout (30 s) and the process always exits 0 with an explicit deny envelope.
WATCHDOG_DEFAULT_SEC, WATCHDOG_MAX_SEC = 20, 25
class _WatchdogTimeoutError(BaseException):
    """Internal watchdog alarm raised before Claude Code's hook timeout makes the guard fail open."""
def fail_closed_hook_envelope(hook_event: str, reason: str = "Harness internal guard error (fail-closed)") -> str:
    """Return the event-specific fail-closed Claude Code hook envelope (SPEC §7.1, CC delta)."""
    if hook_event == "pre-tool":
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}, ensure_ascii=False)
    if hook_event == "session-start":
        return json.dumps({"systemMessage": "Harness guard startup warning: check stderr"}, ensure_ascii=False)
    # Deliberate: stop/post-tool stay open on internal errors. Blocking Stop while the harness itself is broken
    # would deadlock the session; a pending post-PR audit is still enforced by verify-pr-stamps before the next merge.
    return "{}"
def _is_deny_envelope(parsed: dict[str, Any]) -> bool:
    hso = parsed.get("hookSpecificOutput")
    return isinstance(hso, dict) and hso.get("permissionDecision") == "deny"
def build_arg_parser() -> argparse.ArgumentParser:
    """Construct the complete 21-subcommand argparse tree matching SPEC §10."""
    jp = argparse.ArgumentParser(add_help=False)
    jp.add_argument("--json", action="store_true")
    parser = argparse.ArgumentParser(prog="harness.py", description="alps-cc-harness deterministic engineering CLI")
    parser.add_argument("--json", dest="json_top", action="store_true")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    def _add(name: str, specs: Sequence[tuple[tuple[str, ...], dict[str, Any]]] = ()) -> argparse.ArgumentParser:
        p = sub.add_parser(name, parents=[jp])
        for flags, kw in specs:
            p.add_argument(*flags, **kw)
        return p

    _add("hook", [(("event",), {"choices": HOOK_EVENTS})])
    _add("track", [(("--class",), {"dest": "track_class", "required": True, "choices": TRACK_CLASSES}), (("--confidence",), {"type": float, "default": 1.0})])
    _add("quick-fix", [(("--confidence",), {"type": float, "default": 1.0})])
    _add("context7", [(("--package",), {"required": True}), (("--version",), {"required": True}), (("--source",), {"required": True, "choices": ("locked", "greenfield-latest")})])
    _add("validate-plan", [(("--plan",), {"required": True}), (("--check-assets",), {"action": "store_true"})])
    iw_g = _add("init-worktrees", [(("--plan",), {"required": True})]).add_mutually_exclusive_group()
    iw_g.add_argument("--phase", type=int)
    iw_g.add_argument("--refresh", action="store_true")
    _add("pre-pr-run", [(("--plan",), {}), (("--target",), {"action": "append", "default": []}), (("--resume",), {"action": "store_true"})])
    _add("ui", [(("--verdict",), {"required": True, "choices": ("PASS", "FAIL")}), (("--p0",), {"required": True, "type": int}), (("--p1",), {"required": True, "type": int}), (("--target",), {"action": "append", "default": []})])

    p_rev = _add("review", [
        (("--kind",), {"required": True, "choices": REVIEW_KINDS}), (("--provider",), {"choices": REVIEW_PROVIDERS}),
        (("--model",), {}), (("--effort",), {}), (("--max-rounds",), {"type": int}), (("--plan",), {}),
        (("--allow-file",), {"action": "append", "default": []}), (("--target",), {"action": "append", "default": []}),
        (("--auto-stamp",), {"action": "store_true"}), (("--reset-rounds",), {"action": "store_true"}),
    ])
    rev_m = p_rev.add_mutually_exclusive_group()
    for fl, kw in (("--prepare", {"action": "store_true"}), ("--record-file", {}), ("--record-stdin", {"action": "store_true"})):
        rev_m.add_argument(fl, **kw)

    _add("pr-review", [
        (("--verdict",), {"required": True, "choices": ("PASS", "FAIL")}), (("--critical",), {"required": True, "type": int}),
        (("--important",), {"required": True, "type": int}), (("--provider",), {"required": True, "choices": REVIEW_PROVIDERS}),
        (("--model",), {"required": True}), (("--max-rounds",), {"type": int}),
        (("--circuit-breaker-override",), {"action": "store_true"}), (("--reason",), {"default": ""}),
    ])
    p_mut = _add("mutation", [(("--auto-stamp",), {"action": "store_true"}), (("--threshold",), {"type": int}), (("--llm-report",), {}), (("--dry-run",), {"action": "store_true"}), (("--reset-rounds",), {"action": "store_true"})])
    mut_g = p_mut.add_mutually_exclusive_group()
    mut_g.add_argument("--full", action="store_true")
    mut_g.add_argument("--incremental", action="store_true")

    _add("security-scope")
    _add("security", [(("--verdict",), {"required": True, "choices": ("PASS", "FAIL")}), (("--critical",), {"required": True, "type": int}), (("--important",), {"required": True, "type": int}), (("--audited-head",), {"default": ""})])
    _add("verify-pr-stamps", [(("--branch",), {})])
    _add("clear-pr-audit", [(("--verdict",), {"default": "PASS", "choices": ("PASS", "CHANGES_REQUESTED")}), (("--critical",), {"type": int, "default": 0}), (("--important",), {"type": int, "default": 0}), (("--dimensions",), {"default": ""}), (("--branch",), {"default": ""})])
    _add("quiet", [(("label",), {}), (("cmd",), {"nargs": argparse.REMAINDER})])
    _add("mobile-logs", [(("--platform",), {"required": True, "choices": ("ios", "android")}), (("--bundle-id",), {"default": ""}), (("--package",), {"default": ""}), (("--last",), {"default": "5m"}), (("--screenshot",), {"default": ""})])
    _add("doctor", [(("--fix",), {"action": "store_true"}), (("--dry-run",), {"action": "store_true"}), (("--yes",), {"action": "store_true"}), (("--only",), {"choices": ("gitignore", "config", "agents-md")})])
    _add("retro", [(("--last",), {"type": int, "default": 10}), (("--out",), {"default": ""})])
    evo_g = _add("evolve").add_mutually_exclusive_group()
    for fl, kw in (("--check", {"action": "store_true"}), ("--propose", {"action": "store_true"}), ("--apply", {}), ("--rollback", {}), ("--close-branch", {})):
        evo_g.add_argument(fl, **kw)
    _add("lessons-suggest")
    return parser
def _detect_hook_event(argv: Sequence[str]) -> Optional[str]:
    items = list(argv)
    idx = 0
    while idx < len(items) and items[idx] == "--json":
        idx += 1
    if idx < len(items) and items[idx] == "hook":
        nxt = idx + 1
        while nxt < len(items) and items[nxt] == "--json":
            nxt += 1
        return items[nxt] if (nxt < len(items) and items[nxt] in HOOK_EVENTS) else "pre-tool"
    return None
def _disarm_watchdog(armed: bool) -> None:
    if armed and hasattr(signal, "SIGALRM"):
        signal.alarm(0)
def _normalize_hook_output(hook_event: str, result: GateResult) -> str:
    if result.raw_stdout is not None:
        try:
            parsed = json.loads(result.raw_stdout)
            if isinstance(parsed, dict) and (result.ok or hook_event != "pre-tool" or _is_deny_envelope(parsed)):
                return result.raw_stdout
        except Exception:
            pass
    return fail_closed_hook_envelope(hook_event, f"Harness guard rejected ({result.summary})") if not result.ok else "{}"


def _resolve_hook_cwd(payload: dict[str, Any], anchor_root: Optional[Path] = None) -> tuple[Optional[Path], str]:
    base_root = anchor_root or _MAIN_ROOT
    if base_root is None:
        return None, ""
    _, anchor_main, _ = state_mod.resolve_git_roots(base_root)
    eff_anchor = (anchor_main or base_root).resolve()
    wt_res = state_mod.run_git(eff_anchor, ["worktree", "list", "--porcelain"])
    allowed_roots = [str(eff_anchor)]
    if wt_res.returncode == 0:
        allowed_roots.extend(str(Path(ln[9:].strip()).resolve()) for ln in wt_res.stdout.splitlines() if ln.startswith("worktree "))

    def _in_project(raw_p: str) -> Optional[Path]:
        if not os.path.isabs(raw_p):
            return None
        try:
            real = str(Path(raw_p).resolve())  # resolve symlinks BEFORE the containment check
        except (OSError, RuntimeError):
            return None
        if not any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in allowed_roots):
            return None
        return Path(real) if os.path.isdir(real) else None

    conv_id = str(payload.get("session_id") or "").strip()
    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        hit = _in_project(raw_cwd.strip())
        if hit is not None:
            return hit, conv_id
    if conv_id and (eff_anchor / ".harness" / "state").is_dir():
        saved = state_mod.load_conv_state(eff_anchor, conv_id).get("workspaceCwd")
        if isinstance(saved, str) and saved.strip():
            hit = _in_project(saved.strip())
            if hit is not None:
                return hit, conv_id
    return None, conv_id
def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    hook_event = _detect_hook_event(raw_argv)
    armed, emitted = False, False
    try:
        if hook_event is not None and hasattr(signal, "SIGALRM"):
            raw_wd = os.environ.get("HARNESS_WATCHDOG_SEC", str(WATCHDOG_DEFAULT_SEC)).strip()
            wd_sec = max(1, min(WATCHDOG_MAX_SEC, int(raw_wd) if raw_wd.lstrip("-").isdigit() else WATCHDOG_DEFAULT_SEC))
            signal.signal(signal.SIGALRM, lambda _s, _f: (_ for _ in ()).throw(_WatchdogTimeoutError(f"Hook watchdog exceeded {wd_sec}s")))
            signal.alarm(wd_sec)
            armed = True

        args = build_arg_parser().parse_args(raw_argv)
        args.json = bool(getattr(args, "json", False) or getattr(args, "json_top", False))
        if args.subcommand == "quiet":
            rem = list(getattr(args, "cmd", []) or [])
            args.cmd = rem[1:] if (rem and rem[0] == "--") else rem

        hook_cwd, conv_id = None, ""
        if hook_event is not None:
            raw_in = "" if sys.stdin.isatty() else sys.stdin.read()
            payload = json.loads(raw_in) if raw_in.strip() else {}
            args.hook_raw_stdin = raw_in
            args.hook_payload = payload if isinstance(payload, dict) else {}
            hook_cwd, conv_id = _resolve_hook_cwd(args.hook_payload)

        overrides = {k: getattr(args, k) for k in ("kind", "provider", "model", "max_rounds", "threshold") if getattr(args, k, None) is not None} if args.subcommand in ("review", "mutation") else {}
        ctx = state_mod.build_context(plugin_root=_PLUG, cwd=hook_cwd, cli_overrides=overrides)
        if not ctx.is_valid_scope:
            if hook_event is not None:
                sys.stderr.write(f"[alps-cc-harness] invalid install scope in hook ({hook_event}): {ctx.scope_reason}\n")
                out_scope = (
                    json.dumps({"systemMessage": f"[alps-cc-harness] {ctx.scope_reason}"}, ensure_ascii=False)
                    if hook_event == "session-start"
                    else (fail_closed_hook_envelope("pre-tool", ctx.scope_reason) if hook_event == "pre-tool" else "{}")
                )
                _disarm_watchdog(armed)
                armed, emitted = False, True
                sys.stdout.write(out_scope)
                return EXIT_OK
            if args.subcommand != "doctor":
                sys.stdout.write(format_gate_result(GateResult(ok=False, gate=args.subcommand, summary=f"invalid-project-scope:{ctx.scope_reason}"), as_json=args.json) + "\n")
                return EXIT_FAIL

        if hook_event is not None and conv_id and hook_cwd is not None:
            state_mod.update_conv_state(ctx.main_project_root, conv_id, lambda d: d.__setitem__("workspaceCwd", str(hook_cwd)))

        result = dispatch_command(args.subcommand, args, ctx)
        if hook_event is not None:
            out_doc = fail_closed_hook_envelope(hook_event) if (result.summary == "module-not-loaded" and result.raw_stdout is None) else _normalize_hook_output(hook_event, result)
            _disarm_watchdog(armed)
            armed, emitted = False, True
            sys.stdout.write(out_doc)
            return EXIT_OK

        rendered = format_gate_result(result, as_json=args.json)
        if rendered:
            sys.stdout.write(rendered + ("" if result.raw_stdout is not None else "\n"))
        return result.exit_code
    except BaseException as exc:
        _disarm_watchdog(armed)
        armed = False
        if hook_event is not None:
            if not isinstance(exc, SystemExit) or exc.code != 0:
                sys.stderr.write(f"[alps-cc-harness] hook error ({hook_event}): {exc}\n")
                if not isinstance(exc, (SystemExit, config_mod.ConfigValidationError)):
                    traceback.print_exc(file=sys.stderr)
            if not emitted:
                sys.stdout.write(fail_closed_hook_envelope(hook_event))
            return EXIT_OK
        if isinstance(exc, config_mod.ConfigValidationError):
            sys.stdout.write(f"FAIL config {exc}\n")
            return EXIT_FAIL
        if isinstance(exc, SystemExit):
            return exc.code if isinstance(exc.code, int) else EXIT_FAIL
        sys.stderr.write(f"[alps-cc-harness] unhandled error: {exc}\n")
        return EXIT_FAIL
    finally:
        _disarm_watchdog(armed)

if __name__ == "__main__":
    raise SystemExit(main())
