"""Faults that a second independent review found in d954ea7, and one of the approval of a relative goal.

Each test failed because of one fault. The comment says what the right behaviour is and why.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, hook
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light, outputs, snapshot  # noqa: E402
from aiperf.state import Mission  # noqa: E402


class OutputsSecondTest(unittest.TestCase):
    def test_a_missing_field_in_one_row_does_not_shift_the_next_rows_value(self):
        # Fields belong to their row. Printed row 2 has b=2.5, the answer's row 2 has b=4.5.
        # It must not be matched to answer row 1's b=2.5 just because printed row 1 left b out.
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.txt").write_text('{"a":1.5,"b":2.5}\n{"a":3.5,"b":4.5}\n')
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            printed = 'load=0.3\n{"a": 1.5}\n{"a": 3.5, "b": 2.5}\n'
            self.assertIs(outputs.gave_answer(Path(t), original, ["python3", "x.py"], printed, {}, light.is_time, True), False)

    def test_a_json_timer_line_before_the_answer_does_not_refuse_the_answer(self):
        # The second printed line is the right answer (re-serialized); the first is a timer json line,
        # which is_timer calls a time and must not be compared as the answer's "load" field.
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.txt").write_text('{"load":1.5,"mean":2.5,"rows":7}\n')
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            printed = '{"load": 0.3}\n{"load": 1.5, "mean": 2.5, "rows": 7}\n'
            self.assertIs(outputs.gave_answer(Path(t), original, ["python3", "x.py"], printed, {}, light.is_time, True), True)


class LightSecondTest(unittest.TestCase):
    def test_too_quick_still_flags_a_quick_copy_when_the_number_holds_several_runs(self):
        # After one_run, 10.0 is the seconds of ONE run; 5 only says the measured time held 5 runs.
        # A command that took 1 s cannot have done that run, so it must not be recorded as measured.
        m = mock.Mock(root=Path("/nowhere"), baseline=lambda: {"metric": "seconds"})
        self.assertIsNotNone(light.too_quick(m, 10.0, 1.0, 5))

    def test_a_copying_change_takes_the_copy_layout_kind(self):
        # "copying" is the copied/layout/order kind (KIND_WORDS[1]); after that change the next idea
        # must be another kind, not the same one again.
        m = mock.Mock(root=Path("/nowhere"), ledger=lambda: [{"iteration": 1, "bottleneck": "score", "change": "copying rows into one buffer", "verdict": "accept"}])
        with mock.patch.object(light, "read_jsonl", return_value=[]):
            says = light.idea(m, "score")
        self.assertNotIn(light.KINDS[1], says)

    def test_next_does_not_send_to_close_when_only_said_will_refuse_after_a_gain(self):
        # The old reject of load is before the kept change at version 2, so only_said demands a try
        # or two rates for the bare reason. next must not say to run close, which will refuse.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            (perf / "baseline.json").write_text(json.dumps({"iteration": 2, "direction": "lower"}))
            (perf / "ledger.jsonl").write_text(
                json.dumps({"iteration": 1, "bottleneck": "load", "verdict": "reject", "gain_pct": 0}) + "\n"
                + json.dumps({"iteration": 2, "bottleneck": "load", "verdict": "accept", "gain_pct": 10}) + "\n")
            (perf / "left.json").write_text(json.dumps({
                "version": 2, "unexplained": 0.0,
                "parts": [{"name": "load", "share": 0.5, "measured": True, "why": "already at the limit"}]}))
            self.assertNotIn("Run `perfctl close`", light.advise(Mission(perf))["why"])

    def test_a_whole_program_gain_resets_tries_for_every_part(self):
        # A change to the whole program (build, flags, image) reaches every part. The reject of load
        # before that kept change must not count as a try since the last gain to load.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            (perf / "baseline.json").write_text(json.dumps({"iteration": 2, "direction": "lower"}))
            (perf / "ledger.jsonl").write_text(
                json.dumps({"iteration": 1, "bottleneck": "load", "verdict": "reject"}) + "\n"
                + json.dumps({"iteration": 2, "bottleneck": "whole program", "verdict": "accept"}) + "\n")
            (perf / "verdicts" / "001.json").write_text(json.dumps({"guards": [{"held": True}]}))
            (perf / "left.json").write_text(json.dumps({
                "version": 2, "unexplained": 0.0,
                "parts": [{"name": "load", "share": 0.5, "measured": True, "why": "already at the limit"}]}))
            self.assertEqual(light.only_said(Mission(perf)), "load")

    def test_beside_copy_accepts_the_best_copy_run_from_its_parent(self):
        # cd to the parent and run <folder-name>/timed.py does use the best copy folder.
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t) / "a" / "aiperf-best-abcd1234-1"
            folder.mkdir(parents=True)
            (folder / "timed.py").write_text("print(1)\n")
            m = mock.Mock(root=Path(t) / ".perf")
            m.next_iteration.return_value = 1
            cmd = ["bash", "-c", f"cd {folder.parent} && python3 {folder.name}/timed.py"]
            with mock.patch.object(snapshot, "copy_folder", return_value=folder), \
                    mock.patch.object(light, "edits", return_value={"app.py": "modified"}):
                self.assertIsNone(light.beside_copy(m, cmd))

    def test_empty_why_part_name_is_refused(self):
        # --why "=0.4 s" has no <part> name; like other malformed reasons it must be refused,
        # not stored as a nameless reason ": 0.4 s" for the time without a name.
        import perfctl as engine
        with self.assertRaises(SystemExit):
            engine._reasons(["=0.4 s"], ["load"], True)

    def test_two_reasons_for_the_unnamed_time_are_not_silently_dropped(self):
        # The opposite order refuses a second reason for the unnamed time; this order must either
        # refuse it too or keep both, not silently drop the named one.
        import perfctl as engine
        try:
            got = engine._reasons(["container=0.1 s", "rest=0.4 s"], ["load"], True)
        except SystemExit:
            return
        self.assertIn("0.1", got[light.REST])

    def test_edited_early_says_once_when_the_best_copy_cannot_be_made(self):
        # A best file too large to store (sha unstored:...) cannot be put in the copy folder. The hook
        # must still say it once, not repeat on every edit pointing at a folder that does not exist.
        with tempfile.TemporaryDirectory() as t:
            root, perf = Path(t), Path(t) / ".perf"
            (perf / "snapshots" / "objects").mkdir(parents=True)
            (perf / "snapshots" / "also.json").write_text(json.dumps({"files": [], "not_covered": {}}))
            (root / "app.py").write_text("changed")
            doc = {"iteration": 1, "phase": "before", "project": str(root),
                   "files": {"app.py": {"size": 20_000_000, "mode": 0o644, "stamp": [1, 1, 1], "sha": "unstored:20000000:1"}}}
            (perf / "snapshots" / "001-before.json").write_text(json.dumps(doc))
            (perf / "mission.json").write_text(json.dumps({"mode": "light", "status": "active", "created": "2026-01-01T00:00:00+00:00",
                                                            "slo": {"outcome_metric": "wall_seconds", "direction": "lower"}}))
            (perf / "status.jsonl").write_text(json.dumps({"status": "active"}) + "\n")
            (perf / "baseline.json").write_text(json.dumps({"iteration": 0, "metric": "wall_seconds", "direction": "lower", "median": 1.0}))
            m = Mission(perf)
            self.assertIsNotNone(light.edited_early(m))
            self.assertIsNone(light.edited_early(m))


class StartSecondTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Session(self, tmp.name)
        (self.s.dir / "app.py").write_text("import json, time\ntime.sleep(0.01)\njson.dump({'total': 7}, open('out.json', 'w'))\n")
        (self.s.dir / "other.py").write_text("print('other')\n")

    def start_local(self, extra=""):
        return self.s.run(f'start "faster" --run "python3 app.py" --output out.json {extra} --keep "works" --device cpu --memory-gb 0.5')

    def test_a_refused_start_keeps_the_old_confirmation(self):
        # A start refused before writing a new goal must leave the existing mission and its yes untouched.
        self.start_local()
        self.s.run("confirm-slo --by tester", human=True)
        self.s.run('start "other" --run "python3 other.py" --output out.json --metric "bad name" --keep "works" --device cpu --memory-gb 0.5', ok=False)
        self.assertTrue(Mission(self.s.dir / ".perf").mission()["confirmed_by_user"])

    def test_a_changed_target_beside_a_ratio_withdraws_the_yes(self):
        self.start_local("--ratio 0.5")
        self.s.run("confirm-slo --by tester", human=True)
        self.s.run("measure")
        m = Mission(self.s.dir / ".perf")
        self.assertTrue(m.mission()["confirmed_by_user"])
        raw = json.loads(m.mission_path.read_text())
        self.assertIsNotNone(raw["slo"]["target"])
        raw["slo"]["target"] *= 1.9
        m.mission_path.write_text(json.dumps(raw))
        self.assertFalse(m.mission()["confirmed_by_user"])

    def test_another_answer_check_needs_the_users_yes_again(self):
        # --rtol changes what counts as the same answer; the user confirmed exact comparison.
        self.start_local()
        self.s.run("confirm-slo --by tester", human=True)
        res = self.start_local("--rtol 0.5")
        self.assertIn("for_the_user_only", res)

    def test_a_script_printing_wall_seconds_is_not_told_to_start_again(self):
        # wall_seconds is already the default whole-command metric and --metric wall_seconds is the
        # sentinel for timing the whole command, so the its_own_time rerun hint is wrong.
        (self.s.dir / "measure.py").write_text("import json, subprocess\nprint(json.dumps({'wall_seconds': 0.2, 'rows': 7}))\n")
        res = self.s.run('start "faster" --run "python3 measure.py" --output - --keep "works" --device cpu --memory-gb 0.5')
        self.assertNotIn("its_own_time", res)


class HookSecondTest(unittest.TestCase):
    def test_post_write_ignores_json_that_is_not_an_object(self):
        # A PostToolUse hook must never crash on input it cannot treat as a hook event.
        r = hook("post_write.py", [], {"AIPERF_HOOK_PROFILE": "standard"})
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
