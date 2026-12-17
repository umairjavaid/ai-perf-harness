import json
import unittest

from helpers import Project, perfctl

FLAT = [100, 101, 99, 100, 100.5]


class TestFailures(unittest.TestCase):
    def setUp(self):
        self.p, self.q = self.project(), self.project()

    def project(self):
        p = Project()
        self.addCleanup(p.cleanup)
        p.run("base", FLAT)
        perfctl(p.perf, "baseline", "set", "--run", str(p.perf / "runs/base.json"))
        return p

    def judge(self, p, n, after=FLAT, bw=60, mem=70):
        p.contract(n, key=f"k{n}", bottleneck=f"b{n}")
        b = p.run("b", FLAT, mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = p.run("a", after, mech={"link_bw_gbs": bw}, guards={"peak_mem_gb": mem})
        perfctl(p.perf, "verdict", "--contract", str(p.perf / f"contracts/{n:03d}.json"), "--before", str(b), "--after", str(a))

    def mine(self, *args):
        return json.loads(perfctl(self.p.perf, "failures", *args).stdout)

    def test_only_recurring_failures_are_reported(self):
        self.judge(self.p, 1)
        self.judge(self.p, 2)
        d = self.mine()
        self.assertEqual((d["findings"], d["seen_but_not_recurring"]), ([], {"hypothesis_disproved": 2}))

    def test_patterns_add_up_across_missions(self):
        self.judge(self.p, 1)
        self.judge(self.p, 2)
        self.judge(self.q, 1)
        f = self.mine("--also", str(self.q.perf))["findings"]
        self.assertEqual([(x["category"], x["count"], x["missions"]) for x in f], [("hypothesis_disproved", 3, 2)])
        self.assertEqual(f[0]["by_agent"], {"collectives-network": 3})
        same = self.mine("--also", str(self.p.perf))  # the same mission twice is not more evidence
        self.assertEqual(same["missions"], 1)

    def test_one_false_accept_is_enough_and_comes_first(self):
        for n in (1, 2, 3):
            self.judge(self.p, n, mem=79)
        self.judge(self.p, 4, after=[80, 81, 79, 80, 80.5], bw=88)
        perfctl(self.p.perf, "regressed", "--iteration", "4", "--note", "loss diverged")
        f = self.mine()["findings"]
        self.assertEqual([x["category"] for x in f][:2], ["false_accept", "guard_broken"])
        self.assertEqual(f[0]["evidence"][0]["detail"], "loss diverged")

    def test_overpromise(self):
        self.judge(self.p, 1, after=[92, 93, 91, 92, 92.5], bw=88)  # 8% against a promised 15 to 25%
        f = self.mine("--min-count", "1")["findings"]
        self.assertEqual([x["category"] for x in f], ["overpromised"])


if __name__ == "__main__":
    unittest.main()
