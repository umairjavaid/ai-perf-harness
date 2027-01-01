"""D-037: the record opens from what a person would read in the output, the work goes on with a provisional goal, and a measured system names its specialist."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, hook, machine_path
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import fields, light, liveload, nudge  # noqa: E402
from aiperf.state import Mission  # noqa: E402

RISE, FALL = nudge.MUST_NOT_RISE, nudge.MUST_NOT_FALL


def setUpModule():
    """The light route step by step, as it works with the record of flag `trace` switched off (tests/test_trace.py has the other)."""
    was = os.environ.get("AIPERF_FLAG_TRACE")
    os.environ["AIPERF_FLAG_TRACE"] = "off"
    unittest.addModuleCleanup(lambda: os.environ.pop("AIPERF_FLAG_TRACE") if was is None else os.environ.update(AIPERF_FLAG_TRACE=was))


class ReadingTest(unittest.TestCase):
    def test_numbers_are_read_as_a_person_reads_them(self):
        for text, name, value, unit in (
                ("step time (last 50): 812.4, 799.1, 805.0 ms\n", "step_time", 805.0, "ms"),
                ("P99 latency: 1,204.5 ms   Mean latency: 310 ms\n", "p99_latency", 1204.5, "ms"),
                ("app:queue_seconds p50=0.21 p99=0.58\n", "queue_seconds_p99", 0.58, None),
                ('{"trial": 1, "step_ms": 10}\n{"trial": 2, "step_ms": 30}\n{"trial": 3, "step_ms": 12}\n', "step_ms", 12.0, None),
                ('{\n "latency": {"p95": 41},\n "ok": true\n}\n', "latency.p95", 41.0, None),
                ("done: 0 errors, 200 completed\n", "errors", 0.0, None)):
            self.assertEqual(fields.read(text).get(name), {"value": value, "unit": unit}, text)
        self.assertEqual(fields.read("# load 96% of the peak\n"), {})  # a comment
        self.assertNotIn("time", fields.read("time: 3 s\ntime: 9 s\n"))  # which of the two?
        self.assertEqual(fields.read("time: 3 s\ntime: 9 s\ntime: 4 s\n", several=True)["time"]["value"], 4.0)  # a loop

    def test_the_field_that_the_user_means(self):
        def pick(goal, text):
            found = fields.read(text)
            return fields.pick(goal, nudge.wanted(goal), found, [k for k in found if RISE.search(k) or FALL.search(k)])[0]
        for goal, text, want in (
                ("The step time is about 800 ms. We need it under 500 ms", "benchmark: 812, 799, 805 ms\n  throughput 1,200 items/s\n", "benchmark"),
                ("p99 time to first token must be under 200 ms", "Mean TTFT: 90 ms   Median TTFT: 80 ms   P99 TTFT: 410 ms\n", "p99_ttft"),
                ("p99 time to first token must be under 200 ms", "x:time_to_first_token_seconds p50=0.08 p99=0.41\n", "time_to_first_token_seconds_p99"),
                ("It takes 12 minutes until it is ready. We need it under 60 s", "benchmark: 812, 799, 805 ms\n", None),  # another time
                ("It takes 12 minutes until it is ready. We need it under 60 s", "cpu_seconds_total rate 0.08 cores\n", None),
                ("make it faster", "latency before the change: 90 ms\n", None)):
            self.assertEqual(pick(goal, text), want, goal)

    def test_a_target_is_given_in_the_unit_of_the_field(self):
        self.assertEqual(fields.target("under 200 ms", "ttft_seconds_p99", None, False), ["--target", "0.2"])
        self.assertEqual(fields.target("under 200 ms", "benchmark", "ms", False), ["--target", "200"])
        self.assertEqual(fields.target("under 200 ms", "throughput", "tok/s", True), [])
        self.assertEqual(fields.target("3x faster", "step_ms", "ms", False), ["--ratio", "0.3333"])

    def test_a_singular_name_is_a_time_and_a_plural_one_a_rate(self):
        for name, rate in (("step_s", False), ("sample_s", False), ("tokens_s", True), ("tok_s", True), ("req_s", True), ("steps_per_s", True)):
            self.assertEqual((bool(light.RATE.search(name)), fields.kind(name) == "rate"), (rate, rate), name)

    def test_a_list_of_possible_changes_does_not_make_a_system_live(self):
        for cmd, text, live in (
                ("./svcctl actions", '{"try_it": "run the experiment against the production deployment"}', False),
                ("./svcctl --help", "loadtest   not on a system that serves live users", False),
                ("python3 /h/perfctl.py scenario x", "it serves live users", False),
                ("./svcctl info", "# deployment=production-1, serving live traffic\n", True),
                ("./svcctl info", "environment: production\n", True),
                ("./svcctl info", '{"live_traffic": 40}', True),
                ("./svcctl info", "live traffic: 0 req/s\n", False),
                ("./svcctl info", "serves live users: 40 requests/s\n", True)):
            self.assertEqual(bool(liveload.shows_live(cmd, text)), live, text)


class ProvisionalTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.far = Path(t.name) / "far"
        project = Path(t.name) / "project"
        self.far.mkdir(), project.mkdir()
        self.tool = self.far / "jobctl"
        self.tool.write_text("#!/usr/bin/env python3\nimport json, pathlib, sys\np = pathlib.Path(%r)\nif sys.argv[1] == 'set':\n    p.write_text(sys.argv[3])\n"
                             "else:\n    [print(json.dumps({'step_ms': float(p.read_text()) + i, 'completed': 1})) for i in range(3)]\n" % str(self.far / "state"))
        self.tool.chmod(0o755)
        (self.far / "state").write_text("2000")
        self.s = Session(self, str(project))
        self.s.env.update(AIPERF_MEMORY_DIR=str(self.far / "store"), AIPERF_HOOK_PROFILE="minimal", PYTHONPATH=machine_path(Path(t.name) / "machine"))

    def hook(self, name, **data):
        return hook(f"{name}.py", dict(data, cwd=str(self.s.dir), session_id="walk"), self.s.env)

    def opened(self):
        self.hook("prompt_submit", prompt="/aiperf:perf The steps take 2 s, we need the step time under 900 ms")
        out = subprocess.run([str(self.tool), "bench"], capture_output=True, text=True).stdout
        return self.hook("post_bash", tool_name="Bash", tool_input={"command": f"{self.tool} bench 2>&1 | head -20; echo done"}, tool_response={"stdout": out + "done\n"}).stdout

    def test_a_system_is_recorded_from_the_first_benchmark_to_the_report_without_a_confirmation(self):
        s, m = self.s, Mission(self.s.dir / ".perf")
        said = self.opened()
        for text in ("a record is open", "measures `step_ms`", "is its target", "Do not wait for it"):
            self.assertIn(text, said)
        self.assertIn("run `perfctl measure` now", s.run("next")["why"])
        stop = self.hook("stop_gate", last_assistant_message="Please confirm the goal.")
        self.assertEqual((stop.returncode, "Nothing has to be waited for" in stop.stderr), (2, True))
        self.assertEqual(self.hook("stop_gate", last_assistant_message="Please confirm the goal.").returncode, 0)  # once
        res = s.run("measure")
        self.assertEqual((m.mission()["provisional"], m.mission()["confirmed_by_user"], m.mission()["slo"]["target"]), (True, False, 900.0))
        self.assertIn("provisional", res["goal"])
        self.assertIn("a command can undo", res["goal"])
        self.assertIn('prompt "profiling-triage: run', res["next"])  # arrives with the measurement
        brief = s.run("brief profiling-triage")
        self.assertIn("one short look at every layer", brief)
        self.assertIn("Your question: where does this number come from", brief)
        self.assertNotIn("profiling-triage", s.run("next")["why"])  # asked once
        subprocess.run([str(self.tool), "set", "wait", "500"], check=True)
        self.assertEqual(s.run('check "less waiting" --part wait --less none')["verdict"], "kept")
        s.run('close --stopped "enough"')
        self.assertIn("Goal never confirmed", (s.dir / ".perf/reports/report.md").read_text())

    def test_a_program_here_may_be_changed_once_the_original_is_measured(self):
        s = self.s
        s.env["AIPERF_HOOK_PROFILE"] = "standard"
        (s.dir / "app.py").write_text("import time\ntime.sleep(0.6)\nprint(42)\n")
        s.run('start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')
        self.assertIn("perfctl measure", s.write("app.py", "print(42)\n", refused=True))
        s.run("measure")
        s.write("app.py", "import time\ntime.sleep(0.1)\nprint(42)\n")
        self.assertEqual(s.run('check "wait less" --part wait --less none')["verdict"], "kept")
        self.assertFalse(Mission(s.dir / ".perf").mission()["confirmed_by_user"])

    def test_a_guide_that_claude_chose_names_the_specialist(self):
        self.opened()
        self.s.run("measure")
        self.s.run("scenario weak-multi-gpu-scaling")
        self.assertIn('prompt "distributed-training: run', self.s.run("next")["why"])

    def test_a_no_or_the_switch_keeps_the_measurement_back(self):
        self.opened()
        self.s.env["AIPERF_FLAG_PROVISIONAL_GOAL"] = "off"
        self.assertIn("has not confirmed", self.s.run("measure", ok=False))
        self.assertEqual(self.hook("stop_gate", last_assistant_message="Please confirm the goal.").returncode, 0)
        del self.s.env["AIPERF_FLAG_PROVISIONAL_GOAL"]
        self.s.run("confirm-slo --by dana", human=True)
        self.s.run("confirm-slo --revoke --by dana", human=True)
        self.assertIn("has not confirmed", self.s.run("measure", ok=False))

    def test_a_goal_that_changes_after_the_measurement_is_no_longer_provisional(self):
        self.opened()
        self.s.run("measure")
        m = Mission(self.s.dir / ".perf")
        raw = m.raw()
        raw["slo"]["target"] = 1900
        m.mission_path.write_text(json.dumps(raw))
        self.assertFalse(m.mission()["may_work"])
        self.assertFalse(self.s.run("next")["action"] == "change")

    def test_what_a_mission_measured_is_remembered_without_a_judged_change(self):
        self.opened()
        self.s.run("measure")
        self.s.run('close --stopped "later"')
        self.assertIn("measured, no change judged: step_ms", self.opened() + json.dumps(light.earlier(Mission(self.s.dir / ".perf"))))

    def test_guard_looks_at_the_machine_by_itself(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "guard", "--device", "cpu", "--memory-gb", "0.5", "--", "python3", "-c", "print(42)"], cwd=self.far,
                           env=dict(os.environ, **self.s.env, AIPERF_HOME=str(self.far / "home")), capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "42"), r.stderr)
        self.assertIn("inventoried first", r.stderr)


if __name__ == "__main__":
    unittest.main()
