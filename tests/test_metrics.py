import json
import unittest

from helpers import Project, hook, perfctl


class TestMetrics(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))

    def tearDown(self):
        self.p.cleanup()

    def iterate(self, n, key, after, bw):
        self.p.contract(n, key=key)
        b = self.p.run("b", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a", after, mech={"link_bw_gbs": bw}, guards={"peak_mem_gb": 70})
        perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / f"contracts/{n:03d}.json"), "--before", str(b), "--after", str(a))

    def metrics(self):
        return json.loads(perfctl(self.p.perf, "--json", "metrics").stdout)

    def test_empty_mission_reports_unknown_not_zero(self):
        d = self.metrics()
        self.assertEqual(d["judged"], 0)
        self.assertIsNone(d["accept_rate"])
        self.assertIsNone(d["false_accept_rate"])
        self.assertIn("n/a", perfctl(self.p.perf, "metrics").stdout)

    def test_rates_recovery_and_cost(self):
        self.iterate(1, "k1", [100, 101, 99, 100, 100.5], 60)  # reject, no gain, 20 points under the prediction
        self.iterate(2, "k2", [80, 81, 79, 80, 80.5], 88)      # accept, 20% gain, exactly the predicted middle
        d = self.metrics()
        self.assertEqual((d["judged"], d["accepted"], d["accept_rate"]), (2, 1, 0.5))
        self.assertEqual(d["diagnosis_hit_rate"], 0.5)
        self.assertEqual(d["recovery_rate"], 1.0)
        self.assertEqual(d["prediction_bias_points"], -10.0)
        self.assertEqual(d["gpu_hours_per_accept"], 2.0)
        self.assertEqual(d["gain_since_baseline_pct"], 20.0)
        self.assertEqual(d["by_agent"]["collectives-network"]["judged"], 2)

    def test_false_accept_is_recorded_once_and_only_for_accepts(self):
        self.iterate(1, "k1", [100, 101, 99, 100, 100.5], 60)
        self.iterate(2, "k2", [80, 81, 79, 80, 80.5], 88)
        self.assertNotEqual(perfctl(self.p.perf, "regressed", "--iteration", "1", "--note", "x", check=False).returncode, 0)
        perfctl(self.p.perf, "regressed", "--iteration", "2", "--note", "p99 doubled in production")
        self.assertNotEqual(perfctl(self.p.perf, "regressed", "--iteration", "2", "--note", "x", check=False).returncode, 0)
        d = self.metrics()
        self.assertEqual((d["false_accepts"], d["false_accept_rate"]), ([2], 1.0))

    def test_regression_log_is_protected(self):
        r = hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": "rm .perf/regressions.jsonl"}})
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
