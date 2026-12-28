"""Faults a third independent review found in d954ea7..832a564.

Each test fails on 832a564 because of one fault. The comment says what the right behaviour is and why.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light, nudge, outputs  # noqa: E402
from aiperf.state import Mission, append_jsonl, confirmed_hash, write_json  # noqa: E402


class OutputsThirdTest(unittest.TestCase):
    def test_a_printed_row_that_matches_part_of_an_answer_row_must_not_consume_it(self):
        # A row matching only some fields of an answer row must not use it up: a later row that
        # contradicts the rest must still be compared (wrong answer), and the complete row must
        # still count toward the half-of-the-answer rule (right answer).
        self.assertFalse(outputs._agrees('{"a":1.5,"b":2.5}\n', '{"a":1.5}\n{"a":1.5,"b":9.9}\n'))
        self.assertTrue(outputs._agrees('{"a":1.5,"b":2.5,"c":3.5}\n', '{"a":1.5}\n{"a":1.5,"b":2.5,"c":3.5}\n'))

    def test_a_deeply_nested_json_line_is_skipped_not_a_crash(self):
        # _rows skips a line it cannot parse; json.loads raises RecursionError (not ValueError)
        # on a very deeply nested object, and an odd answer must not abort the check with a traceback.
        deep = '{"a":' * 2000 + "1" + "}" * 2000
        self.assertEqual(outputs._rows(deep), [])


class LightThirdTest(unittest.TestCase):
    def test_a_whole_program_gain_resets_failed_tries_too(self):
        # A kept change to "whole program" reaches every part (D-029 and the same reset in _tries);
        # failed_tries' own docstring says since the last kept change to the part, so old lost tries
        # at score must not still count after the whole-program gain.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            perf.mkdir(parents=True)
            (perf / "ledger.jsonl").write_text("".join(
                json.dumps(r) + "\n" for r in (
                    {"iteration": 1, "bottleneck": "score", "verdict": "reject", "gain_pct": 0},
                    {"iteration": 2, "bottleneck": "score", "verdict": "reject", "gain_pct": 0},
                    {"iteration": 3, "bottleneck": "whole program", "verdict": "accept", "gain_pct": 20},
                )))
            self.assertEqual(light.failed_tries(Mission(perf)).get("score", 0), 0)

    def test_after_two_close_refusals_next_does_not_still_demand_more_work(self):
        # close refuses at most twice (MOST_REFUSALS); after two refusals close accepts even with a
        # big part still open. next must then agree with close and say close, not send Claude on.
        with tempfile.TemporaryDirectory() as t:
            perf = Path(t) / ".perf"
            (perf / "verdicts").mkdir(parents=True)
            write_json(perf / "mission.json", {
                "title": "x", "mode": "light", "status": "active", "sent_back": 2,
                "slo": {"outcome_metric": "wall_seconds", "direction": "lower", "unit": "s", "target": 0.5},
                "guards": [], "budget": {"max_iterations": 30}, "constraints": {}, "thresholds": {}})
            (perf / "status.jsonl").write_text('{"status": "active"}\n')
            write_json(perf / "baseline.json", {"iteration": 0, "metric": "wall_seconds", "direction": "lower", "unit": "s", "median": 1.0})
            write_json(perf / "left.json", {"version": 0, "unexplained": 0.0,
                                            "parts": [{"name": "load", "share": 0.6, "measured": True, "why": None}]})
            self.assertEqual(light.advise(Mission(perf))["action"], "close")

    def test_a_left_json_with_a_non_text_reason_counts_as_none(self):
        # usable's docstring says a hand-written left.json that cannot be read counts as none.
        # A numeric why is not a reason; only_said/tried_once call NOT_OURS.match(p["why"]) and crash.
        doc = {"version": 0, "unexplained": 0.0,
               "parts": [{"name": "load", "share": 0.5, "measured": True, "why": 5}]}
        self.assertFalse(light.usable(doc, ("measured", "why")))


class TargetThirdTest(unittest.TestCase):
    def _confirmed(self, raw, conf_slo, medians):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        perf = Path(tmp.name) / ".perf"
        (perf / "approvals").mkdir(parents=True)
        write_json(perf / "mission.json", raw)
        write_json(perf / "approvals" / "mission.json", {"slo_confirmed": {
            "by": "u", "at": "2026-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": conf_slo}})
        for median in medians:
            append_jsonl(perf / "baselines.jsonl", {"iteration": 0, "median": median})
        return Mission(perf)

    def test_a_changed_or_removed_target_beside_a_ratio_withdraws_the_yes(self):
        # confirmed_hash ignores target beside a ratio. _derived_target_holds may only accept the
        # derived number when the user saw no other target; replacing target 30 with derived 50
        # (100 * 0.5) is a changed target.
        def slo(target=None):
            return {"outcome_metric": "wall_seconds", "direction": "lower", "unit": "s",
                    "target_ratio_to_baseline": 0.5, **({"target": target} if target is not None else {})}
        base = {"title": "x", "mode": "light", "status": "active", "guards": [], "budget": {}, "constraints": {}, "thresholds": {}}
        m = self._confirmed(dict(base, slo=slo(50.0)), slo(30.0), [100.0])
        self.assertFalse(m.mission()["confirmed_by_user"])
        m2 = self._confirmed(dict(base, slo=slo()), slo(), [100.0])
        self.assertTrue(m2.mission()["confirmed_by_user"])  # without the number the goal is the ratio, which is what the user confirmed (the review asked for the opposite)


class NudgeThirdTest(unittest.TestCase):
    def test_numbers_printed_only_on_stderr_are_not_a_measuring_command(self):
        # perfctl parses the outcome from stdout only (_capture: _result_rows(g["stdout"], ...));
        # a --metric taken from stderr cannot be measured, so _measures must not offer it.
        self.assertEqual(nudge._measures("./jobctl bench", {"stdout": "done\n", "stderr": '{"p95_ms": 41}\n'}), ("", []))

    def test_a_privileged_command_the_live_gate_refuses_is_not_offered_to_measure_with(self):
        # sudo is the user's (commands/perf.md), and start's preflight live gate refuses it as a
        # recipe command; suggesting it as --run names a start line that cannot run.
        self.assertEqual(nudge._measures("sudo ./jobctl bench", {"stdout": '{"p95_ms": 41, "completed": 1}\n'}), ("", []))

    def test_a_command_that_only_prints_typed_numbers_is_not_a_measurement(self):
        # outputs.only_says says a command that only prints or waits has typed numbers, not measured
        # ones; echo must not be offered as the command to open a mission with.
        self.assertEqual(nudge._measures("echo '{\"p95_ms\": 41}'", {"stdout": '{"p95_ms": 41}\n'}), ("", []))

    def test_a_factor_target_is_offered_as_a_ratio_not_as_target(self):
        # "3x faster" is a factor: start takes it as --ratio (nudge.after says so), while --target
        # takes the metric's own unit (3 ms/s, not 3 times). _ways must not put it under --target.
        says = nudge._ways({"wanted": nudge.wanted("/perf make it at least 3x faster")})
        self.assertIn("--ratio", says)
        self.assertNotIn('--target <the number in the user\'s "at least 3x">', says)


if __name__ == "__main__":
    unittest.main()
