"""Mutation gate: exclude patterns, content-based carry-over across split phases and after rebase/amend."""
from __future__ import annotations

import json, os, subprocess, sys  # noqa: E401
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mutation_doctor_evolve import _Faz3TestCase, _git_env, _mut_args  # noqa: E402

_DRIVER = (
    "import json, os, pathlib, sys\n"
    "args, proj, out, muts, excl, i = sys.argv[1:], '', '', [], [], 0\n"
    "while i < len(args):\n"
    "    if args[i] == '--project': proj = args[i+1]; i += 2\n"
    "    elif args[i] == '--output': out = args[i+1]; i += 2\n"
    "    elif args[i] == '--mutate':\n"
    "        (excl if args[i+1].startswith('!') else muts).append(args[i+1]); i += 2\n"
    "    else: i += 1\n"
    "base = pathlib.Path(os.environ['STUB_DIR'])\n"
    "with open(base / 'calls.log', 'a', encoding='utf-8') as fh:\n"
    "    fh.write(f'proj={pathlib.Path(proj).stem} mutate={\" \".join(sorted(muts))} exclude={\" \".join(excl)}\\n')\n"
    "files = {g.replace('**/', ''): {'mutants': [{'status': 'Killed', 'mutatorName': 'Arith', 'location': {'start': {'line': j+1}}} for j in range(4)]} for g in muts}\n"
    "out_dir = pathlib.Path(out) / 'reports'; out_dir.mkdir(parents=True, exist_ok=True)\n"
    "(out_dir / 'mutation-report.json').write_text(json.dumps({'files': files}), encoding='utf-8')\n"
)


class MutationContentCarryTests(_Faz3TestCase):
    def _git(self, ws: Path, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=ws, env=_git_env(), check=True, capture_output=True, text=True).stdout.strip()

    def _commit(self, ws: Path, msg: str) -> None:
        self._git(ws, "add", "-A")
        self._git(ws, "commit", "-q", "-m", msg)

    def _write(self, ws: Path, rel: str, text: str) -> None:
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text, encoding="utf-8")

    def _dotnet_repo(self, exclude: list[str] | None = None) -> tuple[Path, Path, dict[str, str]]:
        ws = self._repo("cc")
        stub = ws / ".harness" / "cache" / "stub"
        (stub / "bin").mkdir(parents=True, exist_ok=True)
        (stub / "driver.py").write_text(_DRIVER, encoding="utf-8")
        exe = stub / "bin" / "dotnet"
        exe.write_text(f"#!/bin/sh\n[ \"$1\" = \"stryker\" ] || exit 9\nshift\n[ \"${{1:-}}\" = \"--help\" ] && exit 0\nexec \"{sys.executable}\" \"{stub / 'driver.py'}\" \"$@\"\n", encoding="utf-8")
        exe.chmod(0o755)
        for p in ("backend/src/Core/Core.csproj", "backend/src/Market/Market.csproj", "backend/tests/Unit/Unit.csproj", "backend/tests/Integ/Integ.csproj"):
            self._write(ws, p, "<Project/>\n")
        self._write(ws, "backend/App.slnx", "<Solution/>\n")
        self._write(ws, "backend/src/Core/Base.cs", "public class Base { public int F(int x) { return x + 1; } }\n")
        self._write(ws, "backend/tests/Unit/BaseTests.cs", "public class BaseTests {}\n")
        self._write(ws, "backend/tests/Integ/MarketTests.cs", "public class MarketTests {}\n")
        self._commit(ws, "chore: seed")
        cfg = {"profile": "dotnet-stryker", "root": "backend", "groups": [
            {"name": "core", "projects": ["src/Core/*.csproj"], "testProjects": ["tests/Unit/Unit.csproj"]},
            {"name": "market", "projects": ["src/Market/*.csproj"], "testProjects": ["tests/Unit/Unit.csproj", "tests/Integ/Integ.csproj"]},
        ]}
        if exclude is not None:
            cfg["exclude"] = exclude
        self._write(ws, ".harness/mutation.json", json.dumps(cfg))
        env = {"PATH": f"{stub / 'bin'}:{os.environ.get('PATH', '')}", "STUB_DIR": str(stub)}
        return ws, stub / "calls.log", env

    def _calls(self, log: Path) -> list[str]:
        return log.read_text(encoding="utf-8").strip().splitlines() if log.is_file() else []

    def _stamp(self, ws: Path) -> dict:
        from harness_lib import state as state_mod
        return state_mod.read_json_file(self._ctx(ws).branch_state_dir / "mutation.json") or {}

    def _run(self, ws: Path, **kw):
        from harness_lib.mutation import cmd_mutation
        res = cmd_mutation(_mut_args(auto_stamp=not kw.get("dry_run", False), **kw), self._ctx(ws))
        self.assertTrue(res.ok, msg=f"{res.summary} {res.details}")
        return res

    # Sorun 1 -- fitness: exclude patterns reach both the changed-file filter and Stryker's --mutate filter.
    def test_exclude_patterns_filter_changed_files_and_stryker_mutate(self) -> None:
        ws, log, env = self._dotnet_repo(exclude=["tests", "Migrations"])
        self._git(ws, "switch", "-q", "-c", "feat-settlement")
        mig = "backend/src/Market/Persistence/Migrations"
        for rel in (f"{mig}/20261221110808_AddOfferSettlement.cs", f"{mig}/20261221110808_AddOfferSettlement.Designer.cs", f"{mig}/MarketplaceDbContextModelSnapshot.cs", "backend/src/Market/Gen/Client.g.cs"):
            self._write(ws, rel, "public partial class M { public int G(int x) { return x * 3; } }\n")
        self._write(ws, "backend/src/Market/Offer.cs", "public class Offer { public int Settle(int x) { return x - 2; } }\n")
        self._commit(ws, "feat: offer settlement")
        with mock.patch.dict(os.environ, env):
            dry = self._run(ws, dry_run=True).data
        excluded_like = lambda f: "/Migrations/" in f or f.endswith((".Designer.cs", ".g.cs"))  # noqa: E731
        self.assertEqual(dry["changedFiles"], ["backend/src/Market/Offer.cs"])
        self.assertFalse([f for u in dry["units"] for f in u["files"] if excluded_like(f)])
        self.assertEqual(sorted(x["file"] for x in dry["excludedFiles"]), sorted([f"{mig}/20261221110808_AddOfferSettlement.cs", f"{mig}/20261221110808_AddOfferSettlement.Designer.cs", f"{mig}/MarketplaceDbContextModelSnapshot.cs", "backend/src/Market/Gen/Client.g.cs"]))
        cmd = dry["units"][0]["command"]
        self.assertIn("--mutate '!**/Migrations/**'", cmd)
        self.assertIn("--mutate '!**/tests/**'", cmd)
        self.assertNotIn("--mutate tests", cmd)
        self.assertNotIn("--mutate Migrations", cmd)
        self.assertNotIn("Migrations/2026", cmd)
        with mock.patch.dict(os.environ, env):
            self._run(ws)
        self.assertEqual(self._calls(log), ["proj=Market mutate=**/Offer.cs exclude=!**/tests/** !**/tests !**/Migrations/** !**/Migrations"])
        self.assertNotIn("Migrations", json.dumps(self._stamp(ws)["fileResults"]))

    def test_exclude_applies_to_non_stryker_profiles_and_rejects_parent_paths(self) -> None:
        from harness_lib.mutation import cmd_mutation
        ws = self._repo("ccgo")
        self._write(ws, "go.mod", "module example.com/m\n")
        self._commit(ws, "chore: go module")
        self._git(ws, "switch", "-q", "-c", "feat-go")
        self._write(ws, "internal/calc/calc.go", "package calc\nfunc Add(a, b int) int { return a + b }\n")
        self._write(ws, "internal/gen/api.go", "package gen\nfunc Z() int { return 1 }\n")
        self._write(ws, "internal/pb/api.pb.go", "package pb\nfunc P() int { return 2 }\n")
        self._commit(ws, "feat: calc")
        self._write(ws, ".harness/mutation.json", json.dumps({"profile": "go-mutesting", "exclude": ["internal/gen"]}))
        dry = cmd_mutation(_mut_args(dry_run=True), self._ctx(ws)).data
        self.assertEqual(dry["changedFiles"], ["internal/calc/calc.go"])
        self.assertNotIn("api.go", dry["units"][0]["command"])
        self.assertEqual({x["file"] for x in dry["excludedFiles"]}, {"internal/gen/api.go", "internal/pb/api.pb.go"})
        self._write(ws, ".harness/mutation.json", json.dumps({"profile": "go-mutesting", "exclude": ["../outside"]}))
        bad = cmd_mutation(_mut_args(dry_run=True), self._ctx(ws))
        self.assertFalse(bad.ok)
        self.assertIn("exclude", bad.data["reason"])

    # Sorun 2 -- a phase split into stacked PRs: B reuses A's per-file results after A was squash-merged.
    def test_split_phase_second_branch_reruns_only_its_own_files(self) -> None:
        ws, log, env = self._dotnet_repo()
        self._git(ws, "switch", "-q", "-c", "phase-a")
        self._write(ws, "backend/src/Core/A1.cs", "public class A1 { public int F(int x) { return x + 1; } }\n")
        self._write(ws, "backend/src/Market/A2.cs", "public class A2 { public int F(int x) { return x + 2; } }\n")
        self._commit(ws, "feat: phase a")
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self._run(ws).data["runKind"], "full")
        self.assertEqual(len(self._calls(log)), 2)

        self._git(ws, "switch", "-q", "-c", "phase-b")
        self._write(ws, "backend/src/Market/B1.cs", "public class B1 { public int F(int x) { return x + 3; } }\n")
        self._write(ws, "backend/tests/Unit/B1Tests.cs", "public class B1Tests {}\n")
        self._commit(ws, "feat: phase b")
        self._git(ws, "switch", "-q", "main")
        self._git(ws, "merge", "-q", "--squash", "phase-a")
        self._git(ws, "commit", "-q", "-m", "feat: phase a (#1)")
        self._git(ws, "switch", "-q", "phase-b")

        log.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, env):
            res = self._run(ws).data
        self.assertEqual(sorted(res["changedFiles"]), ["backend/src/Core/A1.cs", "backend/src/Market/A2.cs", "backend/src/Market/B1.cs"])
        self.assertEqual(self._calls(log), ["proj=Market mutate=**/B1.cs exclude=!**/tests/**"])
        stamp = self._stamp(ws)
        self.assertEqual((stamp["runKind"], stamp["incremental"]["source"]), ("incremental", "content"))
        self.assertEqual(stamp["carriedFiles"], ["backend/src/Core/A1.cs", "backend/src/Market/A2.cs"])
        self.assertEqual(stamp["incremental"]["contentSources"][0]["branch"], "phase-a")
        self.assertIn("no previous mutation approval", stamp["incremental"]["contentFallbackReason"])

    # Sorun 3 -- rebase / amend: unchanged content is carried without running the tool; verify-pr-stamps passes.
    def test_rebase_and_amend_restamp_without_tool_run(self) -> None:
        from harness_lib import stamps as stamps_mod, state as state_mod
        ws, log, env = self._dotnet_repo()
        self._git(ws, "switch", "-q", "-c", "feat-x")
        self._write(ws, "backend/src/Core/X.cs", "public class X { public int F(int x) { return x + 5; } }\n")
        self._write(ws, "backend/src/Market/Y.cs", "public class Y { public int F(int x) { return x + 6; } }\n")
        self._commit(ws, "feat: x and y")
        with mock.patch.dict(os.environ, env):
            stamps_mod.cmd_track(type("T", (), {"track_class": "small_change", "confidence": 1.0})(), self._ctx(ws))
            self._run(ws)
        self.assertEqual(len(self._calls(log)), 2)

        self._git(ws, "switch", "-q", "main")
        self._write(ws, "backend/src/Core/Base.cs", "public class Base { public int F(int x) { return x + 100; } }\n")
        self._write(ws, "frontend/package.json", "{}\n")
        self._commit(ws, "feat: main moves (source + sibling config)")
        self._git(ws, "switch", "-q", "feat-x")
        old_head = state_mod.get_head_oid(ws)
        self._git(ws, "rebase", "-q", "main")
        self.assertNotEqual(old_head, state_mod.get_head_oid(ws))

        log.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, env):
            res = self._run(ws).data
        self.assertEqual(self._calls(log), [])
        stamp = self._stamp(ws)
        self.assertEqual((stamp["runKind"], stamp["incremental"]["source"], stamp["codeTreeSha"]), ("carried", "content", state_mod.compute_code_tree_sha(ws)))
        self.assertIn("not an ancestor", res["incremental"]["contentFallbackReason"])
        ctx = self._ctx(ws)
        state_mod.atomic_write_json(ctx.branch_state_dir, "pr-review-pass.json", {"verdict": "PASS", "codeTreeSha": state_mod.compute_code_tree_sha(ws), "headOid": state_mod.get_head_oid(ws), "provider": "claude_cli", "model": "m", "criticalCount": 0, "importantCount": 0, "timestamp": state_mod.utc_now_iso()})
        self.assertTrue(stamps_mod.verify_pr_stamps(ctx).ok)

        self._git(ws, "commit", "-q", "--amend", "-m", "feat: x and y (reworded)")
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self._run(ws).data["runKind"], "carried")
        self.assertEqual(self._calls(log), [])

        # Rebase onto a main that deleted a test of group 'market' re-runs only that group.
        self._git(ws, "switch", "-q", "main")
        self._git(ws, "rm", "-q", "backend/tests/Integ/MarketTests.cs")
        self._commit(ws, "test: drop market test")
        self._git(ws, "switch", "-q", "feat-x")
        self._git(ws, "rebase", "-q", "main")
        with mock.patch.dict(os.environ, env):
            res = self._run(ws).data
        self.assertEqual(self._calls(log), ["proj=Market mutate=**/Y.cs exclude=!**/tests/**"])
        self.assertEqual(res["incremental"]["carriedFiles"], ["backend/src/Core/X.cs"])

        # In-scope build/config change on main (Directory.Build.props above the profile root) keeps the safe full run.
        self._git(ws, "switch", "-q", "main")
        self._write(ws, "Directory.Build.props", "<Project/>\n")
        self._commit(ws, "build: props")
        self._git(ws, "switch", "-q", "feat-x")
        self._git(ws, "rebase", "-q", "main")
        log.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, env):
            res = self._run(ws).data
        self.assertEqual(res["runKind"], "full")
        self.assertIn("Directory.Build.props", res["fullReason"])
        self.assertEqual(len(self._calls(log)), 2)
