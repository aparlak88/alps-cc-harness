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


if __name__ == "__main__":
    unittest.main()
