"""Audit invariant AUDIT: the CI workflow that runs the audit cannot be narrowed or softened without a test failing."""
import re
import unittest

from helpers import ROOT

WF = ROOT / ".github" / "workflows" / "audit.yml"


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = WF.read_text()

    def test_it_runs_on_every_pull_request_and_push(self):
        on = re.search(r"^on:\n((?:  .*\n)+)", self.text, re.M).group(1)
        for trigger in ("pull_request:", "push:"):
            self.assertRegex(on, rf"(?m)^  {trigger}\s*$", f"{trigger} must stay, with no filter under it")
        self.assertNotIn("paths", on, "a path filter would let a harness change skip the audit")
        self.assertNotIn("branches", on, "every branch and every pull request")

    def test_both_parts_run_and_nothing_softens_a_failure(self):
        self.assertIn("python3 audit/run.py contracts", self.text)
        self.assertIn("python3 audit/run.py mutants", self.text)
        self.assertIn("python3 evals/run.py", self.text)
        for soft in ("continue-on-error", "|| true", "if: ", "--only", "skip"):
            self.assertNotIn(soft, self.text, f"'{soft}' could turn a failure into a green check")

    def test_the_older_python_runs_too(self):
        self.assertIn('"3.9"', self.text)


if __name__ == "__main__":
    unittest.main()
