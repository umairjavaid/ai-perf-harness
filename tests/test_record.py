"""What stands in the record of a mission: units, targets, commands that changed a system, and which work a line speaks of."""
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, hook
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light  # noqa: E402

BASE = {"median": 200000.0, "unit": "ms", "direction": "lower"}


class RecordTest(unittest.TestCase):
    def test_a_written_unit_counts(self):
        self.assertAlmostEqual(light.parse_parts(["wait=103.7 s"], BASE, {})[0]["wait"], 0.5185)
        self.assertAlmostEqual(light.parse_parts(["wait=103700"], BASE, {})[0]["wait"], 0.5185)
        self.assertAlmostEqual(light.parse_parts(["wait=1.5s"], dict(BASE, median=3.0, unit="s"), {})[0]["wait"], 0.5)
        with self.assertRaisesRegex(ValueError, "share of the time"):  # seconds of what?
            light.parse_parts(["wait=78.003s"], dict(BASE, unit=None), {})
        self.assertAlmostEqual(light.parse_parts(["wait=40%"], dict(BASE, unit=None), {})[0]["wait"], 0.4)
        with self.assertRaises(ValueError):
            light.parse_parts(["wait=3 GB"], BASE, {})

    def test_the_unit_is_found_beside_the_number_or_in_its_name(self):
        for metric, rows, want in (("p95", [{"p95": 3, "unit": "ms"}], "ms"), ("latency_ms_p95", [], "ms"), ("step_s", None, "s"), ("tokens_per_s", [], None), ("p95", [{"p95": 3}], None)):
            self.assertEqual(light.unit_of(metric, rows), want, metric)

    def test_lines_about_the_work_go_with_the_work_they_name(self):
        keep = ["reads every request in the log", "sorts all response times"]
        does = ["report.py:latency sorts the response times", "report.py:parse reads each request"]
        self.assertEqual(light.paired(keep, does), does[::-1])
        self.assertEqual(light.paired(keep, ["a.py:f", "b.py:g"]), ["a.py:f", "b.py:g"])  # the words do not say it

    def test_a_system_mission_records_commands_targets_and_unclean_pairs(self):
        with tempfile.TemporaryDirectory() as t:
            far, project = Path(t) / "far", Path(t) / "project"
            far.mkdir(), project.mkdir()
            tool = far / "jobctl"
            tool.write_text("#!/usr/bin/env python3\nimport json, pathlib, sys\np = pathlib.Path(%r)\n"
                            "if sys.argv[1] == 'set':\n    p.write_text(sys.argv[3])\nelif sys.argv[1] == 'report':\n    print('wait 1.5 s')\n"
                            "else:\n    [print(json.dumps({'step_ms': float(p.read_text()) + i, 'completed': 1})) for i in range(3)]\n" % str(far / "state"))
            tool.chmod(0o755)
            (far / "state").write_text("2000")
            s = Session(self, str(project))
            s.env["AIPERF_MEMORY_DIR"] = str(Path(t) / "store")

            def ran(cmd):
                hook("post_bash.py", {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_response": {"stdout": "ok"}, "cwd": str(project), "session_id": "s1"}, s.env)

            def change(value):
                __import__("subprocess").run([str(tool), "set", "wait", value], check=True)
                ran(f"{tool} set wait {value}")

            hook("prompt_submit.py", {"prompt": "/aiperf:perf shorter steps", "cwd": str(project), "session_id": "s1"}, s.env)
            res = s.run(f'start "steps under 900 ms" --replace-record --system --run "{tool} bench" --metric step_ms --guard completed=min:1 --changes-with "{tool} set" --keep "all data" --device cpu --memory-gb 0.5')
            self.assertIn('your goal says "under 900 ms"', res["no_target_yet"])
            s.run("confirm-slo --by dana", human=True)
            s.run("measure")
            s.run(f"time -- {tool} report")
            self.assertIn("another unit", s.run('left "wait=1.5" --from report-1', ok=False))
            self.assertAlmostEqual(s.run('left "wait=1.5 s" --from report-1')["parts"][0]["share"], 0.75, 2)
            __import__("time").sleep(1.1)  # the record's times have whole seconds
            change("2500")
            self.assertEqual(s.run('check "more" --part wait --less none')["verdict"], "not kept")
            __import__("time").sleep(1.1)
            change("500")
            self.assertEqual(s.run('check "less" --part wait --less none')["verdict"], "kept")
            __import__("time").sleep(1.1)
            change("400")
            res = s.run('close --stopped "no more runs"')
            self.assertIn(f"never checked: {tool} set wait 400", res["tell_the_user"])
            report = (project / ".perf/reports/report.md").read_text()
            for text in (f"Commands that made it: `{tool} set wait 2500`", "Not a clean pair: version 1", "perfctl has no copy of it", 'the goal says "under 900 ms"'):
                self.assertIn(text, report)
            self.assertNotIn("puts this version in place", report)


if __name__ == "__main__":
    unittest.main()
