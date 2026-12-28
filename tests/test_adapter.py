"""scripts/export_adapter.py: the light route for other coding agents. Only the files are tested here, no other agent has run them."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import export_adapter as ea  # noqa: E402


class AdapterTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def test_the_steps_hold_nothing_that_only_claude_code_has(self):
        text = ea.steps()
        for gone in ("${CLAUDE", "$ARGUMENTS", "Bash call", "A hook may"):
            self.assertNotIn(gone, text)
        self.assertEqual(re.findall(r"`/perf-\w+`", text), [])
        for kept in ("perfctl measure", "perfctl check", "perfctl close", "confirm-slo", "slow-storage", "Safety, always", "--less none"):
            self.assertIn(kept, text)
        self.assertLess(len(text.encode()), 20_000)

    def test_the_file_read_in_every_request_gets_three_lines_and_keeps_its_own(self):
        own = "# My project\n\nUse tabs.\n"
        (self.dir / "AGENTS.md").write_text(own)
        for _ in range(2):  # a second run replaces the first
            ea.write("codex", self.dir)
        text = (self.dir / "AGENTS.md").read_text()
        self.assertTrue(text.startswith(own))
        self.assertEqual((text.count(ea.BEGIN), len(text)), (1, len(own) + 1 + len(ea.POINTER)))
        ea.remove("codex", self.dir)
        self.assertEqual((self.dir / "AGENTS.md").read_text(), own)
        self.assertFalse((self.dir / ".aiperf").exists())

    def test_each_agent_gets_the_file_it_reads_and_shares_the_steps(self):
        for agent, f in ea.READS.items():
            ea.write(agent, self.dir)
            self.assertIn(".aiperf/perf.md", (self.dir / f).read_text())
        self.assertTrue((self.dir / ".cursor/rules/aiperf.mdc").read_text().startswith("---\ndescription: "))
        ea.remove("cursor", self.dir)
        self.assertFalse((self.dir / ".cursor/rules/aiperf.mdc").exists())
        self.assertTrue((self.dir / ".aiperf/perf.md").exists())  # the others still point to it
        ea.remove("codex", self.dir)
        ea.remove("gemini", self.dir)
        self.assertFalse((self.dir / ".aiperf").exists())


if __name__ == "__main__":
    unittest.main()
