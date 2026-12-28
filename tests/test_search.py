"""Hybrid search (flag parallel_search): parallel candidates on cheap layers, one change at a time on heavy ones."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import ROOT, Project, perfctl, write  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import search  # noqa: E402

# A kernel family as a recipe would see it: true time per candidate, its compiled artifact, and whether it is correct.
TRUTH = {
    "bk64": (2.40, "bin-a", True), "bk128": (2.10, "bin-b", True), "bk256": (2.05, "bin-c", True),
    "bk256w8": (2.05, "bin-c", True),            # compiles to the same binary as bk256
    "fast_wrong": (1.20, "bin-d", False),        # fastest, but drops the tail of the sequence
    "split4": (1.95, "bin-e", True), "split8": (1.955, "bin-f", True),
}


def cand(i):
    return {"id": i, "env": {"VARIANT": i}}


class Fake:
    def __init__(self, drift=0.0):
        self.timed, self.built_on, self.lock = [], [], threading.Lock()
        self.drift, self.active, self.max_active = drift, 0, 0

    def build(self, c, dev):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.built_on.append(dev)
        threading.Event().wait(0.02)
        with self.lock:
            self.active -= 1
        return TRUTH[c["id"]][1]

    def check(self, c, dev):
        return TRUTH[c["id"]][2]

    def time_one(self, c, trials, label):
        self.timed.append(c["id"])
        t = TRUTH[c["id"]][0] * (1 + self.drift * len(self.timed))  # the machine slows down over time
        return {"median": t, "noise_pct": 0.5}


def round_(state, fake, ids, **kw):
    return search.run_round(state, [cand(i) for i in ids], direction="lower", build=fake.build, check=fake.check,
                            time_one=fake.time_one, need_check=True, **kw)


class TestRound(unittest.TestCase):
    def test_dedup_correctness_and_best(self):
        f, st = Fake(), {"beam": 2}
        s = round_(st, f, ["bk64", "bk128", "bk256", "bk256w8", "fast_wrong"])
        self.assertEqual(s["counts"]["duplicates"], 1)
        self.assertEqual(st["candidates"]["bk256w8"]["duplicate_of"], "bk256")
        self.assertEqual(s["counts"]["incorrect"], 1)
        self.assertNotIn("fast_wrong", f.timed)  # a wrong answer is never timed
        self.assertEqual(s["best"], "bk256")
        self.assertEqual(s["beam"], ["bk256", "bk128"])

    def test_beam_carries_over_and_duplicates_across_rounds_are_dropped(self):
        f, st = Fake(), {"beam": 2}
        round_(st, f, ["bk64", "bk128", "bk256"])
        s2 = round_(st, f, ["split4", "split8", "bk256w8"])
        self.assertEqual(st["candidates"]["bk256w8"]["status"], "duplicate")
        self.assertEqual(s2["best"], "split4")
        self.assertTrue(s2["tied_with_best"])  # split8 is within noise of split4
        self.assertFalse(s2["clear_winner"])

    def test_builds_run_in_parallel_one_device_each(self):
        f = Fake()
        round_({"beam": 2}, f, ["bk64", "bk128", "bk256", "split4"], jobs=2, devices=["0", "1"])
        self.assertEqual(f.max_active, 2)
        self.assertEqual(set(f.built_on), {"0", "1"})

    def test_interleaved_confirmation_cancels_drift(self):
        # With a slowing machine, a candidate timed only last would look worse. Rotation spreads drift evenly.
        f = Fake(drift=0.004)
        s = round_({"beam": 3}, f, ["bk128", "bk256", "split4"])
        self.assertEqual(s["best"], "split4")
        confirm = [i for i in f.timed[3:]]
        self.assertEqual(len(confirm), 9)
        self.assertEqual({confirm[0], confirm[3], confirm[6]}, {"split4", "bk256", "bk128"})  # each opens one pass

    def test_build_failure_and_missing_check(self):
        f = Fake()

        def bad_build(c, d):
            if c["id"] == "bk64":
                raise RuntimeError("ptxas error")
            return f.build(c, d)
        s = search.run_round({"beam": 2}, [cand("bk64"), cand("bk128"), cand("bk256")], direction="lower", build=bad_build,
                             check=lambda c, d: None, time_one=f.time_one, need_check=True)
        self.assertEqual((s["counts"]["build_failed"], s["counts"]["incorrect"]), (1, 2))  # unchecked counts as not correct
        self.assertIsNone(s["best"])


RUNNER = r"""
import json, os
t = {"bk64": 2.4, "bk128": 2.1, "bk256": 2.05, "bk256w8": 2.05, "fast_wrong": 1.2}[os.environ["VARIANT"]]
for _ in range(int(os.environ.get("AIPERF_SEARCH_TRIALS", "3"))):
    print(json.dumps({"t": t, "mem": 1}))
"""
FPRINT = r"""
import os
print({"bk256w8": "bk256"}.get(os.environ["VARIANT"], os.environ["VARIANT"]))
"""
CHECK = r"""
import os, sys
sys.exit(1 if os.environ["VARIANT"] == "fast_wrong" else 0)
"""


class SearchProject(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        for name, src in (("runner.py", RUNNER), ("fp.py", FPRINT), ("check.py", CHECK)):
            (self.p.dir / name).write_text(src)
        self.recipe = write(self.p.perf / "recipes/kernel.json", {
            "device": "cpu", "limits": {"memory_gb": 0.2}, "outcome_metric": "step_time_ms", "cwd": str(self.p.dir),
            "command": [sys.executable, "runner.py"], "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}},
            "search": {"fingerprint": [sys.executable, "fp.py"], "check": [sys.executable, "check.py"]}})
        self.hash = json.loads(perfctl(self.p.perf, "recipe-hash", str(self.recipe)).stdout)["recipe_hash"]

    def contract(self, layer="kernel", ids=("bk64", "bk128", "bk256", "bk256w8", "fast_wrong")):
        c = json.loads(self.p.contract(1, key="triton.matvec.variant=search", recipe=self.hash).read_text())
        c["recipe"]["file"] = str(self.recipe)
        c["change"]["search"] = {"layer": layer, "beam": 2, "candidates": [cand(i) for i in ids]}
        return write(self.p.perf / "contracts/001.json", c)

    def run_search(self, *extra, **flags):
        env = {f"AIPERF_FLAG_{k.upper()}": v for k, v in flags.items()}
        with mock.patch.dict(os.environ, env):
            return perfctl(self.p.perf, "search", "--contract", str(self.contract()), *extra, check=False)


class TestSearchCommand(SearchProject):
    def test_off_without_the_flag(self):
        r = self.run_search()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("behind a flag", r.stderr)

    def test_one_round_end_to_end(self):
        r = self.run_search("--jobs", "2", "--confirm-rounds", "2", parallel_search="on")
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual(res["best"], "bk256")
        self.assertEqual((res["counts"]["duplicates"], res["counts"]["incorrect"]), (1, 1))
        state = json.loads((self.p.perf / "searches/001.json").read_text())
        self.assertTrue(state["candidates"]["bk64"]["fingerprint"].startswith("bin:"))
        self.assertIn("does not prove a gain", res["next"])

    def test_heavy_layer_is_refused(self):
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_PARALLEL_SEARCH": "on"}):
            r = perfctl(self.p.perf, "search", "--contract", str(self.contract(layer="os_host")), check=False)
            self.assertIn("one thing per contract", r.stderr)
            chk = perfctl(self.p.perf, "contract", "check", str(self.contract(layer="multinode")), check=False)
            self.assertEqual(chk.returncode, 2)

    def test_kernel_search_needs_a_reference_check(self):
        doc = json.loads(self.recipe.read_text())
        doc["search"].pop("check")
        write(self.recipe, doc)
        self.hash = json.loads(perfctl(self.p.perf, "recipe-hash", str(self.recipe)).stdout)["recipe_hash"]
        r = self.run_search(parallel_search="on")
        self.assertIn("needs recipe.search.check", r.stderr)


# Every build writes the same file, waits until the others have written theirs too, and then reads it back.
SHARED = r"""
import os, pathlib, sys, time
if sys.argv[1] == "build":
    pathlib.Path("kernel.bin").write_text(os.environ["VARIANT"])
    time.sleep(1)
    print(pathlib.Path("kernel.bin").read_text())
else:
    sys.exit(0 if pathlib.Path("kernel.bin").read_text() == os.environ["VARIANT"] else 1)
"""


class TestSeparateCopies(SearchProject):
    """recipe.search.separate_copies: builds side by side, each in a copy of the project."""
    def setUp(self):
        super().setUp()
        (self.p.dir / "shared.py").write_text(SHARED)
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.temp = Path(t.name)

    def with_copies(self, on, script="shared.py"):
        doc = json.loads(self.recipe.read_text())
        doc["search"] = {"fingerprint": [sys.executable, script, "build"], "check": [sys.executable, script, "check"], **({"separate_copies": True} if on else {})}
        write(self.recipe, doc)
        self.hash = json.loads(perfctl(self.p.perf, "recipe-hash", str(self.recipe)).stdout)["recipe_hash"]
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_PARALLEL_SEARCH": "on", "TMPDIR": str(self.temp)}):
            return perfctl(self.p.perf, "search", "--contract", str(self.contract(ids=("bk64", "bk128", "bk256"))), "--jobs", "3", "--trials", "1", "--confirm-trials", "1",
                           "--confirm-rounds", "1", check=False)

    def test_in_one_folder_the_builds_overwrite_each_other(self):
        res = json.loads(self.with_copies(False).stdout)
        self.assertGreater(res["counts"]["duplicates"] + res["counts"]["incorrect"], 0)

    def test_in_copies_each_keeps_its_own_and_nothing_stays_behind(self):
        r = self.with_copies(True)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual((res["counts"]["duplicates"], res["counts"]["incorrect"], res["best"]), (0, 0, "bk256"))
        self.assertFalse((self.p.dir / "kernel.bin").exists())
        self.assertEqual(list(self.temp.glob("aiperf-copies-*")), [])

    def test_a_command_that_names_the_project_is_refused(self):
        self.assertIn("full path", self.with_copies(True, str(self.p.dir.resolve() / "shared.py")).stderr)


class TestSimulatedAB(unittest.TestCase):
    """The pre-registered proxy comparisons run and report against their rules (results are recorded in VALIDATION.md)."""

    def test_search_ab(self):
        sys.path.insert(0, str(ROOT / "evals"))
        import ab_search
        res = ab_search.run(families=60, seed=1)
        self.assertEqual(res["arms"]["hybrid"]["wrong_picks"], 0)  # a wrong candidate never wins
        self.assertEqual(res["arms"]["hybrid"]["wrong_candidates_timed"], 0)
        self.assertLess(res["arms"]["hybrid"]["timed_runs_mean"], res["arms"]["sequential"]["timed_runs_mean"])
        self.assertIn("checks", res)

    def test_dead_ends_ab(self):
        sys.path.insert(0, str(ROOT / "evals"))
        import ab_dead_ends
        res = ab_dead_ends.run(sequences=60, seed=1)
        self.assertEqual(res["arms"]["block"]["wasted_runs"], 0)
        self.assertLess(res["arms"]["warn"]["wasted_runs"], res["arms"]["off"]["wasted_runs"])


if __name__ == "__main__":
    unittest.main()
