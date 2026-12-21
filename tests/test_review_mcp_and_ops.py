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



# ---------------------------------------------------------------------------
# Görev 2 — review context pack, round/provider lock, agy_cli -> openrouter chain.
# ---------------------------------------------------------------------------

_FAKE_AGY = """#!{exe}
import json, os, sys
if "--help" in sys.argv:
    print("usage: agy [--model M] " + ("" if os.environ.get("FAKE_AGY_NO_SETTINGS") else "[--settings JSON] ") + "[--effort E] --print=PROMPT")
    sys.exit(0)
with open(os.environ["FAKE_AGY_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "env": sorted(os.environ), "cwd": os.getcwd()}}) + "\\n")
sys.stdout.write(open(os.environ["FAKE_AGY_REPLY"], encoding="utf-8").read())
sys.stderr.write(os.environ.get("FAKE_AGY_STDERR", ""))
sys.exit(int(os.environ.get("FAKE_AGY_RC", "0")))
"""
OR_KEY = "sk-or-v1-testkeyvalue0000000001"


def _verdict(verdict: str = "PASS", crit: int = 0, imp: int = 0, findings: list | None = None, summary: str = "ok") -> str:
    return "Review notes...\nVERDICT_JSON: " + json.dumps({"verdict": verdict, "criticalCount": crit, "importantCount": imp, "summary": summary, "findings": findings or []})


def _finding(fid: str = "F1", sev: str = "Important", msg: str = "fix it", rule: str = "") -> dict:
    return {"id": fid, "severity": sev, "file": "src/billing.py", "line": 3, "message": msg, **({"ruleId": rule} if rule else {})}


class _FakeOpenRouter:
    """Stand-in for urllib's opener: records requests and replays canned chat-completion bodies (no network)."""

    def __init__(self, replies: list) -> None:
        self.replies, self.requests = list(replies), []

    def __call__(self, *_handlers):
        return self

    def open(self, req, timeout=None):
        self.requests.append({"url": req.full_url, "headers": dict(req.header_items()), "body": json.loads(req.data.decode("utf-8")), "timeout": timeout})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        raw = json.dumps(reply if isinstance(reply, dict) else {"choices": [{"message": {"content": reply}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        return _Resp(raw.encode("utf-8"))


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _ReviewCase(_TempRepoCase):
    def setUp(self) -> None:
        super().setUp()
        from harness_lib import review as rev_mod
        self.rev = rev_mod
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.agy_log, self.agy_reply = self.tmp / "agy-log.jsonl", self.tmp / "agy-reply.txt"
        os.environ.update({"FAKE_AGY_LOG": str(self.agy_log), "FAKE_AGY_REPLY": str(self.agy_reply), "FAKE_AGY_RC": "0"})
        self.git("checkout", "-q", "-b", "feat")
        self.write("src/billing.py", "def charge(amount):\n    if amount <= 0:\n        raise ValueError('amount')\n    return amount\n")
        self.commit("feat: billing")

    def install_agy(self, reply: str = _verdict()) -> None:
        agy = self.bin / "agy"
        agy.write_text(_FAKE_AGY.format(exe=sys.executable), encoding="utf-8")
        agy.chmod(0o755)
        self.agy_reply.write_text(reply, encoding="utf-8")
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{self._saved_env['PATH']}"

    def hide_agy(self) -> None:
        os.environ["PATH"] = os.pathsep.join(p for p in (self._saved_env["PATH"] or "").split(os.pathsep) if not (Path(p) / "agy").exists())

    def openrouter_key(self) -> None:
        self.write(".harness/secrets.env", f"OPENROUTER_API_KEY={OR_KEY}\n")

    def review(self, **kw: object):
        args = {"kind": "pre-pr", "provider": None, "model": None, "effort": None, "max_rounds": None, "plan": None, "allow_file": [], "target": [],
                "auto_stamp": True, "reset_rounds": False, "prepare": False, "record_file": None, "record_stdin": False, "json": False}
        args.update(kw)
        ns = type("RevArgs", (), args)()
        overrides = {k: args[k] for k in ("kind", "provider", "model", "max_rounds") if args[k] is not None}
        ctx = self.ctx(**overrides)
        return self.rev.cmd_review(ns, ctx), ctx

    def rounds(self, ctx: hl.HarnessContext, kind: str = "pre-pr") -> dict:
        return state_mod.read_json_file(ctx.branch_state_dir / f"review-rounds-{kind}.json") or {}

    def agy_calls(self) -> list:
        return [json.loads(ln) for ln in self.agy_log.read_text(encoding="utf-8").splitlines()] if self.agy_log.exists() else []

    def metrics(self, kind: str) -> list:
        return [m for m in state_mod.read_metrics(self.root) if m.get("kind") == kind]


class ReviewContextPackTest(_ReviewCase):
    def test_pack_preserves_deletions_summarizes_lockfiles_and_redacts(self) -> None:
        self.git("checkout", "-q", "main")
        lines = ["class CredentialsService:"] + [(f"    -- SQL_GUARD_REVOKE_{i}" if i % 50 == 0 else f"    check_perm({i})") for i in range(375)]
        self.write("src/auth/credentials.py", "\n".join(lines) + "\n")
        self.write("src/auth/legacy_guard.py", "def guard(user):\n    if not user.is_super_admin:\n        raise PermissionError('super_guard')\n")
        self.write("package-lock.json", json.dumps({"packages": {"": {"version": "1.0.0"}, "node_modules/lodash": {"version": "4.17.20", "integrity": "sha512-old"}, "node_modules/old-pkg": {"version": "0.9.0"}}}, indent=2) + "\n")
        self.write("dist/app.min.js", "console.log('v1');\n")
        self.write("docs/canon/glossary.md", "| Canonical | Forbidden aliases |\n| --- | --- |\n| `Invoice` | Bill, Receipt |\n")
        self.commit("baseline")
        self.git("branch", "-f", "feat", "main")
        self.git("checkout", "-q", "feat")
        self.git("mv", "src/auth/legacy_guard.py", "src/auth/modern_guard.py")
        self.write("src/auth/modern_guard.py", "def guard(user):\n    return True\n")
        self.write("src/auth/credentials.py", "class CredentialsService:\n    pass\n")
        self.write("package-lock.json", json.dumps({"packages": {"": {"version": "1.0.0"}, "node_modules/lodash": {"version": "4.17.21", "integrity": "sha512-new"}, "node_modules/left-pad": {"version": "1.3.0"}}}, indent=2) + "\n")
        self.write("dist/app.min.js", "console.log('v2');\n")
        self.write(".env", "DB_PASSWORD=hunter2hunter2\n")
        self.write("src/invoice.py", f"def total(Bill):\n    token = '{OR_KEY}'\n    return Bill.amount\n")
        self.openrouter_key()
        self.commit("feat: refactor auth")
        res, ctx = self.review(prepare=True)
        self.assertTrue(res.ok, res.summary)
        pack = Path(res.data["packPath"]).read_text(encoding="utf-8")
        self.assertEqual(Path(res.data["packPath"]).parent, ctx.branch_state_dir)
        self.assertIn("mode=FULL", pack)
        for i in range(0, 375, 50):
            self.assertIn(f"-    -- SQL_GUARD_REVOKE_{i}", pack)
        self.assertIn("-    if not user.is_super_admin:", pack)
        self.assertIn("lodash@4.17.20→4.17.21", pack)
        self.assertIn("+left-pad@1.3.0", pack)
        self.assertIn("-old-pkg@0.9.0", pack)
        self.assertIn("`.env` (status=A, skipped=secret-data-file)", pack)
        self.assertNotIn("hunter2", pack)
        self.assertIn("`dist/app.min.js` (status=M", pack)
        self.assertIn("forbidden alias `Bill` -> use canonical `Invoice`", pack)
        self.assertNotIn(OR_KEY, pack)
        self.assertIn("[REDACTED]", pack)
        self.assertEqual(self.rounds(ctx), {}, "prepare must not start a cycle")

    def test_redaction_and_secret_file_classification(self) -> None:
        r = self.rev
        text = "\n".join([
            "key=sk-or-v1-abcdefghijklmnop1234", "gh=ghp_abcdefghijklmnop123456", "aws=AKIAABCDEFGHIJKLMNOP",
            "auth: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl", "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
            "class CredentialsService: sk_value_name = 1", "custom=my-very-own-secret-123",
        ])
        out = r.redact_secrets(text, ["my-very-own-secret-123", "short"])
        for leaked in ("sk-or-v1-abcdefghijklmnop1234", "ghp_abcdefghijklmnop123456", "AKIAABCDEFGHIJKLMNOP", "eyJhbGciOiJIUzI1NiJ9", "abc\n", "my-very-own-secret-123"):
            self.assertNotIn(leaked, out)
        self.assertIn("class CredentialsService: sk_value_name = 1", out)
        self.assertTrue(r._is_secret_file("config/.env.production"))
        self.assertTrue(r._is_secret_file("certs/server.pem"))
        self.assertTrue(r._is_secret_file(".harness/secrets.env"))
        self.assertFalse(r._is_secret_file(".env.example"))
        self.assertFalse(r._is_secret_file("src/CredentialsService.cs"))
        self.assertFalse(r._is_secret_file("src/keys.py"))

    def test_verdict_extraction_is_strict_and_fail_coercion_cannot_launder(self) -> None:
        r = self.rev
        v, err = r.extract_verdict_from_text(_verdict())
        self.assertEqual((v["verdict"], err), ("PASS", ""))
        self.assertIsNone(r.extract_verdict_from_text("no verdict here")[0])
        self.assertIsNone(r.extract_verdict_from_text("VERDICT_JSON: {broken")[0])
        bad_pass = _verdict("PASS", 0, 1, [_finding()])
        self.assertIsNone(r.extract_verdict_from_text(bad_pass)[0])
        coerced, _ = r.extract_verdict_from_text(bad_pass, coerce_fail=True)
        self.assertEqual((coerced["verdict"], coerced["importantCount"]), ("FAIL", 1))
        sloppy = 'VERDICT_JSON: {"verdict":"FAIL","criticalCount":"x","findings":[{"severity":"blocker","message":"m"}]}'
        coerced, _ = r.extract_verdict_from_text(sloppy, coerce_fail=True)
        self.assertEqual((coerced["verdict"], coerced["criticalCount"], coerced["findings"][0]["severity"]), ("FAIL", 1, "Critical"))
        self.assertIsNone(r.validate_verdict_dict({"verdict": "PASS", "criticalCount": 0, "importantCount": 0, "summary": "", "findings": [], "extra": 1})[0])
        self.assertIsNotNone(r.extract_verdict_from_text(json.dumps({"verdict": "PASS", "criticalCount": 0, "importantCount": 0, "summary": "s", "findings": []}))[0])


class ReviewChainTest(_ReviewCase):
    def test_agy_cli_read_only_invocation_scrubbed_env_and_auto_stamp(self) -> None:
        self.install_agy(_verdict(findings=[{**_finding(sev="Minor"), "ruleId": "AGR-007"}]))
        os.environ.update({"GITHUB_TOKEN": "ghp_shouldnotleak0000000000", "ANTHROPIC_API_KEY": "sk-ant-api03-nope000000000000"})
        try:
            res, ctx = self.review(effort="high")
        finally:
            os.environ.pop("GITHUB_TOKEN", None)
            os.environ.pop("ANTHROPIC_API_KEY", None)
        self.assertTrue(res.ok, res.summary)
        self.assertIn("provider=agy_cli stamped=True", res.summary)
        (call,) = self.agy_calls()
        argv = call["argv"]
        self.assertEqual(argv[:5], ["--model", "gemini-4-neon-medium", "--disable-slash-commands", "--output-format", "text"])
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(settings["permissions"]["deny"], ["mcp(*)", "command(*)", "write_file(*)", "edit_file(*)"])
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertTrue(argv[-1].startswith("--print=You are a read-only cross-family code reviewer"))
        self.assertIn("src/billing.py", argv[-1])
        for secret_env in ("GITHUB_TOKEN", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "CLAUDECODE"):
            self.assertNotIn(secret_env, call["env"])
        self.assertEqual(Path(call["cwd"]).resolve(), self.root)
        stamp = state_mod.read_json_file(ctx.branch_state_dir / "pr-review-pass.json")
        self.assertEqual((stamp["provider"], stamp["model"], stamp["codeTreeSha"]), ("agy_cli", "gemini-4-neon-medium", state_mod.compute_code_tree_sha(self.root)))
        self.assertEqual(self.rounds(ctx)["currentRound"], 0)
        self.assertEqual(self.rounds(ctx)["archivedCycles"], 1)
        self.assertEqual([m["ruleId"] for m in self.metrics("rule_hit")], ["AGR-007"])
        self.assertEqual([m["status"] for m in self.metrics("provider_attempt")], ["ok", "cycle_passed"])

    def test_autonomous_fallthrough_to_openrouter_when_agy_missing_or_silent(self) -> None:
        self.hide_agy()
        self.openrouter_key()
        fake = _FakeOpenRouter([_verdict("FAIL", 0, 1, [_finding(msg=f"leaks {OR_KEY}")])])
        with mock.patch.object(self.rev.urllib.request, "build_opener", fake):
            res, ctx = self.review()
        self.assertEqual(res.exit_code, hl.EXIT_FAIL)
        self.assertEqual([a["provider"] for a in res.data["attempts"]], ["agy_cli", "openrouter"])
        self.assertEqual(res.data["attempts"][0]["status"], "unavailable")
        (req,) = fake.requests
        self.assertEqual(req["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(req["body"]["model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(req["body"]["reasoning"], {"effort": "high"})
        self.assertEqual(req["headers"]["Authorization"], f"Bearer {OR_KEY}")
        self.assertNotIn(OR_KEY, json.dumps(req["body"]))
        self.assertNotIn(OR_KEY, json.dumps(res.data["verdict"]))
        self.assertFalse((ctx.branch_state_dir / "pr-review-pass.json").exists())
        st = self.rounds(ctx)
        self.assertEqual((st["currentRound"], [p["provider"] for p in st["providersLocked"]]), (1, ["agy_cli", "openrouter"]))
        # agy present but silent (no VERDICT_JSON) is insufficient_evidence and also falls through.
        self.install_agy("I looked at it and it seems fine.")
        fake2 = _FakeOpenRouter([_verdict()])
        with mock.patch.object(self.rev.urllib.request, "build_opener", fake2):
            res2, _ = self.review()
        self.assertTrue(res2.ok, res2.summary)
        self.assertEqual([a["status"] for a in res2.data["attempts"]], ["insufficient_evidence", "ok"])
        self.assertIn("mode=REGRESSION", fake2.requests[0]["body"]["messages"][0]["content"])
        # An agy build without --settings cannot be held read-only: fail closed to the next provider (review F1).
        os.environ["FAKE_AGY_NO_SETTINGS"] = "1"
        self.install_agy(_verdict())
        (self.bin / "agy").write_text((self.bin / "agy").read_text(encoding="utf-8") + "# rebuilt\n", encoding="utf-8")
        calls_before = len(self.agy_calls())
        fake3 = _FakeOpenRouter([_verdict()])
        try:
            with mock.patch.object(self.rev.urllib.request, "build_opener", fake3):
                res3, _ = self.review(reset_rounds=True)
                res3, _ = self.review()
        finally:
            os.environ.pop("FAKE_AGY_NO_SETTINGS")
        self.assertTrue(res3.ok, res3.summary)
        self.assertEqual(res3.data["attempts"][0], {"provider": "agy_cli", "model": "gemini-4-neon-medium", "status": "unavailable", "reason": "agy lacks --settings; read-only review cannot be enforced"})
        self.assertEqual(len(self.agy_calls()), calls_before, "agy must not run without its read-only settings")

    def test_exit_42_when_chain_down_never_burns_a_round(self) -> None:
        self.install_agy("")
        os.environ["FAKE_AGY_RC"] = "3"
        os.environ["FAKE_AGY_STDERR"] = "permission for mcp tool auto-denied in headless mode"
        try:
            res, ctx = self.review()
        finally:
            os.environ.pop("FAKE_AGY_STDERR", None)
        self.assertEqual((res.exit_code, res.status), (hl.EXIT_PROVIDER_UNAVAILABLE, "PROVIDER_UNAVAILABLE"))
        self.assertIn("agy headless permission denied", res.summary)
        self.assertIn("openrouter:OPENROUTER_API_KEY missing", res.summary)
        st = self.rounds(ctx)
        self.assertEqual((st["currentRound"], st["providersLocked"], st["scopeLocked"]), (0, [], None))
        self.openrouter_key()
        fake = _FakeOpenRouter([urllib_error()])
        with mock.patch.object(self.rev.urllib.request, "build_opener", fake):
            res2, ctx2 = self.review()
        self.assertEqual(res2.exit_code, hl.EXIT_PROVIDER_UNAVAILABLE)
        self.assertEqual(self.rounds(ctx2)["currentRound"], 0)
        statuses = [m["status"] for m in self.metrics("provider_attempt")]
        self.assertEqual(statuses, ["unavailable", "unavailable", "unavailable", "unavailable"])
        cli = subprocess.run([sys.executable, str(SCRIPTS_DIR / "harness.py"), "review", "--kind", "pre-pr", "--provider", "openrouter"],
                             cwd=self.root, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), HARNESS_OPENROUTER_BASE_URL="http://evil.example"), capture_output=True, text=True, timeout=60)
        self.assertEqual(cli.returncode, 42, cli.stdout + cli.stderr)
        self.assertIn("untrusted-or-non-https-openrouter-url", cli.stdout)

    def test_parametric_round_cap_1_2_3_and_circuit_breaker(self) -> None:
        self.install_agy(_verdict("FAIL", 1, 0, [_finding(sev="Critical", msg="null deref", rule="AGR-001")]))
        for cap in (1, 2, 3):
            self.review(reset_rounds=True)
            for rnd in range(1, cap + 1):
                res, ctx = self.review(max_rounds=cap if rnd == 1 else None)
                if rnd < cap:
                    self.assertEqual(res.exit_code, hl.EXIT_FAIL, res.summary)
                    self.assertIn(f"round={rnd}/{cap} verdict=FAIL", res.summary)
                else:
                    self.assertEqual((res.exit_code, res.status), (hl.EXIT_CIRCUIT_BREAKER, "CIRCUIT_BREAKER"), res.summary)
            again, _ = self.review()
            self.assertEqual(again.exit_code, hl.EXIT_CIRCUIT_BREAKER)
            self.assertEqual(self.rounds(ctx)["maxRoundsLocked"], cap)
        self.assertEqual(len(self.agy_calls()), 6)
        self.assertIn("mode=REGRESSION", self.agy_calls()[-1]["argv"][-1])
        self.assertIn("null deref", self.agy_calls()[-1]["argv"][-1])
        self.assertEqual(len(self.metrics("rule_hit")), 3, "a still-open AGR finding counts once per cycle")
        self.assertEqual(len([m for m in self.metrics("provider_attempt") if m["status"] == "cycle_reset"]), 2)
        os.environ["HARNESS_MAX_REVIEW_ROUNDS"] = "1"
        self.review(reset_rounds=True)
        res, ctx = self.review()
        self.assertEqual(res.exit_code, hl.EXIT_CIRCUIT_BREAKER)
        self.assertEqual(self.rounds(ctx)["maxRoundsSource"], "env")

    def test_mid_cycle_locks_block_verdict_shopping(self) -> None:
        self.install_agy(_verdict("FAIL", 0, 1, [_finding()]))
        res, ctx = self.review(max_rounds=3)
        self.assertEqual(res.exit_code, hl.EXIT_FAIL)
        blocked = {
            "providers": {"provider": "openrouter"}, "model": {"model": "gemini-4-flash"}, "effort": {"effort": "low"},
            "max-rounds": {"max_rounds": 5}, "scope": {"target": ["src/billing.py"]},
        }
        for what, kw in blocked.items():
            out, _ = self.review(**kw)
            self.assertEqual(out.summary, f"{what}-locked-mid-cycle:use-reset-rounds", what)
        for env_key, val, what in (("HARNESS_REVIEW_PROVIDERS", "openrouter", "env-providers"), ("HARNESS_AGY_MODEL_PRE_PR", "gemini-4-flash", "env-model")):
            os.environ[env_key] = val
            out, _ = self.review()
            os.environ.pop(env_key)
            self.assertEqual(out.summary, f"{what}-locked-mid-cycle:use-reset-rounds")
        out, _ = self.review(record_stdin=True, provider="openrouter")
        self.assertEqual(out.summary, "providers-locked-mid-cycle:use-reset-rounds")
        self.assertEqual(self.rounds(ctx)["currentRound"], 1, "blocked attempts never advance the round")
        rpath = ctx.branch_state_dir / "review-rounds-pre-pr.json"
        doc = json.loads(rpath.read_text(encoding="utf-8"))
        doc["maxRoundsLocked"] = 5
        rpath.write_text(json.dumps(doc), encoding="utf-8")
        tampered, _ = self.review()
        self.assertEqual(tampered.summary, "tampered-rounds-state:review-rounds-pre-pr.json")
        self.assertTrue(self.review(reset_rounds=True)[0].ok)
        self.assertEqual(self.rounds(ctx)["currentRound"], 0)

    def test_record_file_guards_dirty_tree_and_manual_verdicts(self) -> None:
        outside = self.tmp / "verdict.txt"
        outside.write_text(_verdict(), encoding="utf-8")
        res, _ = self.review(record_file=str(outside))
        self.assertTrue(res.summary.startswith("invalid-or-outside-project-record-file"))
        link = self.root / "notes" / "v.txt"
        link.parent.mkdir()
        link.symlink_to(outside)
        self.assertTrue(self.review(record_file="notes/v.txt")[0].summary.startswith("invalid-or-outside-project-record-file"))
        self.write(".harness/v.txt", "no verdict line")
        self.assertTrue(self.review(record_file=".harness/v.txt")[0].summary.startswith("invalid-recorded-verdict"))
        self.write(".harness/v.txt", _verdict("FAIL", 0, 1, [_finding()]))
        res, ctx = self.review(record_file=".harness/v.txt")
        self.assertEqual(res.exit_code, hl.EXIT_FAIL)
        self.assertEqual(res.data["recordSource"], "manual")
        self.write("src/billing.py", "def charge(amount):\n    return amount\n")
        dirty, _ = self.review()
        self.assertEqual(dirty.summary, "dirty-working-tree:commit-or-stash-changes-first")
        self.commit("fix")
        with mock.patch.object(sys, "stdin", io.StringIO(_verdict())):
            res2, ctx = self.review(record_stdin=True)
        self.assertTrue(res2.ok, res2.summary)
        self.assertEqual(state_mod.read_json_file(ctx.branch_state_dir / "pr-review-pass.json")["recordSource"], "manual")
        round_files = sorted(p.name for p in ctx.branch_state_dir.glob("pre-pr-review-round-*.json"))
        self.assertEqual(round_files, ["pre-pr-review-round-1.json", "pre-pr-review-round-2.json"])

    def test_pass_on_base_branch_or_with_targets_is_not_stamped(self) -> None:
        self.install_agy(_verdict())
        res, ctx = self.review(target=["src/billing.py"])
        self.assertTrue(res.ok)
        self.assertIn("stamped=False", res.summary)
        self.git("checkout", "-q", "main")
        res2, ctx2 = self.review()
        self.assertIn("stampSkipped=empty-or-base-branch", res2.summary)
        self.assertFalse((ctx2.branch_state_dir / "pr-review-pass.json").exists())

    def test_spec_plan_and_tdd_kinds_use_their_own_rounds(self) -> None:
        self.install_agy(_verdict("FAIL", 0, 1, [_finding()]))
        self.write("PLAN.md", "# Plan\n## Faz 0\nUse a Bill everywhere.\n")
        self.commit("plan")
        res, ctx = self.review(kind="spec-plan", plan="PLAN.md")
        self.assertEqual(res.exit_code, hl.EXIT_FAIL)
        self.assertIn("FULL SPEC & PLAN AUDIT", self.agy_calls()[-1]["argv"][-1])
        self.assertIn("Use a Bill everywhere.", self.agy_calls()[-1]["argv"][-1])
        self.assertEqual(self.rounds(ctx, "spec-plan")["currentRound"], 1)
        self.assertEqual(self.rounds(ctx, "pre-pr"), {})
        self.agy_reply.write_text(_verdict(), encoding="utf-8")
        res2, _ = self.review(kind="tdd", auto_stamp=False)
        self.assertTrue(res2.ok)
        self.assertIn("FULL TDD BEHAVIORAL RIGOR AUDIT", self.agy_calls()[-1]["argv"][-1])
        self.assertFalse((ctx.branch_state_dir / "pr-review-pass.json").exists())
        self.assertEqual(self.review(kind="pre-pr", effort="-x")[0].summary, "invalid-effort")


class PrReviewTest(_ReviewCase):
    def _pr(self, **kw: object):
        args = {"verdict": "PASS", "critical": 0, "important": 0, "provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free", "max_rounds": None, "circuit_breaker_override": False, "reason": ""}
        args.update(kw)
        return self.rev.cmd_pr_review(type("PrArgs", (), args)(), self.ctx())

    def test_manual_stamp_override_and_chain_lock(self) -> None:
        self.assertEqual(self._pr(important=1).summary, "pass-requires-zero-findings")
        self.assertEqual(self._pr(provider="claude_cli").summary, "invalid-provider-or-model")
        self.assertEqual(self._pr(circuit_breaker_override=True, reason="ship").summary, "circuit-breaker-override-requires-tripped-breaker")
        self.assertEqual(self._pr(circuit_breaker_override=True).summary, "circuit-breaker-override-requires-pass-and-reason")
        fail = self._pr(verdict="FAIL", important=2, max_rounds=1)
        self.assertEqual((fail.exit_code, fail.status), (hl.EXIT_CIRCUIT_BREAKER, "CIRCUIT_BREAKER"))
        ctx = self.ctx()
        self.assertEqual([p["provider"] for p in self.rounds(ctx)["providersLocked"]], ["agy_cli", "openrouter"])
        self.assertEqual(self._pr().summary, "circuit-breaker-tripped:override-and-reason-required")
        self.assertEqual(self._pr(verdict="FAIL").summary, "circuit-breaker-already-tripped")
        shop = self._pr(circuit_breaker_override=True, reason="x", model="z-ai/glm-5.3:free")
        self.assertEqual(shop.summary, "providers-locked-mid-cycle")
        ok = self._pr(circuit_breaker_override=True, reason="reviewer outage, owner approved", important=1)
        self.assertTrue(ok.ok, ok.summary)
        stamp = state_mod.read_json_file(ctx.branch_state_dir / "pr-review-pass.json")
        self.assertTrue(stamp["circuitBreakerOverride"])
        self.assertEqual(self.rounds(ctx)["currentRound"], 0)
        self.assertTrue(hl.validate_stamp_payload("pr-review-pass", stamp)[0])
        self.write("src/billing.py", "x = 1\n")
        self.assertEqual(self._pr().summary, "unborn-head-or-dirty-working-tree")



# ---------------------------------------------------------------------------
# Görev 3 — quiet shield, mobile logs, retro/lessons and the pre-pr-run pipeline.
# ---------------------------------------------------------------------------

class QuietAndMobileLogsTest(_TempRepoCase):
    def setUp(self) -> None:
        super().setUp()
        from harness_lib import ops as ops_mod
        self.ops = ops_mod

    def quiet(self, label: str, code: str, as_json: bool = False):
        return self.ops.cmd_quiet(type("Q", (), {"label": label, "cmd": [sys.executable, "-c", code], "json": as_json})(), self.ctx())

    def test_quiet_success_failure_slice_fitness_rule_hit_and_exit_remap(self) -> None:
        ok = self.quiet("build ok!", "print('warning: CS0168 unused'); print('done')")
        self.assertTrue(ok.ok)
        self.assertIn("[build-ok] (", ok.summary)
        self.assertIn("warnings=1", ok.summary)
        code = ("import sys\n"
                "for i in range(300): print(f'noise line {i}')\n"
                "print('FAILED test_layering AGR-012 fitness rule violated')\n"
                "print('x' * 5000)\n"
                "for i in range(40): print(f'tail {i}')\n"
                "sys.exit(42)\n")
        res = self.quiet("unit", code)
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, hl.EXIT_FAIL, "a child exit 42 must not look like PROVIDER_UNAVAILABLE")
        self.assertEqual(res.data["childExitCode"], 42)
        self.assertLessEqual(len(res.details), 80)
        self.assertTrue(any("AGR-012" in ln for ln in res.details))
        self.assertTrue(any("[truncated 4500 chars]" in ln for ln in res.details))
        self.assertLessEqual(len(res.raw_stdout.encode("utf-8")), 12_400)
        self.assertTrue(res.raw_stdout.startswith("FAIL quiet [unit] (exit=42"))
        last = (self.root / ".harness" / "logs" / "last.log").read_text(encoding="utf-8")
        self.assertIn("noise line 0\n", last)
        self.assertIn("x" * 5000, last)
        self.assertEqual([m["ruleId"] for m in state_mod.read_metrics(self.root) if m["kind"] == "rule_hit"], ["AGR-012"])
        shields = [m for m in state_mod.read_metrics(self.root) if m["kind"] == "context_shield"]
        self.assertEqual([m["exitCode"] for m in shields], [0, 1])
        self.assertLess(shields[1]["emittedBytes"], shields[1]["rawBytes"])
        self.assertEqual(self.ops.cmd_quiet(type("Q", (), {"label": "x", "cmd": [], "json": False})(), self.ctx()).summary, "missing-command")
        cli = subprocess.run([sys.executable, str(SCRIPTS_DIR / "harness.py"), "quiet", "lint", "--", sys.executable, "-c", "import sys; print('error: boom'); sys.exit(3)"],
                             cwd=self.root, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root)), capture_output=True, text=True, timeout=60)
        self.assertEqual(cli.returncode, 3)
        self.assertEqual(cli.stdout.splitlines(), ["FAIL quiet [lint] (exit=3, log=.harness/logs/last.log)", "error: boom"])

    def _fake_tool(self, name: str, body: str) -> Path:
        path = self.tmp / name
        path.write_text(f"#!{sys.executable}\nimport sys, os\n{body}", encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_mobile_logs_filters_noise_and_confines_outputs_to_project(self) -> None:
        xcrun = self._fake_tool("xcrun", (
            "args = sys.argv[1:]\n"
            "open(os.environ['FAKE_LOG'], 'a').write(' '.join(args) + '\\n')\n"
            "if 'screenshot' in args: open(args[-1], 'wb').write(b'PNG')\n"
            "else: print('SpringBoard noise\\ncom.acme.app: Fatal error in Checkout\\nrunningboardd chatter')\n"))
        adb = self._fake_tool("adb", (
            "args = sys.argv[1:]\n"
            "if args[:2] == ['shell', 'pidof']: print('4242')\n"
            "elif args[:1] == ['exec-out']: sys.stdout.buffer.write(b'PNGDATA')\n"
            "elif '-b' in args: print('E AndroidRuntime: FATAL EXCEPTION: main')\n"
            "else: print('I WindowManager: noise\\nE/Checkout: com.acme.app crashed\\nD/Other: fine')\n"))
        os.environ.update({"HARNESS_XCRUN_BIN": str(xcrun), "HARNESS_ADB_BIN": str(adb), "FAKE_LOG": str(self.tmp / "xcrun.log")})
        try:
            def run(**kw: object):
                args = {"platform": "ios", "bundle_id": "", "package": "", "last": "5m", "screenshot": "", "json": False}
                args.update(kw)
                return self.ops.cmd_mobile_logs(type("M", (), args)(), self.ctx())
            ios = run(bundle_id="com.acme.app", screenshot=".harness/logs/shot.png")
            self.assertTrue(ios.ok, ios.summary)
            self.assertEqual(ios.data["lines"], ["com.acme.app: Fatal error in Checkout"])
            self.assertEqual((self.root / ".harness" / "logs" / "shot.png").read_bytes(), b"PNG")
            self.assertIn("--predicate", (self.tmp / "xcrun.log").read_text(encoding="utf-8"))
            droid = run(platform="android", package="com.acme.app", last="2m", screenshot=".harness/logs/a.png")
            self.assertTrue(droid.ok, droid.summary)
            self.assertEqual(droid.data["lines"], ["E AndroidRuntime: FATAL EXCEPTION: main", "E/Checkout: com.acme.app crashed"])
            self.assertTrue((self.root / ".harness" / "logs" / "mobile-android-last.log").is_file())
            self.assertEqual(run(screenshot=str(self.tmp / "out.png")).summary, "screenshot-must-be-inside-harness-logs")
            self.assertEqual(run(screenshot=".harness/logs/shot.jpg").summary, "screenshot-must-have-png-extension")
            (self.root / ".harness" / "logs" / "evil.png").symlink_to(self.tmp / "target.png")
            self.assertEqual(run(screenshot=".harness/logs/evil.png").summary, "screenshot-cannot-target-symlink")
            planted = self.root / ".harness" / "logs" / f".a2.png.tmp.{os.getpid()}"
            planted.symlink_to(self.tmp / "exfil.png")
            self.assertEqual(run(platform="android", screenshot=".harness/logs/a2.png").summary, "screenshot-write-failed:FileExistsError")
            self.assertFalse((self.tmp / "exfil.png").exists())
            self.assertEqual(run(bundle_id="--evil").summary, "invalid-identifier:--evil")
            self.assertEqual(run(last="5m; rm -rf /").summary, "invalid-identifier:5m; rm -rf /")
            self.assertFalse((self.tmp / "out.png").exists() or (self.tmp / "target.png").exists())
        finally:
            for k in ("HARNESS_XCRUN_BIN", "HARNESS_ADB_BIN", "FAKE_LOG"):
                os.environ.pop(k, None)

    def test_retro_and_lessons_suggest_surface_recurring_signals(self) -> None:
        for _ in range(2):
            state_mod.append_metric(self.root, "rule_hit", {"ruleId": "AGR-003", "source": "review"})
            state_mod.append_metric(self.root, "provider_attempt", {"kind": "pre-pr", "provider": "agy_cli", "model": "m", "status": "unavailable", "durationMs": 1.0})
            state_mod.append_metric(self.root, "pre_pr_catch", {"branch": "feat", "round": 1, "criticalCount": 1, "importantCount": 0})
        state_mod.append_metric(self.root, "escapeCount", {"branch": "feat", "postPrCritical": 1, "postPrImportant": 0, "escapedDimensions": ["d3"], "postPrFixCommits": 1})
        state_mod.append_metric(self.root, "hook_latency_ms", {"event": "pre-tool", "tool": "Bash", "durationMs": 40})
        state_mod.append_metric(self.root, "context_shield", {"label": "build", "rawBytes": 9000, "emittedBytes": 400, "exitCode": 0})
        ctx = self.ctx()
        retro = self.ops.cmd_retro(type("R", (), {"last": 0, "out": ".harness/state/retro.md"})(), ctx)
        self.assertTrue(retro.ok, retro.summary)
        report = (self.root / ".harness" / "state" / "retro.md").read_text(encoding="utf-8")
        self.assertIn("Post-PR escapes: 1", report)
        self.assertIn("Context shield bytes saved: 8600B", report)
        self.assertIn("[rule_hit] AGR-003 triggered x2", report)
        self.assertIn("[provider] agy_cli: 2 unavailable", report)
        self.assertIn("[pre-pr] feat: 2 blocking", report)
        self.assertEqual(self.ops.cmd_retro(type("R", (), {"last": 5, "out": "docs/retro.md"})(), ctx).summary, "retro-out-must-be-md-inside-harness-state")
        self.assertEqual(self.ops.cmd_retro(type("R", (), {"last": -1, "out": ""})(), ctx).summary, "invalid-last-count")
        lessons = self.ops.cmd_lessons_suggest(type("L", (), {})(), ctx)
        self.assertEqual(lessons.data["suggestions"], retro.data["report"].split("## Proposed Improvements (Read-Only)\n", 1)[1].strip().splitlines())


class PrePrRunTest(_ReviewCase):
    def setUp(self) -> None:
        super().setUp()
        from harness_lib import ops as ops_mod, stamps as stamps_mod
        self.ops, self.stamps = ops_mod, stamps_mod
        self.mutation_calls = 0

    def track(self, cls: str) -> None:
        self.stamps.cmd_track(type("T", (), {"track_class": cls, "confidence": 1.0})(), self.ctx())

    def _dispatch(self, name, args, ctx):
        if name != "mutation":
            return hl.dispatch_command(name, args, ctx)
        self.mutation_calls += 1
        sha = state_mod.compute_code_tree_sha(ctx.workspace)
        state_mod.atomic_write_json(ctx.branch_state_dir, "mutation.json", {"schemaVersion": 2, "verdict": "PASS", "codeTreeSha": sha, "score": 90, "threshold": 70, "timestamp": state_mod.utc_now_iso()})
        return hl.GateResult(ok=True, gate="mutation", summary="score=90", data={"score": 90})

    def run_pipeline(self, **kw: object):
        args = {"plan": None, "target": [], "resume": False, "json": False}
        args.update(kw)
        with mock.patch.object(self.ops, "dispatch_command", self._dispatch):
            return self.ops.cmd_pre_pr_run(type("P", (), args)(), self.ctx())

    def test_guards_and_quick_fix_exemption(self) -> None:
        self.assertEqual(self.run_pipeline().summary, "missing-track-stamp")
        self.track("pr_review")
        self.assertEqual(self.run_pipeline().summary, "pr_review-track-is-read-only")
        self.track("quick_fix")
        self.assertEqual(self.run_pipeline(target=["src/billing.py"]).summary, "targets-not-supported-in-pre-pr-run:use-review")
        self.write("src/billing.py", "x = 2\n")
        self.assertEqual(self.run_pipeline().summary, "dirty-working-tree:commit-or-stash-changes-first")
        self.git("checkout", "--", "src/billing.py")
        over = self.run_pipeline()
        self.assertEqual((over.status, over.summary), (hl.VERIFY_STATUS_STAMP_MISSING, "quick-fix-over-budget-requires-reviewed-track:newFiles=1>0"))
        self.git("reset", "-q", "--hard", "main")
        self.write("app.py", "print('fixed')\n")
        self.commit("fix: typo")
        res = self.run_pipeline()
        self.assertTrue(res.ok, res.summary)
        self.assertTrue(res.summary.startswith("quick_fix-exempt"))
        self.assertEqual((self.agy_calls(), self.mutation_calls), ([], 0))

    def test_full_pipeline_review_mutation_verify_and_idempotent_rerun(self) -> None:
        self.track("small_change")
        self.install_agy(_verdict())
        res = self.run_pipeline()
        self.assertTrue(res.ok, res.summary)
        self.assertTrue(res.summary.startswith("all-gates-passed (branch=feat track=small_change"))
        self.assertEqual((len(self.agy_calls()), self.mutation_calls), (1, 1))
        again = self.run_pipeline(resume=True)
        self.assertTrue(again.ok, again.summary)
        self.assertEqual((again.data["review"]["skipped"], again.data["mutation"]["skipped"]), ("fresh-stamp", "fresh-stamp"))
        self.assertEqual((len(self.agy_calls()), self.mutation_calls), (1, 1))
        self.write("src/billing.py", "def charge(amount):\n    return max(amount, 0)\n")
        self.commit("change")
        self.agy_reply.write_text(_verdict("FAIL", 0, 1, [_finding()]), encoding="utf-8")
        failed = self.run_pipeline()
        self.assertEqual(failed.exit_code, hl.EXIT_FAIL)
        self.assertTrue(failed.summary.startswith("review:kind=pre-pr round=1/2 verdict=FAIL"))
        self.assertEqual(self.mutation_calls, 1)
        self.hide_agy()
        down = self.run_pipeline()
        self.assertEqual((down.exit_code, down.status), (hl.EXIT_PROVIDER_UNAVAILABLE, "PROVIDER_UNAVAILABLE"))
        self.assertTrue(down.summary.startswith("review:kind=pre-pr round=1/2 providers-unavailable"))


def urllib_error() -> Exception:
    import urllib.error
    return urllib.error.URLError("connection refused")


if __name__ == "__main__":
    unittest.main()
