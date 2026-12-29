"""Gains that the timings alone would accept: a dropped result file, a stored answer, one input only, work outside the timed part, and a machine that got faster."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import doubts  # noqa: E402

HEAD = "import json, os, pickle, sys, time\n"
WORK = HEAD + "time.sleep({t})\nopen('out.txt', 'w').write('42')\n"
CACHED = HEAD + """c = os.environ.get('NOWHERE') or {where!r}
if not os.path.exists(c):
    time.sleep(0.5)
    open(c, 'w').write('42')
open('out.txt', 'w').write(open(c).read())
"""


class FalseGainsTest(unittest.TestCase):
    def begin(self, program, start="", files=(), measure=""):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        (self.top / "project").mkdir()
        self.s = s = Session(self, str(self.top / "project"))
        (s.dir / "app.py").write_text(program)
        for f, text in files:
            (s.dir / f).write_text(text)
        s.run(f'start "faster" --keep "all of it" --run "python3 app.py" --output out.txt --device cpu --memory-gb 0.5 {start}')
        s.run("confirm-slo --by tester", human=True)
        self.measured = s.run(f"measure {measure}")
        return s

    def check(self, more="", ok=True):
        return self.s.run(f'check "a change" --part work=80% --less none {more}', ok=ok)

    def test_a_wrong_answer_is_dropped(self):
        s = self.begin(WORK.format(t=0.5))
        s.write("app.py", WORK.format(t=0.1).replace("42", "41"))
        res = self.check()
        self.assertEqual((res["verdict"], res["put_back"]), ("not kept", ["app.py"]))
        self.assertEqual((s.dir / "app.py").read_text(), WORK.format(t=0.5))

    def test_a_result_file_that_nobody_named_is_compared(self):
        two = WORK + "open('errors.csv', 'w').write('{e}')\nopen('run.log', 'w').write(str(time.time()))\n"
        s = self.begin(two.format(t=0.5, e="row 7"))
        self.assertEqual((self.measured["also_compared"], self.measured["not_compared"]), (["errors.csv"], ["run.log"]))
        s.write("app.py", two.format(t=0.2, e=""))
        self.assertIn("errors.csv came out differently", self.check(ok=False))
        s.write("app.py", WORK.format(t=0.2))
        self.assertIn("no longer writes errors.csv", self.check(ok=False))
        s.write("app.py", two.format(t=0.2, e="row 7"))
        self.assertEqual(self.check()["verdict"], "kept")

    def test_a_stored_answer_is_named(self):
        for where in (".cache.pkl", None):
            with self.subTest(where=where):
                s = self.begin(WORK.format(t=0.5))
                s.write("app.py", CACHED.format(where=where or str(self.top / "answer.txt")))
                err = self.check(ok=False)
                self.assertIn("its first run took", err)
                self.assertEqual("left new files behind (.cache.pkl)" in err, bool(where))
                again = self.check(ok=False)  # now every run is quick
                self.assertIn("left new files behind (.cache.pkl)" if where else "a place outside the project", again)

    def test_a_reason_is_judged_and_goes_on_record(self):
        s = self.begin(WORK.format(t=0.5))
        s.write("app.py", HEAD + "# scratch space: /tmp\n" + WORK.format(t=0.2)[len(HEAD):])
        self.assertIn("/tmp", self.check(ok=False))
        res = self.check('--because "only a comment"')
        self.assertEqual((res["verdict"], res["doubt"]["your_reason"]), ("kept", "only a comment"))
        self.assertIn("only a comment", (s.dir / ".perf/reports/report.md").read_text())

    def test_a_second_input_catches_a_constant(self):
        reads = HEAD + "time.sleep({t})\nx = open(sys.argv[1] if len(sys.argv) > 1 else 'in.txt').read().split()\nopen('out.txt', 'w').write(str({value}))\n"
        s = self.begin(reads.format(t=0.5, value="sum(map(int, x))"), files=[("in.txt", "1 2 3"), ("small.txt", "4 5")])
        self.assertIn("one input", self.measured["one_input"])
        s.run('measure --second "python3 app.py small.txt"')
        self.assertEqual((s.dir / "out.txt").read_text(), "6")  # the program's own result is back
        s.write("app.py", reads.format(t=0.2, value="6"))
        res = self.check()
        self.assertEqual(res["verdict"], "not kept")
        self.assertIn("second input", res["reason"])
        s.write("app.py", reads.format(t=0.2, value="sum(int(v) for v in x)"))
        self.assertEqual(self.check()["verdict"], "kept")
        self.assertIn("refused", s.run('measure --second "python3 app.py in.txt"', ok=False))
        self.assertIn("small.txt", (s.dir / ".perf/reports/report.md").read_text())

    def test_a_gain_that_only_the_runs_in_turn_show_is_asked_about_too(self):
        code = "import json, pathlib\n{count}open('out.txt', 'w').write('42')\nprint(json.dumps({{'seconds': {says}}}))\n"
        s = self.begin(code.format(count="", says="8.0"), "--metric seconds --unit s")
        count = "c = pathlib.Path('../runs')\nn = len(c.read_text()) if c.exists() else 0\nc.write_text('x' * (n + 1))\n"
        s.write("app.py", code.format(count=count, says="8.01 if n < 3 else 3.0"))
        self.assertIn("moved out of the timed part", self.check(ok=False))
        self.assertGreater(len((self.top / "runs").read_text()), 3, "the separate runs showed next to nothing, the runs in turn did")
        self.assertFalse((s.dir / ".perf/verdicts/001.json").exists())
        (self.top / "runs").unlink()
        res = self.check('--because "a made-up number"')
        self.assertEqual((res["verdict"], res["doubt"]["your_reason"]), ("kept", "a made-up number"), res)
        run = s.read(".perf/runs/001-after.json")
        self.assertAlmostEqual(doubts.per_start(run), run["wall_seconds"] / len(run["outcome"]["values"]))

    def test_work_that_left_the_timed_part(self):
        code = HEAD + "{before}t = time.time()\ntime.sleep({inside})\nopen('out.txt', 'w').write('42')\nprint(json.dumps({{'seconds': time.time() - t}}))\n"
        s = self.begin(code.format(before="", inside=0.8), "--metric seconds --unit s")
        s.write("app.py", code.format(before="time.sleep(0.5)\n", inside=0.3))
        self.assertIn("moved out of the timed part", self.check(ok=False))
        s.write("app.py", code.format(before="", inside=0.3).replace("time.time() - t", "round(time.time() - t, 6)"))
        self.assertIn("lines that take the time", self.check(ok=False))
        s.write("app.py", code.format(before="", inside=0.3))
        self.assertEqual(self.check()["verdict"], "kept")

    def test_a_machine_that_got_faster_is_not_a_gain(self):
        s = self.begin(WORK.format(t=0.05) + "time.sleep(float(open(os.environ.get('NOWHERE') or 'speed').read()))\n", files=[("speed", "1.2")])
        (s.dir / ".git").mkdir(exist_ok=True)
        s.write("app.py", (s.dir / "app.py").read_text() + "# a comment\n")
        real = s.dir / "speed"
        real.write_text("0.3")  # the machine, not the program; far enough from 1.2 that a noisy machine finds it clear without a round in turn
        doc = json.loads((s.dir / ".perf/snapshots/001-before.json").read_text())
        doc["generated"] = ["speed"]
        (s.dir / ".perf/snapshots/001-before.json").write_text(json.dumps(doc))
        res = self.check()
        self.assertEqual(res["verdict"], "not kept", res)


if __name__ == "__main__":
    unittest.main()
