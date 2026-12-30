"""Audit invariant ROUTE: the light route stays light for simple work, and the record (not the machine's size alone) says
when to ask one specialist or hand over to the team."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, perfctl

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import route  # noqa: E402
from aiperf.state import append_jsonl, write_json  # noqa: E402


def sig(*names):
    return [{"signal": n, "evidence": n} for n in names]


class DecisionTest(unittest.TestCase):
    def test_nothing_known_stays_light(self):
        self.assertEqual(route.decide([]), "stay")

    def test_many_gpus_alone_do_not_call_the_team(self):
        self.assertEqual(route.decide(sig("wide_hardware")), "stay")

    def test_one_gpu_can_still_need_a_specialist(self):
        # one GPU, a serving engine, and a third of the time nobody can name
        self.assertEqual(route.decide(sig("engine", "unexplained")), "specialist")

    def test_repeated_failures_call_one_specialist(self):
        self.assertEqual(route.decide(sig("repeated_failures")), "specialist")

    def test_failures_across_layers_call_the_team(self):
        self.assertEqual(route.decide(sig("repeated_failures", "many_layers")), "team")
        self.assertEqual(route.decide(sig("many_layers", "unexplained", "wide_hardware")), "team")

    def test_every_signal_has_a_strength(self):
        self.assertEqual(set(route.STRENGTH), {"repeated_failures", "many_layers", "unexplained", "wide_hardware", "engine"})


class LightMissionTest(unittest.TestCase):
    """Through perfctl, on a light mission's own records."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.perf = Path(self.tmp.name) / ".perf"
        perfctl(self.perf, "init", "--title", "t", "--mode", "light")
        write_json(self.perf / "inventory/hardware.json", {"accelerator": {"status": "none", "count": 0}})

    def advise(self):
        return json.loads(perfctl(self.perf, "route").stdout)

    def fail_at(self, part, n):
        for i in range(n):
            append_jsonl(self.perf / "timings.jsonl", {"attempt": f"try {i}", "parts": [{"part": part, "before": 1.0, "after": 1.0, "faster": False}]})

    def test_a_fresh_light_mission_stays_light(self):
        r = self.advise()
        self.assertEqual((r["route"], r["signals"]), ("stay", []))

    def test_two_failed_attempts_at_one_part_ask_for_one_specialist(self):
        self.fail_at("parse", 2)
        r = self.advise()
        self.assertEqual(r["route"], "specialist")
        self.assertIn("perfctl stuck", r["next"])

    def parts(self, *rows, **more):
        write_json(self.perf / "left.json", dict({"parts": [{"name": n, "share": s} for n, s in rows], "unexplained": 0.1}, **more))

    def test_an_ordinary_program_with_two_misses_is_not_sent_to_the_team(self):
        self.fail_at("parse", 2)
        self.parts(("parse", 0.4), ("io", 0.3), ("sort", 0.2))
        r = self.advise()
        self.assertEqual(r["route"], "specialist")
        self.assertIn("perfctl scenario", r["next"])
        self.assertNotIn("perfctl mode", r["next"])
        self.assertNotIn("route", json.loads(perfctl(self.perf, "next").stdout))

    def test_failures_over_several_machines_do_call_the_team(self):
        self.fail_at("parse", 2)
        write_json(self.perf / "workload.json", {"nodes": 2, "gpus": 8})
        self.assertEqual(self.advise()["route"], "team")

    def test_a_kept_gain_on_the_part_ends_the_count(self):
        for verdict in ("reject", "reject", "accept", "reject"):
            append_jsonl(self.perf / "ledger.jsonl", {"iteration": 1, "verdict": verdict, "bottleneck": "parse", "gain_pct": 0})
        self.assertEqual(self.advise()["route"], "stay")

    def test_a_list_of_parts_that_cannot_be_read_counts_as_none(self):
        for doc in ({"parts": [{"share": 0.4}]}, {"parts": ["parse"]}, {"parts": [{"name": "parse", "share": "much"}]}, ["parse"], {"version": 0}):
            with self.subTest(doc=doc):
                write_json(self.perf / "left.json", doc)
                for cmd in ("route", "stuck", "next"):
                    perfctl(self.perf, cmd)

    def test_counts_written_in_words_do_not_break_the_advice(self):
        write_json(self.perf / "workload.json", {"nodes": "two machines"})
        self.assertEqual(self.advise()["route"], "stay")

    def test_a_single_gpu_serving_engine_with_time_unexplained_escalates(self):
        write_json(self.perf / "inventory/hardware.json", {"accelerator": {"status": "usable", "count": 1}})
        write_json(self.perf / "recipes/main.json", {"command": ["vllm", "bench", "serve"]})
        write_json(self.perf / "left.json", {"parts": [{"name": "decode", "share": 0.5}], "unexplained": 0.45})
        self.assertEqual(self.advise()["route"], "specialist")


if __name__ == "__main__":
    unittest.main()
