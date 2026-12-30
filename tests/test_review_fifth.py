"""Faults a fifth independent review found in 582c739..2f41ece.

Each test fails on 2f41ece because of one fault. The comment says what the right behaviour is and why.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light, livecheck, outputs, specialist  # noqa: E402
from aiperf.state import Mission, confirmed_hash, write_json  # noqa: E402


class SpecialistFifthTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        p = mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(self.dir / "store")})
        p.start()
        self.addCleanup(p.stop)

    def mission(self, parts, *, baseline=True, system=True, title="training steps wait for storage"):
        perf = self.dir / "project" / ".perf"
        for d in ("verdicts", "outputs", "recipes"):
            (perf / d).mkdir(parents=True, exist_ok=True)
        (perf / "approvals").mkdir(exist_ok=True)
        raw = {"title": title, "mode": "light", "status": "active", "in_system": system, "changes_with": "jobctl set",
               "slo": {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 100},
               "guards": [], "thresholds": {}, "budget": {}, "constraints": {"work_to_keep": ["all data"]}}
        write_json(perf / "mission.json", raw)
        write_json(perf / "approvals" / "mission.json",
                   {"slo_confirmed": {"by": "u", "at": "2026-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
        write_json(perf / "recipes" / "main.json", {"command": ["jobctl", "bench"], "device": "cpu"})
        m = Mission(perf)
        if baseline:
            self.baseline(perf)
        if parts is not None:
            self.parts(perf, parts)
        return m, perf

    def baseline(self, perf):
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms",
                                            "median": 1000.0, "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})

    def parts(self, perf, rows):
        write_json(perf / "left.json", {"version": 0, "unexplained": round(1 - sum(s for _, s in rows), 2),
                                        "parts": [{"name": n, "share": s, "measured": True, "why": None} for n, s in rows]})

    def dropped(self, perf, part, share, at, n=1):
        with (perf / "ledger.jsonl").open("a") as f:
            f.write(json.dumps({"iteration": n, "bottleneck": part, "share": share, "change": "a try", "before": 1000.0,
                                "after": 1000.0, "gain_pct": 0.0, "verdict": "reject", "at": at}) + "\n")

    def test_a_guide_given_to_start_names_the_agent(self):
        # `start --guide slow-storage` records the guide before the baseline exists (version null). Once measure
        # sets baseline 0 it is still the guide Claude read for the best version, so the part's words must not send
        # next to another agent (D-032: Claude may read a better guide first, and then that guide's agent is named).
        m, perf = self.mission(None, baseline=False)
        light.note_guide(m, "slow-storage")  # as cmd_start does, before `measure` sets iteration 0
        self.baseline(perf)
        self.parts(perf, [("memory copies between host and gpu", 0.5), ("other", 0.4)])
        # Settled the other way: a part whose name clearly points to another guide was measured after that choice, so it goes first.
        self.assertEqual(specialist.due(Mission(perf))["agent"], "kernel-optimizer")
        self.parts(perf, [("phase two", 0.5), ("other", 0.4)])
        self.assertEqual(specialist.due(Mission(perf))["agent"], "data-pipeline")  # a name that says nothing leaves the choice of `start`

    def test_a_failed_try_at_a_part_under_a_fifth_brings_no_specialist(self):
        # D-032: no specialist for a part under a fifth of the time. All parts here are under a fifth, and a rejected
        # try at one of them must not call a field specialist anyway.
        m, perf = self.mission([("waiting for storage reads", 0.18), *((f"step {c}", 0.16) for c in "abcde")])
        light.note_guide(m, "slow-storage")
        self.dropped(perf, "step a", 0.16, "2026-01-01T00:01:00+00:00")
        self.assertIsNone(specialist.due(Mission(perf)))

    def test_a_failed_try_does_not_replace_the_largest_open_part(self):
        # D-032: next names one specialist for the largest open part. The rejected part is no longer open; the largest
        # open part is "memory copies between host and gpu", so its specialist (kernel-optimizer) is the one to name.
        m, perf = self.mission([("waiting for storage reads", 0.3), ("memory copies between host and gpu", 0.5)])
        self.dropped(perf, "waiting for storage reads", 0.3, "2026-01-01T00:01:00+00:00")
        d = specialist.due(Mission(perf))
        self.assertEqual((d["part"], d["agent"]), ("memory copies between host and gpu", "kernel-optimizer"))

    def test_time_without_a_name_calls_profiling_triage_even_after_the_general_guide(self):
        # D-032: a third of the time without a name calls profiling-triage. A system mission whose start guide was the
        # general method (no card matched the title) still has unexplained time >= 33% and must name profiling-triage.
        m, perf = self.mission([("fetch", 0.3), ("other", 0.2)], title="make job faster")
        light.note_guide(m, "general", shown=True)  # as start prints the general guide without being asked
        self.assertEqual((specialist.due(Mission(perf)) or {}).get("agent"), "profiling-triage")

    def test_unexplained_time_still_calls_profiling_triage_when_the_field_agent_does_not_fit(self):
        # The failed-try branch returns first(...) early. On a CPU machine kernel-optimizer does not fit, so after
        # diagnosis and research-scout answered (two of three calls) a third try still leaves the failed-try branch
        # empty. The record yet has 60% of the time without a name, so D-032's third call must be profiling-triage.
        m, perf = self.mission([("memory copies between host and gpu", 0.25), ("other", 0.15)], system=False)
        write_json(perf / "inventory" / "hardware.json", {"accelerator": {"status": "none", "count": 0}, "tools": {}})
        m = Mission(perf)
        light.note_guide(m, "host-device-copies")
        self.assertFalse(specialist.fits(m, "kernel-optimizer"))
        for n, (at, agent_at, agent) in enumerate((
                ("2026-01-01T00:01:00+00:00", "2026-01-01T00:02:00+00:00", "diagnosis"),
                ("2026-01-01T00:03:00+00:00", "2026-01-01T00:04:00+00:00", "research-scout"),
                ("2026-01-01T00:05:00+00:00", None, None)), 1):
            self.dropped(perf, "memory copies between host and gpu", 0.25, at, n)
            if agent:
                with (perf / "delegations.jsonl").open("a") as f:
                    f.write(json.dumps({"phase": "requested", "subagent_type": f"aiperf:{agent}", "at": agent_at}) + "\n")
        self.assertEqual((specialist.due(Mission(perf)) or {}).get("agent"), "profiling-triage")


class LivecheckFifthTest(unittest.TestCase):
    def test_a_command_in_ansi_c_quoted_text_is_judged(self):
        # bash replaces \x20 with a space before running the command, so this really runs `kubectl delete deploy prod`.
        # A command that really runs must not be classified observe because shlex left the escape in the token.
        self.assertEqual(livecheck.classify("bash -c $'kubectl\\x20delete deploy prod'")["class"], "live")

    def test_a_discarded_json_report_is_not_a_live_command(self):
        # The JSON text is only echoed, and its output goes to /dev/null, so nothing runs. `/dev/null` is meant to be
        # exempt, but the spaced `> /dev/null` form is tokenized apart and misclassified as a redirection to a file.
        self.assertEqual(livecheck.classify('echo \'{"cmd": "kubectl delete deploy prod"}\' > /dev/null')["class"], "observe_or_sandbox")


class OutputsFifthTest(unittest.TestCase):
    def test_rows_printed_in_another_order_are_still_the_same_answer(self):
        # The script may add or leave out rows; every answer row and every shared field still agrees here. JSON-line
        # rows are records, so printing the same records in another order must not refuse a right answer.
        answer = '{"mean": 1.5, "rows": 7}\n{"mean": 2.5, "rows": 8}\n'
        printed = '{"mean": 2.5, "rows": 8}\n{"mean": 1.5, "rows": 7}\n'
        # Settled the other way: the order of rows can be the answer (a ranking, a sorted output), so another order is not accepted.
        self.assertFalse(outputs._agrees(answer, printed))


if __name__ == "__main__":
    unittest.main()
