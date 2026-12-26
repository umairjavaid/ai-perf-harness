"""Audit invariant PRIO: a contract targets the share the profile of the current version measured, reads it truly, and goes
after the largest one first or says why not. Controlled scenarios from the owner's brief of 2026-12-26."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from helpers import ROOT, Project, perfctl, write

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import evidence  # noqa: E402
from aiperf.state import append_jsonl, write_json  # noqa: E402


def item(name, share, tool="nsys", ev="profiles/p1.txt", **kw):
    return dict({"name": name, "regime": "compute_bound", "share": share, "source_tool": tool, "evidence_file": ev}, **kw)


def contract(name, share, **b):
    return {"iteration": 2, "bottleneck": dict({"name": name, "regime": "compute_bound", "share": share}, **b)}


class Scenarios(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / ".perf"
        (self.root / "profiles").mkdir(parents=True)
        (self.root / "verdicts").mkdir()
        (self.root / "profiles/p1.txt").write_text("profile of version 1\n")

    def accept_at(self, when):
        write_json(self.root / "verdicts/001.json", {"verdict": "accept", "judged_at": when})

    def register(self, f, at, ok=True):
        import hashlib
        p = self.root / f
        append_jsonl(self.root / "profiles.jsonl", {"iteration": 1, "phase": "before", "tool": "nsys", "file": f, "ok": ok, "at": at,
                                                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})

    def problems(self, c, items, parked=None):
        return evidence.problems(self.root, c, {"iteration": 2, "items": items}, parked)

    def test_the_obvious_largest_share(self):
        self.assertEqual(self.problems(contract("attention", 0.6), [item("attention", 0.6), item("loader", 0.1)]), [])

    def test_a_tempting_but_insignificant_share(self):
        errs = self.problems(contract("logging", 0.06), [item("attention", 0.6), item("logging", 0.06)])
        self.assertTrue(any("'attention' (60%" in e and "why_not_top" in e for e in errs), errs)

    def test_an_uncertain_share_does_not_outrank_a_measured_one(self):
        # 0.5 written from a benchmark, not a profiler: it may be wrong, so it does not force the order
        self.assertEqual(self.problems(contract("attention", 0.3), [item("attention", 0.3), item("guess", 0.5, tool="benchmark")]), [])

    def test_two_dependent_shares_with_a_reason(self):
        c = contract("allreduce", 0.3, why_not_top="the loader waits on allreduce: fixing it first frees the loader")
        self.assertEqual(self.problems(c, [item("allreduce", 0.3), item("loader", 0.5)]), [])

    def test_a_reason_of_a_word_is_not_a_reason(self):
        self.assertTrue(self.problems(contract("allreduce", 0.3, why_not_top="easier"), [item("allreduce", 0.3), item("loader", 0.5)]))

    def test_a_parked_larger_share_lets_the_next_go_first(self):
        self.assertEqual(self.problems(contract("allreduce", 0.3), [item("allreduce", 0.3), item("loader", 0.5)], parked=["loader"]), [])

    def test_effort_counts_in_the_order(self):
        # loader is larger but rated five times the effort: its score is below allreduce's
        self.assertEqual(self.problems(contract("allreduce", 0.3), [item("allreduce", 0.3), item("loader", 0.4, effort=5)]), [])

    def test_a_near_tie_in_the_ranking_is_the_planners_call(self):
        # the demo mission's iteration 3: attention 27% at effort 4 against the loader's 15% at effort 2 scores 9.2 to 8.8
        self.assertEqual(self.problems(contract("loader", 0.15), [item("loader", 0.15, effort=2), item("attention", 0.27, effort=4)]), [])

    def test_a_claimed_share_must_be_the_measured_one(self):
        errs = self.problems(contract("attention", 0.9), [item("attention", 0.6)])
        self.assertTrue(any("bottleneck.share is 0.9" in e for e in errs), errs)
        self.assertEqual(self.problems(contract("attention", 0.62), [item("attention", 0.6)]), [], "rounding is not a different share")

    def test_a_registered_profile_from_before_the_last_accept_is_stale(self):
        self.register("profiles/p1.txt", at="2026-12-26T10:00:00+00:00")
        self.accept_at("2026-12-26T11:00:00+00:00")
        errs = self.problems(contract("attention", 0.6), [item("attention", 0.6)])
        self.assertTrue(any("before the change accepted" in e for e in errs), errs)

    def test_a_registered_profile_after_the_last_accept_is_fresh(self):
        self.accept_at("2026-12-26T09:00:00+00:00")
        self.register("profiles/p1.txt", at="2026-12-26T10:00:00+00:00")
        self.assertEqual(self.problems(contract("attention", 0.6), [item("attention", 0.6)]), [])

    def test_a_registered_profile_that_changed_since_is_refused(self):
        self.register("profiles/p1.txt", at="2026-12-26T10:00:00+00:00")
        (self.root / "profiles/p1.txt").write_text("edited by hand\n")
        errs = self.problems(contract("attention", 0.6), [item("attention", 0.6)])
        self.assertTrue(any("changed after" in e for e in errs), errs)

    def test_a_profile_recorded_as_unusable_is_refused(self):
        self.register("profiles/p1.txt", at="2026-12-26T10:00:00+00:00", ok=False)
        self.assertTrue(self.problems(contract("attention", 0.6), [item("attention", 0.6)]))

    def test_an_unregistered_file_older_than_the_last_accept_is_stale(self):
        old = time.time() - 3600
        os.utime(self.root / "profiles/p1.txt", (old, old))
        self.accept_at(evidence._iso(time.time() - 60))
        errs = self.problems(contract("attention", 0.6), [item("attention", 0.6)])
        self.assertTrue(any("dates from" in e for e in errs), errs)

    def test_a_correctness_fix_targets_a_defect_not_a_share(self):
        c = dict(contract("logging", 0.06), change_type="correctness")
        self.assertEqual(self.problems(c, [item("attention", 0.6), item("logging", 0.06)]), [])


class AfterAnAcceptedChangeTest(unittest.TestCase):
    """The original bottleneck disappears after a change: the next iteration needs a new profile, and its largest share."""

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        res = perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"), "--before", str(b), "--after", str(a))
        self.assertEqual(json.loads(res.stdout)["verdict"], "accept")
        self.b2 = self.p.run("b2", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        self.a2 = self.p.run("a2", [70, 71, 69.5, 70.2, 70.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})

    def verdict2(self):
        return perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/002.json"), "--before", str(self.b2),
                       "--after", str(self.a2), check=False)

    def test_the_old_profile_copied_forward_is_refused(self):
        old = self.p.perf / "profiles/001.nsys-rep.txt"
        past = time.time() - 3600
        os.utime(old, (past, past))
        bd1 = json.loads((self.p.perf / "breakdowns/001.json").read_text())
        write(self.p.perf / "breakdowns/002.json", dict(bd1, iteration=2))  # same shares, same evidence file
        self.p.contract(2, key="k2")
        res = self.verdict2()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("describes the old version", res.stderr)

    def test_a_new_profile_where_the_old_bottleneck_shrank_moves_the_target(self):
        (self.p.perf / "profiles/002.txt").write_text("profile of version 2\n")
        write(self.p.perf / "breakdowns/002.json", {"iteration": 2, "attributed_share": 0.9, "items": [
            {"name": "allreduce", "regime": "communication_bound", "share": 0.1, "source_tool": "nsys", "evidence_file": "profiles/002.txt"},
            {"name": "compute", "regime": "compute_bound", "share": 0.7, "source_tool": "nsys", "evidence_file": "profiles/002.txt"}]})
        self.p.contract(2, key="k2")  # still aimed at allreduce, now a tenth of the step
        res = self.verdict2()
        self.assertIn("'compute' (70%", res.stderr)


if __name__ == "__main__":
    unittest.main()
