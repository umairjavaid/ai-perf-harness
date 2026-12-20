"""Lessons from Asari, AlphaEvolve, KernelEvolve and Dynamo, built into our own engine behind flags."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import ROOT, Project, perfctl, write  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import distmatch, search  # noqa: E402


def seq(shift=0.0, flip_at=None, n=20):
    toks = []
    for i in range(n):
        top = {"a": -0.2 - shift, "b": -1.8 + shift, "c": -3.0}
        if flip_at is not None and i >= flip_at:
            top = {"a": -1.2, "b": -0.4, "c": -3.0}
        toks.append({"token": "a", "logprob": top["a"], "top": top})
    return toks


def rows(**kw):
    return {f"p{i}": seq(**kw) for i in range(10)}


class TestDistMatch(unittest.TestCase):
    def test_identical_passes(self):
        r = distmatch.judge(distmatch.compare(rows(), rows()))
        self.assertEqual((r["dist_kl_mean"], r["dist_top1_agree"], r["verdict"]), (0.0, 1.0, "pass"))

    def test_small_shift_and_top1_flip(self):
        small = distmatch.judge(distmatch.compare(rows(), rows(shift=0.002)))
        self.assertEqual(small["verdict"], "pass")
        self.assertGreater(small["dist_kl_mean"], 0)
        flipped = distmatch.judge(distmatch.compare(rows(), rows(flip_at=10)))
        self.assertEqual(flipped["verdict"], "fail")
        self.assertLess(flipped["dist_top1_agree"], 0.99)
        self.assertIn("top-1 agreement", flipped["why"])

    def test_alignment_stops_at_divergence_and_missing_prompts_fail(self):
        a = {"p0": seq(n=5)}
        b = {"p0": seq(n=5)[:2] + [{"token": "z", "logprob": -0.1, "top": {"z": -0.1}}] + seq(n=2)}
        res = distmatch.compare(a, b)
        self.assertEqual((res["positions"], res["sequences_cut_at_divergence"]), (2, 1))
        miss = distmatch.judge(distmatch.compare(rows(), {"p0": seq()}))
        self.assertEqual(miss["verdict"], "fail")
        self.assertFalse(distmatch.compare({"p0": seq()}, {"x": seq()})["ok"])

    def test_cli(self):
        p = Project()
        self.addCleanup(p.cleanup)
        ref = p.dir / "ref.jsonl"
        cand = p.dir / "cand.jsonl"
        ref.write_text("".join(json.dumps({"id": k, "tokens": v}) + "\n" for k, v in rows().items()))
        cand.write_text("".join(json.dumps({"id": k, "tokens": v}) + "\n" for k, v in rows(flip_at=5).items()))
        row = json.loads(perfctl(p.perf, "distmatch", "--ref", str(ref), "--cand", str(ref), "--row").stdout)
        self.assertEqual(set(row), {"dist_kl_mean", "dist_kl_ub", "dist_top1_agree", "dist_lp_diff_p99"})
        r = perfctl(p.perf, "distmatch", "--ref", str(ref), "--cand", str(cand), "--strict", check=False)
        self.assertEqual(r.returncode, 3)


class TestDistributionGuardFlag(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def contract(self, guards=None, layer="kernel"):
        c = json.loads(self.p.contract(1, key="vllm.fused_moe=custom").read_text())
        c["change"]["layer"] = layer
        if guards:
            c["guards"] += guards
        return write(self.p.perf / "contracts/001.json", c)

    def check(self, path, mode):
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_DISTRIBUTION_GUARD": mode}):
            r = perfctl(self.p.perf, "contract", "check", str(path), check=False)
        return r.returncode, json.loads(r.stdout)

    def test_inference_kernel_change_needs_the_guard(self):
        write(self.p.perf / "workload.json", {"hardware": "8xH100", "driver": "560", "cuda": "12.6", "gpus": 8, "nodes": 2, "engine": "vllm"})
        self.assertEqual(self.check(self.contract(), "off")[0], 0)
        code, res = self.check(self.contract(), "block")
        self.assertEqual(code, 2)
        self.assertIn("distmatch", res["errors"][0])
        code, res = self.check(self.contract(), "warn")
        self.assertEqual(code, 0)
        self.assertTrue(res["warnings"])
        ok = self.contract([{"name": "dist_kl_ub", "kind": "max", "limit": 0.005}])
        self.assertEqual(self.check(ok, "block")[0], 0)

    def test_training_and_non_numeric_changes_are_left_alone(self):
        self.assertEqual(self.check(self.contract(), "block")[0], 0)  # the helper's workload is training-like (no engine)
        write(self.p.perf / "workload.json", {"hardware": "8xH100", "gpus": 8, "nodes": 2, "engine": "vllm"})
        self.assertEqual(self.check(self.contract(layer="os_host"), "block")[0], 0)


class TestPolicyCodeSearch(unittest.TestCase):
    def test_policy_code_needs_an_offline_replay(self):
        p = Project()
        self.addCleanup(p.cleanup)
        (p.dir / "replay.py").write_text("import json,os\nfor _ in range(3): print(json.dumps({'t': 1.0 + len(os.environ['POLICY'])/100}))\n")
        recipe = write(p.perf / "recipes/replay.json", {"device": "cpu", "limits": {"memory_gb": 0.2}, "outcome_metric": "step_time_ms",
                                                        "cwd": str(p.dir), "command": [sys.executable, "replay.py"],
                                                        "parse": {"outcome": "t"}, "search": {}})
        h = json.loads(perfctl(p.perf, "recipe-hash", str(recipe)).stdout)["recipe_hash"]
        c = json.loads(p.contract(1, key="router.policy=search", recipe=h).read_text())
        c["recipe"]["file"] = str(recipe)
        c["change"]["search"] = {"layer": "policy_code", "candidates": [{"id": "fifo", "env": {"POLICY": "fifo"}},
                                                                        {"id": "sjf", "env": {"POLICY": "sjf"}}]}
        path = write(p.perf / "contracts/001.json", c)
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_PARALLEL_SEARCH": "on"}):
            r = perfctl(p.perf, "search", "--contract", str(path), check=False)
            self.assertIn("recorded trace", r.stderr)
            doc = json.loads(recipe.read_text())
            doc["search"]["offline_replay"] = True
            write(recipe, doc)
            c["recipe"]["hash"] = json.loads(perfctl(p.perf, "recipe-hash", str(recipe)).stdout)["recipe_hash"]
            write(path, c)
            r = perfctl(p.perf, "search", "--contract", str(path), "--confirm-rounds", "1", check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["best"], "sjf")


class TestPredictStep(unittest.TestCase):
    """Kept in the library for the simulated A/B only; perfctl does not expose it (it failed its rule)."""

    def test_prunes_by_prediction_and_never_on_failure(self):
        truth = {f"c{i}": 1 + i / 10 for i in range(6)}
        timed = []

        def predict(c, d):
            if c["id"] == "c5":
                raise RuntimeError("simulator crashed")
            return truth[c["id"]]
        s = search.run_round({"beam": 2}, [{"id": k, "env": {"V": k}} for k in truth], direction="lower",
                             build=lambda c, d: c["id"], check=lambda c, d: True,
                             time_one=lambda c, n, label: timed.append(c["id"]) or {"median": truth[c["id"]], "noise_pct": 0.1},
                             predict=predict, predict_keep=3)
        self.assertEqual(s["counts"]["pruned_by_prediction"], 3)
        self.assertIn("c5", timed)  # an unknown prediction is never pruned
        self.assertEqual(s["best"], "c0")


class TestSimulatedAB(unittest.TestCase):
    def test_distmatch_ab_runs(self):
        sys.path.insert(0, str(ROOT / "evals"))
        import ab_distmatch
        res = ab_distmatch.run(changes=8, seed=2)
        self.assertEqual(res["stats"]["exact"]["guard_reject"], 0)
        self.assertIn("guard_catch_pct", res["checks"])


if __name__ == "__main__":
    unittest.main()
