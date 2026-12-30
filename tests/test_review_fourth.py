"""Faults a fourth independent review found in 832a564..582c739.

Each test fails on 582c739 because of one fault. The comment says what the right behaviour is and why.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import ending, light, livecheck, nudge, outputs  # noqa: E402
from aiperf.state import Mission, confirmed_hash, write_json  # noqa: E402
import perfctl as engine  # noqa: E402


class LivecheckFourthTest(unittest.TestCase):
    def test_a_json_string_piped_to_a_program_that_runs_it_is_not_data(self):
        # The JSON token is stripped from echo as a report, but jq extracts the command and bash runs it.
        # A command that really runs must be classified live, whatever quoting or pipeline carries it.
        cmd = "echo '{\"cmd\": \"kubectl delete deploy prod\"}' | jq -r .cmd | bash"
        self.assertEqual(livecheck.classify(cmd)["class"], "live")

    def test_a_record_note_with_equals_is_still_only_a_note(self):
        # --why=... and --undid=... are valid argparse forms of words perfctl only records, never runs.
        # Treating them as live refuses a sound check/use command and sends Claude to ask for an approval it does not need.
        cmd = f"python3 {PERFCTL} check 'fix' --part load --less none --why='the old kubectl delete deploy prod is gone'"
        self.assertEqual(livecheck.classify(cmd)["class"], "observe_or_sandbox")


class EndingFourthTest(unittest.TestCase):
    def test_a_slowdown_is_not_a_gain_claim(self):
        # "slower by 2x" says the new program is slower, not 2x faster. The second FACTORS regex matches
        # "lower" inside "slower" without a word boundary, so a true statement would be called a false gain.
        self.assertEqual(ending.claims("it is slower by 2x"), [])

    def test_a_percentage_before_the_claim_word_is_a_gain_claim(self):
        # "faster by 40%" says the same as "40% faster". PERCENT only looks for a percentage followed by
        # the word, so a false high claim written this way passes too_high unchecked.
        self.assertTrue(ending.claims("faster by 40%"))

    def test_a_closed_record_already_on_disk_is_not_called_no_record(self):
        # A mission closed in an earlier session is still a record on disk, with its report and baseline.
        # The absence of had_one in this session does not make it "no record. No mission was opened".
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "approvals").mkdir(parents=True)
            raw = {"title": "x", "mode": "light", "status": "done",
                   "slo": {"outcome_metric": "wall_seconds", "direction": "lower", "unit": "s", "target": 0.5},
                   "guards": [], "thresholds": {}, "constraints": {}, "budget": {}}
            write_json(perf / "mission.json", raw)
            write_json(perf / "approvals" / "mission.json",
                       {"slo_confirmed": {"by": "u", "at": "2025-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
            write_json(perf / "baseline.json", {"iteration": 0, "metric": "wall_seconds", "direction": "lower", "unit": "s", "median": 1.0})
            (perf / "baselines.jsonl").write_text(json.dumps({"iteration": 0, "median": 1.0}) + "\n")
            (perf / "ledger.jsonl").write_text("")
            with mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(Path(t) / "store")}), \
                    mock.patch.object(ending, "changed", return_value=None):
                store = nudge._store("s1")
                store.parent.mkdir(parents=True)
                write_json(store, {"alone": 2})
                line = ending.tell(Mission(perf), "s1", "")
            self.assertNotIn("no record", line or "")

    def test_a_stopped_mission_without_a_measurement_is_not_still_open(self):
        # tell() knows the mission is stopped. A stopped mission with no baseline is closed, not "open".
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "approvals").mkdir(parents=True)
            raw = {"title": "x", "mode": "light", "status": "stopped",
                   "slo": {"outcome_metric": "wall_seconds", "direction": "lower", "unit": "s", "target": 0.5},
                   "guards": [], "thresholds": {}, "constraints": {}, "budget": {}}
            write_json(perf / "mission.json", raw)
            write_json(perf / "approvals" / "mission.json",
                       {"slo_confirmed": {"by": "u", "at": "2025-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
            with mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(Path(t) / "store")}), \
                    mock.patch.object(ending, "changed", return_value=None):
                store = nudge._store("s1")
                store.parent.mkdir(parents=True)
                write_json(store, {"alone": 0, "had_one": True})
                line = ending.tell(Mission(perf), "s1", "")
            self.assertNotIn("record is open", line or "")


class LightFourthTest(unittest.TestCase):
    BASE = {"median": 2000.0, "unit": "ms", "direction": "lower"}

    def test_a_comma_number_is_parsed_or_refused_not_a_crash(self):
        # parse_parts catches ValueError to report a clean refusal; _in_unit fullmatch returns None for
        # "1,000" and calls .groups() on it, so a comma or other number format crashes with AttributeError.
        try:
            light.parse_parts(["wait=1,000"], self.BASE, {})
        except ValueError:
            pass

    def test_a_failed_undo_is_still_a_change_the_system_saw(self):
        # _undid records back=False when the best version's number did not come back, so the undo failed.
        # Its command still ran in the system after the last verdict and was not checked; applied must keep it.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            write_json(perf / "mission.json", {
                "title": "x", "mode": "light", "status": "active", "in_system": True, "changes_with": "jobctl set",
                "slo": {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 100},
                "guards": [], "thresholds": {}, "budget": {}, "constraints": {}})
            write_json(perf / "baseline.json", {
                "iteration": 1, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0,
                "noise_pct": 0.5, "set_at": "2026-01-01T00:00:10+00:00"})
            write_json(perf / "verdicts" / "001.json", {"iteration": 1, "verdict": "reject", "judged_at": "2026-01-01T00:00:20+00:00"})
            (perf / "commands.md").write_text("- 2026-01-01T00:00:30+00:00 `jobctl set wait 1612`: ok\n")
            (perf / "undone.jsonl").write_text(json.dumps({"iteration": 1, "change": "more", "by": "jobctl set wait 1612", "back": False}) + "\n")
            self.assertEqual(light.applied(Mission(perf)), ["jobctl set wait 1612"])

    def test_an_undo_is_not_confirmed_by_a_measurement_faster_than_the_best(self):
        # The best version's number is 1000; the rejected change was faster (400) but wrong. Measuring 400
        # again shows the best number is not back, so back must be false and the change must stay active.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            (perf / "runs").mkdir()
            write_json(perf / "mission.json", {
                "title": "x", "mode": "light", "status": "active", "in_system": True, "changes_with": "jobctl set",
                "slo": {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 100},
                "guards": [], "thresholds": {}, "budget": {}, "constraints": {}})
            write_json(perf / "baseline.json", {
                "iteration": 1, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0,
                "noise_pct": 0.5, "set_at": "2026-01-01T00:00:10+00:00"})
            (perf / "baselines.jsonl").write_text(json.dumps({"iteration": 0, "median": 1000.0}) + "\n")
            (perf / "ledger.jsonl").write_text(json.dumps({
                "iteration": 1, "bottleneck": "wait", "share": 0.5, "change": "faster but wrong",
                "before": 1000.0, "after": 400.0, "gain_pct": 60.0, "verdict": "reject"}) + "\n")
            write_json(perf / "verdicts" / "001.json", {"iteration": 1, "verdict": "reject", "judged_at": "2026-01-01T00:00:20+00:00"})
            m = Mission(perf)

            def capture(m, recipe, out, *a, **k):
                Path(out).write_text(json.dumps({"outcome": {"values": [400.0]}}))
                return {}

            with mock.patch.object(engine, "do_capture", capture), mock.patch.object(engine, "_step", lambda *a, **k: {}), \
                    mock.patch.object(engine, "_shown", lambda *a, **k: None):
                with self.assertRaises(SystemExit):  # it says that the number is not back
                    engine._undid(m, ["jobctl set wait 1000"])
            row = json.loads((perf / light.UNDONE).read_text().splitlines()[-1])
            self.assertFalse(row["back"])


class OutputsFourthTest(unittest.TestCase):
    def test_a_printed_field_from_another_answer_row_must_agree(self):
        # A field belongs to its row: the printed row prints b=9.9 while the answer's b is 2.5. It must
        # not pass only because the same row carried the right a from another answer row.
        self.assertFalse(outputs._agrees('{"a":1.5}\n{"b":2.5}\n', '{"a":1.5,"b":9.9}\n'))

    def test_a_timer_line_matching_a_later_row_does_not_refuse_the_answer(self):
        # A JSON timer line may share a field with the answer and match a later row. It is an extra line;
        # it must not consume that row and make the earlier answer row look wrong.
        self.assertTrue(outputs._agrees('{"epoch":1,"mean":1.5}\n{"epoch":2,"mean":2.5}\n',
                                        '{"epoch":2,"seconds":0.5}\n{"epoch":1,"mean":1.5}\n{"epoch":2,"mean":2.5}\n'))


if __name__ == "__main__":
    unittest.main()
