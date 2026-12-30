"""Tests for tests/run_parallel.py: exact discovery, failure propagation, and import-error detection."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

import run_parallel


class RunParallelTest(unittest.TestCase):
    def test_discovers_every_test_unittest_discovers(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "test_alpha.py").write_text(
                "import unittest\n"
                "class A(unittest.TestCase):\n"
                "    def test_one(self): self.assertEqual(1 + 1, 2)\n"
                "    def test_two(self): self.assertTrue(True)\n"
            )
            (p / "test_beta.py").write_text(
                "import unittest\n"
                "class B(unittest.TestCase):\n"
                "    def test_three(self): self.assertEqual(3, 3)\n"
            )
            ids, errors = run_parallel.discover(p)
            self.assertEqual(errors, [])
            self.assertEqual(sorted(ids), ["test_alpha.A.test_one", "test_alpha.A.test_two", "test_beta.B.test_three"])
            buf = io.StringIO()
            rc = run_parallel.run(tests_dir=p, workers=2, stream=buf)
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertIn("Ran 3/3 tests", buf.getvalue())

    def test_reports_failures_with_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "test_fail.py").write_text(
                "import unittest\n"
                "class F(unittest.TestCase):\n"
                "    def test_ok(self): pass\n"
                "    def test_bad(self): self.fail('boom')\n"
            )
            buf, err = io.StringIO(), io.StringIO()
            rc = run_parallel.run(tests_dir=p, workers=2, stream=buf, err_stream=err)
            self.assertEqual(rc, 1)
            self.assertIn("FAILED", buf.getvalue())
            self.assertIn("boom", err.getvalue())

    def test_import_error_fails_immediately(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "test_broken.py").write_text("import no_such_module_aiperf_xyz\n")
            ids, errors = run_parallel.discover(p)
            self.assertEqual(ids, [])
            self.assertTrue(errors)
            buf, err = io.StringIO(), io.StringIO()
            self.assertEqual(run_parallel.run(tests_dir=p, workers=2, stream=buf, err_stream=err), 1)
            self.assertIn("IMPORT ERROR", err.getvalue())

    def test_serial_modules_separated_and_large_modules_chunked(self):
        ids = [f"test_big.C.test_{i}" for i in range(30)] + ["test_window.W.test_a", "test_small.S.test_b"]
        par, ser = run_parallel.plan(ids, chunk_size=10)
        self.assertEqual([m for m, _ in ser], ["test_window"])
        self.assertEqual(sum(len(t) for _, t in par), 31)
        big_chunks = [t for label, t in par if label.startswith("test_big[")]
        self.assertEqual(len(big_chunks), 3)
        self.assertEqual(sorted(x for c in big_chunks for x in c), sorted(f"test_big.C.test_{i}" for i in range(30)))


if __name__ == "__main__":
    unittest.main()
