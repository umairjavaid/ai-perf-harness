import json
import unittest

from helpers import Project, perfctl, write


class TestLoop(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))

    def tearDown(self):
        self.p.cleanup()

    def verdict(self, n, before, after, *extra, check=True):
        return perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / f"contracts/{n:03d}.json"),
                       "--before", str(before), "--after", str(after), *extra, check=check)

    def test_noisy_baseline_refused(self):
        self.p.run("noisy", [100, 120, 90, 110, 80])
        r = perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/noisy.json"), "--rebaseline", "--reason", "x", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("noise", r.stderr)

    def test_baseline_cannot_be_overwritten(self):
        r = perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"), check=False)
        self.assertIn("ratchet", r.stderr)

    def test_accept_ratchets_baseline(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        res = json.loads(self.verdict(1, b, a).stdout)
        self.assertEqual(res["verdict"], "accept")
        base = json.loads((self.p.perf / "baseline.json").read_text())
        self.assertAlmostEqual(base["median"], 80.1)
        ledger = (self.p.perf / "ledger.jsonl").read_text().strip().splitlines()
        self.assertEqual(len(ledger), 1)

    def test_guard_breaks_reject(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 79})
        res = json.loads(self.verdict(1, b, a).stdout)
        self.assertEqual(res["verdict"], "reject")
        base = json.loads((self.p.perf / "baseline.json").read_text())
        self.assertAlmostEqual(base["median"], 100)

    def test_unmeasured_guard_is_broken(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88})
        self.assertEqual(json.loads(self.verdict(1, b, a).stdout)["verdict"], "reject")

    def test_suspicious_then_rerun(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 61}, guards={"peak_mem_gb": 70})
        self.assertEqual(json.loads(self.verdict(1, b, a).stdout)["verdict"], "suspicious")
        res = json.loads(self.verdict(1, b, a, "--rerun").stdout)
        self.assertEqual(res["verdict"], "accept")
        self.assertIn("diagnosis_wrong", res["flags"])

    def test_mechanism_only_is_reject_shifted(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [99.5, 100, 99, 100.5, 100], mech={"link_bw_gbs": 90}, guards={"peak_mem_gb": 70})
        res = json.loads(self.verdict(1, b, a).stdout)
        self.assertEqual(res["verdict"], "reject")
        self.assertIn("bottleneck_shifted", res["flags"])

    def test_recipe_mismatch_voids(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70}, recipe="other")
        self.assertEqual(json.loads(self.verdict(1, b, a).stdout)["verdict"], "void")

    def test_rejected_change_not_retried_until_context_changes(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        self.verdict(1, b, b)  # nothing moved -> reject
        c2 = self.p.contract(2)
        r = perfctl(self.p.perf, "contract", "check", str(c2), check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("tried-change ledger", r.stdout)
        write(self.p.perf / "inventory.json", {"hardware": "8xH100", "driver": "570", "cuda": "12.8"})
        r = perfctl(self.p.perf, "contract", "check", str(c2), check=False)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_oscillation_block(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        self.verdict(1, b, a)
        c2 = self.p.contract(2, key="nccl.algo=ring", reverts=["nccl.algo=tree"])
        r = perfctl(self.p.perf, "contract", "check", str(c2), check=False)
        self.assertIn("oscillation", r.stdout)

    def test_attempt_limit_parks_bottleneck(self):
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        for n, key in enumerate(["k1", "k2", "k3"], start=1):
            self.p.contract(n, key=key)
            self.verdict(n, b, b)
        c4 = self.p.contract(4, key="k4")
        r = perfctl(self.p.perf, "contract", "check", str(c4), check=False)
        self.assertIn("attempt limit", r.stdout)
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertIn("ideas_exhausted", [f["rule"] for f in sc["fired"]])

    def test_target_met_stops(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [78, 79, 78.5, 78.2, 78.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        self.verdict(1, b, a)
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertTrue(sc["stop"])
        self.assertIn("target_met", [f["rule"] for f in sc["fired"]])

    def test_diminishing_returns_from_breakdown(self):
        write(self.p.perf / "breakdowns/001.json", {"attributed_share": 0.95, "items": [
            {"name": "small", "regime": "memory_bound", "share": 0.02}, {"name": "tiny", "regime": "latency_bound", "share": 0.01}]})
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertIn("diminishing_returns", [f["rule"] for f in sc["fired"]])

    def test_speed_of_light(self):
        write(self.p.perf / "breakdowns/001.json", {"items": [{"name": "gemm", "regime": "compute_bound", "share": 0.7, "ceiling_fraction": 0.93}]})
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertIn("speed_of_light", [f["rule"] for f in sc["fired"]])

    def test_contract_validation(self):
        p = write(self.p.perf / "contracts/001.json", {"iteration": 1})
        r = perfctl(self.p.perf, "contract", "check", str(p), check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing field", r.stdout)

    def test_rank(self):
        p = write(self.p.perf / "breakdowns/001.json", {"items": [
            {"name": "a", "regime": "io_bound", "share": 0.04}, {"name": "b", "regime": "communication_bound", "share": 0.38}]})
        r = json.loads(perfctl(self.p.perf, "rank", str(p)).stdout)
        self.assertEqual(r["ranked"][0]["name"], "b")
        self.assertAlmostEqual(r["ranked"][0]["ceiling_x"], 1.613, places=2)


if __name__ == "__main__":
    unittest.main()
