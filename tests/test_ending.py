"""The end of a turn after /perf: a record that is missing, open or changed is said to the user, and so is the recorded gain."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, hook
from test_light import app
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import ending  # noqa: E402


class ClaimsTest(unittest.TestCase):
    def test_what_counts_as_a_claim(self):
        for text, want in (("It is 6.7x faster now", 6.7), ("a 6.7 times speedup", 6.7), ("Speedup: 6.7×", 6.7), ("from 3.35 s to 0.5 s", 6.7), ("**3350 ms** → **500 ms**", 6.7),
                           ("35% faster", 1.35)):
            self.assertAlmostEqual(ending.claims(text)[0][0], want, 2, text)
        for text in ("it is not 2x faster", "ran 5 times", "2x4 cores", "3 of 5 versions", "uses 40% of the memory", "from 0.5 s to 3 s", "4 times in a row, no faster version"):
            self.assertEqual(ending.claims(text), [], text)


class CrowdedTest(unittest.TestCase):
    def test_a_long_conversation_is_named_and_a_short_one_or_an_agents_is_not(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "s.jsonl"

            def row(i, read):
                return json.dumps({"type": "assistant", "timestamp": f"2026-12-28T10:00:0{i}Z", "message": {"id": f"m{i}", "model": "claude-x", "usage": {
                    "input_tokens": 5, "cache_read_input_tokens": read, "cache_creation_input_tokens": 0, "output_tokens": 9}, "content": []}}) + "\n"
            f.write_text(row(1, 50_000) + row(2, ending.FULL))
            self.assertIn("/compact", ending.crowded(str(f)))
            f.write_text(row(1, ending.FULL) + row(2, 30_000))  # shortened already
            self.assertIsNone(ending.crowded(str(f)))
            (Path(t) / "s" / "subagents").mkdir(parents=True)
            (Path(t) / "s" / "subagents" / "agent-1.jsonl").write_text(row(3, ending.FULL))
            self.assertIsNone(ending.crowded(str(f)))
            self.assertIsNone(ending.crowded(str(Path(t) / "gone.jsonl")))
            self.assertIsNone(ending.crowded(None))


class EndingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "project"
        self.dir.mkdir()
        self.s = Session(self, str(self.dir))
        self.env = dict(self.s.env, AIPERF_MEMORY_DIR=str(Path(tmp.name) / "store"), AIPERF_HOOK_PROFILE="minimal")
        self.s.env = self.env

    def event(self, script, **data):
        return hook(script, dict(data, cwd=str(self.dir), session_id="s1"), self.env)

    def ran(self, cmd):
        self.event("post_bash.py", tool_name="Bash", tool_input={"command": cmd}, tool_response={"stdout": ""})

    def stop(self, text="", again=False):
        """(what Claude is sent back with, what the user sees)"""
        r = self.event("stop_gate.py", last_assistant_message=text, stop_hook_active=again)
        self.assertIn(r.returncode, (0, 2), r.stderr)
        return r.stderr, json.loads(r.stdout)["systemMessage"] if r.stdout else ""

    def test_work_without_a_record_is_only_named_as_such(self):
        self.ran("./jobctl set workers 8")
        self.ran("./jobctl bench")
        self.assertEqual(self.stop("done"), ("", ""))  # /perf was not called
        self.event("prompt_submit.py", prompt="/aiperf:perf make the job faster")
        self.assertEqual(self.stop("What is slow?"), ("", ""))
        self.ran("./jobctl set workers 8")
        self.ran("./jobctl bench")
        back, told = self.stop("Now 3x faster")
        self.assertEqual(back, "")  # keeping a record is the user's choice
        self.assertIn("no record", told)
        self.assertEqual(self.stop("Nothing is on record"), ("", ""))  # once is enough

    def test_the_recorded_gain_an_open_record_and_a_changed_one(self):
        (self.dir / "app.py").write_text(app(0.6, 0.1))
        self.event("prompt_submit.py", prompt="/aiperf:perf make it faster")
        self.s.run('start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        self.ran("python3 perfctl.py start")
        self.assertIn("Nothing has to be waited for", self.stop("Please confirm")[0])  # D-037: the goal may be provisional
        self.assertEqual(self.stop("Please confirm"), ("", ""))  # said once
        self.s.run("confirm-slo --by dana", human=True)
        self.s.run("measure")
        (self.dir / "app.py").write_text(app(0.1, 0.1))
        self.s.run('check "load faster" --part load --less none')
        self.ran("python3 perfctl.py check")
        back, told = self.stop("It is faster")
        self.assertEqual(back, "")
        self.assertIn("still open, not closed", told)
        self.assertIn("1 kept", told)
        self.s.run('close --stopped "enough for a test"')
        back, _ = self.stop("The program is 60 times faster")
        self.assertIn("your message says 60 times faster", back)
        _, told = self.stop("The program is 60 times faster", again=True)
        self.assertIn("message says 60 times; the recorded number counts", told)
        self.assertNotIn("does not match", told)
        real = float(told.split("record: ")[1].split(" times")[0])
        back, told = self.stop(f"load is 60 times faster, the whole program {real} times")  # a part, beside the recorded gain
        self.assertEqual(back, "")
        self.assertNotIn("60", told)

        ledger = self.dir / ".perf/ledger.jsonl"
        ledger.write_text(ledger.read_text().replace('"verdict": "accept"', '"verdict": "accept" '))
        _, told = self.stop("done")
        self.assertIn("ledger.jsonl was changed outside perfctl", told)
        self.s.run("report")
        self.assertIn("**Changed record**", (self.dir / ".perf/reports/report.md").read_text())


if __name__ == "__main__":
    unittest.main()
