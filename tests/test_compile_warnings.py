"""Every module under lib/ compiles without warnings (hooks write them to stderr)."""
import unittest
import warnings

from helpers import ROOT


class CompileWarningTests(unittest.TestCase):
    def test_lib_modules_compile_with_warnings_as_errors(self):
        files = sorted((ROOT / "lib").rglob("*.py"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=str(path.relative_to(ROOT))):
                with warnings.catch_warnings():
                    warnings.simplefilter("error")
                    compile(path.read_text(encoding="utf-8"), str(path), "exec")


if __name__ == "__main__":
    unittest.main()
