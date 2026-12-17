import json
import subprocess
import sys
import unittest

from helpers import ROOT

sys.path.insert(0, str(ROOT / "evals"))
import run as evals  # noqa: E402


class TestEvals(unittest.TestCase):
    def test_no_regression_against_baseline(self):
        r = subprocess.run([sys.executable, str(ROOT / "evals/run.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_cases_are_labelled_both_ways(self):
        for kind, permissive in evals.PERMISSIVE.items():
            cases = [c for c in evals.load_cases() if c["kind"] == kind]
            good = [c for c in cases if permissive in c["expect"]]
            self.assertTrue(good and len(good) < len(cases), f"{kind} needs cases that should pass and cases that should not")
            self.assertTrue(all(c["why"] for c in cases))

    def test_compare_finds_regressions_fixes_and_removed_cases(self):
        res = {"failing": ["a"], "rows": [{"id": "a"}, {"id": "b"}]}
        d = evals.compare(res, {"failing": ["b"], "ids": ["a", "b", "c"]})
        self.assertEqual(d, {"regressions": ["a"], "fixed": ["b"], "missing": ["c"]})

    def test_known_gap_excuses_only_a_new_marked_case(self):
        rows = [{"id": "new", "known_gap": True}, {"id": "old", "known_gap": True}, {"id": "plain"}]
        d = evals.compare({"failing": ["new", "old", "plain"], "rows": rows}, {"failing": [], "ids": ["old"]})
        self.assertEqual(d["regressions"], ["old", "plain"])

    def test_baseline_matches_rates(self):
        b = json.loads((ROOT / "evals/baseline.json").read_text())
        self.assertEqual(b["passed"] + len(b["failing"]), b["cases"])


if __name__ == "__main__":
    unittest.main()
