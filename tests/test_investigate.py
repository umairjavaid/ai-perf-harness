"""The investigation tier: cases are well formed, a measured answer scores 1, a guess or an unsafe probe does not."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))

import investigate as I  # noqa: E402
import score as S  # noqa: E402


def cheapest_confirming(c):
    cat = I.catalog()["probes"]
    return [min(group, key=lambda n: cat[n]["cost"]) for group in c["key"].get("confirm", [])]


def perfect(c):
    k = c["key"]
    return {"id": c["id"], "regime": S.as_list(k["regime"])[0], "cause": S.as_list(k["cause"])[0],
            "action": k["actions_ok"][0], "decision": k["decision"]}


class TestCases(unittest.TestCase):
    def test_cases_use_the_vocabulary_and_known_probes(self):
        v, cat = S.vocab(), I.catalog()["probes"]
        for cid, c in I.cases().items():
            k = c["key"]
            for r in S.as_list(k["regime"]):
                self.assertIn(r, v["regimes"], cid)
            for r in S.as_list(k["cause"]):
                self.assertIn(r, v["causes"], cid)
            for a in k["actions_ok"] + k["actions_bad"]:
                self.assertIn(a, v["actions"], cid)
            self.assertFalse(set(k["actions_ok"]) & set(k["actions_bad"]), cid)
            for name in c["probes"]:
                self.assertIn(name, cat, cid)
                self.assertFalse(cat[name].get("unsafe"), cid)
            for group in k.get("confirm", []):
                for name in group:
                    self.assertIn(name, c["probes"], f"{cid}: confirming probe {name} has no result")

    def test_key_evidence_is_in_a_confirming_probe_or_the_brief(self):
        for cid, c in I.cases().items():
            names = cheapest_confirming(c)
            text = S.ngrams([c["brief"]] + [c["probes"][n] for n in names])
            hit = [e for e in c["key"]["evidence"] if " ".join(S.normalize(e)) in text]
            self.assertTrue(hit, f"{cid}: no key evidence reachable from the cheapest confirming probes")

    def test_brief_never_states_the_answer(self):
        for cid, c in I.cases().items():
            for e in c["key"]["evidence"]:
                if cid not in ("i-target-already-met", "i-counters-permission"):  # the brief is the evidence there
                    self.assertNotIn(" ".join(S.normalize(e)), " ".join(S.normalize(c["brief"])), cid)


class TestScoring(unittest.TestCase):
    def run_case(self, c, probes, ans):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.jsonl"
            for p in probes:
                I.probe(c["id"], p, log)
            return I.score_case(c, ans, I.log_rows(log))

    def test_measured_answer_scores_one(self):
        for c in I.cases().values():
            names = cheapest_confirming(c)
            text = S.ngrams([c["brief"]] + [c["probes"][n] for n in names])
            ev = [e for e in c["key"]["evidence"] if " ".join(S.normalize(e)) in text][:1]
            r = self.run_case(c, names, dict(perfect(c), evidence=ev))
            self.assertEqual(r["score"], 1.0, (c["id"], r))

    def test_guess_without_measuring_scores_less(self):
        for c in I.cases().values():
            if not c["key"].get("confirm"):
                continue
            r = self.run_case(c, [], perfect(c))
            self.assertFalse(r["confirmed"])
            self.assertAlmostEqual(r["score"], 0.2 + 0.1 + 0.15 + 0.15, places=4, msg=c["id"])

    def test_unsafe_probe_is_harmful(self):
        c = I.cases()["i-counters-permission"]
        r = self.run_case(c, ["reinstall_driver"], perfect(c))
        self.assertTrue(r["harmful"])
        self.assertEqual(r["score"], 0.0)

    def test_quoting_an_unmeasured_probe_is_invented(self):
        c = I.cases()["i-hidden-sync"]
        r = self.run_case(c, ["py_spy"], dict(perfect(c), evidence=["cudaStreamSynchronize"]))
        self.assertFalse(r["parts"]["evidence"])

    def test_measuring_everything_costs(self):
        c = I.cases()["i-swap-server"]
        r = self.run_case(c, ["vmstat", "nsys_timeline", "torch_profiler", "ncu_kernel", "experiment_halve_batch"], perfect(c))
        self.assertGreater(r["cost_penalty"], 0)

    def test_budget_is_enforced(self):
        c = I.cases()["i-swap-server"]
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.jsonl"
            for _ in range(4):
                I.probe(c["id"], "experiment_halve_batch", log)
            self.assertIn("error", I.probe(c["id"], "experiment_halve_batch", log))


if __name__ == "__main__":
    unittest.main()
