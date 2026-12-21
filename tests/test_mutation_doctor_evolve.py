from __future__ import annotations

import json, os, shutil, subprocess, sys, unittest, uuid  # noqa: E401
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    base = {
        **os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    if extra:
        base.update(extra)
    return base


def _init_repo(prefix: str = "f3") -> Path:
    root = REPO_ROOT / ".harness" / "cache" / "test-workspaces"
    root.mkdir(parents=True, exist_ok=True)
    ws = root / f"{prefix}-{uuid.uuid4().hex[:8]}"
    ws.mkdir(parents=True, exist_ok=True)
    env = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=ws, env=env, check=True, capture_output=True)
    (ws / ".gitignore").write_text(".harness/\n.worktrees/\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=ws, env=env, check=True)
    subprocess.run(["git", "commit", "-m", "chore: init"], cwd=ws, env=env, check=True, capture_output=True)
    return ws


def _mut_args(auto_stamp: bool = False, threshold: int | None = None, llm_report: str | None = None, dry_run: bool = False, reset_rounds: bool = False, full: bool = False, incremental: bool = False):
    return type("M", (), {"auto_stamp": auto_stamp, "threshold": threshold, "llm_report": llm_report, "dry_run": dry_run, "reset_rounds": reset_rounds, "full": full, "incremental": incremental})()


class _Faz3TestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._dirs: list[Path] = []
        self._env_patch = mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        for d in self._dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _repo(self, prefix: str = "f3") -> Path:
        ws = _init_repo(prefix)
        self._dirs.append(ws)
        # Claude Code installs plugins outside the project (plugin cache); mirror that with a sibling directory.
        plug_parent = ws.parent / f"plug-{ws.name}"
        self._dirs.append(plug_parent)
        plug = plug_parent / "alps-cc-harness"
        (plug / ".claude-plugin").mkdir(parents=True, exist_ok=True)
        (plug / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "alps-cc-harness"}), encoding="utf-8")
        (plug / "hooks").mkdir(parents=True, exist_ok=True)
        (plug / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        return ws

    @staticmethod
    def _plug(ws: Path) -> Path:
        return ws.parent / f"plug-{ws.name}" / "alps-cc-harness"

    def _ctx(self, ws: Path, overrides: dict | None = None, env: dict[str, str] | None = None):
        from harness_lib import state as state_mod
        return state_mod.build_context(plugin_root=self._plug(ws), cwd=ws, cli_overrides=overrides, env=env)


class MutationEngineTests(_Faz3TestCase):
    def test_consolidated_profiles_and_all_seven_language_detections_and_parsers(self) -> None:
        from harness_lib.mutation import discover, parsers

        profiles_map, order = discover.load_profiles()
        expected_ids = ["ts-stryker", "dotnet-stryker", "kotlin-pit", "swift-muter", "python-mutmut", "go-mutesting", "rust-cargo-mutants"]
        self.assertEqual(order, expected_ids)
        self.assertEqual(set(profiles_map.keys()), set(expected_ids))
        self.assertEqual(profiles_map["dotnet-stryker"]["check"], "dotnet stryker --help")

        markers = [
            ("ts-stryker", "package.json", "{}\n"), ("dotnet-stryker", "App.slnx", "<Solution/>\n"),
            ("kotlin-pit", "build.gradle.kts", "plugins {}\n"), ("swift-muter", "Package.swift", "// swift-tools-version:5.9\n"),
            ("python-mutmut", "pyproject.toml", "[project]\nname='demo'\n"), ("go-mutesting", "go.mod", "module example.com/demo\n"),
            ("rust-cargo-mutants", "Cargo.toml", "[package]\nname='demo'\n"),
        ]
        for pid, marker_file, content in markers:
            ws = self._repo(f"det-{pid}")
            (ws / marker_file).write_text(content, encoding="utf-8")
            detected = discover.detect_profile(ws)
            self.assertIsNotNone(detected, msg=pid)
            self.assertEqual(detected["id"], pid)

        stryker_res = parsers.parse_report("stryker", json.dumps({"files": {"src/calc.ts": {"mutants": [
            {"status": "Killed", "mutatorName": "Arithmetic", "location": {"start": {"line": 4}}},
            {"status": "Timeout", "mutatorName": "Loop", "location": {"start": {"line": 8}}},
            {"status": "Survived", "mutatorName": "Equality", "location": {"start": {"line": 12}}},
        ]}}}))
        self.assertEqual((stryker_res["killed"], stryker_res["timeout"], len(stryker_res["survived"])), (1, 1, 1))
        self.assertAlmostEqual(stryker_res["score"], 66.67, places=2)
        self.assertIn("src/calc.ts", stryker_res["per_file"])

        pit_xml = (
            "<mutations><mutation status='KILLED'><sourceFile>Order.kt</sourceFile><mutatedClass>com.app.Order</mutatedClass>"
            "<lineNumber>10</lineNumber><mutator>MathMutator</mutator></mutation>"
            "<mutation status='SURVIVED'><sourceFile>Order.kt</sourceFile><mutatedClass>com.app.Order</mutatedClass>"
            "<lineNumber>14</lineNumber><mutator>NegateConditionalsMutator</mutator></mutation></mutations>"
        )
        pit_res = parsers.parse_report("pit", pit_xml, changed_files=["src/main/kotlin/com/app/Order.kt"])
        self.assertEqual((pit_res["score"], pit_res["killed"], len(pit_res["survived"])), (50, 1, 1))

        muter_res = parsers.parse_report("muter", json.dumps({"fileReports": [{"fileName": "Auth.swift", "appliedMutationOperators": [
            {"testSuiteOutcome": "failed", "mutationPoint": {"filePath": "Sources/Auth.swift", "position": {"line": 7}, "mutationOperatorId": "ROR"}},
            {"testSuiteOutcome": "passed", "mutationPoint": {"filePath": "Sources/Auth.swift", "position": {"line": 9}, "mutationOperatorId": "AOR"}},
        ]}]}))
        self.assertEqual((muter_res["score"], muter_res["killed"], len(muter_res["survived"])), (50, 1, 1))

        mutmut_res = parsers.parse_report("mutmut", "src.billing.x_calc__mutmut_1: killed\nsrc.billing.x_calc__mutmut_2: survived\n", changed_files=["src/billing.py"])
        self.assertEqual((mutmut_res["score"], mutmut_res["killed"], len(mutmut_res["survived"])), (50, 1, 1))

        go_res = parsers.parse_report("go-mutesting", 'PASS "/tmp/go-mutesting-123/pkg/math.go.0" (branch/if)\nFAIL "/tmp/go-mutesting-123/pkg/math.go.1" (arithmetic/add)\n@@ -27,3 +27,3 @@\n')
        self.assertEqual((go_res["score"], go_res["killed"], go_res["survived"][0]["line"]), (50, 1, 27))

        rust_res = parsers.parse_report("cargo-mutants", json.dumps({"outcomes": [
            {"scenario": "Baseline", "summary": "CaughtMutant"},
            {"scenario": {"Mutant": {"file": "src/lib.rs", "genre": "FnValue", "span": {"start": {"line": 19}}}}, "summary": "CaughtMutant"},
            {"scenario": {"Mutant": {"file": "src/lib.rs", "genre": "BinaryOp", "span": {"start": {"line": 23}}}}, "summary": "MissedMutant"},
        ]}))
        self.assertEqual((rust_res["score"], rust_res["killed"], rust_res["survived"][0]["line"]), (50, 1, 23))

        self.assertIn("error", parsers.parse_llm({"killed": 2, "survived": [{"file": "a.py", "line": 1, "mutator": "flip"}]}))
        llm_ok = parsers.parse_llm({"killed": 4, "survived": [{"file": "a.py", "line": 3, "mutator": "boundary"}]})
        self.assertEqual((llm_ok["score"], llm_ok["mode"]), (80, "llm"))
        self.assertTrue(any("src/calc.ts:12" in ln and "Equality" in ln for ln in parsers.format_survivor_table(stryker_res["survived"], limit=5)))

    def test_dotnet_groups_unit_cwd_project_full_incremental_and_carried_reapproval(self) -> None:
        from harness_lib import stamps as stamps_mod, state as state_mod
        from harness_lib.mutation import cmd_mutation

        ws, env = self._repo("inc"), _git_env()
        stub_dir = ws / ".harness" / "cache" / "stub"
        (stub_dir / "bin").mkdir(parents=True, exist_ok=True)
        (stub_dir / "results").mkdir(parents=True, exist_ok=True)
        calls_log = stub_dir / "calls.log"
        dotnet_stub = stub_dir / "bin" / "dotnet"
        dotnet_stub.write_text(f"#!/bin/sh\n[ \"$1\" = \"stryker\" ] || exit 9\nshift\n[ \"${{1:-}}\" = \"--help\" ] && exit 0\nexec \"{sys.executable}\" \"{stub_dir / 'driver.py'}\" \"$@\"\n", encoding="utf-8")
        dotnet_stub.chmod(0o755)
        (stub_dir / "driver.py").write_text(
            "import json, os, pathlib, sys\n"
            "args, proj, out, muts, i = sys.argv[1:], '', '', [], 0\n"
            "while i < len(args):\n"
            "    if args[i] == '--project': proj = args[i+1]; i += 2\n"
            "    elif args[i] == '--output': out = args[i+1]; i += 2\n"
            "    elif args[i] == '--mutate':\n"
            "        if not args[i+1].startswith('!'): muts.append(args[i+1])\n"
            "        i += 2\n"
            "    else: i += 1\n"
            "base = pathlib.Path(os.environ['STUB_DIR'])\n"
            "with open(base / 'calls.log', 'a', encoding='utf-8') as fh:\n"
            "    fh.write(f'cwd={pathlib.Path.cwd().name} proj={pathlib.Path(proj).stem} mutate={\" \".join(muts)}\\n')\n"
            "files = {}\n"
            "for g in muts:\n"
            "    name = g.replace('**/', '')\n"
            "    rf = base / 'results' / pathlib.Path(name).name\n"
            "    k, s = ([int(x) for x in rf.read_text().split()] if rf.is_file() else [4, 0])\n"
            "    files[name] = {'mutants': [{'status': 'Killed', 'mutatorName': 'Arith', 'location': {'start': {'line': j+1}}} for j in range(k)] + [{'status': 'Survived', 'mutatorName': 'Cond', 'location': {'start': {'line': 50+j}}} for j in range(s)]}\n"
            "out_dir = pathlib.Path(out) / 'reports'; out_dir.mkdir(parents=True, exist_ok=True)\n"
            "(out_dir / 'mutation-report.json').write_text(json.dumps({'files': files}), encoding='utf-8')\n",
            encoding="utf-8",
        )
        for fname, counts in (("A.cs", "8 2\n"), ("B.cs", "10 0\n"), ("P.cs", "18 2\n")):
            (stub_dir / "results" / fname).write_text(counts, encoding="utf-8")

        backend = ws / "backend"
        for rel_d in ("src/Core", "src/Trivial", "src/Pers", "tests/Unit", "tests/Integ"):
            (backend / rel_d).mkdir(parents=True, exist_ok=True)
        (backend / "App.slnx").write_text("<Solution/>\n", encoding="utf-8")
        for p in ("src/Core/Core.csproj", "src/Trivial/Trivial.csproj", "src/Pers/Pers.csproj", "src/Ungrouped/Ungrouped.csproj", "tests/Unit/Unit.csproj", "tests/Integ/Integ.csproj"):
            (backend / p).parent.mkdir(parents=True, exist_ok=True)
            (backend / p).write_text("<Project/>\n", encoding="utf-8")
        (backend / "src/Core/A.cs").write_text("public class A { public int Add(int x) { return x + 1; } }\n", encoding="utf-8")
        (backend / "src/Core/B.cs").write_text("public class B { public int Sub(int x) { return x - 1; } }\n", encoding="utf-8")
        (backend / "src/Trivial/Dto.cs").write_text("public record OrderDto(string Id) { public int Version { get; init; } = 1; }\n", encoding="utf-8")
        (backend / "src/Pers/P.cs").write_text("public class P { public int Save(int x) { return x * 2; } }\n", encoding="utf-8")
        (backend / "src/Ungrouped/U.cs").write_text("public class U { public int Calc(int x) { return x + 7; } }\n", encoding="utf-8")
        (backend / "tests/Unit/ATests.cs").write_text("public class ATests {}\n", encoding="utf-8")
        (backend / "tests/Integ/PTests.cs").write_text("public class PTests {}\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "chore: seed backend"], cwd=ws, env=env, check=True, capture_output=True)

        subprocess.run(["git", "switch", "-c", "feat-orders"], cwd=ws, env=env, check=True, capture_output=True)
        for f in ("src/Core/A.cs", "src/Core/B.cs", "src/Trivial/Dto.cs", "src/Pers/P.cs"):
            with open(backend / f, "a", encoding="utf-8") as fh:
                fh.write("// v1\n")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: touch all modules"], cwd=ws, env=env, check=True, capture_output=True)

        (ws / ".harness").mkdir(parents=True, exist_ok=True)
        (ws / ".harness" / "mutation.json").write_text(json.dumps({
            "profile": "dotnet-stryker", "root": "backend", "skipTrivialProjects": True,
            "groups": [
                {"name": "core", "projects": ["src/Core/*.csproj", "src/Trivial/*.csproj"], "testProjects": ["tests/Unit/Unit.csproj"]},
                {"name": "pers", "projects": ["src/Pers/*.csproj"], "testProjects": ["tests/Integ/Integ.csproj"]},
            ],
        }), encoding="utf-8")

        with mock.patch.dict(os.environ, {"PATH": f"{stub_dir / 'bin'}:{os.environ.get('PATH', '')}", "STUB_DIR": str(stub_dir)}):
            stamps_mod.cmd_track(type("T", (), {"track_class": "small_change", "confidence": 1.0})(), self._ctx(ws))

            # 1. Solution file inside unitCwd ("project") fails before running tool
            rogue_sln = backend / "src" / "Core" / "Rogue.sln"
            rogue_sln.write_text("\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "chore: rogue sln"], cwd=ws, env=env, check=True, capture_output=True)
            bad_sln = cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws))
            self.assertFalse(bad_sln.ok)
            self.assertIn("solution", (bad_sln.summary + " " + " ".join(bad_sln.details)).lower())
            self.assertFalse(calls_log.exists())
            rogue_sln.unlink()
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "chore: remove rogue sln"], cwd=ws, env=env, check=True, capture_output=True)

            # 1b. Unmapped production .cs file outside configured groups MUST fail config validation (F3-I3)
            (backend / "src" / "Rogue").mkdir(parents=True, exist_ok=True)
            (backend / "src" / "Rogue" / "Rogue.csproj").write_text("<Project/>\n", encoding="utf-8")
            (backend / "src" / "Rogue" / "Unmapped.cs").write_text("public class Unmapped { public int F(int x) { return x + 9; } }\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "chore: unmapped proj"], cwd=ws, env=env, check=True, capture_output=True)
            unmapped_res = cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws))
            self.assertFalse(unmapped_res.ok)
            self.assertIn("unmapped", " ".join(unmapped_res.details).lower())
            shutil.rmtree(backend / "src" / "Rogue")
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "chore: drop unmapped proj"], cwd=ws, env=env, check=True, capture_output=True)

            # 2. Initial full run: Trivial skipped, unitCwd=="project", score=90
            full_res = cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws))
            self.assertTrue(full_res.ok, msg=f"{full_res.summary} {full_res.details}")
            calls = calls_log.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(calls), 2)
            self.assertTrue("cwd=Core proj=Core" in calls[0] and "cwd=Pers proj=Pers" in calls[1])
            stamp_path = self._ctx(ws).branch_state_dir / "mutation.json"
            stamp1 = state_mod.read_json_file(stamp_path)
            self.assertEqual((stamp1["schemaVersion"], stamp1["verdict"], stamp1["runKind"], stamp1["score"]), (2, "PASS", "full", 90))

            # 3. Test-only commit -> carried (0 tool calls)
            calls_log.write_text("", encoding="utf-8")
            with open(backend / "tests/Unit/ATests.cs", "a", encoding="utf-8") as fh:
                fh.write("// extra assertion\n")
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "test: strengthen ATests"], cwd=ws, env=env, check=True, capture_output=True)
            self.assertTrue(cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws)).ok)
            self.assertEqual(calls_log.read_text(encoding="utf-8"), "")
            self.assertEqual(state_mod.read_json_file(stamp_path)["runKind"], "carried")

            # 4. Root /AGENTS.md change -> carried (0 tool calls)
            (ws / "AGENTS.md").write_text("# Root AGENTS\n\n## Proje Temel Kuralları\n- Pure domain.\n", encoding="utf-8")
            subprocess.run(["git", "add", "AGENTS.md"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "docs: update root AGENTS.md"], cwd=ws, env=env, check=True, capture_output=True)
            self.assertTrue(cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws)).ok)
            self.assertEqual(calls_log.read_text(encoding="utf-8"), "")
            self.assertEqual(state_mod.read_json_file(stamp_path)["runKind"], "carried")

            # 5. Production change in A.cs ONLY -> incremental
            with open(backend / "src/Core/A.cs", "a", encoding="utf-8") as fh:
                fh.write("// prod change\n")
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "feat: update A.cs"], cwd=ws, env=env, check=True, capture_output=True)
            (stub_dir / "results" / "A.cs").write_text("4 6\n", encoding="utf-8")
            self.assertTrue(cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws)).ok)
            self.assertEqual(calls_log.read_text(encoding="utf-8").strip().splitlines(), ["cwd=Core proj=Core mutate=**/A.cs"])
            stamp4 = state_mod.read_json_file(stamp_path)
            self.assertEqual((stamp4["runKind"], stamp4["score"]), ("incremental", 80))

            ctx_now = self._ctx(ws)
            state_mod.atomic_write_json(ctx_now.branch_state_dir, "pr-review-pass.json", {"verdict": "PASS", "codeTreeSha": state_mod.compute_code_tree_sha(ws), "headOid": state_mod.get_head_oid(ws), "provider": "claude_cli", "model": "claude-opus-5-5", "criticalCount": 0, "importantCount": 0, "timestamp": state_mod.utc_now_iso()})
            state_mod.atomic_write_json(ctx_now.branch_state_dir, "track.json", {"class": "full_project", "confidence": 1.0, "maxNewFiles": 15, "maxNetLoc": 500, "timestamp": state_mod.utc_now_iso()})
            self.assertTrue(stamps_mod.verify_pr_stamps(ctx_now).ok)

            # 6. Deleting a test file in Integ.csproj re-runs ONLY group 'pers'
            calls_log.write_text("", encoding="utf-8")
            subprocess.run(["git", "rm", "-q", "backend/tests/Integ/PTests.cs"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "test: remove PTests"], cwd=ws, env=env, check=True, capture_output=True)
            self.assertTrue(cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws)).ok)
            self.assertEqual(calls_log.read_text(encoding="utf-8").strip().splitlines(), ["cwd=Pers proj=Pers mutate=**/P.cs"])

            # 6b. Modifying a .cs file in a pre-existing ungrouped project AFTER baseline MUST fail config error, NEVER stamp carried PASS (F3-R2-I1)
            with open(backend / "src/Ungrouped/U.cs", "a", encoding="utf-8") as fh:
                fh.write("// ungrouped edit\n")
            subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "feat: edit ungrouped U.cs"], cwd=ws, env=env, check=True, capture_output=True)
            unmapped_inc = cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws))
            self.assertFalse(unmapped_inc.ok)
            self.assertIn("unmapped", " ".join(unmapped_inc.details).lower())
            subprocess.run(["git", "checkout", "main", "--", "backend/src/Ungrouped/U.cs"], cwd=ws, env=env, check=True)
            subprocess.run(["git", "commit", "-m", "chore: revert ungrouped U.cs"], cwd=ws, env=env, check=True, capture_output=True)

            # 7. --incremental refuses silent fallback to full without burning consecutiveErrors
            stamp_path.unlink()
            strict_inc = cmd_mutation(_mut_args(auto_stamp=True, incremental=True), self._ctx(ws))
            self.assertFalse(strict_inc.ok)
            self.assertIn("full run would be needed", " ".join(strict_inc.details))
            self.assertEqual(state_mod.read_json_file(self._ctx(ws).branch_state_dir / "mutation-rounds.json")["consecutiveErrors"], 0)

    def test_circuit_breaker_diagnostic_logs_quick_fix_and_llm_fallback(self) -> None:
        from harness_lib import EXIT_CIRCUIT_BREAKER, stamps as stamps_mod
        from harness_lib.mutation import cmd_mutation

        ws, env = self._repo("cb"), _git_env()
        (ws / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
        (ws / "src").mkdir()
        (ws / "src" / "index.ts").write_text("export const calc = (x: number) => x + 1;\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "chore: seed ts"], cwd=ws, env=env, check=True, capture_output=True)
        subprocess.run(["git", "switch", "-c", "feat-calc"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "src" / "index.ts").write_text("export const calc = (x: number) => x + 2;\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: update calc"], cwd=ws, env=env, check=True, capture_output=True)

        ctx = self._ctx(ws)
        stamps_mod.cmd_quick_fix(type("Q", (), {"confidence": 1.0})(), ctx)
        self.assertTrue(cmd_mutation(_mut_args(auto_stamp=True), ctx).ok)
        self.assertFalse((ctx.branch_state_dir / "mutation.json").exists())

        stamps_mod.cmd_track(type("T", (), {"track_class": "small_change", "confidence": 1.0})(), ctx)
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            nl = cmd_mutation(_mut_args(auto_stamp=True), self._ctx(ws))
            self.assertTrue(nl.ok and nl.data["status"] == "needs_llm")
            self.assertFalse((ctx.branch_state_dir / "mutation.json").exists())
            llm_file = ws / ".harness" / "llm-rep.json"
            llm_file.write_text(json.dumps({"killed": 4, "survived": [{"file": "src/index.ts", "line": 1, "mutator": "Arith"}]}), encoding="utf-8")
            self.assertTrue(cmd_mutation(_mut_args(auto_stamp=True, threshold=70, llm_report=str(llm_file)), self._ctx(ws)).ok)
            self.assertTrue((ctx.branch_state_dir / "mutation.json").is_file())

        bad_rep = ws / ".harness" / "weak-stryker.json"
        bad_rep.write_text(json.dumps({"files": {"src/index.ts": {"mutants": [
            {"status": "Killed", "mutatorName": "Arith", "location": {"start": {"line": 1}}},
            {"status": "Survived", "mutatorName": "Cond", "location": {"start": {"line": 2}}},
        ]}}}), encoding="utf-8")
        (ws / ".harness" / "mutation.json").write_text(json.dumps({"profile": "ts-stryker", "check": "true", "run": f"mkdir -p reports/mutation && cp '{bad_rep}' reports/mutation/mutation.json"}), encoding="utf-8")

        r1 = cmd_mutation(_mut_args(auto_stamp=True, threshold=70, full=True), self._ctx(ws))
        self.assertTrue((not r1.ok) and r1.exit_code == 1 and any("src/index.ts:2" in ln for ln in r1.details))
        r2 = cmd_mutation(_mut_args(auto_stamp=True, threshold=70, full=True), self._ctx(ws))
        self.assertEqual((r2.ok, r2.exit_code), (False, EXIT_CIRCUIT_BREAKER))
        self.assertTrue(cmd_mutation(_mut_args(reset_rounds=True), self._ctx(ws)).ok)

        (ws / ".harness" / "mutation.json").write_text(json.dumps({"profile": "ts-stryker", "check": "true", "run": "echo 'boom crash detail' && exit 9"}), encoding="utf-8")
        self.assertFalse(cmd_mutation(_mut_args(threshold=70, full=True), self._ctx(ws)).ok)
        logs = list((ws / ".harness" / "mutation-logs").rglob("*.log"))
        self.assertTrue(logs and "boom crash detail" in logs[0].read_text(encoding="utf-8"))

        (ctx.branch_state_dir / "mutation-rounds.json").write_text("{corrupt", encoding="utf-8")
        self.assertEqual(cmd_mutation(_mut_args(auto_stamp=True, threshold=70, full=True), self._ctx(ws)).exit_code, EXIT_CIRCUIT_BREAKER)
        cmd_mutation(_mut_args(reset_rounds=True), self._ctx(ws))
        (ws / "src" / "index.ts").write_text("export const dirty = true;\n", encoding="utf-8")
        self.assertIn("dirty-working-tree", cmd_mutation(_mut_args(auto_stamp=True, threshold=70, full=True), self._ctx(ws)).summary)

    def test_changed_source_files_detects_single_file_html_with_inline_script(self) -> None:
        from harness_lib.mutation import discover

        ws, env = self._repo("html-mut"), _git_env()
        subprocess.run(["git", "switch", "-c", "feat-html"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "app.html").write_text(
            "<html><body><script>\nconst a = 1;\nconst b = 2;\n\nconst c = a + b;\nconst d = c * 2;\nconsole.log(d);\n</script></body></html>\n",
            encoding="utf-8",
        )
        (ws / "pure.html").write_text("<html><body><h1>Static</h1></body></html>\n", encoding="utf-8")
        (ws / "short.html").write_text("<html><body><script>\nconst a = 1;\nconst b = 2;\nconst c = 3;\nconst d = 4;\n</script></body></html>\n", encoding="utf-8")
        (ws / "ext.htm").write_text("<html><body><script src='app.js'>\n1\n2\n3\n4\n5\n6\n</script></body></html>\n", encoding="utf-8")
        (ws / "tests").mkdir(exist_ok=True)
        (ws / "tests" / "fixture.html").write_text("<script>\n1\n2\n3\n4\n5\n</script>\n", encoding="utf-8")
        (ws / "node_modules" / "pkg").mkdir(parents=True, exist_ok=True)
        (ws / "node_modules" / "pkg" / "index.html").write_text("<script>\n1\n2\n3\n4\n5\n</script>\n", encoding="utf-8")
        (ws / "util.js").write_text("export const x = 1;\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: html samples"], cwd=ws, env=env, check=True, capture_output=True)
        files, err = discover.changed_source_files(ws, "main")
        self.assertEqual(err, "")
        self.assertEqual(sorted(files or []), ["app.html", "util.js"])

    def test_v1_fixture_parity_for_all_report_parsers(self) -> None:
        from harness_lib.mutation import parsers

        fx = REPO_ROOT / "tests" / "fixtures" / "mutation"
        expected = {
            ("stryker", "stryker.json"): (75, 2, 1), ("pit", "pit.xml"): (75, 2, 1), ("muter", "muter.json"): (50, 1, 0),
            ("mutmut", "mutmut.json"): (75, 2, 1), ("go-mutesting", "go-mutesting.txt"): (75, 2, 1),
            ("cargo-mutants", "cargo-mutants.json"): (75, 2, 1),
        }
        for (parser, name), (score, killed, timeout) in expected.items():
            res = parsers.parse_report(parser, (fx / name).read_text(encoding="utf-8"))
            self.assertEqual((res.get("score"), res.get("killed"), res.get("timeout"), len(res.get("survived") or [])), (score, killed, timeout, 1), msg=name)
        self.assertIn("malformed stryker report", parsers.parse_report("stryker", (fx / "malformed.json").read_text(encoding="utf-8"))["error"])
        self.assertEqual(parsers.parse_llm((fx / "llm-report.json").read_text(encoding="utf-8"))["score"], 75)
        v3 = parsers.parse_report("mutmut", "src.billing.x_calc__mutmut_1: survived\nsrc.billing.x_calc__mutmut_2: killed\n")
        self.assertEqual([x["file"] for x in v3["survived"]], ["src/billing.py"])

    def test_malformed_threshold_returns_gate_result(self) -> None:
        from harness_lib.mutation import cmd_mutation

        ws = self._repo("thr")
        res = cmd_mutation(_mut_args(threshold="abc"), self._ctx(ws))  # type: ignore[arg-type]
        self.assertFalse(res.ok)
        self.assertEqual(res.summary, "invalid-threshold:abc")

    def test_changed_files_follow_configured_integration_base_branch(self) -> None:
        from harness_lib.mutation import cmd_mutation

        ws, env = self._repo("base-br"), _git_env()
        subprocess.run(["git", "switch", "-c", "release/v2"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "integrated.py").write_text("def merged(a, b):\n    return a + b\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: integrated"], cwd=ws, env=env, check=True, capture_output=True)
        subprocess.run(["git", "switch", "-c", "faz-x"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "feature.py").write_text("def feature(a, b):\n    return a * b\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: feature"], cwd=ws, env=env, check=True, capture_output=True)
        on_main = cmd_mutation(_mut_args(dry_run=True), self._ctx(ws, env={"PATH": os.environ.get("PATH", "")}))
        on_release = cmd_mutation(_mut_args(dry_run=True), self._ctx(ws, env={"PATH": os.environ.get("PATH", ""), "HARNESS_BASE_BRANCH": "release/v2"}))
        self.assertEqual(sorted(on_main.data.get("changedFiles") or []), ["feature.py", "integrated.py"])
        self.assertEqual(on_release.data.get("changedFiles"), ["feature.py"])


class DoctorTests(_Faz3TestCase):
    def _doc_args(self, fix: bool = False, dry_run: bool = False, yes: bool = False, only: str | None = None):
        return type("D", (), {"fix": fix, "dry_run": dry_run, "yes": yes, "only": only, "json": False})()

    def test_scope_leak_reftx_providers_and_four_component_budget_gates(self) -> None:
        from harness_lib import state as state_mod
        from harness_lib.doctor import cmd_doctor

        ws = self._repo("gates")
        mount = self._plug(ws)
        fake_global = REPO_ROOT / ".harness" / "cache" / f"global-doc-{uuid.uuid4().hex[:6]}"
        fake_global.mkdir(parents=True, exist_ok=True)
        self._dirs.append(fake_global)
        bad_ctx = state_mod.build_context(plugin_root=fake_global, cwd=ws)
        g_res = cmd_doctor(self._doc_args(), bad_ctx)
        self.assertFalse(g_res.ok)
        self.assertEqual({c["name"]: c for c in g_res.data["checks"]}["project_scope"]["status"], "FAIL")
        self.assertFalse(cmd_doctor(self._doc_args(fix=True, only="agents-md"), bad_ctx).ok)
        self.assertFalse((ws / "AGENTS.md").exists())

        gpath = "/usr/bin:/bin"
        with mock.patch.dict(os.environ, {"PATH": gpath, "OPENROUTER_API_KEY": ""}):
            r0 = cmd_doctor(self._doc_args(), self._ctx(ws, env={"PATH": gpath, "OPENROUTER_API_KEY": ""}))
            self.assertFalse(r0.ok)
            cmap0 = {c["name"]: c["status"] for c in r0.data["checks"]}
            self.assertEqual((cmap0["reference_transaction_hook"], cmap0["review_providers"]), ("FAIL", "FAIL"))

            state_mod.install_reference_transaction(ws, strict=True)
            (ws / ".harness").mkdir(parents=True, exist_ok=True)
            (ws / ".harness" / "secrets.env").write_text('OPENROUTER_API_KEY="sk-or-top-secret"\n', encoding="utf-8")
            r1 = cmd_doctor(self._doc_args(), self._ctx(ws, env={"PATH": gpath}))
            self.assertTrue(r1.ok, msg=f"{r1.summary} {r1.details}")
            self.assertNotIn("sk-or-top-secret", json.dumps(r1.data))
            cmap1 = {c["name"]: c["status"] for c in r1.data["checks"]}
            self.assertEqual((cmap1["review_providers"], cmap1["fixed_context_budget"]), ("OK", "OK"))

            leaked = mount / "AGENTS.md"
            leaked.write_text("# Leaked\n", encoding="utf-8")
            r_leak = cmd_doctor(self._doc_args(), self._ctx(ws, env={"PATH": gpath}))
            self.assertFalse(r_leak.ok)
            self.assertEqual({c["name"]: c["status"] for c in r_leak.data["checks"]}["leaked_plugin_agents_md"], "FAIL")
            leaked.unlink()

            (mount / "rules").mkdir(parents=True, exist_ok=True)
            (mount / "rules" / "AGENTS.md").write_text("# Constitution\n" + ("rule " * 400), encoding="utf-8")
            (mount / ".mcp.json").write_text(json.dumps({"mcpServers": {"jev": {"command": "python3"}}}), encoding="utf-8")
            (mount / "skills" / "demo-skill").mkdir(parents=True, exist_ok=True)
            (mount / "skills" / "demo-skill" / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Concise engineering skill description.\n---\nBody\n", encoding="utf-8")

            (ws / "CLAUDE.md").write_text("G" * 36000, encoding="utf-8")
            r_warn = cmd_doctor(self._doc_args(), self._ctx(ws, env={"PATH": gpath}))
            self.assertTrue(r_warn.ok)
            self.assertEqual({c["name"]: c["status"] for c in r_warn.data["checks"]}["fixed_context_budget"], "WARN")
            comps = r_warn.data["fixedContextBudget"]["components"]
            self.assertTrue(comps["rulesAgentsBytes"] > 0 and comps["skillDescriptionsBytes"] > 0 and comps["mcpSchemaBytes"] > 0)

            (ws / "CLAUDE.md").write_text("G" * 85000, encoding="utf-8")
            r_fail = cmd_doctor(self._doc_args(), self._ctx(ws, env={"PATH": gpath}))
            self.assertFalse(r_fail.ok)
            self.assertEqual({c["name"]: c["status"] for c in r_fail.data["checks"]}["fixed_context_budget"], "FAIL")

    def test_agents_md_bootstrap_preserve_large_user_section_tamper_warns_and_audithook(self) -> None:
        from harness_lib import state as state_mod
        from harness_lib.doctor import cmd_doctor

        ws = self._repo("bootstrap")
        mount = self._plug(ws)
        state_mod.install_reference_transaction(ws, strict=True)
        (ws / ".harness").mkdir(parents=True, exist_ok=True)
        (ws / ".harness" / "secrets.env").write_text("OPENROUTER_API_KEY=sk-test\n", encoding="utf-8")
        (ws / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
        (ws / "src" / "domain").mkdir(parents=True, exist_ok=True)
        (ws / "tests").mkdir(parents=True, exist_ok=True)
        (ws / "tests" / "test_sample.py").write_text("import unittest\n", encoding="utf-8")
        gpath = "/usr/bin:/bin"

        with mock.patch.dict(os.environ, {"PATH": gpath}):
            self.assertTrue(cmd_doctor(self._doc_args(fix=True, dry_run=True, only="agents-md"), self._ctx(ws, env={"PATH": gpath})).ok)
            self.assertFalse((ws / "AGENTS.md").exists())

            self.assertTrue(cmd_doctor(self._doc_args(fix=True, only="agents-md"), self._ctx(ws, env={"PATH": gpath})).ok)
            agents_txt = (ws / "AGENTS.md").read_text(encoding="utf-8")
            sp = state_mod.split_agents_md(agents_txt)
            self.assertTrue("## Proje Temel Kuralları" in agents_txt and sp.has_markers and sp.marker_valid)

            self.assertTrue(cmd_doctor(self._doc_args(fix=True, only="config"), self._ctx(ws, env={"PATH": gpath})).ok)
            self.assertTrue(cmd_doctor(self._doc_args(fix=True, only="gitignore"), self._ctx(ws, env={"PATH": gpath})).ok)
            self.assertIn("docs/canon/", (ws / ".gitignore").read_text(encoding="utf-8"))

            cfg_obj = json.loads((ws / ".harness" / "config.json").read_text(encoding="utf-8"))
            cfg_obj["walkthrough"] = "on"
            (ws / ".harness" / "config.json").write_text(json.dumps(cfg_obj), encoding="utf-8")
            (ws / "AGENTS.md").write_text(state_mod.render_agents_md(sp.user_section, "- [AGR-999] [review] Unauthorized."), encoding="utf-8")
            ctx_t = self._ctx(ws, env={"PATH": gpath})
            state_mod.atomic_write_json(ctx_t.branch_state_dir, "review-rounds-pre-pr.json", {"kind": "pre-pr", "currentRound": 1, "maxRoundsLocked": 2, "maxRoundsSource": "config", "providersLocked": ["openrouter"], "openFindings": [], "roundsStateSha256": "deadbeef", "updatedAt": state_mod.utc_now_iso()})
            cmap_t = {c["name"]: c["status"] for c in cmd_doctor(self._doc_args(), ctx_t).data["checks"]}
            self.assertEqual((cmap_t["config_integrity"], cmap_t["evolved_block_integrity"], cmap_t["rounds_state_integrity"]), ("WARN", "WARN", "WARN"))
            # doctor --fix --only config without --yes MUST NOT launder tampered configSha256 (F3-I5)
            after_no_yes = cmd_doctor(self._doc_args(fix=True, only="config"), self._ctx(ws, env={"PATH": gpath}))
            self.assertEqual({c["name"]: c["status"] for c in after_no_yes.data["checks"]}["config_integrity"], "WARN")

            large_user = "# Custom Team Constitution\n\n## Proje Temel Kuralları\n" + ("- Domain rule line that must never be truncated.\n" * 160)
            (ws / "AGENTS.md").write_text(large_user, encoding="utf-8")
            adopt = cmd_doctor(self._doc_args(fix=True, only="agents-md"), self._ctx(ws, env={"PATH": gpath}))
            self.assertTrue(adopt.ok)
            sp_large = state_mod.split_agents_md((ws / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertEqual(sp_large.user_section.strip(), large_user.strip())
            self.assertEqual({c["name"]: c["status"] for c in adopt.data["checks"]}["root_agents_md"], "WARN")

        shutil.copytree(SCRIPTS_DIR, mount / "scripts", dirs_exist_ok=True)
        shome, stmp = ws / ".harness" / "cache" / "home", ws / ".harness" / "cache" / "tmp"
        shome.mkdir(parents=True, exist_ok=True)
        stmp.mkdir(parents=True, exist_ok=True)
        plug_data = ws.parent / f"plug-{ws.name}" / "plugin-data"
        plug_data.mkdir(parents=True, exist_ok=True)
        # Reads may touch the out-of-project plugin install; every write must stay inside the project.
        runner = (
            "import os, sys\n"
            f"WS = {str(ws.resolve())!r}\n"
            f"READ_OK = (WS, {str(mount.resolve())!r}, os.path.realpath(sys.base_prefix), os.path.realpath(sys.exec_prefix), '/dev/null')\n"
            "WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC\n"
            "VIOLATIONS = []\n"
            "def _within(r, roots): return any(r == x or r.startswith(x.rstrip('/') + '/') for x in roots)\n"
            "def _h(ev, a):\n"
            "    if ev not in ('open', 'os.listdir', 'os.scandir', 'os.mkdir', 'os.unlink', 'os.rename', 'os.remove', 'os.rmdir') or not a or isinstance(a[0], int): return\n"
            "    s = os.fsdecode(a[0]); r = os.path.realpath(s if os.path.isabs(s) else os.path.join(os.getcwd(), s))\n"
            "    writes = ev in ('os.mkdir', 'os.unlink', 'os.rename', 'os.remove', 'os.rmdir') or (ev == 'open' and ((isinstance(a[1], str) and any(c in a[1] for c in 'wax+')) or (isinstance(a[2], int) and a[2] & WRITE_FLAGS)))\n"
            "    if not _within(r, (WS, '/dev/null') if writes else READ_OK): VIOLATIONS.append((ev, r))\n"
            "sys.addaudithook(_h)\n"
            f"sys.path.insert(0, {str((mount / 'scripts').resolve())!r})\n"
            "import harness\n"
            "assert harness.main(['doctor', '--json']) == 0 and not VIOLATIONS, VIOLATIONS\n"
            "assert harness.main(['doctor', '--fix', '--json']) == 0 and not VIOLATIONS, VIOLATIONS\n"
            "assert harness.main(['evolve', '--check', '--json']) == 0 and not VIOLATIONS, VIOLATIONS\n"
        )
        run_env = _git_env({"HOME": str(shome), "TMPDIR": str(stmp), "PATH": gpath, "CLAUDE_PROJECT_DIR": str(ws), "CLAUDE_PLUGIN_ROOT": str(mount), "CLAUDE_PLUGIN_DATA": str(plug_data)})
        ap = subprocess.run([sys.executable, "-B", "-c", runner], cwd=ws, env=run_env, capture_output=True, text=True)
        self.assertEqual(ap.returncode, 0, msg=f"{ap.stdout}\n{ap.stderr}")
        self.assertEqual(list(plug_data.iterdir()), [], "CLAUDE_PLUGIN_DATA must never be written")


    def test_claude_code_plugin_assets_self_host_gitignore_and_claude_md_bridge(self) -> None:
        from harness_lib import config as config_mod, state as state_mod
        from harness_lib.doctor import build_initial_agents_md, check_plugin_assets, cmd_doctor

        ws = self._repo("cc-assets")
        plug = self._plug(ws)
        self.assertEqual(check_plugin_assets(plug)[0], "OK")
        (plug / ".mcp.json").write_text("[]", encoding="utf-8")
        (plug / "hooks" / "hooks.json").write_text("{broken", encoding="utf-8")
        status, msg = check_plugin_assets(plug)
        self.assertEqual(status, "FAIL")
        self.assertIn("hooks/hooks.json", msg)
        self.assertIn(".mcp.json", msg)
        ctx = self._ctx(ws, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual({c["name"]: c["status"] for c in cmd_doctor(self._doc_args(), ctx).data["checks"]}["plugin_assets"], "FAIL")

        agents_md = build_initial_agents_md(ctx)
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/harness.py", agents_md)
        self.assertNotIn(str(plug), agents_md)
        (ws / "AGENTS.md").write_text(agents_md, encoding="utf-8")
        bridge = lambda: {c["name"]: c["status"] for c in cmd_doctor(self._doc_args(), self._ctx(ws, env={"PATH": "/usr/bin:/bin"})).data["checks"]}["claude_md_bridge"]  # noqa: E731
        self.assertEqual(bridge(), "WARN")
        (ws / "CLAUDE.md").write_text("# Project\n@AGENTS.md\n", encoding="utf-8")
        self.assertEqual(bridge(), "OK")

        self_host = self._repo("cc-selfhost")
        (self_host / ".claude-plugin").mkdir(parents=True, exist_ok=True)
        (self_host / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": config_mod.PLUGIN_NAME}), encoding="utf-8")
        (self_host / "hooks").mkdir(parents=True, exist_ok=True)
        (self_host / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        sh_ctx = state_mod.build_context(plugin_root=self_host, cwd=self_host, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(sh_ctx.scope_mode, "self_host_root")
        fix = cmd_doctor(self._doc_args(fix=True, only="gitignore"), sh_ctx)
        self.assertIn("/AGENTS.md", (self_host / ".gitignore").read_text(encoding="utf-8"))
        self.assertEqual({c["name"]: c["status"] for c in fix.data["checks"]}["gitignore_hygiene"], "OK")


class EvolveTests(_Faz3TestCase):
    def _evo_args(self, check: bool = False, propose: bool = False, apply_id: str | None = None, rollback_id: str | None = None, close_branch: str | None = None):
        return type("E", (), {"check": check, "propose": propose, "apply": apply_id, "rollback": rollback_id, "close_branch": close_branch, "json": False})()

    def test_dimension_ratchet_never_reapproves_tampered_config(self) -> None:
        from harness_lib import close_lifecycle, state as state_mod
        from harness_lib.doctor import cmd_doctor, read_recorded_integrity, record_integrity

        ws = self._repo("ratchet-tamper")
        (ws / ".harness").mkdir(parents=True, exist_ok=True)
        state_mod.atomic_write_json(ws / ".harness", "config.json", {"walkthrough": "off"})
        record_integrity(ws, config_sha256="0" * 64)
        state_mod.append_metric(ws, "escapeCount", {"branch": "feat-t", "postPrCritical": 1, "postPrImportant": 0, "escapedDimensions": ["d5"], "postPrFixCommits": 1})
        self.assertTrue(close_lifecycle(self._ctx(ws), branch="feat-t", mode="local").ok)
        self.assertIn(5, state_mod.read_json_file(ws / ".harness" / "config.json")["review"]["prAuditorFullDimensions"])
        self.assertEqual(read_recorded_integrity(ws)["configSha256"], "0" * 64)
        doc = cmd_doctor(type("D", (), {"fix": False, "dry_run": False, "yes": False, "only": None, "json": False})(), self._ctx(ws, env={"PATH": "/usr/bin:/bin"}))
        self.assertEqual({c["name"]: c["status"] for c in doc.data["checks"]}["config_integrity"], "WARN")

    def test_claude_code_floor_targets_and_release_branch_footprint(self) -> None:
        from harness_lib import state as state_mod
        from harness_lib.evolve import compute_code_footprint, validate_proposal_security_floor

        for target in (".claude-plugin/plugin.json", "hooks/hooks.json", "scripts/harness_lib/hooks.py", ".claude/settings.json"):
            self.assertFalse(validate_proposal_security_floor({"target": target, "kind": "file"}, {})[0], msg=target)
        self.assertTrue(validate_proposal_security_floor({"target": "AGENTS.md", "kind": "agents_md"}, {})[0])

        ws, env = self._repo("rel-foot"), _git_env()
        subprocess.run(["git", "switch", "-c", "release/v2"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "integrated.py").write_text("\n".join(f"A{i} = {i}" for i in range(50)) + "\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: integrated"], cwd=ws, env=env, check=True, capture_output=True)
        subprocess.run(["git", "switch", "-c", "faz-x"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "nano.py").write_text("X = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: nano"], cwd=ws, env=env, check=True, capture_output=True)
        on_main = compute_code_footprint(self._ctx(ws), "faz-x")
        on_rel = compute_code_footprint(self._ctx(ws, env={"HARNESS_BASE_BRANCH": "release/v2"}), "faz-x")
        self.assertEqual((on_main["createdFiles"], on_main["netLocDelta"]), (2, 51))
        self.assertEqual((on_rel["createdFiles"], on_rel["netLocDelta"], on_rel["nanoFileCount"]), (1, 1, 1))
        self.assertTrue(state_mod.get_head_oid(ws) != "UNBORN")

    def test_close_lifecycle_scorecard_nano_files_dimension_ratchet_and_rule_hit_evolution(self) -> None:
        from harness_lib import close_lifecycle, state as state_mod
        from harness_lib.doctor import cmd_doctor
        from harness_lib.evolve import cmd_evolve

        ws, env = self._repo("lifecycle"), _git_env()
        (ws / ".harness").mkdir(parents=True, exist_ok=True)
        (ws / ".harness" / "secrets.env").write_text("OPENROUTER_API_KEY=sk-test\n", encoding="utf-8")

        initial_agents = state_mod.render_agents_md(
            "# AGENTS.md\n\n## Proje Temel Kuralları\n- Preserve this team rule untouched.",
            "\n".join([
                "- [AGR-001] [review] Validate all incoming DTO boundaries at application entrypoints.",
                "- [AGR-002] [review] Legacy stale rule with zero hits across six merges.",
                "- [AGR-003] [review] Keep helper calls aligned with `src/deleted_module.py`.",
                "- [AGR-004] [review] Domain modules must never import infrastructure adapters.",
            ]),
        )
        (ws / "AGENTS.md").write_text(initial_agents, encoding="utf-8")
        (ws / "src").mkdir(exist_ok=True)
        (ws / "src" / "keep.py").write_text("\n".join(f"LINE_{i} = {i}" for i in range(40)) + "\n", encoding="utf-8")
        subprocess.run(["git", "add", "AGENTS.md", "src/keep.py"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "chore: seed tracked AGENTS.md"], cwd=ws, env=env, check=True, capture_output=True)
        state_mod.install_reference_transaction(ws, strict=True)

        subprocess.run(["git", "switch", "-c", "feat-nano"], cwd=ws, env=env, check=True, capture_output=True)
        (ws / "src" / "tiny_prod.py").write_text("def tiny() -> int:\n    return 1\n", encoding="utf-8")
        (ws / "src" / "meta.json").write_text('{"declarative": true}\n', encoding="utf-8")
        (ws / "tests").mkdir(exist_ok=True)
        (ws / "tests" / "test_tiny.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "feat: add tiny prod file"], cwd=ws, env=env, check=True, capture_output=True)
        subprocess.run(["git", "switch", "main"], cwd=ws, env=env, check=True, capture_output=True)
        subprocess.run(["git", "merge", "--ff-only", "feat-nano"], cwd=ws, env=env, check=True, capture_output=True)

        for idx in range(5):
            state_mod.append_metric(ws, "lifecycle_closed", {"branch": f"old-{idx}", "mode": "local", "escapeCount": 0})
        state_mod.append_metric(ws, "rule_hit", {"ruleId": "AGR-001", "source": "review"})
        state_mod.append_metric(ws, "rule_hit", {"ruleId": "AGR-004", "source": "fitness_test"})
        for ms in (12, 18, 22, 45, 110):
            state_mod.append_metric(ws, "hook_latency_ms", {"event": "PreToolUse", "tool": "Bash", "durationMs": ms})
        state_mod.update_conv_state(ws, "c-1", lambda d: d.update(modelCalls=6, toolCalls=14, denyCount=1, denyRetryTurns=1, toolResultBytesEst=4096))
        state_mod.append_metric(ws, "escapeCount", {"branch": "feat-nano", "postPrCritical": 0, "postPrImportant": 1, "escapedDimensions": ["d2", "d6"], "postPrFixCommits": 1})

        self.assertTrue(close_lifecycle(self._ctx(ws), branch="feat-nano", mode="local").ok)
        self.assertEqual(sorted(state_mod.read_json_file(ws / ".harness" / "config.json")["review"]["prAuditorFullDimensions"]), [1, 2, 3, 4, 6])

        all_metrics = state_mod.read_metrics(ws)
        self.assertTrue(any(m.get("kind") == "code_footprint" and m.get("nanoFileCount") == 1 for m in all_metrics))
        self.assertTrue(any(m.get("kind") == "token_ledger" and m.get("modelCalls") == 6 for m in all_metrics))
        sc = [m for m in all_metrics if m.get("kind") == "lifecycle_closed" and m.get("branch") == "feat-nano"][0]
        self.assertEqual((sc["nanoFileCount"], sc["tokenLedger"]["modelCalls"]), (1, 6))
        self.assertGreaterEqual(sc["hookLatencyMs"]["p95"], 45)
        self.assertGreaterEqual(sc["hookLatencyMs"]["preToolUseP95"], 45)
        # Idempotent close_lifecycle does not double-count merges (F3-M6)
        closed_before = sum(1 for m in state_mod.read_metrics(ws) if m.get("kind") == "lifecycle_closed")
        close_lifecycle(self._ctx(ws), branch="feat-nano", mode="local")
        self.assertEqual(sum(1 for m in state_mod.read_metrics(ws) if m.get("kind") == "lifecycle_closed"), closed_before)

        self.assertTrue(cmd_evolve(self._evo_args(check=True), self._ctx(ws)).data["triggered"])
        prop = cmd_evolve(self._evo_args(propose=True), self._ctx(ws))
        self.assertTrue(prop.ok)
        agents_prop = next(p for p in prop.data["proposals"] if p["target"] == "AGENTS.md")
        self.assertTrue(agents_prop["addedRules"])
        self.assertEqual({r["ruleId"] for r in agents_prop["removedRules"]}, {"AGR-002", "AGR-003", "AGR-004"})

        head_before = state_mod.get_head_oid(ws)
        app = cmd_evolve(self._evo_args(apply_id=agents_prop["proposalId"]), self._ctx(ws))
        self.assertTrue(app.ok, msg=f"{app.summary} {app.details}")
        self.assertNotEqual(head_before, state_mod.get_head_oid(ws))
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=ws, env=env, capture_output=True, text=True).stdout.strip(), "")

        evolved_txt = (ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue("Preserve this team rule untouched." in evolved_txt and "AGR-001" in evolved_txt and "AGR-005" in evolved_txt)
        self.assertTrue(all(g not in evolved_txt for g in ("AGR-002", "AGR-003", "AGR-004")))
        self.assertIn("AGR-002", (ws / "docs" / "canon" / "lessons.md").read_text(encoding="utf-8"))

        # Subsequent propose WITHOUT injecting fake rule_hits on newly added AGR-005+ MUST keep new rules (age=0 < 6) and report up_to_date (F3-I2)
        prop_clean = cmd_evolve(self._evo_args(propose=True), self._ctx(ws))
        self.assertEqual(prop_clean.data["agentsMdStatus"], "up_to_date")

        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            doc_ok = cmd_doctor(type("D", (), {"fix": False, "dry_run": False, "yes": False, "only": None, "json": False})(), self._ctx(ws, env={"PATH": "/usr/bin:/bin"}))
            cmap = {c["name"]: c["status"] for c in doc_ok.data["checks"]}
            self.assertEqual((cmap["evolved_block_integrity"], cmap["config_integrity"]), ("OK", "OK"))

        rb = cmd_evolve(self._evo_args(rollback_id=app.data["evolutionId"]), self._ctx(ws))
        self.assertTrue(rb.ok, msg=rb.summary)
        self.assertEqual((ws / "AGENTS.md").read_text(encoding="utf-8"), initial_agents)
        self.assertTrue((ws / "docs" / "canon" / "lessons.md").is_file())
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=ws, env=env, capture_output=True, text=True).stdout.strip(), "")

    def test_untouchable_security_floor_and_paired_quality_rollback_recommendation(self) -> None:
        from harness_lib import close_lifecycle, state as state_mod
        from harness_lib.evolve import cmd_evolve

        ws = self._repo("floor")
        (ws / ".harness" / "state").mkdir(parents=True, exist_ok=True)
        state_mod.atomic_write_json(ws / ".harness", "config.json", {"review": {"prAuditorMode": "full"}})
        state_mod.atomic_write_json(ws / ".harness" / "state", "evolve-proposals.json", {"proposals": [
            {"proposalId": "bad-hook", "target": "command_guard.py", "kind": "file", "content": "# weaken"},
            {"proposalId": "bad-thresh", "target": ".harness/config.json", "kind": "config", "patch": {"mutationThreshold": 50}},
            {"proposalId": "bad-rounds", "target": ".harness/config.json", "kind": "config", "patch": {"review": {"maxReviewRounds": 0}}},
            {"proposalId": "bad-relax", "target": ".harness/config.json", "kind": "config", "userApprovedRelaxation": True, "patch": {"review": {"prAuditorFullDimensions": [1]}}},
            {"proposalId": "bad-mode", "target": ".harness/config.json", "kind": "config", "patch": {"review": {"prAuditorMode": "hybrid"}}},
            {"proposalId": "bad-secrets", "target": ".harness/secrets.env", "kind": "file", "content": "OPENROUTER_API_KEY=x"},
            {"proposalId": "good-econ", "target": ".harness/config.json", "kind": "config", "category": "economy", "patch": {"routingProfile": "economy"}},
        ]})
        for pid in ("bad-hook", "bad-thresh", "bad-rounds", "bad-relax", "bad-mode", "bad-secrets"):
            rej = cmd_evolve(self._evo_args(apply_id=pid), self._ctx(ws))
            self.assertFalse(rej.ok, msg=pid)
            self.assertIn("security-floor", rej.summary)

        ok_econ = cmd_evolve(self._evo_args(apply_id="good-econ"), self._ctx(ws))
        self.assertTrue(ok_econ.ok)
        # Remote squash-merge close (unmerged local branch ref, mode='remote') emits standalone code_footprint & token_ledger (F3-R3-M3)
        state_mod.append_metric(ws, "escapeCount", {"branch": "feat-reg", "postPrCritical": 1, "postPrImportant": 0, "escapedDimensions": ["d2"], "postPrFixCommits": 1})
        self.assertTrue(close_lifecycle(self._ctx(ws), branch="feat-reg", mode="remote").ok)
        kinds_after = [m["kind"] for m in state_mod.read_metrics(ws)]
        self.assertTrue("code_footprint" in kinds_after and "token_ledger" in kinds_after)
        self.assertEqual(cmd_evolve(self._evo_args(check=True), self._ctx(ws)).data.get("recommendedRollbackId"), ok_econ.data["evolutionId"])

        # Rolling back economy config MUST restore routingProfile='quality' WITHOUT undoing post-apply d2 ratchet or prAuditorMode='full' (F3-C1, F3-R3-M2)
        rb_cfg = cmd_evolve(self._evo_args(rollback_id=ok_econ.data["evolutionId"]), self._ctx(ws))
        self.assertTrue(rb_cfg.ok, msg=rb_cfg.summary)
        final_cfg = state_mod.read_json_file(ws / ".harness" / "config.json")
        self.assertEqual((final_cfg["routingProfile"], final_cfg["review"]["prAuditorMode"]), ("quality", "full"))
        self.assertEqual(sorted(final_cfg["review"]["prAuditorFullDimensions"]), [1, 2, 3, 4])

    def test_evolve_check_diagnostic_signals_leak_provider_and_mutation_blind_spot(self) -> None:
        from harness_lib import state as state_mod
        from harness_lib.evolve import cmd_evolve

        ws = self._repo("diag-signals")
        (ws / ".harness" / "state").mkdir(parents=True, exist_ok=True)
        # Clean baseline stays untriggered
        state_mod.append_metric(ws, "context_shield", {"label": "test", "rawBytes": 8000, "emittedBytes": 120, "exitCode": 0})
        state_mod.append_metric(ws, "provider_attempt", {"kind": "pre-pr", "provider": "agy_cli", "model": "m", "status": "unavailable", "durationMs": 5.0})
        state_mod.append_metric(ws, "mutation_efficiency", {"mode": "full", "totalUnits": 1, "executedUnits": 0, "score": 0.0, "verdict": "needs_llm", "branch": "feat-small"})
        base_chk = cmd_evolve(self._evo_args(check=True), self._ctx(ws)).data
        self.assertFalse(base_chk["triggered"], msg=base_chk)

        # Trigger all 3 self-diagnostic signals
        state_mod.append_metric(ws, "context_shield", {"label": "quiet-fail", "rawBytes": 33000, "emittedBytes": 33050, "exitCode": 1})
        state_mod.append_metric(ws, "provider_attempt", {"kind": "pre-pr", "provider": "openrouter", "model": "m", "status": "insufficient_evidence", "durationMs": 12.0})
        state_mod.append_metric(ws, "lifecycle_closed", {"branch": "feat-html", "mode": "local", "escapeCount": 0, "nanoFileCount": 0, "netLocDelta": 841, "hookLatencyMs": {"p95": 10.0}, "tokenLedger": {"toolCalls": 4, "denyRetryTurns": 0, "tokensPerNetLoc": 5.0}})
        state_mod.append_metric(ws, "mutation_efficiency", {"mode": "skipped", "totalUnits": 0, "executedUnits": 0, "score": 100.0, "verdict": "skipped", "branch": "feat-html"})

        chk = cmd_evolve(self._evo_args(check=True), self._ctx(ws)).data
        self.assertTrue(chk["triggered"])
        joined = " ".join(chk["reasons"])
        self.assertIn("contextShieldLeak=33050B", joined)
        self.assertIn("providerDegraded=2", joined)
        self.assertIn("mutationBlindSpot=2", joined)


if __name__ == "__main__":
    unittest.main()
