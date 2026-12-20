"""TPU and JAX / PyTorch-XLA support, from recorded output (no TPU needed). Not yet validated on a real TPU."""
import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from aiperf import hwprobe, livecheck, platforms, preflight, profiler, recipes, roster  # noqa: E402
from aiperf.platforms import tpu_vm  # noqa: E402
from aiperf.state import Mission  # noqa: E402
from helpers import Project, perfctl, write  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "platforms" / "tpu-vm"
TPU_INV = {"accelerator": {"status": "usable", "kind": "tpu", "count": 4, "summary": "TPU v6e chip x4"},
           "tpu": {"usable": True, "devices": [{"index": i, "name": "TPU v6e chip", "memory_total_mib": 32000.0} for i in range(4)]}}


def runner(answers):
    def run(argv, timeout=None):
        joined = " ".join(argv)
        for needle, file in answers:
            if needle in joined:
                return (FIX / file).read_text()
        return None
    return run


class TpuInfoTest(unittest.TestCase):
    def test_parses_chips_and_runtime(self):
        info = tpu_vm.parse_tpu_info((FIX / "tpu-info.txt").read_text())
        self.assertEqual(len(info["chips"]), 4)
        self.assertEqual(info["chips"][0]["pid"], 51234)
        self.assertIsNone(info["chips"][2]["pid"])
        self.assertEqual(len(info["runtime"]), 4)  # the TensorCore table is not read as runtime rows
        self.assertAlmostEqual(info["runtime"][0]["used_mib"], 18.25 * 1024)
        self.assertEqual(info["runtime"][1]["util_pct"], 86.9)

    def test_adapter_reads_tpu_info(self):
        p = platforms.get("tpu-vm", runner=runner([("tpu-info", "tpu-info.txt")]))
        inv = p.inventory()
        self.assertTrue(inv["usable"])
        self.assertEqual(inv["source"], "tpu-info")
        self.assertEqual(p.compute_pids(), {51234})
        self.assertIsNone(p.telemetry()[0]["temp_c"])

    def test_falls_back_to_the_jax_device_list(self):
        p = platforms.get("tpu-vm", runner=runner([("jax.devices", "jax-devices.json")]))
        inv = p.inventory()
        self.assertEqual(inv["source"], "jax")
        self.assertEqual([d["index"] for d in inv["devices"]], [0, 1])
        self.assertEqual(inv["devices"][0]["memory_total_mib"], 16 * 1024)  # v5e: 16 GiB HBM per chip
        self.assertEqual(inv["jax"]["backend"], "tpu")

    def test_cpu_only_jax_is_not_a_tpu(self):
        def run(argv, timeout=None):
            if "jax.devices" in " ".join(argv):
                return json.dumps({"backend": "cpu", "version": "0.4", "devices": [{"id": 0, "kind": "cpu", "platform": "cpu"}]})
            return None
        self.assertFalse(platforms.get("tpu-vm", runner=run).inventory()["usable"])

    def test_hints(self):
        empty = Path(self.id().replace(".", "_"))
        self.assertTrue(tpu_vm.hints({"TPU_ACCELERATOR_TYPE": "v6e-8"}, dev=empty))
        with mock.patch.object(tpu_vm.shutil, "which", return_value=None):
            self.assertFalse(tpu_vm.hints({}, dev=empty))

    def test_accelerator_status_and_detection(self):
        st = hwprobe.accelerator_status({"tpu": TPU_INV["tpu"]})
        self.assertEqual((st["status"], st["kind"], st["count"]), ("usable", "tpu", 4))
        self.assertEqual(platforms.detect(TPU_INV), "tpu-vm")

    def test_hbm_budget_without_live_numbers_uses_the_chip_size(self):
        p = platforms.get("tpu-vm", runner=lambda argv, timeout=None: None)
        v = p.guard_limits(TPU_INV, 1)
        self.assertEqual(v["gpu_index"], 1)
        self.assertFalse(v["drives_display"])
        self.assertAlmostEqual(v["vram_cap_gb"], 32000 / 1024 - 0.3, places=1)


class ProfilerTest(unittest.TestCase):
    def test_xla_trace_device_ops_copies_and_host_runtime(self):
        top = profiler.xla_trace_top(FIX / "train.trace.json.gz")
        self.assertEqual(top["unit"], "ns")
        self.assertEqual(top["self"][0]["frame"], "fusion.12")
        self.assertEqual(top["samples"], (600 + 250 + 100) * 1000)  # copies are not compute
        self.assertEqual(top["memcpy"][0]["frame"], "copy-start.2")
        self.assertEqual([r["frame"] for r in top["cuda_api"]], ["PjitFunction(train_step)"])  # python_loop is not runtime

    def test_gpu_kernel_top_reads_an_xla_trace(self):
        self.assertEqual(profiler.gpu_kernel_top(FIX / "train.trace.json.gz")["device"], "tpu")
        self.assertEqual(profiler.top_path(Path("p/001-before.trace.json.gz")), Path("p/001-before.top.json"))

    def test_torch_xla_metrics(self):
        top = profiler.torch_xla_metrics_top(FIX / "metrics-report.txt")
        self.assertEqual(top["compiles"], 37)
        self.assertEqual(top["cpu_fallback_ops"], 440)
        self.assertAlmostEqual(top["metrics"]["CompileTime"]["accumulator_ms"], 62553.521, places=2)
        self.assertEqual(top["unit"], "count")


class PerfctlTpuTest(unittest.TestCase):
    def test_xla_metrics_profile_gives_a_count_mechanism(self):
        p = Project()
        src = FIX / "metrics-report.txt"
        out = p.perf / "profiles" / "001-before-xla-metrics.txt"
        cmd = [sys.executable, "-c", f"import shutil; shutil.copy({str(src)!r}, {str(out)!r})"]
        r = perfctl(p.perf, "profile", "--iteration", "1", "--phase", "before", "--tool", "torch-xla-metrics", "--memory-gb", "0.5",
                    "--device", "cpu", "--out", str(out), "--", *cmd)
        self.assertIn("top_json", r.stdout)
        write(p.perf / "runs" / "001-before.json", {"recipe_hash": "r", "outcome": {"metric": "step_time_ms", "values": [1, 1, 1]}})
        r = perfctl(p.perf, "mechanism", "--run", str(p.perf / "runs" / "001-before.json"), "--name", "compiles", "--iteration", "1",
                    "--phase", "before", "--frame", "CompileTime", "--count")
        self.assertEqual(json.loads(r.stdout)["mechanism"]["compiles"], 37.0)

    def test_jax_profile_directory_registers_the_trace(self):
        p = Project()
        out_dir = p.perf / "profiles" / "001-before-jax"
        src = FIX / "train.trace.json.gz"
        code = (f"import os, shutil; d = os.path.join({str(out_dir)!r}, 'plugins', 'profile', 'run1'); os.makedirs(d, exist_ok=True); "
                f"shutil.copy({str(src)!r}, os.path.join(d, 'host.trace.json.gz'))")
        r = perfctl(p.perf, "profile", "--iteration", "1", "--phase", "before", "--tool", "jax-profiler", "--memory-gb", "0.5",
                    "--device", "cpu", "--out", str(out_dir) + "/", "--", sys.executable, "-c", code)
        res = json.loads(r.stdout)
        self.assertTrue(res["ok"])
        self.assertTrue(res["file"].endswith("host.trace.json.gz"))
        self.assertEqual(res["top_self"][0]["frame"], "fusion.12")


class PreflightTpuTest(unittest.TestCase):
    def check(self, inv, device, limits=None):
        p = Project()
        full = dict(hwprobe.probe(), **inv)
        write(p.perf / "inventory" / "hardware.json", full)
        with mock.patch.object(platforms.TpuVm, "memory", return_value=[]):
            return preflight.check(Mission(p.perf), {"device": device, "limits": dict({"memory_gb": 0.5}, **(limits or {})),
                                                     "command": ["python3"]})

    def test_tpu_recipe_on_a_tpu_host(self):
        r = self.check(TPU_INV, "tpu", {"vram_gb": 12})
        self.assertTrue(r["ok"], r["failures"])
        self.assertEqual(r["budget"]["platform"], "tpu-vm")
        self.assertEqual(r["budget"]["vram"]["vram_cap_gb"], 12.0)

    def test_tpu_recipe_must_declare_hbm(self):
        r = self.check(TPU_INV, "tpu")
        self.assertTrue(any("TPU recipe must declare limits.vram_gb" in f for f in r["failures"]), r["failures"])

    def test_gpu_recipe_on_a_tpu_host_is_refused(self):
        r = self.check(TPU_INV, "gpu", {"vram_gb": 4})
        self.assertTrue(any("accelerator is a TPU" in f for f in r["failures"]), r["failures"])

    def test_tpu_recipe_without_a_tpu_is_refused(self):
        r = self.check({"accelerator": {"status": "none", "kind": "cpu", "count": 0}}, "tpu", {"vram_gb": 4})
        self.assertTrue(any("needs a TPU" in f for f in r["failures"]), r["failures"])

    def test_recipe_init_on_a_tpu_host(self):
        with mock.patch.object(platforms.TpuVm, "memory", return_value=[]):
            r = recipes.build("jax", dict(hwprobe.probe(), **TPU_INV))
        self.assertEqual(r["device"], "tpu")
        self.assertLessEqual(r["limits"]["vram_gb"], 12)
        self.assertEqual(r["parse"]["outcome"], "step_time_ms")


class GateAndRosterTest(unittest.TestCase):
    def test_tpu_vm_changes_are_live(self):
        self.assertEqual(livecheck.classify("gcloud compute tpus tpu-vm delete t --zone z")["class"], "live")
        self.assertEqual(livecheck.classify("gcloud compute tpus tpu-vm ssh t --command 'python3 start.py'")["class"],
                         "observe_or_sandbox")

    def test_kernel_optimizer_applies_on_tpu_but_cuda_only_agents_do_not(self):
        p = Project()
        write(p.perf / "inventory" / "hardware.json", dict(hwprobe.probe(), **TPU_INV))
        res = roster.applicable(Mission(p.perf))
        yes = {a["id"] for a in res["applicable"]}
        self.assertIn("tpu", res["facts"]["has"])
        self.assertIn("kernel-optimizer", yes)
        self.assertNotIn("gpu-driver-runtime", yes)
        self.assertNotIn("kernel-analyst", yes)


if __name__ == "__main__":
    unittest.main()
