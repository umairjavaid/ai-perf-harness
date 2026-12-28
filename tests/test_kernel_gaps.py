"""Gap fixes taken from KernelAgent and the self-evolving inference repo, each behind a flag (aiperf.flags)."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import ROOT, Project, perfctl, write  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import flags, ncu  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "ncu"
GOOD = [80, 81, 79.5, 80.2, 80.1]
FLAT = [100, 101, 99, 100, 100.5]


def flag_env(**kw):
    return mock.patch.dict(os.environ, {f"AIPERF_FLAG_{k.upper()}": v for k, v in kw.items()})


class TestFlags(unittest.TestCase):
    def test_every_flag_starts_off_but_those_with_a_decision(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in [k for k in os.environ if k.startswith("AIPERF_FLAG_")]:
                os.environ.pop(k)
            self.assertEqual({n: v["value"] for n, v in flags.listing().items()}, {n: "on" if n in flags.DEFAULT else "off" for n in flags.FLAGS})  # D-032, D-033
        self.assertEqual(json.loads((ROOT / "config" / "flags.json").read_text()), {})

    def test_env_wins_and_bad_values_are_off(self):
        with flag_env(dead_ends="block"):
            self.assertEqual(flags.get("dead_ends"), "block")
        with flag_env(dead_ends="yes please"):
            self.assertEqual(flags.get("dead_ends"), "off")

    def test_config_file_switches_a_flag(self):
        tmp = Project()
        self.addCleanup(tmp.cleanup)
        cfg = write(tmp.dir / "flags.json", {"parallel_search": "on"})
        with mock.patch.object(flags, "CONFIG", cfg):
            self.assertEqual(flags.get("parallel_search"), "on")


class TestNcuLabel(unittest.TestCase):
    def test_details_page_memory_bound_with_evidence(self):
        res = ncu.label_file(FIX / "details-memory.csv")
        p = res["primary"]
        self.assertEqual((p["kernel"], p["regime"]), ("matvec_kernel", "memory_bound"))
        self.assertEqual(p["top_stall"], "long_scoreboard")
        self.assertEqual(p["duration_ns"], 2091200.0)
        self.assertIn({"metric": "Memory Throughput", "value": 72.4}, p["evidence"])
        tiny = [k for k in res["kernels"] if k["kernel"] == "rmsnorm_kernel"][0]
        self.assertEqual(tiny["regime"], "underutilized")

    def test_raw_page_latency_and_compute(self):
        res = ncu.label_file(FIX / "raw-latency.csv")
        by = {k["kernel"]: k for k in res["kernels"]}
        self.assertEqual(by["gather_kernel"]["regime"], "latency_bound")
        self.assertEqual(by["gemm_kernel"]["regime"], "compute_bound")
        self.assertEqual(res["primary"]["kernel"], "gather_kernel")
        self.assertEqual(ncu.label_file(FIX / "raw-latency.csv", "gemm")["primary"]["kernel"], "gemm_kernel")

    def test_moderate_counters_give_no_label(self):
        text = ('"Kernel Name","Metric Name","Metric Unit","Metric Value"\n"k","Memory Throughput","%","55"\n'
                '"k","Compute (SM) Throughput","%","50"\n')
        self.assertIsNone(ncu.label(text)["primary"]["regime"])

    def test_cli(self):
        p = Project()
        self.addCleanup(p.cleanup)
        res = json.loads(perfctl(p.perf, "ncu-label", str(FIX / "details-memory.csv")).stdout)
        self.assertEqual(res["primary"]["regime"], "memory_bound")
        self.assertNotEqual(perfctl(p.perf, "ncu-label", str(FIX / "nothing.csv"), check=False).returncode, 0)


def kernel_contract(p, n=1, regime="memory_bound", **extra):
    c = json.loads(p.contract(n, key="triton.matvec=one_row_per_program").read_text())
    # owner stays as the helper wrote it (a kernel owner needs a GPU in the inventory); change.layer marks a kernel change
    c["bottleneck"] = {"name": "matvec", "regime": regime, "share": 0.6}
    c["change"]["layer"] = "kernel"
    for k, v in extra.items():
        c[k] = v
    return write(p.perf / "contracts" / f"{n:03d}.json", c)


class TestContractFlags(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def check(self, path):
        r = perfctl(self.p.perf, "contract", "check", str(path), check=False)
        return r.returncode, json.loads(r.stdout) if r.stdout.strip().startswith("{") else r.stdout

    def test_shape_coverage(self):
        c = kernel_contract(self.p)
        self.assertEqual(self.check(c)[0], 0)  # flag off: nothing changes
        with flag_env(shape_coverage="warn"):
            code, res = self.check(c)
            self.assertEqual(code, 0)
            self.assertIn("shape coverage", res["warnings"][0])
        with flag_env(shape_coverage="block"):
            code, res = self.check(c)
            self.assertEqual(code, 2)
            self.assertTrue(any("tagged \"max\"" in e for e in res["errors"]))
            ok = kernel_contract(self.p, correctness={"shapes": [
                {"desc": "benchmark: M=2048 K=1048576"}, {"desc": "max_seq_len 4096", "tags": ["max"]},
                {"desc": "K=1000003", "tags": ["irregular"]}]})
            self.assertEqual(self.check(ok)[0], 0)

    def test_shape_coverage_leaves_other_layers_alone(self):
        with flag_env(shape_coverage="block"):
            self.assertEqual(self.check(self.p.contract(1))[0], 0)

    def test_ncu_label(self):
        (self.p.perf / "profiles").mkdir(exist_ok=True)
        (self.p.perf / "profiles/001-ncu.csv").write_text((FIX / "details-memory.csv").read_text())
        with flag_env(ncu_label="check"):
            code, res = self.check(kernel_contract(self.p))
            self.assertEqual(code, 2)
            self.assertIn("bottleneck.ncu_csv", res["errors"][0])
            c = kernel_contract(self.p)
            doc = json.loads(c.read_text())
            doc["bottleneck"]["ncu_csv"] = "profiles/001-ncu.csv"
            write(c, doc)
            self.assertEqual(self.check(c)[0], 0)
            doc["bottleneck"]["regime"] = "compute_bound"
            write(c, doc)
            code, res = self.check(c)
            self.assertEqual(code, 2)
            self.assertIn("counters for matvec_kernel say memory_bound", res["errors"][0])
        with flag_env(ncu_label="warn"):
            code, res = self.check(c)
            self.assertEqual(code, 0)
            self.assertIn("memory_bound", res["warnings"][0])


class TestDeadEnds(unittest.TestCase):
    """A change rejected in one mission is a known dead end for the next mission in the same environment."""

    def setUp(self):
        self.store = Project()
        self.addCleanup(self.store.cleanup)
        env = mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(self.store.dir / "mem")})
        env.start()
        self.addCleanup(env.stop)
        first = self.mission_with_reject()
        perfctl(first.perf, "memory", "promote")
        self.next = Project()
        self.addCleanup(self.next.cleanup)

    def mission_with_reject(self):
        p = Project()
        self.addCleanup(p.cleanup)
        recipe = write(p.perf / "recipes/main.json", {
            "device": "cpu", "limits": {"memory_gb": 0.2}, "outcome_metric": "step_time_ms",
            "command": [sys.executable, "-c", "print(open('rows.jsonl').read())"], "cwd": str(p.dir),
            "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}, "mechanism": {"link_bw_gbs": "bw"}}})
        h = json.loads(perfctl(p.perf, "recipe-hash", str(recipe)).stdout)["recipe_hash"]

        def cap(name, values, bw):
            (p.dir / "rows.jsonl").write_text("".join(json.dumps({"t": v, "bw": bw, "mem": 70}) + "\n" for v in values))
            out = p.perf / f"runs/{name}.json"
            perfctl(p.perf, "capture", "--recipe", str(recipe), "--out", str(out))
            return out
        perfctl(p.perf, "baseline", "set", "--run", str(cap("base", FLAT, 60)))
        c = p.contract(1, key="nccl.algo=tree", recipe=h)
        perfctl(p.perf, "verdict", "--contract", str(c), "--before", str(cap("001-before", FLAT, 60)),
                "--after", str(cap("001-after", FLAT, 60)))
        return p

    def check(self, path):
        r = perfctl(self.next.perf, "contract", "check", str(path), check=False)
        return r.returncode, json.loads(r.stdout)

    def test_off_by_default(self):
        self.assertEqual(self.check(self.next.contract(1))[0], 0)

    def test_warn_and_block(self):
        c = self.next.contract(1)
        with flag_env(dead_ends="warn"):
            code, res = self.check(c)
            self.assertEqual(code, 0)
            self.assertIn("dead end: 'nccl.algo=tree'", res["warnings"][0])
        with flag_env(dead_ends="block"):
            code, res = self.check(c)
            self.assertEqual(code, 2)
            self.assertIn("revisit_reason", res["errors"][-1])
            self.assertEqual(self.check(self.next.contract(1, key="NCCL.algo = Tree"))[0], 2)  # respelling does not revive it
            self.assertEqual(self.check(self.next.contract(1, key="nccl.algo=ring"))[0], 0)

    def test_revisit_reason_is_recorded(self):
        c = self.next.contract(1)
        doc = json.loads(c.read_text())
        doc["change"]["revisit_reason"] = "the model is now twice as wide, so the message size doubled"
        write(c, doc)
        with flag_env(dead_ends="block"):
            code, res = self.check(c)
            self.assertEqual(code, 0)
            self.assertIn("Revisited on purpose", res["warnings"][0])

    def test_other_environment_is_not_a_dead_end(self):
        write(self.next.perf / "workload.json", {"hardware": "8xH100", "driver": "570", "cuda": "12.6", "gpus": 8, "nodes": 2})
        with flag_env(dead_ends="block"):
            self.assertEqual(self.check(self.next.contract(1))[0], 0)

    def test_listing_and_next_step(self):
        res = json.loads(perfctl(self.next.perf, "memory", "dead-ends").stdout)
        self.assertEqual([d["change_key"] for d in res["dead_ends"]], ["nccl.algo=tree"])
        self.assertIn("hardware", res["dead_ends"][0]["same_on"])


if __name__ == "__main__":
    unittest.main()
