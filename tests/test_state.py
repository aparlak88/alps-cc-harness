import os
import unittest

from helpers import HarnessTestCase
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
