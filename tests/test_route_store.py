"""route.py: ordering, session-to-branch binding, pure reads."""
import os

from helpers import HarnessTestCase, git
from alps_harness import gitinfo, route, state


class RouteStoreTests(HarnessTestCase):
    def _ctx(self, repo):
        ctx = gitinfo.repo_context(repo)
        return state.StateStore(ctx), ctx

    def test_heavier(self):
        self.assertEqual(route.heavier("quick_fix", "full_project"), "full_project")
        self.assertEqual(route.heavier("small_change", "bug_investigation"), "small_change")

    def test_bind_copies_on_feature_branch(self):
        repo = self.make_repo("feat/x")
        self.put_session_route(repo, "s1", "small_change")
        store, ctx = self._ctx(repo)
        got = route.bind_session_route(store, ctx, "s1")
        self.assertEqual(got["route"], "small_change")
        self.assertEqual(self.branch_route(repo)["route"], "small_change")
        self.assertEqual(store.read(store.session_dir("s1"), "route.json")["boundTo"], "feat/x")

    def test_bind_does_not_write_on_protected_branch(self):
        repo = self.make_repo("main")
        self.put_session_route(repo, "s1", "quick_fix")
        store, ctx = self._ctx(repo)
        self.assertIsNone(route.bind_session_route(store, ctx, "s1"))
        self.assertIsNone(self.branch_route(repo))
        self.assertNotIn("boundTo", store.read(store.session_dir("s1"), "route.json"))

    def test_bind_does_not_write_when_detached(self):
        repo = self.make_repo("feat/x")
        git(repo, "checkout", "-q", "--detach")
        self.put_session_route(repo, "s1", "quick_fix")
        store, ctx = self._ctx(repo)
        self.assertIsNone(route.bind_session_route(store, ctx, "s1"))
        self.assertIsNone(self.branch_route(repo))

    def test_branch_route_wins(self):
        repo = self.make_repo("feat/x")
        self.put_branch_route(repo, "full_project")
        self.put_session_route(repo, "s1", "quick_fix")
        store, ctx = self._ctx(repo)
        self.assertEqual(route.bind_session_route(store, ctx, "s1")["route"], "full_project")

    def test_read_effective_writes_nothing(self):
        repo = self.make_repo("feat/x")
        self.put_session_route(repo, "s1", "quick_fix")
        store, ctx = self._ctx(repo)
        before = sorted(str(p) for p in self.state_dir.rglob("*"))
        self.assertEqual(route.read_effective(store, ctx, "s1")["route"], "quick_fix")
        self.assertEqual(sorted(str(p) for p in self.state_dir.rglob("*")), before)
        self.assertIsNone(self.branch_route(repo))

    def test_read_effective_ignores_bound_session_route(self):
        repo = self.make_repo("feat/x")
        self.put_session_route(repo, "s1", "quick_fix")
        store, ctx = self._ctx(repo)
        route.bind_session_route(store, ctx, "s1")
        git(repo, "checkout", "-q", "-b", "feat/y")
        store, ctx = self._ctx(repo)
        self.assertIsNone(route.read_effective(store, ctx, "s1"))

    def test_save_fills_recorded_at(self):
        repo = self.make_repo("feat/x")
        store, ctx = self._ctx(repo)
        route.save_branch(store, {"route": "quick_fix", "source": "user"})
        self.assertTrue(self.branch_route(repo)["recordedAt"])
        route.save_session(store, "s9", {"route": "quick_fix", "recordedAt": "T"})
        self.assertEqual(store.read(store.session_dir("s9"), "route.json")["recordedAt"], "T")


_BIND_SCRIPT = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from alps_harness import gitinfo, route, state
ctx = gitinfo.repo_context(Path(sys.argv[2]))
print("bound" if route.bind_session_route(state.StateStore(ctx), ctx, sys.argv[3]) else "none")
"""


class ConcurrentBindTests(HarnessTestCase):
    def test_concurrent_binds_across_branches_bind_exactly_once(self):
        import subprocess
        import sys
        from helpers import ROOT
        repo = self.make_repo("main")
        for i in range(6):
            wa = self.add_worktree(repo, f"feat/a{i}")
            wb = self.add_worktree(repo, f"feat/b{i}")
            sid = f"sess{i}"
            self.put_session_route(wa, sid, "quick_fix")
            store = self._store_for(wa)
            procs = []
            with store.locked(store.session_dir(sid)):  # both hooks start blocked
                for wt in (wa, wb):
                    procs.append(subprocess.Popen(
                        [sys.executable, "-c", _BIND_SCRIPT, str(ROOT / "lib"), str(wt), sid],
                        stdout=subprocess.PIPE, text=True, env=dict(os.environ)))
            outs = [p.communicate()[0].strip() for p in procs]
            self.assertEqual(sorted(outs), ["bound", "none"], outs)
            routed = [wt for wt in (wa, wb) if self.branch_route(wt) is not None]
            self.assertEqual(len(routed), 1)

    def _store_for(self, repo):
        ctx = gitinfo.repo_context(repo)
        return state.StateStore(ctx)
