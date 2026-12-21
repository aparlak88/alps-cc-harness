#!/usr/bin/env python3
"""Project-scoped jev-mcp stdio launcher with zero-leak env and JSON-RPC tools/list schema compression.

Claude Code starts this from the plugin's `.mcp.json` (wired in Faz 5). The project is CLAUDE_PROJECT_DIR (or the
process cwd); every cache/home/tmp path handed to the child lives under `<project>/.harness/cache/`.
"""
from __future__ import annotations

import os, sys  # noqa: E401
from pathlib import Path

_PLUG = Path(__file__).resolve().parents[1]


def _project_anchor() -> Path:
    raw = os.environ.get("CLAUDE_PROJECT_DIR", "").strip()
    return Path(raw) if (raw and os.path.isabs(raw) and os.path.isdir(raw)) else Path.cwd()


def _main_root_from_dot_git(cand: Path) -> "Path | None":
    gm = cand / ".git"
    if gm.is_dir():
        return cand
    if gm.is_file():
        try:
            raw = gm.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return cand
        if raw.startswith("gitdir:"):
            gd = Path(raw[7:].strip())
            gd = gd.resolve() if gd.is_absolute() else (cand / gd).resolve()
            return gd.parents[2] if (gd.parent.name == "worktrees" and gd.parents[1].name == ".git") else cand
    return None


_MAIN_ROOT = _main_root_from_dot_git(_project_anchor())
if _MAIN_ROOT is not None:
    sys.pycache_prefix = str(_MAIN_ROOT / ".harness" / "cache" / "pycache")
else:
    sys.dont_write_bytecode = True
if str(_PLUG / "scripts") not in sys.path:
    sys.path.insert(0, str(_PLUG / "scripts"))

import contextlib, copy, json, re, shlex, shutil, subprocess, threading  # noqa: E401, E402
from typing import Any, BinaryIO, Optional, Sequence  # noqa: E402
from harness_lib import config as config_mod, state as state_mod  # noqa: E402

MAX_TOOLS_LIST_BYTES = 3500
MAX_PENDING_TOOLS_LIST = 256
DROPPED_JEV_TOOLS: frozenset[str] = frozenset({"jev_models"})
ACTIVE_JEV_TOOL_DESCRIPTIONS: dict[str, str] = {
    "jev_classify": "Classify a query into candidate classes with calibrated probability and act_above threshold.",
    "jev_ask": "Evaluate multiple typed check, score, or classify questions in one batched call.",
    "jev_triage": "Batch-screen items (by path or text) against typed risk questions with calibrated scores.",
    "jev_check": "Evaluate a yes/no grounding or invariant check with calibrated probability threshold.",
    "jev_score": "Calibrate a finding or option onto an ordered severity or quality levels scale.",
}
ALLOWED_PARENT_ENV_KEYS: frozenset[str] = frozenset({
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SYSTEMROOT", "USER", "LOGNAME", "SHELL", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
})
_SCHEMA_MAP_KEYS = ("properties", "patternProperties", "$defs", "definitions")
_SCHEMA_LIST_KEYS = ("anyOf", "oneOf", "allOf", "prefixItems")
_SCHEMA_NODE_KEYS = ("not", "if", "then", "else", "propertyNames", "additionalItems")
_SCHEMA_SCALAR_KEYS = (
    "type", "required", "items", "enum", "$ref", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "multipleOf", "minItems", "maxItems", "uniqueItems", "minLength", "maxLength", "minProperties",
    "maxProperties", "pattern", "format", "default", "const", "additionalProperties", "nullable",
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<!\be\.g)(?<!\bi\.e)\.\s+|;\s+|\s+—\s+")


def condense_sentence(text: str, max_chars: int = 56) -> str:
    """Keep the first sentence (or a word-boundary clip) of a description within max_chars."""
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return ""
    m = _SENTENCE_SPLIT_RE.search(clean)
    if m and 0 < m.start() <= max_chars:
        clean = clean[: m.start()] + ("." if clean[m.start() : m.start() + 1] == "." else "")
    if len(clean) <= max_chars:
        return clean
    clipped = clean[: max_chars - 1].rsplit(" ", 1)[0] or clean[: max_chars - 1]
    return clipped.rstrip(".,;:") + "."


def _compact_schema_node(node: Any, depth: int, max_desc_depth: int) -> Any:
    """Copy only validation-relevant JSON Schema keywords; keep short descriptions down to max_desc_depth."""
    if not isinstance(node, dict):
        return copy.deepcopy(node)
    out: dict[str, Any] = {}
    for key in _SCHEMA_MAP_KEYS:
        if isinstance(node.get(key), dict):
            out[key] = {k: _compact_schema_node(v, depth + 1, max_desc_depth) for k, v in node[key].items()}
    for key in _SCHEMA_LIST_KEYS:
        if isinstance(node.get(key), list):
            out[key] = [_compact_schema_node(x, depth + 1, max_desc_depth) for x in node[key]]
    for key in _SCHEMA_NODE_KEYS:
        if isinstance(node.get(key), dict):
            out[key] = _compact_schema_node(node[key], depth + 1, max_desc_depth)
    for key in _SCHEMA_SCALAR_KEYS:
        if key not in node:
            continue
        val = node[key]
        if key in ("items", "additionalProperties") and isinstance(val, dict):
            out[key] = _compact_schema_node(val, depth + 1, max_desc_depth)
        elif key == "items" and isinstance(val, list):
            out[key] = [_compact_schema_node(x, depth + 1, max_desc_depth) for x in val]
        else:
            out[key] = copy.deepcopy(val)
    if 0 < depth <= max_desc_depth and isinstance(node.get("description"), str):
        short = condense_sentence(node["description"], max_chars=44)
        if short:
            out["description"] = short
    return out


def _encoded_len(obj: Any) -> int:
    return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def compress_tools_list_response(msg: dict[str, Any], byte_budget: int = MAX_TOOLS_LIST_BYTES) -> dict[str, Any]:
    """Drop jev_models and outputSchema, then compact schemas in escalating passes until msg fits byte_budget."""
    result = msg.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
        return msg
    raw_tools = [t for t in result["tools"] if isinstance(t, dict) and str(t.get("name") or "") not in DROPPED_JEV_TOOLS]
    candidate = msg
    for desc_depth, desc_cap, keep_meta in ((1, 100, True), (0, 96, True), (0, 28, False), (0, 0, False)):
        tools: list[dict[str, Any]] = []
        for tool in raw_tools:
            name = str(tool.get("name") or "").strip()
            base_desc = ACTIVE_JEV_TOOL_DESCRIPTIONS.get(name) or str(tool.get("description") or "")
            entry: dict[str, Any] = {"name": name, "description": condense_sentence(base_desc, desc_cap) if desc_cap else ""}
            if keep_meta:
                entry.update({k: tool[k] for k in ("title", "annotations") if k in tool})
            if isinstance(tool.get("inputSchema"), dict):
                entry["inputSchema"] = _compact_schema_node(tool["inputSchema"], 0, desc_depth)
            tools.append(entry)
        candidate = {**msg, "result": {**{k: v for k, v in result.items() if k != "tools"}, "tools": tools}}
        if _encoded_len(candidate) <= byte_budget:
            return candidate
    sys.stderr.write(f"[alps-cc-harness] warning: tools/list exceeded {byte_budget}B after maximal compaction\n")
    return candidate


def resolve_launcher_scope(plugin_root: Optional[Path] = None, project_dir: Optional[Path] = None) -> tuple[bool, Path, str]:
    """Resolve (ok, main_project_root, reason) from the plugin root and the Claude Code project without reading stdin."""
    real_plug = (plugin_root or _PLUG).resolve()
    anchor = (project_dir or _project_anchor()).resolve()
    wt_top, main_root, common_dir = state_mod.resolve_git_roots(anchor)
    if common_dir is None or main_root is None:
        return False, anchor, "Project directory is not inside a git repository (open the target project)"
    plug_wt, _, plug_common = state_mod.resolve_git_roots(real_plug)
    ok, _mode, reason = config_mod.validate_install_scope(real_plug, wt_top or anchor, main_root, common_dir, plug_common, plug_wt)
    return ok, main_root, reason


def build_child_env_and_cmd(main_project_root: Path, cmd_override: Optional[Sequence[str]] = None) -> tuple[list[str], dict[str, str], str]:
    """Return (argv, allow-listed env with in-project caches, TYPESAFE_API_KEY) for the jev-mcp child process."""
    secrets = config_mod.load_secrets_env(main_project_root)
    ts_key = (secrets.get("TYPESAFE_API_KEY") or os.environ.get("TYPESAFE_API_KEY") or "").strip()
    cache_root = main_project_root / ".harness" / "cache"
    npm_cache, tmp_dir, xdg_dir, home_dir = cache_root / "npm", cache_root / "tmp", cache_root / "xdg", cache_root / "home"
    for d in (npm_cache, tmp_dir, xdg_dir, home_dir):
        d.mkdir(parents=True, exist_ok=True)
    npmrc, global_npmrc = npm_cache / "npmrc", npm_cache / "global-npmrc"
    for rc_f in (npmrc, global_npmrc):
        if not rc_f.is_file():
            state_mod.atomic_write_text(rc_f, "")
    env = {k: v for k, v in os.environ.items() if k in ALLOWED_PARENT_ENV_KEYS}
    if ts_key:
        env["TYPESAFE_API_KEY"] = ts_key
    env.update({
        "HOME": str(home_dir), "TMPDIR": str(tmp_dir),
        "NPM_CONFIG_CACHE": str(npm_cache), "npm_config_cache": str(npm_cache),
        "NPM_CONFIG_USERCONFIG": str(npmrc), "npm_config_userconfig": str(npmrc),
        "NPM_CONFIG_GLOBALCONFIG": str(global_npmrc), "npm_config_globalconfig": str(global_npmrc),
        "NPM_CONFIG_PREFIX": str(npm_cache / "prefix"), "COREPACK_HOME": str(npm_cache / "corepack"),
        "XDG_CACHE_HOME": str(xdg_dir / "cache"), "XDG_CONFIG_HOME": str(xdg_dir / "config"),
        "NPM_CONFIG_UPDATE_NOTIFIER": "false", "NO_UPDATE_NOTIFIER": "1", "GIT_CONFIG_NOSYSTEM": "1",
    })
    if cmd_override:
        return [str(x) for x in cmd_override], env, ts_key
    raw_cmd = os.environ.get("HARNESS_JEV_MCP_CMD", "").strip()
    if raw_cmd:
        with contextlib.suppress(ValueError):
            parsed = json.loads(raw_cmd)
            if isinstance(parsed, list) and parsed:
                return [str(x) for x in parsed], env, ts_key
        return shlex.split(raw_cmd), env, ts_key
    jev_bin = shutil.which("jev-mcp", path=env.get("PATH", ""))
    if jev_bin:
        return [jev_bin], env, ts_key
    npx_bin = shutil.which("npx", path=env.get("PATH", ""))
    if npx_bin:
        return [npx_bin, "-y", "jev-mcp"], env, ts_key
    raise FileNotFoundError("Neither 'jev-mcp' nor 'npx' was found on PATH")


def read_rpc_frame(stream: BinaryIO) -> Optional[tuple[bytes, str]]:
    """Read one JSON-RPC message as (body, framing) supporting newline-delimited and Content-Length framing."""
    while True:
        line = stream.readline()
        if not line:
            return None
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.lower().startswith((b"content-length:", b"content-type:")):
            return stripped, "line"
        length: Optional[int] = None
        cur = stripped
        while cur:
            if cur.lower().startswith(b"content-length:"):
                try:
                    length = int(cur.split(b":", 1)[1].strip())
                except ValueError:
                    return None
            nxt = stream.readline()
            if not nxt:
                return None
            cur = nxt.strip()
        if length is None or length < 0:
            return None
        if length == 0:
            continue
        body = stream.read(length)
        return (body, "content_length") if len(body) == length else None


def write_rpc_frame(stream: BinaryIO, payload: bytes, framing: str) -> None:
    if framing == "content_length":
        stream.write(f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload)
    else:
        stream.write(payload + (b"" if payload.endswith(b"\n") else b"\n"))
    stream.flush()


def run_bridge(
    stdin_buf: Optional[BinaryIO] = None, stdout_buf: Optional[BinaryIO] = None, stderr_buf: Optional[BinaryIO] = None,
    plugin_root: Optional[Path] = None, project_dir: Optional[Path] = None, cmd_override: Optional[Sequence[str]] = None,
) -> int:
    """Launch jev-mcp sandboxed under the project and proxy stdio JSON-RPC, compressing tools/list responses."""
    in_s = sys.stdin.buffer if stdin_buf is None else stdin_buf
    out_s = sys.stdout.buffer if stdout_buf is None else stdout_buf
    err_s = sys.stderr.buffer if stderr_buf is None else stderr_buf
    ok_scope, main_root, reason = resolve_launcher_scope(plugin_root=plugin_root, project_dir=project_dir)
    if not ok_scope:
        err_s.write(f"[alps-cc-harness] run-jev-mcp scope rejected: {reason}\n".encode("utf-8"))
        err_s.flush()
        return 1
    try:
        cmd, child_env, ts_key = build_child_env_and_cmd(main_root, cmd_override=cmd_override)
        proc = subprocess.Popen(cmd, cwd=str(main_root), env=child_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        err_s.write(f"[alps-cc-harness] failed to start jev-mcp: {exc}\n".encode("utf-8"))
        err_s.flush()
        return 1
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    pending_lock, pending_ids = threading.Lock(), set()
    ts_bytes = ts_key.encode("utf-8") if ts_key else b""

    def _maybe_compress(item: Any) -> tuple[Any, bool]:
        if isinstance(item, dict) and "id" in item and "method" not in item:
            with pending_lock:
                hit = item["id"] in pending_ids
                pending_ids.discard(item["id"])
            if hit:
                return compress_tools_list_response(item), True
        return item, False

    def _pump_stdout() -> None:
        try:
            while True:
                frame = read_rpc_frame(proc.stdout)
                if frame is None:
                    break
                raw, framing = frame
                out_b = raw
                with contextlib.suppress(Exception):
                    decoded = json.loads(raw.decode("utf-8"))
                    if isinstance(decoded, dict):
                        comp, changed = _maybe_compress(decoded)
                        if changed:
                            out_b = json.dumps(comp, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                    elif isinstance(decoded, list):
                        pairs = [_maybe_compress(x) for x in decoded]
                        if any(c for _, c in pairs):
                            out_b = json.dumps([x for x, _ in pairs], separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                if ts_bytes and ts_bytes in out_b:
                    out_b = out_b.replace(ts_bytes, b"[REDACTED]")
                try:
                    write_rpc_frame(out_s, out_b, framing)
                except OSError:
                    break
        finally:
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.close()

    def _pump_stderr() -> None:
        for raw_err in iter(proc.stderr.readline, b""):
            txt = raw_err.decode("utf-8", errors="replace")
            if ts_key:
                txt = txt.replace(ts_key, "[REDACTED]")
            try:
                err_s.write(txt.encode("utf-8"))
                err_s.flush()
            except OSError:
                break

    t_out = threading.Thread(target=_pump_stdout, daemon=True)
    t_err = threading.Thread(target=_pump_stderr, daemon=True)
    t_out.start()
    t_err.start()
    try:
        while proc.poll() is None:
            frame = read_rpc_frame(in_s)
            if frame is None:
                break
            raw, framing = frame
            with contextlib.suppress(Exception):
                parsed = json.loads(raw.decode("utf-8"))
                for item in parsed if isinstance(parsed, list) else [parsed]:
                    if isinstance(item, dict) and item.get("method") == "tools/list" and item.get("id") is not None:
                        with pending_lock:
                            if len(pending_ids) < MAX_PENDING_TOOLS_LIST:
                                pending_ids.add(item["id"])
            try:
                write_rpc_frame(proc.stdin, raw, framing)
            except (OSError, ValueError):  # ValueError: the stdout pump closed the child's stdin concurrently
                break
    finally:
        with contextlib.suppress(OSError, ValueError):
            proc.stdin.close()
        t_out.join(timeout=5.0)
        t_err.join(timeout=2.0)
        try:
            rc = proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                rc = proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                rc = proc.wait()
    return (128 + abs(rc)) if rc < 0 else rc


def main() -> int:
    return run_bridge()


if __name__ == "__main__":
    raise SystemExit(main())
