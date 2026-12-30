import json
import unittest

from helpers import Project, perfctl, write, write_as_perfctl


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
        # re-judging the same after run is not a rerun
        self.assertNotEqual(self.verdict(1, b, a, "--rerun", check=False).returncode, 0)
        a2 = self.p.run("a2", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 61}, guards={"peak_mem_gb": 70})
        res = json.loads(self.verdict(1, b, a2, "--rerun").stdout)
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
        write(self.p.perf / "workload.json", {"hardware": "8xH100", "driver": "570", "cuda": "12.8", "gpus": 8, "nodes": 2})
        r = perfctl(self.p.perf, "contract", "check", str(c2), check=False)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_agent_cannot_reopen_a_rejected_idea_by_retyping_machine_facts(self):
        hw = self.p.perf / "inventory/hardware.json"
        d = json.loads(hw.read_text())
        d["nvidia"] = {"usable": True, "driver_cuda": "12.6", "gpus": [{"name": "H100", "driver_version": "560.35"}]}
        write_as_perfctl(hw, d)  # as `perfctl inventory` reads it from the machine
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        self.verdict(1, b, b)
        c2 = self.p.contract(2)
        write(self.p.perf / "workload.json", {"hardware": "8xH100", "driver": "999", "cuda": "13", "gpus": 8, "nodes": 2})  # agent-written
        self.assertEqual(perfctl(self.p.perf, "contract", "check", str(c2), check=False).returncode, 2)
        d["nvidia"]["gpus"][0]["driver_version"] = "570.10"
        write_as_perfctl(hw, d)  # the machine really changed (perfctl inventory again)
        self.assertEqual(perfctl(self.p.perf, "contract", "check", str(c2), check=False).returncode, 0)

    def test_void_loop_stops_the_mission(self):
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70}, recipe="other")
        self.assertEqual(json.loads(self.verdict(1, b, a, check=False).stdout)["verdict"], "void")
        self.assertFalse(json.loads(perfctl(self.p.perf, "stop-check").stdout)["stop"])
        self.assertEqual(json.loads(self.verdict(1, b, a, check=False).stdout)["verdict"], "void")
        res = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertTrue(res["stop"])
        self.assertEqual(res["fired"][0]["rule"], "void_loop")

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
        self.assertFalse(sc["stop"])  # reached once, not yet confirmed by a repeated run
        self.assertTrue(any("not yet confirmed" in n for n in sc["notes"]))
        c = self.p.run("confirm1", [78.3, 79.1, 78.6, 78.4, 78.2], guards={"peak_mem_gb": 70})
        perfctl(self.p.perf, "confirm", "--run", str(c))
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertTrue(sc["stop"])
        self.assertIn("target_met", [f["rule"] for f in sc["fired"]])
        self.assertEqual(perfctl(self.p.perf, "stop-check", "--exit-code", check=False).returncode, 3)

    def test_diminishing_returns_from_breakdown(self):
        write(self.p.perf / "breakdowns/001.json", {"attributed_share": 0.95, "items": [
            {"name": "small", "regime": "memory_bound", "share": 0.02, "share_basis": "elapsed_exposed"},
            {"name": "tiny", "regime": "latency_bound", "share": 0.01, "share_basis": "elapsed_exposed"}]})
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertIn("diminishing_returns", [f["rule"] for f in sc["fired"]])

    def test_speed_of_light(self):
        write(self.p.perf / "breakdowns/001.json", {"items": [{"name": "gemm", "regime": "compute_bound", "share": 0.7, "ceiling_fraction": 0.93,
                                                                    "source_tool": "ncu", "evidence_file": "profiles/gemm.txt"}]})
        write(self.p.perf / "profiles/gemm.txt", {"report": "ncu"})
        sc = json.loads(perfctl(self.p.perf, "stop-check").stdout)
        self.assertIn("speed_of_light", [f["rule"] for f in sc["fired"]])

    def test_contract_validation(self):
        p = write(self.p.perf / "contracts/001.json", {"iteration": 1})
        r = perfctl(self.p.perf, "contract", "check", str(p), check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing field", r.stdout)

    def test_rank(self):
        p = write(self.p.perf / "breakdowns/001.json", {"items": [
            {"name": "a", "regime": "io_bound", "share": 0.04, "share_basis": "elapsed_exposed"},
            {"name": "b", "regime": "communication_bound", "share": 0.38, "share_basis": "elapsed_exposed"}]})
        r = json.loads(perfctl(self.p.perf, "rank", str(p)).stdout)
        self.assertEqual(r["ranked"][0]["name"], "b")
        self.assertAlmostEqual(r["ranked"][0]["ceiling_x"], 1.613, places=2)


class TestHardening(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_baseline_refused_before_confirmation(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        perfctl(self.p.perf, "confirm-slo", "--by", "human", "--revoke")
        m["confirmed_by_user"] = True  # agent-written; ignored
        self.p.put_mission(m, confirm=False)
        self.p.run("base", [100, 101, 99, 100, 100.5])
        r = perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"), check=False)
        self.assertIn("not confirmed", r.stderr)

    def test_baseline_needs_min_trials_metric_and_guards(self):
        self.p.run("short", [100, 101, 99])
        r = perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/short.json"), check=False)
        self.assertIn("min_trials", r.stderr)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["guards"] = [{"name": "final_loss", "kind": "max_increase", "limit": 0.01}]
        self.p.put_mission(m)
        self.p.run("noguard", [100, 101, 99, 100, 100.5])
        r = perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/noguard.json"), check=False)
        self.assertIn("final_loss", r.stderr)

    def test_target_ratio_sets_target(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["slo"]["target"] = None
        m["slo"]["target_ratio_to_baseline"] = 0.6
        self.p.put_mission(m)
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.assertAlmostEqual(json.loads((self.p.perf / "mission.json").read_text())["slo"]["target"], 60.0)

    def test_relative_guard(self):
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        c = json.loads(self.p.contract(1).read_text())
        c["guards"] = [{"name": "final_loss", "kind": "max_increase_pct", "limit": 1.0}]
        write(self.p.perf / "contracts/001.json", c)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"final_loss": 2.0})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"final_loss": 2.05})
        r = json.loads(perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"),
                               "--before", str(b), "--after", str(a)).stdout)
        self.assertEqual(r["verdict"], "reject")
        self.assertIn("2.5", r["guards"][0]["check"])

    def test_short_runs_void(self):
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        r = json.loads(perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"),
                               "--before", str(b), "--after", str(a)).stdout)
        self.assertEqual(r["verdict"], "void")

    def test_capture_runs_recipe(self):
        script = self.p.dir / "bench.py"
        script.write_text("import json\nfor i in range(5):\n    print(json.dumps({'trial': i, 't': 10 + i * 0.01, 'loss': 1.5}))\n")
        recipe = write(self.p.perf / "recipes/main.json", {
            "device": "cpu", "limits": {"memory_gb": 0.5}, "command": ["python3", str(script)], "cwd": str(self.p.dir), "outcome_metric": "step_time_ms", "unit": "ms",
            "parse": {"outcome": "t", "guards": {"final_loss": "loss"}}})
        r = json.loads(perfctl(self.p.perf, "capture", "--recipe", str(recipe), "--out", str(self.p.perf / "runs/c.json")).stdout)
        self.assertEqual(r["n"], 5)
        run = json.loads((self.p.perf / "runs/c.json").read_text())
        self.assertEqual(run["guards"]["final_loss"], 1.5)
        h = json.loads(perfctl(self.p.perf, "recipe-hash", str(recipe)).stdout)["recipe_hash"]
        self.assertEqual(run["recipe_hash"], h)


class TestPlanningChecks(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.wrapper = self.p.dir / "wrap.py"
        self.wrapper.write_text("print('v1')\n")
        self.recipe = write(self.p.perf / "recipes/m.json", {
            "device": "cpu", "limits": {"memory_gb": 0.5}, "command": ["python3", "wrap.py"], "cwd": str(self.p.dir), "hash_files": [str(self.wrapper)],
            "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}, "mechanism": {"other": "o"}}})

    def tearDown(self):
        self.p.cleanup()

    def _contract_with_recipe(self):
        h = json.loads(perfctl(self.p.perf, "recipe-hash", str(self.recipe)).stdout)["recipe_hash"]
        c = json.loads(self.p.contract(1, recipe=h).read_text())
        c["recipe"]["file"] = str(self.recipe)
        return write(self.p.perf / "contracts/001.json", c)

    def test_mechanism_not_in_recipe_refused_at_planning(self):
        r = perfctl(self.p.perf, "contract", "check", str(self._contract_with_recipe()), check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("mechanism metric 'link_bw_gbs' is not captured", r.stdout)

    def test_hash_files_change_the_recipe_hash(self):
        c = self._contract_with_recipe()
        self.wrapper.write_text("print('v2')\n")
        r = perfctl(self.p.perf, "contract", "check", str(c), check=False)
        self.assertIn("recipe.hash does not match", r.stdout)

    def test_noise_warning_in_verdict(self):
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.p.contract(1)
        b = self.p.run("b1", [100, 108, 95, 103, 99], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [60, 66, 58, 63, 61], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        r = json.loads(perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"),
                               "--before", str(b), "--after", str(a)).stdout)
        self.assertEqual(r["verdict"], "accept")
        self.assertTrue(any("exceeds max_noise_pct" in w for w in r["warnings"]))

    def test_rank_marks_parked(self):
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        for n, key in enumerate(["k1", "k2", "k3"], start=1):
            self.p.contract(n, key=key)
            perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / f"contracts/{n:03d}.json"), "--before", str(b), "--after", str(b))
        bd = write(self.p.perf / "breakdowns/004.json", {"items": [
            {"name": "allreduce", "regime": "communication_bound", "share": 0.38},
            {"name": "io", "regime": "io_bound", "share": 0.1}]})
        r = json.loads(perfctl(self.p.perf, "rank", str(bd)).stdout)["ranked"]
        self.assertEqual(r[0]["name"], "io")
        self.assertTrue(r[1]["parked"])


class TestIntegrity(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))

    def tearDown(self):
        self.p.cleanup()

    def judge(self, n=1):
        b = self.p.run("b", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        return perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / f"contracts/{n:03d}.json"),
                       "--before", str(b), "--after", str(a), check=False)

    def test_hand_written_runs_are_flagged_not_refused(self):
        self.p.contract(1)
        r = json.loads(self.judge().stdout)
        self.assertEqual(r["verdict"], "accept")
        self.assertEqual(sum("not produced by" in w for w in r["warnings"]), 2)

    def test_contract_can_still_raise_the_bar(self):
        c = json.loads(self.p.contract(1).read_text())
        c["acceptance_bar"] = {"noise_multiple": 2, "min_effect_pct": 30}
        write(self.p.perf / "contracts/001.json", c)
        self.assertEqual(json.loads(self.judge().stdout)["verdict"], "reject")

    def test_mission_guard_checked_at_verdict_too(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["guards"] = [{"name": "final_loss", "kind": "max", "limit": 2.3}]
        self.p.put_mission(m)
        self.p.contract(1)
        r = self.judge()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("final_loss", r.stderr)

    def test_loosened_thresholds_are_shown(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["thresholds"]["noise_multiple"] = 0.5
        self.p.put_mission(m)
        self.assertIn("noise_multiple=0.5", perfctl(self.p.perf, "status").stdout)


if __name__ == "__main__":
    unittest.main()
