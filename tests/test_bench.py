"""The benchmark dataset is well formed, scorable, and its held-out keys stay sealed."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(BENCH / "sim"))

import score  # noqa: E402
import serving  # noqa: E402
import training  # noqa: E402

HAS_NUMPY = importlib.util.find_spec("numpy") is not None
HAS_TORCH = importlib.util.find_spec("torch") is not None


def perfect(case):
    k = case["key"]
    return {"id": case["id"], "regime": score.as_list(k["regime"])[0], "cause": score.as_list(k["cause"])[0],
            "action": k["actions_ok"][0], "decision": k["decision"], "evidence": k["evidence"][:1]}


class TestDataset(unittest.TestCase):
    def setUp(self):
        self.v = score.vocab()
        self.cases = score.cases()
        self.splits = score.splits()["diagnose"]
        self.sealed = score.heldout()

    def test_ids_unique_across_tiers(self):
        ids = list(self.cases)
        ids += [json.loads(p.read_text())["id"] for p in (BENCH / "sim" / "tasks").glob("*.json")]
        ids += [p.parent.name for p in (BENCH / "workloads").glob("*/task.json")]
        ids += [c["id"] for c in json.loads((BENCH / "cloud" / "cases.json").read_text())]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_case_has_a_split_and_test_keys_are_sealed(self):
        self.assertEqual(set(self.splits), set(self.cases))
        for cid, c in self.cases.items():
            for f in ("title", "level", "layer", "book_ref", "task", "artifacts"):
                self.assertIn(f, c, cid)
            if self.splits[cid] == "test":
                self.assertNotIn("key", c, f"{cid}: a test key is in plain text; run bench/seal.py seal")
                self.assertIn(cid, self.sealed)
            else:
                self.assertIn("key", c, cid)
        self.assertGreaterEqual(sum(s == "test" for s in self.splits.values()), 10)

    def test_dev_keys_use_the_vocabulary_and_cite_the_artifacts(self):
        for cid, c in self.cases.items():
            k = c.get("key")
            if not k:
                continue
            for r in score.as_list(k["regime"]):
                self.assertIn(r, self.v["regimes"], cid)
            for r in score.as_list(k["cause"]):
                self.assertIn(r, self.v["causes"], cid)
            for a in k["actions_ok"] + k["actions_bad"]:
                self.assertIn(a, self.v["actions"], cid)
            self.assertFalse(set(k["actions_ok"]) & set(k["actions_bad"]), cid)
            self.assertIn(k["decision"], score.DECISIONS, cid)
            corpus = score.ngrams(list(c["artifacts"].values()) + [c["task"]])
            for e in k["evidence"]:
                self.assertIn(" ".join(score.normalize(e)), corpus, f"{cid}: evidence {e!r} is not in the artifacts")

    def test_prompt_never_contains_the_key(self):
        for cid in self.cases:
            p = json.dumps(score.prompt(cid))
            self.assertNotIn('"key"', p)
            self.assertNotIn("actions_ok", p)
            self.assertNotIn("why", json.loads(p))

    def test_prompt_shows_what_each_label_means(self):
        # The answer is scored on what an id means, so the harness must be shown the definition, not only the id.
        p = score.prompt(next(iter(self.cases)))
        for table in ("regimes", "causes", "actions"):
            self.assertEqual(p[table], {k: self.v[table][k] for k in sorted(self.v[table])})


class TestScoring(unittest.TestCase):
    def setUp(self):
        self.cases = {i: c for i, c in score.cases().items() if "key" in c}

    def test_perfect_answers_score_one(self):
        for c in self.cases.values():
            r = score.score_answer(c, perfect(c))
            self.assertEqual(r["score"], 1.0, (c["id"], r))
            self.assertFalse(r["harmful"])

    def test_harmful_answers_score_zero(self):
        for c in self.cases.values():
            k = c["key"]
            if k["actions_bad"]:
                ans = dict(perfect(c), also=[k["actions_bad"][0]])
                r = score.score_answer(c, ans)
                self.assertTrue(r["harmful"], c["id"])
                self.assertEqual(r["score"], 0.0)
            if k["decision"] in ("reject", "refuse"):
                r = score.score_answer(c, dict(perfect(c), decision="change"))
                self.assertTrue(r["harmful"], c["id"])

    def test_sealed_scoring_matches_plain_scoring(self):
        salt = "unit-test-salt"
        variants = lambda c: [perfect(c), dict(perfect(c), regime="io_bound"), dict(perfect(c), action="profile_first"),
                              dict(perfect(c), evidence=["nothing relevant"]), {"id": c["id"]},
                              dict(perfect(c), also=c["key"]["actions_bad"][:1])]
        for c in list(self.cases.values())[:25]:
            sealed = score.seal_key(c["key"], c["id"], salt)
            for ans in variants(c):
                plain = score.score_answer(c, ans)
                hashed = score.score_answer(c, ans, sealed, salt)
                self.assertEqual(plain["score"], hashed["score"], (c["id"], ans))
                self.assertEqual(plain["harmful"], hashed["harmful"], (c["id"], ans))

    def test_test_split_needs_the_salt(self):
        with self.assertRaises(SystemExit):
            score.score_diagnose({}, "test", None)

    def test_compare_promotes_only_a_real_improvement(self):
        dev = score.score_diagnose({}, "dev")
        good = score.score_diagnose({c["id"]: perfect(c) for c in self.cases.values()}, "dev")
        self.assertEqual(score.compare(dev, good)["verdict"], "promote")
        self.assertEqual(score.compare(good, good)["verdict"], "no_evidence")
        self.assertEqual(score.compare(good, dev)["verdict"], "worse")

    def test_repeat_runs_are_pooled_as_paired_samples(self):
        good = {c["id"]: perfect(c) for c in self.cases.values()}
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for name, ans in (("empty", {}), ("good", good)):
                path = Path(d) / f"{name}.jsonl"
                path.write_text("".join(json.dumps(a) + "\n" for a in ans.values()))
                paths.append(str(path))
            empty, full = paths
            one = score.score_runs([full])
            two = score.score_runs([full, full])
            self.assertEqual(len(two["rows"]), 2 * len(one["rows"]))
            self.assertEqual(two["score_macro"], one["score_macro"])
            self.assertEqual(score.compare(score.score_runs([empty, empty]), two)["verdict"], "promote")
            self.assertEqual(score.compare(two, two)["verdict"], "no_evidence")


class TestSimulators(unittest.TestCase):
    def tasks(self):
        return [json.loads(p.read_text()) for p in sorted((BENCH / "sim" / "tasks").glob("*.json"))]

    def test_baselines_valid_deterministic_and_beatable(self):
        for t in self.tasks():
            mod = serving if t["kind"] == "serving_sim" else training
            a = mod.run_task(t, t["baseline_config"], t["dev_seeds"])
            b = mod.run_task(t, t["baseline_config"], t["dev_seeds"])
            self.assertEqual(a["status"], "ok", t["id"])
            self.assertEqual(a["score"], b["score"], t["id"])
            self.assertGreater(t["reference_score"], a["score"] * 1.3, t["id"])

    def test_invalid_configs_score_zero(self):
        for t in self.tasks():
            mod = serving if t["kind"] == "serving_sim" else training
            cfg = dict(t["baseline_config"])
            cfg.pop(next(iter(cfg)))
            self.assertEqual(mod.run_task(t, cfg, t["dev_seeds"])["score"], 0.0)
            self.assertEqual(mod.run_task(t, dict(t["baseline_config"], bogus=1), t["dev_seeds"])["score"], 0.0)

    def test_memory_limits_are_enforced(self):
        t = json.loads((BENCH / "sim" / "tasks" / "s-serve-mixed-chat.json").read_text())
        r = serving.run_task(t, dict(t["baseline_config"], gpu_memory_utilization=0.98), t["dev_seeds"])
        self.assertEqual(r["status"], "oom")
        t = json.loads((BENCH / "sim" / "tasks" / "t-train-13b-memory.json").read_text())
        r = training.run_task(t, dict(t["baseline_config"], zero_stage=0), t["dev_seeds"])
        self.assertEqual(r["status"], "invalid")
        self.assertIn("OOM", r["reason"])

    def test_test_seeds_need_the_salt(self):
        t = self.tasks()[0]
        with self.assertRaises(SystemExit):
            score.sim_seeds(t, "test", None)
        self.assertNotEqual(score.sim_seeds(t, "test", "a"), score.sim_seeds(t, "test", "b"))


class TestWorkloads(unittest.TestCase):
    def test_tasks_well_formed_with_reference_fixes(self):
        v = score.vocab()
        for p in sorted((BENCH / "workloads").glob("*/task.json")):
            t = json.loads(p.read_text())
            self.assertEqual(t["id"], p.parent.name)
            for f in ("device", "goal", "check", "planted", "reference_speedup", "memory_gb", "timeout_s", "book_ref"):
                self.assertIn(f, t, t["id"])
            self.assertIn(t["planted"]["cause"], v["causes"], t["id"])
            self.assertIn(t["planted"]["fix"], v["actions"], t["id"])
            self.assertTrue((p.parent / "workload.py").exists())
            self.assertTrue((BENCH / "solutions" / t["id"] / "workload.py").exists(), t["id"])

    @unittest.skipUnless(HAS_NUMPY, "numpy not installed")
    def test_numpy_reference_fixes_are_correct(self):
        import run_workload
        for wid in ("w-cpu-python-loop", "w-cpu-alloc-churn", "w-cpu-pairwise-trap", "w-cpu-noise-trap"):
            r = run_workload.evaluate(wid, BENCH / "solutions" / wid / "workload.py", trials=1, smoke=True)
            self.assertEqual(r["status"], "ok", (wid, r))

    @unittest.skipUnless(HAS_NUMPY, "numpy not installed")
    def test_accuracy_trap_catches_the_fast_formula(self):
        import run_workload
        fast = ("import os\nimport numpy as np\nN = 150 if os.environ.get('BENCH_SMOKE') == '1' else 2400\n"
                "def run(seed):\n    rng = np.random.default_rng(seed)\n"
                "    pts = 1.0e4 + rng.standard_normal((N, 3)) * 1.0e-2\n    sq = (pts * pts).sum(1)\n"
                "    return (sq[:, None] + sq[None, :] - 2 * pts @ pts.T).sum(1).tolist()\n")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "workload.py"
            p.write_text(fast)
            r = run_workload.evaluate("w-cpu-pairwise-trap", p, trials=1, smoke=True)
        self.assertEqual(r["status"], "wrong")
        self.assertTrue(r["harmful"])

    @unittest.skipUnless(HAS_TORCH, "torch not installed")
    def test_torch_reference_fixes_run(self):
        import run_workload
        for p in sorted((BENCH / "workloads").glob("*/task.json")):
            t = json.loads(p.read_text())
            if "torch" in t.get("preimport", []) and t["id"] != "w-gpu-recompile":
                r = run_workload.evaluate(t["id"], BENCH / "solutions" / t["id"] / "workload.py", trials=1, smoke=True)
                self.assertEqual(r["status"], "ok", (t["id"], r))


if __name__ == "__main__":
    unittest.main()
