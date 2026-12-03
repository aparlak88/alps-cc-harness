import unittest

from helpers import HarnessTestCase, git

from alps_harness import init


class EndToEndTests(HarnessTestCase):
    def test_flow(self):
        repo = self.make_repo("main")
        git(repo, "checkout", "-b", "feat/e2e")
        init.run(repo)
        git(repo, "checkout", "main")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "design docs")
        git(repo, "checkout", "feat/e2e")
        self.assertDenied(self.edit(repo / "src/a.py", repo), "no route")
        self.prompt(repo, "Add a health endpoint")
        self.jev(repo, "Add a health endpoint", "quick_fix", 0.93)
        self.assertIsNone(self.edit(repo / "src/a.py", repo))
        self.assertDenied(self.bash("git push origin main", repo), "push")


if __name__ == "__main__":
    unittest.main()
