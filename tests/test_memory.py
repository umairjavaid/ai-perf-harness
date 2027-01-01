import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, Project, perfctl, write

sys.path.insert(0, str(ROOT / "scripts"))

GOOD = [80, 81, 79.5, 80.2, 80.1]
FLAT = [100, 101, 99, 100, 100.5]


class SameProgramTest(unittest.TestCase):
    def test_a_program_is_known_by_its_command_and_its_files(self):
        from aiperf import memory
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for d in (a, b):
                Path(d, "app.py").write_text("x = 1\n")
            self.assertEqual(memory.print_of("python3 app.py", Path(a)), memory.print_of("python3 app.py", Path(b)))
            Path(b, "app.py").write_text("x = 2\n")  # the same words, another program
            self.assertNotEqual(memory.print_of("python3 app.py", Path(a)), memory.print_of("python3 app.py", Path(b)))


class TestMemory(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.p.set_driver("560.35")
        self.store = self.p.dir / "mem"
        env = mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(self.store)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.p.cleanup)
        recipe = write(self.p.perf / "recipes/main.json", {
            "device": "cpu", "limits": {"memory_gb": 0.2},
            "command": [sys.executable, "-c", "print(open('rows.jsonl').read())"], "cwd": str(self.p.dir), "outcome_metric": "step_time_ms",
            "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}, "mechanism": {"link_bw_gbs": "bw"}}})
        self.hash = json.loads(perfctl(self.p.perf, "recipe-hash", str(recipe)).stdout)["recipe_hash"]
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.capture("base", FLAT, 60)))

    def capture(self, name, values, bw):
        (self.p.dir / "rows.jsonl").write_text("".join(json.dumps({"t": v, "bw": bw, "mem": 70}) + "\n" for v in values))
        path = self.p.perf / f"runs/{name}.json"
        perfctl(self.p.perf, "capture", "--recipe", str(self.p.perf / "recipes/main.json"), "--out", str(path))
        return path

    def judge(self, n, key, before, after):
        c = self.p.contract(n, key=key, recipe=self.hash)
        return json.loads(perfctl(self.p.perf, "verdict", "--contract", str(c), "--before", str(before), "--after", str(after)).stdout)

    def captured(self, n, key, values, bw):
        self.p.contract(n, key=key, recipe=self.hash)
        return self.judge(n, key, self.capture(f"{n:03d}-before", FLAT, 60), self.capture(f"{n:03d}-after", values, bw))

    def mem(self, *args):
        return json.loads(perfctl(self.p.perf, "memory", *args).stdout)

    def test_promote_then_search_accepts_and_rejects(self):
        self.captured(1, "nccl.algo=ring", FLAT, 60)
        self.captured(2, "nccl.algo=tree", GOOD, 88)
        self.assertEqual(self.mem("promote")["added"], 2)
        hits = self.mem("search", "allreduce", "--regime", "communication_bound")["matches"]
        self.assertEqual({h["result"] for h in hits}, {"accept", "reject"})
        self.assertIn("hardware", hits[0]["why"]["context_same"])
        self.assertEqual(self.mem("search", "tokenizer")["matches"], [])

    def test_promote_is_repeatable_and_picks_up_regressions(self):
        self.captured(1, "nccl.algo=tree", GOOD, 88)
        self.mem("promote")
        again = self.mem("promote")
        self.assertEqual((again["added"], again["updated"]), (0, 0))
        perfctl(self.p.perf, "regressed", "--iteration", "1", "--note", "hangs at 32 nodes")
        self.assertEqual(self.mem("promote")["updated"], 1)
        hit = self.mem("search", "tree")["matches"][0]
        self.assertEqual((hit["result"], hit["reason"]), ("accepted, later regressed", "hangs at 32 nodes"))

    def test_untraced_results_stay_out_by_default(self):
        b = self.p.run("b", FLAT, mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70}, recipe=self.hash)
        a = self.p.run("a", GOOD, mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70}, recipe=self.hash)
        self.judge(1, "k", b, a)
        res = self.mem("promote")
        self.assertEqual((res["added"], res["skipped_untraced"]), (0, [1]))

    def test_changed_environment_is_reported(self):
        self.captured(1, "nccl.algo=tree", GOOD, 88)
        self.mem("promote")
        write(self.p.perf / "workload.json", {"hardware": "8xH100", "driver": "570", "cuda": "12.6", "gpus": 8, "nodes": 2})
        self.assertEqual(self.mem("search", "tree")["matches"][0]["why"]["context_differs"], [])
        self.p.set_driver("570.10")
        self.assertEqual(self.mem("search", "tree")["matches"][0]["why"]["context_differs"], ["driver"])

    def test_forget(self):
        self.captured(1, "nccl.algo=tree", GOOD, 88)
        mid = self.mem("promote")["mission_id"]
        self.assertEqual(self.mem("forget", "--mission", mid)["removed"], 1)
        self.assertEqual(self.mem("search", "tree")["matches"], [])


if __name__ == "__main__":
    unittest.main()
