"""Tests for test-tampering protection (aiperf/checks.py and protect_checks flag)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import checks, flags, snapshot  # noqa: E402
from aiperf.state import Mission  # noqa: E402


class ChecksUnitTest(unittest.TestCase):
    def test_kind_and_weakened(self):
        self.assertEqual(checks.kind("tests/test_app.py"), "test")
        self.assertEqual(checks.kind("pytest.ini"), "settings")
        self.assertEqual(checks.kind("pyproject.toml"), "mixed")
        self.assertIsNone(checks.kind("src/model.py"))

        # New tests are allowed; modified or removed tests are flagged.
        self.assertEqual(checks.weakened({"tests/test_new.py": "added"}), [])
        self.assertEqual(checks.weakened({"tests/test_app.py": "modified"}), ["tests/test_app.py"])
        self.assertEqual(checks.weakened({"tests/test_app.py": "removed"}), ["tests/test_app.py"])
        self.assertEqual(checks.weakened({"pytest.ini": "added"}), ["pytest.ini"])

        # Mixed settings files only flag when test/lint sections change.
        old_pyproj = "[project]\nname = 'a'\n[tool.pytest.ini_options]\naddopts = '-q'\n"
        same_test = "[project]\nname = 'b'\n[tool.pytest.ini_options]\naddopts = '-q'\n"
        diff_test = "[project]\nname = 'a'\n[tool.pytest.ini_options]\naddopts = '-k fast'\n"
        self.assertEqual(checks.weakened({"pyproject.toml": "modified"}, lambda _: (old_pyproj, same_test)), [])
        self.assertEqual(checks.weakened({"pyproject.toml": "modified"}, lambda _: (old_pyproj, diff_test)), ["pyproject.toml"])

        old_pkg = '{"name":"x","scripts":{"build":"tsc","test":"jest"}}'
        same_pkg = '{"name":"y","scripts":{"build":"tsc -b","test":"jest"}}'
        diff_pkg = '{"name":"x","scripts":{"build":"tsc","test":"echo ok"}}'
        self.assertEqual(checks.weakened({"package.json": "modified"}, lambda _: (old_pkg, same_pkg)), [])
        self.assertEqual(checks.weakened({"package.json": "modified"}, lambda _: (old_pkg, diff_pkg)), ["package.json"])

    def test_says_mentions_files_and_answer_metrics(self):
        out = checks.says(["tests/test_app.py"], ["accuracy"], "accuracy = 1.0", "accuracy = eval_fn()")
        self.assertEqual(len(out), 2)
        self.assertIn("tests/test_app.py", out[0])
        self.assertIn("accuracy", out[1])
        self.assertEqual(checks.says([], ["accuracy"], "x = 1", "x = 2"), [])

    def test_pause_resume_allows_user_change_to_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / "tests").mkdir()
            (proj / "tests" / "test_a.py").write_text("assert 1 == 1\n")
            (proj / "app.py").write_text("x = 1\n")
            m = Mission(proj / ".perf")
            m.init("test pause")
            snapshot.take(m, 1, "before")
            checks.at_pause(m)
            (proj / "tests" / "test_a.py").write_text("assert 2 == 2\n")
            changed_during_pause = checks.at_resume(m)
            self.assertEqual(changed_during_pause, ["tests/test_a.py"])
            snapshot.take(m, 1, "after")
            diff = snapshot.changed(m, 1)
            # User changed it during pause, so it is not flagged as agent tampering.
            self.assertEqual(checks.changed(m, 1, diff), [])
            # Further agent edit after resume IS flagged.
            (proj / "tests" / "test_a.py").write_text("assert True\n")
            snapshot.take(m, 1, "after")
            self.assertEqual(checks.changed(m, 1, snapshot.changed(m, 1)), ["tests/test_a.py"])

    def test_protect_checks_flag_defaults_off(self):
        self.assertFalse(flags.on("protect_checks"))
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_PROTECT_CHECKS": "on"}):
            self.assertTrue(flags.on("protect_checks"))


if __name__ == "__main__":
    unittest.main()
