"""D-032: perfctl names the one specialist for the largest open part, and every agent and skill has a route."""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, ROOT, hook

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light, roster, scenarios, specialist, trace  # noqa: E402
from aiperf.state import Mission, confirmed_hash, write_json  # noqa: E402


class SpecialistTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        p = mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(self.dir / "store")})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("AIPERF_FLAG_SPECIALISTS", None)
        self.perf = self.dir / "project" / ".perf"
        self.mission()
        self.parts(("waiting for storage reads", 0.6), ("other", 0.3))

    def mission(self, system=True, title="training steps wait for storage"):
        for d in ("verdicts", "outputs", "recipes"):
            (self.perf / d).mkdir(parents=True, exist_ok=True)
        (self.perf / "approvals").mkdir(exist_ok=True)
        raw = {
            "title": title, "mode": "light", "status": "active", "in_system": system, "changes_with": "jobctl set",
            "slo": {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 100}, "guards": [{"name": "completed", "kind": "min", "limit": 200}], "thresholds": {}, "budget": {},
            "constraints": {"work_to_keep": ["all data"]}}
        write_json(self.perf / "mission.json", raw)
        write_json(self.perf / "approvals" / "mission.json", {"slo_confirmed": {"by": "u", "at": "2026-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
        write_json(self.perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0, "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})
        write_json(self.perf / "recipes" / "main.json", {"command": ["jobctl", "bench"], "device": "cpu"})
        self.m = Mission(self.perf)

    def parts(self, *rows):
        write_json(self.perf / "left.json", {"version": 0, "unexplained": round(1 - sum(s for _, s in rows), 2),
                                             "parts": [{"name": n, "share": s, "measured": True, "why": None} for n, s in rows]})

    def row(self, file, **row):
        with (self.perf / file).open("a") as f:
            f.write(json.dumps(row) + "\n")

    def asked(self, agent, at):
        self.row("delegations.jsonl", phase="requested", subagent_type=f"aiperf:{agent}", at=at)

    def dropped(self, part, at, n=1):
        self.row("ledger.jsonl", iteration=n, bottleneck=part, share=0.6, change="a try", before=1000.0, after=1000.0, gain_pct=0.0, verdict="reject", at=at)

    def test_the_largest_part_names_its_specialist_once(self):
        d = specialist.due(self.m)
        self.assertEqual((d["agent"], d["card"]), ("data-pipeline", "slow-storage"))
        why = light.advise(self.m)["why"]
        self.assertIn('subagent_type "aiperf:data-pipeline"', why)
        self.assertIn("brief data-pipeline", why)
        self.assertIn("by the guide slow-storage", why)
        self.asked("data-pipeline", "2026-01-01T00:01:00+00:00")
        self.assertIsNone(specialist.due(self.m))  # one answer for one field
        self.parts(("memory copies between host and gpu", 0.5), ("other", 0.4))
        self.assertEqual(specialist.due(self.m)["agent"], "kernel-optimizer")  # another field

    def test_a_try_that_gained_nothing_brings_another_view_and_there_is_an_end(self):
        part = "waiting for storage reads"
        self.asked("data-pipeline", "2026-01-01T00:01:00+00:00")
        for n, (agent, minute) in enumerate((("diagnosis", 2), ("research-scout", 4)), 1):
            self.dropped(part, f"2026-01-01T00:0{minute}:00+00:00", n)
            self.assertEqual(specialist.due(self.m)["agent"], agent)
            self.asked(agent, f"2026-01-01T00:0{minute + 1}:00+00:00")
            self.assertIsNone(specialist.due(self.m))  # not again before another try
        self.dropped(part, "2026-01-01T00:08:00+00:00", 3)
        self.assertIsNone(specialist.due(self.m))

    def test_time_without_a_name_is_a_question_of_its_own(self):
        self.parts(("waiting for storage reads", 0.3), ("other", 0.1))
        self.assertEqual(specialist.due(self.m)["agent"], "profiling-triage")

    def test_a_guide_read_after_the_numbers_goes_before_the_words(self):
        light.note_guide(self.m, "gpu-waits-for-data")
        light.note_guide(self.m, "host-interference")
        self.assertEqual(specialist.due(self.m)["agent"], "os-host-tuning")
        self.asked("os-host-tuning", "2026-01-01T00:01:00+00:00")
        self.assertEqual(specialist.due(self.m)["agent"], "data-pipeline")

    def test_a_small_part_and_an_ordinary_program_need_none(self):
        self.parts(("waiting for storage reads", 0.18), *((f"step {c}", 0.16) for c in "abcde"))
        self.assertIsNone(specialist.due(self.m))
        self.mission(system=False)
        self.parts(("load", 0.6), ("score", 0.3))
        light.note_guide(self.m, "ordinary-program")
        self.assertIsNone(specialist.due(self.m))
        for n in (1, 2):
            self.dropped("load", f"2026-01-01T00:0{n}:00+00:00", n)
            self.assertEqual((specialist.due(self.m) or {}).get("agent"), None if n == 1 else "code-intelligence")

    def test_a_guess_lets_claude_choose_the_guide(self):
        self.parts(("phase two", 0.6), ("other", 0.3))
        d = specialist.due(self.m)
        self.assertEqual((d["part"], len(d["choose"])), ("phase two", 3))
        self.assertIn("`perfctl scenario <id>`", light.advise(self.m)["why"])
        light.note_guide(self.m, "slow-storage")
        self.assertEqual(specialist.due(self.m)["agent"], "data-pipeline")

    def test_one_shared_word_does_not_name_a_guide(self):
        for text, want in (("copy files", None), ("read csv", None), ("schema compile", None), ("prefill", "slow-first-token"), ("memory copies between host and gpu", "host-device-copies")):
            self.assertEqual(scenarios.sure(text), want, text)

    def test_a_guide_about_missing_hardware_still_reaches_its_agent(self):
        self.mission(system=False)
        with mock.patch.object(roster, "facts", return_value={"gpus": 0, "nodes": 1, "has": [], "task": None, "inventory": True, "model_type": None}):
            self.assertFalse(specialist.may_be_asked(self.m, "gpu-driver-runtime"))
            light.note_guide(self.m, "gpu-not-used")
            self.assertTrue(specialist.may_be_asked(self.m, "gpu-driver-runtime"))

    def test_a_target_is_compared_with_what_can_be_reached(self):
        self.assertIn("asks for 10 times, and with waiting for storage reads gone altogether it would be 2.5 times", light.reach(self.m))
        write_json(self.perf / "left.json", {"version": 0, "unexplained": 0.1, "parts": [{"name": "a", "share": 0.6, "measured": True, "why": None}, {"name": "b", "share": 0.3, "measured": True, "why": "not ours: the user's network"}]})
        self.assertIn("it cannot be reached", light.reach(self.m))
        self.dropped("a", "2026-01-01T00:02:00+00:00")
        self.assertEqual(light.reach(self.m), "")  # said before the first change only

    def test_one_part_may_be_nearly_all_of_the_time(self):
        self.assertEqual([p["name"] for p in light.list_times(self.m, {"a": 0.99, "b": 0.01})["parts"]], ["a", "b"])
        self.assertEqual([p["name"] for p in light.list_times(self.m, {"everything": 0.99, "a": 0.6, "b": 0.3})["parts"]], ["a", "b"])

    def test_the_switch_turns_only_the_calls_off(self):
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_SPECIALISTS": "off"}):
            self.assertIsNone(specialist.due(self.m))
            self.assertIn("The largest part still open is waiting for storage reads", light.advise(self.m)["why"])
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_SPECIALISTS": "nonsense"}):
            self.assertIsNotNone(specialist.due(self.m))

    def test_hardware_of_this_machine_says_nothing_about_a_system_elsewhere(self):
        with mock.patch.object(roster, "facts", return_value={"gpus": 0, "nodes": 1, "has": [], "task": None, "inventory": True, "model_type": None}):
            self.assertTrue(specialist.fits(self.m, "kernel-analyst"))
            self.mission(system=False)
            self.assertFalse(specialist.fits(self.m, "kernel-analyst"))
            self.assertTrue(specialist.fits(self.m, "classic-model-serving"))  # the guide knows the kind of model

    def test_the_brief_is_short_and_holds_the_record(self):
        (self.perf / "outputs" / "report-1.txt").write_text("read wait 600 ms\n")
        text = specialist.brief(self.m, "data-pipeline")
        for want in ("Change nothing", "waiting for storage reads 60%", "all data", "report-1.txt", "do not run those", "[slow-storage]", "Nothing was tried yet", "Cause:", "Proof:", "Change:", "If not:"):
            self.assertIn(want, text)
        self.assertLess(len(text), 5000)
        self.dropped("waiting for storage reads", "2026-01-01T00:02:00+00:00")
        self.assertIn("not kept (+0%, waiting for storage reads): a try", specialist.brief(self.m, "diagnosis"))

    def test_the_agent_gets_its_brief_and_may_not_edit(self):
        import subprocess
        res = subprocess.run([sys.executable, str(PERFCTL), "--perf-dir", str(self.perf), "brief", "data-pipeline"], capture_output=True, text=True)
        self.assertIn("Your question: why does waiting for storage reads", res.stdout, res.stderr)
        self.assertIsNone(specialist.due(self.m))  # without hooks the brief shows that it was asked
        (self.perf.parent / "app.py").write_text("x = 1\n")
        data = {"tool_name": "Write", "tool_input": {"file_path": str(self.perf.parent / "app.py"), "content": "x = 2\n"}, "cwd": str(self.perf.parent), "session_id": "s"}
        self.assertEqual(hook("pre_edit.py", dict(data, agent_type="aiperf:data-pipeline", agent_id="a1")).returncode, 2)
        self.assertEqual(hook("pre_edit.py", data).returncode, 0)


class ReviewTest(unittest.TestCase):
    """Flag second_review: one more reading of a kept version that changes how numbers are worked out."""
    setUp, mission, parts, row = SpecialistTest.setUp, SpecialistTest.mission, SpecialistTest.parts, SpecialistTest.row

    def kept(self, change, n=1, at="2026-01-01T00:01:00+00:00"):
        self.row("ledger.jsonl", iteration=n, bottleneck="matmul", share=0.6, change=change, before=1000.0, after=500.0, gain_pct=50.0, verdict="accept", at=at)
        write_json(self.perf / "left.json", {"version": 0, "unexplained": 0.05, "parts": [{"name": "matmul", "share": 0.95, "measured": True, "why": "a limit of the device"}]})

    def on(self, name="on"):
        p = mock.patch.dict(os.environ, {"AIPERF_FLAG_SECOND_REVIEW": name})
        p.start()
        self.addCleanup(p.stop)

    def test_off_nothing_is_asked(self):
        self.kept("build with -ffast-math")
        self.assertIsNone(specialist.review(self.m))
        self.assertNotIn("correctness-numerics", light.advise(self.m)["why"])

    def test_a_risky_version_is_read_once_before_close(self):
        self.on()
        self.kept("build with -ffast-math")
        d = specialist.review(self.m)
        self.assertEqual((d["agent"], d["version"]), ("correctness-numerics", 1))
        self.assertTrue(specialist.may_be_asked(self.m, "correctness-numerics"))
        text = specialist.brief(self.m, "correctness-numerics")
        for want in ("build with -ffast-math", "On which other inputs", "Finding:", "Check:"):
            self.assertIn(want, text)
        self.assertNotIn("which one change is likely", text)
        self.row("delegations.jsonl", phase="requested", subagent_type="aiperf:correctness-numerics", at="2026-01-01T00:02:00+00:00")
        self.assertIsNone(specialist.review(self.m))

    def test_next_names_it_only_when_nothing_is_open(self):
        self.on()
        self.kept("weights in int8")
        with mock.patch.object(light, "unfinished", return_value=None), mock.patch.object(light, "asks", return_value=None):
            step = light.advise(self.m)
            self.assertEqual(step["action"], "close")
            self.assertIn('"aiperf:correctness-numerics"', step["why"])
            self.assertIn("Then run `perfctl close`", step["why"])
            self.assertEqual(trace._named(self.m)["named"], "correctness-numerics")
        with mock.patch.object(light, "unfinished", return_value="a part is open"):
            self.assertEqual(trace._named(self.m).get("named"), (specialist.due(self.m) or {}).get("agent"))

    def test_three_specialists_do_not_use_it_up(self):
        self.on()
        for i in range(specialist.MOST):
            self.row("delegations.jsonl", phase="requested", subagent_type="aiperf:data-pipeline", at=f"2026-01-01T00:00:0{i}+00:00")
        self.kept("quantized weights")
        self.assertIsNone(specialist.due(self.m))
        self.assertIsNotNone(specialist.review(self.m))

    def test_an_ordinary_version_needs_none(self):
        self.on()
        for change in ("read the rows in one query", "a point8 format", "half the workers", "paint8 brushes"):
            (self.perf / "ledger.jsonl").unlink(missing_ok=True)
            self.kept(change)
            self.assertIsNone(specialist.review(self.m), change)


class RoutesTest(unittest.TestCase):
    def test_every_agent_and_skill_has_a_route(self):
        r = specialist.routes()
        for name, a in r["agents"].items():
            self.assertTrue(a["guides"] or a["step"], f"no route leads to the agent {name}")
            if a["where"]:
                self.assertRegex((ROOT / a["where"]).read_text(), rf"(aiperf:|[\"`]){re.escape(name)}\b", name)
        for name, s in r["skills"].items():
            self.assertTrue(s["guides"] or s["agents"], f"no route leads to the skill {name}")

    def test_every_guide_leads_to_an_agent_that_exists(self):
        self.assertLessEqual({s["stuck"] for s in scenarios.load()["scenarios"]}, {a["id"] for a in roster.load()["agents"]})

    def test_the_table_is_current(self):
        self.assertEqual((ROOT / "docs" / "ROUTES.md").read_text(), specialist.markdown() + "\n")


if __name__ == "__main__":
    unittest.main()
