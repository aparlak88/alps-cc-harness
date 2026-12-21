"""Faz 2 unit tests: project-scoped jev launcher, cross-family review engine and operational shields.

Run with: python3 -m unittest discover -s tests -v   (stdlib only; providers are mocked, no network)
"""
from __future__ import annotations

import importlib.util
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
SCRIPTS_DIR = REPO_ROOT / "scripts"
LAUNCHER = SCRIPTS_DIR / "run-jev-mcp.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import harness_lib as hl  # noqa: E402
from harness_lib import state as state_mod  # noqa: E402

_GIT_ENV_KEYS = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
_SCRUBBED_TEST_ENV = (
    "CLAUDE_PROJECT_DIR", "HARNESS_REVIEW_PROVIDERS", "HARNESS_OPENROUTER_MODEL", "HARNESS_MAX_REVIEW_ROUNDS",
    "HARNESS_BASE_BRANCH", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY", "HARNESS_JEV_MCP_CMD", "HARNESS_REVIEW_TIMEOUT_SEC",
    "HARNESS_AGY_MODEL_PRE_PR", "HARNESS_AGY_EFFORT_PRE_PR", "HARNESS_OPENROUTER_MODEL_PRE_PR",
)


def _load_launcher():
    spec = importlib.util.spec_from_file_location("run_jev_mcp", LAUNCHER)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _bloated_jev_tools(extra_props: int = 0) -> list[dict]:
    """A jev-mcp style tools/list payload, deliberately ~5x over the 3,500 byte budget."""
    pad = " Verbose multi-sentence description (e.g. calibration note) with repeated usage disclaimers." * 5
    out_s = {"type": "object", "properties": {"p": {"type": "number", "description": "Score." + pad}}}
    q_def = {
        "type": "object", "additionalProperties": False, "required": ["id", "type", "question"],
        "properties": {
            "id": {"type": "string", "description": "ID." + pad},
            "type": {"type": "string", "enum": ["check", "score", "classify"], "description": "Mode." + pad},
            "question": {"type": "string", "description": "Prompt." + pad},
            "levels": {"type": "array", "uniqueItems": True, "items": {"type": "string"}, "description": "Scale." + pad},
        },
    }
    q_ref = {"$ref": "#/$defs/QuestionItem"}
    extra = {f"opt_field_{i}": {"type": "string", "description": f"Field {i} (e.g. value)." + pad} for i in range(extra_props)}
    specs = [
        ("jev_classify", ["classes", "query"], {"classes": {"type": "array", "items": {"type": "string"}, "minItems": 2, "description": "Classes." + pad}, "query": {"type": "string", "description": "Query." + pad}, "act_above": {"type": "number", "minimum": 0, "maximum": 1, "description": "Threshold." + pad}, **extra}, None),
        ("jev_ask", ["state", "questions"], {"state": {"type": "string", "description": "Context." + pad}, "questions": {"type": "array", "minItems": 1, "items": q_ref, "description": "Questions." + pad}}, {"QuestionItem": q_def}),
        ("jev_triage", ["items", "questions"], {"items": {"type": "array", "maxItems": 50, "items": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}, "path": {"type": "string"}}}, "description": "Items." + pad}, "questions": {"type": "array", "items": q_ref}}, {"QuestionItem": q_def}),
        ("jev_check", ["state", "question"], {"state": {"type": "string", "description": "Evidence." + pad}, "question": {"type": "string", "description": "Check." + pad}}, None),
        ("jev_score", ["state", "question", "levels"], {"state": {"type": "string"}, "question": {"type": "string"}, "levels": {"type": "array", "minItems": 2, "items": {"type": "string"}, "description": "Levels." + pad}}, None),
        ("jev_models", [], {"verbose": {"type": "boolean", "description": "Verbose." + pad}}, None),
    ]
    tools = []
    for name, req, props, defs in specs:
        in_s = {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object", "required": req, "properties": props, **({"$defs": defs} if defs else {})}
        tools.append({"name": name, "description": f"Tool {name} (e.g. calibrated)." + pad, "inputSchema": in_s, "outputSchema": out_s})
    return tools


class _TempRepoCase(unittest.TestCase):
    """An isolated git repository (branch main, one commit) with a scrubbed provider environment."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.root = self.tmp / "proj"
        self.root.mkdir()
        gcfg = self.tmp / "gitconfig"
        gcfg.write_text("", encoding="utf-8")
        self._saved_env = {k: os.environ.get(k) for k in (*_GIT_ENV_KEYS, *_SCRUBBED_TEST_ENV, "PATH")}
        for k in _SCRUBBED_TEST_ENV:
            os.environ.pop(k, None)
        os.environ.update({
            "GIT_CONFIG_GLOBAL": str(gcfg), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t.example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t.example.invalid",
        })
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

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def ctx(self, **overrides: object) -> hl.HarnessContext:
        return state_mod.build_context(plugin_root=REPO_ROOT, cwd=self.root, cli_overrides=overrides or None)


# ---------------------------------------------------------------------------
# Görev 1 — project-scoped jev launcher and tools/list schema compressor.
# ---------------------------------------------------------------------------

_FAKE_LINE_SERVER = """\
import json, os, sys
TOOLS = json.loads(os.environ.get('FAKE_TOOLS_JSON') or open(sys.argv[1]).read())
sys.stderr.write('child-stderr key=' + os.environ.get('TYPESAFE_API_KEY', '') + '\\n'); sys.stderr.flush()
for raw in sys.stdin:
    if not raw.strip():
        continue
    msg = json.loads(raw); mid, m = msg.get('id'), msg.get('method')
    if m == 'initialize':
        resp = {'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': '2024-11-05'}}
    elif m == 'tools/list':
        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/message', 'params': {}}) + '\\n')
        resp = {'jsonrpc': '2.0', 'id': mid, 'result': {'tools': TOOLS}}
    elif m == 'tools/call':
        keys = ('OPENROUTER_API_KEY', 'GITHUB_TOKEN', 'ANTHROPIC_API_KEY', 'AWS_SECRET_ACCESS_KEY', 'NPM_TOKEN', 'DATABASE_URL')
        resp = {'jsonrpc': '2.0', 'id': mid, 'result': {
            'echoParams': msg.get('params'), 'hasTypesafeKey': os.environ.get('TYPESAFE_API_KEY') == 'ts_live_secretvalue123456',
            'leakedSecrets': [k for k in keys if k in os.environ], 'cwd': os.getcwd(),
            'paths': {k: os.environ.get(k, '') for k in ('HOME', 'NPM_CONFIG_CACHE', 'NPM_CONFIG_GLOBALCONFIG', 'TMPDIR', 'XDG_CACHE_HOME')}}}
    else:
        continue
    sys.stdout.write(json.dumps(resp) + '\\n'); sys.stdout.flush()
"""

_FAKE_CL_SERVER = """\
import json, sys
TOOLS = json.loads(open(sys.argv[1]).read())
buf, out = sys.stdin.buffer, sys.stdout.buffer
while True:
    hdr = buf.readline()
    if not hdr:
        break
    if not hdr.lower().startswith(b'content-length:'):
        continue
    n = int(hdr.split(b':', 1)[1].strip())
    while buf.readline().strip():
        pass
    msg = json.loads(buf.read(n).decode('utf-8'))
    body = json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'tools': TOOLS}}).encode('utf-8')
    out.write(b'Content-Type: application/vscode-jsonrpc; charset=utf8\\r\\nContent-Length: ' + str(len(body)).encode() + b'\\r\\n\\r\\n' + body)
    out.flush()
"""


class JevLauncherTest(_TempRepoCase):
    def setUp(self) -> None:
        super().setUp()
        self.tools_file = self.tmp / "tools.json"
        self.tools_file.write_text(json.dumps(_bloated_jev_tools()), encoding="utf-8")

    def _server(self, name: str, body: str) -> Path:
        path = self.tmp / name
        path.write_text(body, encoding="utf-8")
        return path

    def test_stdio_bridge_compresses_tools_list_and_sandboxes_child(self) -> None:
        self.write(".harness/secrets.env", 'TYPESAFE_API_KEY="ts_live_secretvalue123456"\nOPENROUTER_API_KEY="sk-or-v1-shouldnotleak123456"\n')
        self.assertGreater(len(self.tools_file.read_bytes()), 15000)
        server = self._server("fake_jev.py", _FAKE_LINE_SERVER)
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "jev_classify", "arguments": {"classes": ["a", "b"], "query": "q"}}},
        ]
        env = dict(
            os.environ, CLAUDE_PROJECT_DIR=str(self.root), GITHUB_TOKEN="ghp_parentsecret1234567890", NPM_TOKEN="npm_secret",
            DATABASE_URL="postgres://secret", ANTHROPIC_API_KEY="sk-ant-api03-parentsecret123456", AWS_SECRET_ACCESS_KEY="awssecret",
            HARNESS_JEV_MCP_CMD=json.dumps([sys.executable, str(server), str(self.tools_file)]),
        )
        proc = subprocess.run([sys.executable, str(LAUNCHER)], cwd=self.tmp, env=env, input="\n".join(json.dumps(r) for r in reqs) + "\n", capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 4)
        self.assertEqual(json.loads(lines[1])["method"], "notifications/message")
        self.assertLessEqual(len(lines[2].encode("utf-8")), 3500)
        tools = json.loads(lines[2])["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["jev_classify", "jev_ask", "jev_triage", "jev_check", "jev_score"])
        self.assertTrue(all("outputSchema" not in t for t in tools))
        ask = next(t for t in tools if t["name"] == "jev_ask")["inputSchema"]
        self.assertEqual(ask["properties"]["questions"]["items"], {"$ref": "#/$defs/QuestionItem"})
        self.assertEqual(ask["$defs"]["QuestionItem"]["properties"]["type"]["enum"], ["check", "score", "classify"])
        self.assertTrue(ask["$defs"]["QuestionItem"]["properties"]["levels"]["uniqueItems"])
        self.assertEqual(ask["required"], ["state", "questions"])
        call = json.loads(lines[3])["result"]
        self.assertEqual(call["echoParams"], reqs[2]["params"])
        self.assertTrue(call["hasTypesafeKey"])
        self.assertEqual(call["leakedSecrets"], [])
        self.assertEqual(Path(call["cwd"]).resolve(), self.root)
        cache = (self.root / ".harness" / "cache").resolve()
        for key, val in call["paths"].items():
            self.assertTrue(str(Path(val).resolve()).startswith(str(cache) + os.sep), key)
        self.assertNotIn("ts_live_secretvalue123456", proc.stderr)
        self.assertIn("child-stderr key=[REDACTED]", proc.stderr)

    def test_content_length_framing_and_zero_writes_outside_project(self) -> None:
        self.write(".harness/secrets.env", "TYPESAFE_API_KEY=ts_live_auditkey987654\n")
        server = self._server("fake_cl.py", _FAKE_CL_SERVER)
        req_b = json.dumps({"jsonrpc": "2.0", "id": "cl-1", "method": "tools/list"}).encode("utf-8")
        framed = f"Content-Type: application/json\r\nContent-Length: {len(req_b)}\r\n\r\n".encode("ascii") + req_b
        runner = (
            "import importlib.util, io, json, os, sys\n"
            f"ROOT = {str(self.root)!r}\n"
            "BAD = []\n"
            "W = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC\n"
            "def _hook(ev, a):\n"
            "    if not a or isinstance(a[0], int):\n"
            "        return\n"
            "    writes = (ev == 'open' and ((isinstance(a[1], str) and any(c in a[1] for c in 'wax+')) or (isinstance(a[2], int) and a[2] & W))) or ev in ('os.mkdir', 'os.unlink', 'os.rename', 'os.remove')\n"
            "    if writes:\n"
            "        p = os.path.realpath(os.fsdecode(a[0]))\n"
            "        if not (p == ROOT or p.startswith(ROOT + '/')) and p != '/dev/null':\n"
            "            BAD.append((ev, p))\n"
            "sys.addaudithook(_hook)\n"
            f"spec = importlib.util.spec_from_file_location('m', {str(LAUNCHER)!r}); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
            f"out = io.BytesIO()\n"
            f"rc = mod.run_bridge(stdin_buf=io.BytesIO({framed!r}), stdout_buf=out, stderr_buf=io.BytesIO(), project_dir=__import__('pathlib').Path(ROOT), cmd_override=[sys.executable, {str(server)!r}, {str(self.tools_file)!r}])\n"
            "assert rc == 0 and not BAD, (rc, BAD)\n"
            "head, body = out.getvalue().split(b'\\r\\n\\r\\n', 1)\n"
            "assert head == b'Content-Length: %d' % len(body), head\n"
            "assert len(body) <= 3500 and len(json.loads(body)['result']['tools']) == 5\n"
        )
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), PYTHONDONTWRITEBYTECODE="1")
        res = subprocess.run([sys.executable, "-c", runner], cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, f"{res.stdout}\n{res.stderr}")

    def test_non_project_scope_is_rejected_without_writing(self) -> None:
        outside = self.tmp / "not-a-repo"
        outside.mkdir()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        proc = subprocess.run([sys.executable, str(LAUNCHER)], cwd=outside, env=env, input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("scope rejected", proc.stderr)
        self.assertEqual(list(outside.iterdir()), [])
        launcher = _load_launcher()
        ok, _, reason = launcher.resolve_launcher_scope(project_dir=outside)
        self.assertFalse(ok)
        self.assertIn("git", reason)
        ok_in, _, _ = launcher.resolve_launcher_scope(plugin_root=REPO_ROOT, project_dir=REPO_ROOT / "scripts")
        self.assertTrue(ok_in)

    def test_compressor_budget_worktree_root_and_frame_parser(self) -> None:
        launcher = _load_launcher()
        huge = {"jsonrpc": "2.0", "id": 9, "result": {"tools": _bloated_jev_tools(extra_props=18), "nextCursor": "c1"}}
        comp = launcher.compress_tools_list_response(huge)
        self.assertLessEqual(len(json.dumps(comp, separators=(",", ":")).encode("utf-8")), 3500)
        self.assertEqual(comp["result"]["nextCursor"], "c1")
        self.assertIn("opt_field_17", comp["result"]["tools"][0]["inputSchema"]["properties"])
        self.assertIs(launcher.compress_tools_list_response({"id": 1, "result": {"x": 1}})["result"]["x"], 1)
        self.assertIsNone(launcher.read_rpc_frame(io.BytesIO(b"Content-Type: x\r\nContent-Length: bad\r\n\r\n{}")))
        self.assertIsNone(launcher.read_rpc_frame(io.BytesIO(b"Content-Length: 10\r\n\r\n{}")))
        self.assertEqual(launcher.read_rpc_frame(io.BytesIO(b"\n{\"a\":1}\n")), (b'{"a":1}', "line"))
        self.assertEqual(launcher.condense_sentence("First part. Second part.", 40), "First part.")
        wt = self.tmp / "wt"
        self.git("worktree", "add", "-q", "-b", "faz-x", str(wt), "main")
        ok, root, _ = launcher.resolve_launcher_scope(plugin_root=REPO_ROOT, project_dir=wt)
        self.assertTrue(ok)
        self.assertEqual(root, self.root)
        cmd, env, key = launcher.build_child_env_and_cmd(self.root, cmd_override=["jev"])
        self.assertEqual((cmd, key), (["jev"], ""))
        self.assertNotIn("TYPESAFE_API_KEY", env)
        os.environ["HARNESS_JEV_MCP_CMD"] = "npx -y jev-mcp@1"
        self.assertEqual(launcher.build_child_env_and_cmd(self.root)[0], ["npx", "-y", "jev-mcp@1"])


if __name__ == "__main__":
    unittest.main()
