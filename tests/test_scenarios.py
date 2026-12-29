"""The scenario cards: complete, short, and pointing only at things that exist."""
import json
import re
import subprocess
import sys
import tempfile
import unittest

from helpers import PERFCTL, ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import scenarios  # noqa: E402

DOC = scenarios.load()
CARDS = DOC["scenarios"]


def run(*args, cwd):
    return subprocess.run([sys.executable, str(PERFCTL), "scenario", *args], capture_output=True, text=True, cwd=cwd)


class TestCards(unittest.TestCase):
    def test_every_card_is_complete_and_its_ids_are_unique(self):
        ids = [s["id"] for s in CARDS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn(scenarios.GENERAL, ids)
        for s in CARDS:
            for key in ("title", "first", "proof", "stuck", "more", "book", "seen_as"):
                self.assertTrue(s.get(key), (s["id"], key))
            self.assertGreaterEqual(len(s["read"]), 2, s["id"])  # one possible result separates nothing
            for r in s["read"]:
                self.assertTrue(r["if"] and r["cause"] and r["fix"], s["id"])

    def test_cards_name_only_things_that_exist(self):
        agents = {a["id"] for a in json.loads((ROOT / "spec/roster.json").read_text())["agents"]}
        ids = {s["id"] for s in CARDS}
        for s in CARDS:
            self.assertIn(s["stuck"], agents, s["id"])
            for skill in s["more"]:
                self.assertTrue((ROOT / "skills" / skill / "SKILL.md").exists(), (s["id"], skill))
            for ref in re.findall(r"go to ([a-z-]+)(?: or ([a-z-]+))?", json.dumps(s)):
                for r in filter(None, ref):
                    self.assertIn(r, ids - {s["id"]}, s["id"])

    def test_tested_claims_can_be_checked(self):
        for s in CARDS:
            t = s["tested"]
            self.assertIn(t["level"], scenarios.LEVELS, s["id"])
            self.assertTrue(t["note"], s["id"])
            self.assertEqual(bool(t.get("by")), t["level"] == "checks", s["id"])
            for f in t.get("by", []):
                self.assertTrue((ROOT / f).exists(), (s["id"], f))
            if t["level"] == "session":  # a claim needs a date
                self.assertRegex(t["note"], r"20\d\d", s["id"])

    def test_perf_names_the_command_that_lists_every_guide(self):
        """The list itself costs tokens in every step, so it is printed on demand; the step-by-step text and `perfctl scenario` hold it."""
        self.assertIn("scenario` lists guides to causes and fixes", (ROOT / "commands/perf.md").read_text())
        out = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "scenario"], capture_output=True, text=True).stdout
        self.assertEqual([s["id"] for s in CARDS if s["id"] not in out], [])

    def test_every_book_chapter_has_a_scenario(self):
        seen = set()
        for s in CARDS:
            for a, b in re.findall(r"(\d+)(?: to (\d+))?", s["book"]):
                seen |= set(range(int(a), int(b or a) + 1))
        self.assertEqual(seen, set(range(1, 21)))

    def test_every_book_topic_leads_somewhere(self):
        ids = {s["id"] for s in CARDS} | {scenarios.GENERAL}
        rows = [r.split(" | ") for r in (ROOT / "docs/BOOK_COVERAGE.md").read_text().splitlines() if re.match(r"\| (\d+|App\.) \|", r)]
        self.assertEqual({r[0].strip("| ") for r in rows}, {*map(str, range(1, 21)), "App."})
        used = set()
        for chapter, topic, to in rows:
            named = re.findall(r"`([a-z-]+)`", to)
            self.assertTrue(named or re.search(r"left out: \w+", to), topic)
            self.assertFalse(set(named) - ids, topic)
            used |= set(named)
        outside = {s["id"] for s in CARDS if s["book"] == "outside"}
        self.assertEqual(ids - used, outside)  # a card the book does not support says so

    def test_a_card_stays_short(self):
        for s in CARDS:
            self.assertLessEqual(len(scenarios.card(s).split()), 240, s["id"])
        self.assertLessEqual(len(scenarios.listing(DOC).split()), 600)


class TestCommand(unittest.TestCase):
    def test_works_without_a_mission_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            for args, needle in (((), "gpu-waits-for-data: "), (("out-of-memory",), "Measure first:"), (("general",), "\n8. ")):
                r = run(*args, cwd=t)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(needle, r.stdout)
            self.assertEqual(subprocess.run(["ls", "-A", t], capture_output=True, text=True).stdout, "")

    def test_free_text_gets_the_list_not_a_guess(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(run("my GPU is idle", cwd=t).stdout, run(cwd=t).stdout)

    def test_the_page_matches_the_cards(self):
        self.assertEqual((ROOT / "docs/SCENARIOS.md").read_text(), scenarios.markdown() + "\n",
                         "run: python3 scripts/perfctl.py scenario --markdown > docs/SCENARIOS.md")


if __name__ == "__main__":
    unittest.main()
