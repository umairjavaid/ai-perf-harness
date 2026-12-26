"""Audit invariant AUDIT: the audit itself cannot give a false green. A critical test that is missing, skipped, failing or
empty fails `audit/run.py contracts`; a mutant whose tests stay green, or that no longer applies, fails `audit/run.py mutants`."""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from helpers import ROOT

# loaded under its own name: evals/run.py is also a module called "run" in the same test process
_spec = importlib.util.spec_from_file_location("aiperf_audit_run", ROOT / "audit" / "run.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "test_fake_audit_cases.py").write_text(textwrap.dedent('''
            import unittest
            class Fake(unittest.TestCase):
                def test_passes(self): pass
                def test_fails(self): self.fail("broken gate")
                @unittest.skip("no tool")
                def test_skipped(self): pass
            class Empty(unittest.TestCase):
                pass
        '''))
        self.addCleanup(sys.modules.pop, "test_fake_audit_cases", None)

    def problems(self, tests):
        inv = self.dir / "inv.json"
        inv.write_text(json.dumps({"invariants": {"X": {"what": "x", "tests": tests}}}))
        return audit.contracts(inv, self.dir, stream=io.StringIO())

    def test_a_passing_test_passes(self):
        self.assertEqual(self.problems(["test_fake_audit_cases.Fake.test_passes"]), [])

    def test_a_failing_test_fails_the_audit(self):
        self.assertTrue(any("failed" in p for p in self.problems(["test_fake_audit_cases.Fake.test_fails"])))

    def test_a_skipped_test_fails_the_audit(self):
        self.assertTrue(any("skipped" in p for p in self.problems(["test_fake_audit_cases.Fake.test_skipped"])))

    def test_a_missing_test_fails_the_audit(self):
        self.assertTrue(any("no longer exists" in p for p in self.problems(["test_fake_audit_cases.Fake.test_renamed"])))

    def test_an_empty_class_fails_the_audit(self):
        self.assertTrue(any("holds no test" in p for p in self.problems(["test_fake_audit_cases.Empty"])))

    def test_an_invariant_without_tests_fails_the_audit(self):
        self.assertTrue(any("names no test" in p for p in self.problems([])))

    def test_a_mutant_whose_text_moved_is_reported(self):
        (self.dir / "f.py").write_text("a = 1\na = 1\n")
        self.assertIn("occurs 2 times", audit.apply(self.dir, {"file": "f.py", "find": "a = 1", "replace": "a = 2"}))
        self.assertIn("occurs 0 times", audit.apply(self.dir, {"file": "f.py", "find": "b = 1", "replace": "b = 2"}))

    def test_a_caught_and_an_uncaught_mutant(self):
        caught = {"id": "t1", "invariant": "ROUTE", "what": "x", "file": "scripts/aiperf/route.py", "find": "FAILS_STRONG = 2",
                  "replace": "FAILS_STRONG = 99", "tests": ["test_audit_routing.DecisionTest"]}
        self.assertEqual(audit.run_mutant(caught, 300)["result"], "survived", "DecisionTest checks decide(), not the threshold")
        caught["tests"] = ["test_audit_routing.LightMissionTest.test_two_failed_attempts_at_one_part_ask_for_one_specialist"]
        self.assertEqual(audit.run_mutant(caught, 300)["result"], "killed")

    def test_every_mutant_names_a_known_invariant_and_tests(self):
        inv = set(json.loads((ROOT / "audit/invariants.json").read_text())["invariants"])
        for m in json.loads((ROOT / "audit/mutants.json").read_text())["mutants"]:
            self.assertIn(m["invariant"], inv, m["id"])
            self.assertTrue(m["tests"], m["id"])
        covered = {m["invariant"] for m in json.loads((ROOT / "audit/mutants.json").read_text())["mutants"]}
        self.assertEqual(inv - covered, set(), "every invariant has at least one mutant that weakens it")


if __name__ == "__main__":
    unittest.main()
