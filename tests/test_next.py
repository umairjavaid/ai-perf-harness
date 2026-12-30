import json
import unittest

from helpers import Project, perfctl, write

FLAT = [100, 101, 99, 100, 100.5]
GOOD = [85, 86, 84.5, 85.2, 85.1]


class TestNext(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def next(self):
        return json.loads(perfctl(self.p.perf, "next").stdout)

    def baseline(self):
        self.p.run("base", FLAT)
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))

    def breakdown(self, n, share=0.38, name="allreduce"):
        ev = self.p.perf / "profiles" / f"{n:03d}.txt"
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text("profile\n")
        write(self.p.perf / f"breakdowns/{n:03d}.json", {"attributed_share": 0.95, "items": [
            {"name": name, "regime": "communication_bound", "share": share, "share_basis": "elapsed_exposed", "source_tool": "nsys",
             "evidence_file": f"profiles/{n:03d}.txt"}]})

    def judge(self, n, key, values, bw):
        self.p.contract(n, key=key)
        b = self.p.run(f"{n:03d}-before", FLAT, mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run(f"{n:03d}-after", values, mech={"link_bw_gbs": bw}, guards={"peak_mem_gb": 70})
        perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / f"contracts/{n:03d}.json"), "--before", str(b), "--after", str(a))

    def test_hardware_comes_before_the_baseline(self):
        (self.p.perf / "inventory/hardware.json").unlink()
        self.assertEqual(self.next()["action"], "inventory")

    def test_walks_one_iteration_in_order(self):
        self.assertEqual(self.next()["action"], "baseline")
        self.baseline()
        self.assertEqual(self.next()["action"], "profile")
        self.breakdown(1)
        d = self.next()
        self.assertEqual((d["action"], d["bottleneck"], d["effort"]["tier"]), ("diagnose", "allreduce", "high"))
        write(self.p.perf / "work-orders/001.json", {"bottleneck": "allreduce"})
        self.assertEqual(self.next()["action"], "propose")
        write(self.p.perf / "proposals/001-collectives.json", {"proposals": []})
        self.assertEqual(self.next()["action"], "merge")
        write(self.p.perf / "proposals/001-lead.json", {"proposals": []})
        self.assertEqual(self.next()["action"], "plan")

        self.p.contract(1)
        self.assertEqual(self.next()["action"], "capture_before")
        b = self.p.run("001-before", FLAT, mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        self.assertEqual(self.next()["action"], "change_and_capture_after")
        a = self.p.run("001-after", GOOD, mech={"link_bw_gbs": 61}, guards={"peak_mem_gb": 70})
        self.assertEqual(self.next()["action"], "verdict")
        args = ("verdict", "--contract", str(self.p.perf / "contracts/001.json"), "--before", str(b), "--after", str(a))
        perfctl(self.p.perf, *args)
        self.assertEqual(self.next()["action"], "rerun_after")
        a2 = self.p.run("001-after-rerun", GOOD, mech={"link_bw_gbs": 61}, guards={"peak_mem_gb": 70})
        perfctl(self.p.perf, *args[:-1], str(a2), "--rerun")
        self.assertEqual(self.next()["action"], "profile")

    def test_effort_follows_ceiling_and_rejects(self):
        self.baseline()
        self.breakdown(1, share=0.06)
        low = self.next()["effort"]
        self.assertEqual((low["tier"], low["specialists"], low["lead_merge"]), ("low", 1, False))
        self.breakdown(1, share=0.15)
        self.assertEqual(self.next()["effort"]["tier"], "medium")
        self.judge(1, "k1", FLAT, 60)
        self.breakdown(2, share=0.06)
        self.assertEqual(self.next()["effort"]["tier"], "high")  # small, but it already resisted a fix

    def test_low_effort_skips_the_merge(self):
        self.baseline()
        self.breakdown(1, share=0.06)
        write(self.p.perf / "work-orders/001.json", {"bottleneck": "allreduce"})
        write(self.p.perf / "proposals/001-collectives.json", {"proposals": []})
        self.assertEqual(self.next()["action"], "plan")

    def test_reject_surfaces_untried_proposals(self):
        self.baseline()
        write(self.p.perf / "proposals/001-lead.json", {"proposals": [{"change_key": "K1"}, {"change_key": "k2"}]})
        self.judge(1, "k1", FLAT, 60)
        d = self.next()
        self.assertIn("rival causes", d["why"])
        self.assertEqual(d["untried_proposals"], ["k2"])

    def test_void_asks_for_recapture_and_target_for_confirmation(self):
        self.baseline()
        self.p.contract(1)
        b = self.p.run("001-before", FLAT, recipe="other")
        perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"), "--before", str(b), "--after", str(b))
        self.assertEqual(self.next()["action"], "recapture")
        self.judge(2, "k2", [78, 79, 78.5, 78.2, 78.1], 88)
        self.assertEqual(self.next()["action"], "confirm")
        c = self.p.run("confirm", [78.3, 79.1, 78.6, 78.4, 78.2])
        perfctl(self.p.perf, "confirm", "--run", str(c))
        step = self.next()  # the book's loop ends with a profile of what was shipped
        self.assertEqual((step["action"], step.get("final")), ("profile", True))
        self.breakdown(3)
        self.assertEqual(self.next()["action"], "close")


if __name__ == "__main__":
    unittest.main()
