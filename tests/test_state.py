import os
import unittest

from helpers import HarnessTestCase, git
from alps_harness import gitinfo
from alps_harness.state import StateStore


class StateTests(HarnessTestCase):
    def setUp(self):
        super().setUp()
        old = os.environ.get("ALPS_HARNESS_STATE_DIR")
        os.environ["ALPS_HARNESS_STATE_DIR"] = str(self.state_dir)
        self.addCleanup(self._restore, old)

    @staticmethod
    def _restore(old):
        if old is None:
            os.environ.pop("ALPS_HARNESS_STATE_DIR", None)
        else:
            os.environ["ALPS_HARNESS_STATE_DIR"] = old

    def test_branch_dirs_do_not_collide_with_other_namespaces(self):
        import hashlib
        repo = self.make_repo("main")
        git(repo, "checkout", "-q", "--detach")
        detached = StateStore(gitinfo.repo_context(repo))
        head7 = detached.ctx.head[:7]
        git(repo, "checkout", "-q", "main")
        sha6 = hashlib.sha256(b"feat/x").hexdigest()[:6]
        dirs = {"detached": detached.branch_dir(),
                "session": detached.session_dir("s1").parent}
        for name in ("feat/x", f"feat__x-{sha6}", "_sessions", "detached-unborn",
                     f"detached-{head7}"):
            git(repo, "checkout", "-q", "-b", name)
            dirs[name] = StateStore(gitinfo.repo_context(repo)).branch_dir()
            git(repo, "checkout", "-q", "main")
        import dataclasses
        unborn = StateStore(dataclasses.replace(detached.ctx, branch=None, head=None))
        dirs["detached unborn"] = unborn.branch_dir()
        names = {k: v.name for k, v in dirs.items()}
        self.assertEqual(len(set(names.values())), len(names), names)

    def test_write_read_atomic_and_private(self):
        ctx = gitinfo.repo_context(self.make_repo("main"))
        st = StateStore(ctx)
        st.write(st.branch_dir(), "route.json", {"route": "quick_fix"})
        self.assertEqual(st.read(st.branch_dir(), "route.json"), {"route": "quick_fix"})
        self.assertEqual(oct((st.branch_dir() / "route.json").stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct(st.branch_dir().stat().st_mode & 0o777), "0o700")
        self.assertTrue(str(st.branch_dir()).startswith(os.environ["ALPS_HARNESS_STATE_DIR"]))

    def test_read_missing_or_corrupt_returns_none(self):
        st = StateStore(gitinfo.repo_context(self.make_repo()))
        self.assertIsNone(st.read(st.branch_dir(), "nope.json"))
        st.write(st.branch_dir(), "bad.json", {})
        (st.branch_dir() / "bad.json").write_text("{not json")
        self.assertIsNone(st.read(st.branch_dir(), "bad.json"))

    def test_locked_serializes(self):
        st = StateStore(gitinfo.repo_context(self.make_repo()))
        with st.locked(st.branch_dir()):
            self.assertTrue((st.branch_dir() / ".lock").exists())

    def test_bad_session_id_rejected(self):
        st = StateStore(gitinfo.repo_context(self.make_repo()))
        with self.assertRaises(ValueError):
            st.session_dir("../etc")
        self.assertEqual(st.session_dir("abc_1-2").name, "abc_1-2")

    def test_bad_file_names_rejected(self):
        st = StateStore(gitinfo.repo_context(self.make_repo()))
        for name in ("a/b.json", "..\\x", "..", ".", ""):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    st.write(st.branch_dir(), name, {})
                with self.assertRaises(ValueError):
                    st.read(st.branch_dir(), name)


if __name__ == "__main__":
    unittest.main()
