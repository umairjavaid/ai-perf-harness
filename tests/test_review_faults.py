"""Independent review tests for faults in d1bec9c..896f529.

Each test fails because of one fault and passes once that behaviour is fixed.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light, outputs, snapshot  # noqa: E402
from aiperf.state import Mission  # noqa: E402


class OutputsReviewTest(unittest.TestCase):
    def test_a_command_that_only_echoes_the_answer_did_no_work(self):
        # only_says(cmd) means the lines (and the times) were typed, not measured. It must be False even
        # when a recorded printed answer exists, otherwise echo+sleep records typed times as measured.
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.txt").write_text("mean 12.345678\n")
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            cmd = ["bash", "-c", "sleep 0.8; echo 'load=0.7'; echo 'mean 12.345678'"]
            printed = "load=0.7\nmean 12.345678\n"
            self.assertIs(outputs.gave_answer(Path(t), original, cmd, printed, {}, light.is_time), False)

    def test_agrees_checks_every_json_line_not_only_the_last(self):
        # A scripted answer with three JSON lines: the first two rows printed wrong values, the last row
        # is right. All shared fields of the answer must agree, not just those of the last line.
        with tempfile.TemporaryDirectory() as t:
            answer = '{"mean": 1.5, "rows": 1}\n{"mean": 2.5, "rows": 2}\n{"mean": 3.5, "rows": 3}\n'
            (Path(t) / "a.txt").write_text(answer)
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            printed = ('load=0.3\n{"mean": 9.5, "rows": 1}\n'
                       '{"mean": 8.5, "rows": 2}\n{"mean": 3.5, "rows": 3}\n')
            self.assertIs(outputs.gave_answer(Path(t), original, ["python3", "x.py"], printed, {}, light.is_time, True), False)

    def test_result_check_does_not_crash_on_nan(self):
        # Python's json.loads accepts NaN. A NaN is never a matching answer and _result must not raise
        # ValueError from int(nan).
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.txt").write_text('{"mean": NaN, "rows": 3}\n')
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            printed = 'load=0.3\n{"mean": NaN, "rows": 3, "seconds": 1.0}\n'
            self.assertIs(outputs.gave_answer(Path(t), original, ["python3", "x.py"], printed, {}, light.is_time, True), False)


class LightReviewTest(unittest.TestCase):
    def test_longer_than_the_run_does_not_crash_on_a_huge_number(self):
        # 1e999 parses to inf. It is not a time of the run and must not raise OverflowError from int(inf).
        with mock.patch("os.cpu_count", return_value=4):
            found, alone, out = light.longer_than_the_run("load=0.1\nscore=1e999\n", 1.0, {"load": 0.1})
        self.assertEqual(found, {"load": 0.1})
        self.assertFalse(alone)

    def test_longer_than_the_run_ignores_times_that_are_part_of_the_json_answer(self):
        # The recorded answer is the whole JSON line; its string field contains "loss=1.25". That number
        # is an answer value, not a timer, so it must not become a multi-worker part.
        answer = '{"ok": true, "said": "loss=1.25\\n"}\n'
        text = "load=0.3\n" + answer
        with mock.patch("os.cpu_count", return_value=4):
            found, alone, out = light.longer_than_the_run(text, 0.5, {"load": 0.3}, answer)
        self.assertEqual(found, {"load": 0.3})
        self.assertFalse(alone)

    def test_explains_rest_reads_microseconds_as_a_time(self):
        # 400 us is 0.0004 s, far less than half of 0.4 s of a 1 s run. SECONDS knows "us"; SPAN must too,
        # so the weak reason is not accepted merely because it contains a digit.
        doc = {"unexplained": 0.4, "parts": [{"name": "score"}]}
        with mock.patch.object(light, "timed_whole", return_value=1.0):
            self.assertFalse(light.explains_rest(None, dict(doc, why_unexplained="start-up, 400 us")))

    def test_beside_copy_does_not_accept_a_path_that_merely_contains_the_folder_name(self):
        # The command runs a different folder whose path starts with the best-copy folder's name. It is
        # not the best copy, so beside_copy must return its warning, not None.
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t) / "a" / "aiperf-best-abcd1234-1"
            other = Path(t) / "b" / "aiperf-best-abcd1234-1-other"
            folder.mkdir(parents=True)
            other.mkdir(parents=True)
            (other / "timed.py").write_text("print('x')\n")
            m = mock.Mock(root=Path(t) / ".perf")
            m.next_iteration.return_value = 1
            with mock.patch.object(snapshot, "copy_folder", return_value=folder), \
                    mock.patch.object(light, "edits", return_value={"app.py": "modified"}):
                why = light.beside_copy(m, ["python3", str(other / "timed.py")])
        self.assertIsNotNone(why)
        self.assertIn("does not use the best version", why)

    def test_carry_times_works_nothing_out_when_a_joined_part_names_two_parts(self):
        # "load+score" changes both parts at once. When several parts changed nobody knows what each
        # took, so carry_times must not invent worked_out shares for them.
        doc = {"parts": [{"name": "load", "share": 0.5, "measured": True, "why": None},
                         {"name": "score", "share": 0.3, "measured": True, "why": None}],
               "unexplained": 0.2}
        m = mock.Mock()
        m.baseline.return_value = {"direction": "lower", "iteration": 0}
        with mock.patch.object(light, "note_leftovers", return_value={"parts": {}}) as note:
            self.assertIsNone(light.carry_times(m, doc, {"load+score": 0.8}, 1.0, 0.5))
        note.assert_not_called()

    def test_located_accepts_a_file_and_function_without_spaces(self):
        # app.py:load() is a place in the code and is not just the words of --keep ("loads the scores").
        self.assertTrue(light.located("app.py:load()", "loads the scores"))

    def test_one_run_honours_explicit_runs_when_the_timed_copy_is_slow(self):
        # The user said the measured command runs the program 5 times. Even if this timed copy takes
        # 1.5 s because of its own overhead, one run is 2.0/5 = 0.4 s, not 2.0 s.
        m = mock.Mock(root=Path("/nowhere"))
        whole, runs = light.one_run(m, 2.0, 1.5, {"fetch": 0.4}, {}, {}, 5)
        self.assertEqual(runs, 5)
        self.assertAlmostEqual(whole, 0.4)

    def test_only_said_asks_again_when_the_old_try_was_before_the_last_gain(self):
        # Version 1 rejected load, version 2 kept a change to load. Since that last gain there was no
        # try, so a bare reason for load (the largest part) must not be enough; only_said returns it.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            (perf / "baseline.json").write_text(json.dumps({"iteration": 2, "direction": "lower"}))
            (perf / "ledger.jsonl").write_text(
                json.dumps({"iteration": 1, "bottleneck": "load", "verdict": "reject"}) + "\n"
                + json.dumps({"iteration": 2, "bottleneck": "load", "verdict": "accept"}) + "\n")
            (perf / "left.json").write_text(json.dumps({
                "version": 2, "unexplained": 0.0,
                "parts": [{"name": "load", "share": 0.5, "measured": True, "why": "already at the limit"}]}))
            self.assertEqual(light.only_said(Mission(perf)), "load")

    def test_in_one_call_tries_the_largest_open_part_even_when_the_top_recorded_part_is_closed(self):
        # load (the top recorded part) has a "not ours" reason, so the largest open part is score. The
        # one-line next step must name a try/check for score (--part "score"), not only close --why score=.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            (perf / "baseline.json").write_text(json.dumps({"iteration": 0}))
            (perf / "left.json").write_text(json.dumps({
                "version": 0, "unexplained": 0.0,
                "parts": [{"name": "load", "share": 0.5, "measured": True, "why": "not ours: a fixed wait of the task"},
                          {"name": "score", "share": 0.3, "measured": True, "why": None}]}))
            line = light.in_one_call(Mission(perf))
        self.assertIn('--part "score"', line)


class MissionReviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Session(self, tmp.name)
        (self.s.dir / "app.py").write_text(
            "import json, time\ntime.sleep(0.2)\njson.dump({'total': 7}, open('out.json', 'w'))\n")
        (self.s.dir / "other.py").write_text("print('other')\n")

    def start_local(self, run="python3 app.py"):
        return self.s.run(f'start "faster" --run "{run}" --output out.json --keep "works" --device cpu --memory-gb 0.5')

    def test_start_replacing_an_unmeasured_system_mission_does_not_keep_in_system(self):
        # The old mission was --system and unmeasured, so start may replace it. The new local mission
        # must not inherit in_system=True from the old mission's file.
        s = self.s
        s.run('start "system goal" --system --run "python3 app.py" --metric step_ms --unit ms '
              '--guard completed=min:1 --keep "works" --device cpu --memory-gb 0.5')
        self.start_local()
        mission = json.loads((s.dir / ".perf" / "mission.json").read_text())
        self.assertNotIn("in_system", mission)
        self.assertFalse(light.in_system(Mission(s.dir / ".perf")))

    def test_start_replacing_an_unmeasured_mission_with_another_run_needs_confirmation(self):
        # The user confirmed the goal of timing app.py. Replacing it with other.py is another goal and
        # must ask for confirmation again, not reuse the yes for the old run.
        s = self.s
        self.start_local()
        s.run("confirm-slo --by tester", human=True)
        res = self.start_local(run="python3 other.py")
        self.assertIn("for_the_user_only", res)

    def test_overlapping_part_times_are_not_recorded_as_measured(self):
        # Nested parts load and inner add up to more than the run; cmd_time says overlap and makes no
        # list, so those shares must not stay in timings.jsonl as measured times of the best version.
        s = self.s
        self.start_local()
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        base = json.loads((s.dir / ".perf" / "baseline.json").read_text())["median"]
        with tempfile.TemporaryDirectory() as t:
            out = (s.dir / "out.json").read_text()
            part = round(base * 0.6, 4)
            (Path(t) / "copy.py").write_text(
                f"import time\nt = time.time()\ntime.sleep({part})\nprint('load={part}')\n"
                f"time.sleep({part})\nprint('inner={part}')\n"
                f"open(r'{t}/out.json', 'w').write({out!r})\n")
            res = s.run(f"time -- python3 {t}/copy.py")
        self.assertIn("overlap", res)
        self.assertEqual(light.timings(Mission(s.dir / ".perf")), {})


if __name__ == "__main__":
    unittest.main()
