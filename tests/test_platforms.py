"""Platform adapter conformance: every registered adapter passes the same tests from recorded output, no hardware.

Each adapter has a folder in tests/fixtures/platforms/<name>/ and an entry in FIXTURES below that says which recorded
file answers which probe command. A new adapter without fixtures fails `test_every_adapter_has_fixtures`.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import guard, hwprobe, platforms  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "platforms"

# adapter -> [(substring every matching argv contains, fixture file)], first match wins
FIXTURES = {
    "nvidia-local": [("--query-compute-apps", "pids.txt"), ("utilization.gpu", "telemetry.csv"),
                     ("--query-gpu=index,memory.total,memory.used", "memory.csv"), ("--query-gpu=", "query-gpu.csv"),
                     ("topo", "topo.txt"), ("nvlink", "nvlink.txt"), ("nvidia-smi", "smi.txt")],
    "tpu-vm": [("tpu-info", "tpu-info.txt")],
    "cluster": [],  # driven through its launcher; tests/test_cluster.py runs it on fake local nodes
    "amd-local": [("--showpids", "pids.json"), ("--showuse", "telemetry.json"), ("rocm-smi", "product.json")],
    "edge-remote": [],  # needs a declared device; tests/test_edge_amd.py drives it from recorded tegrastats and dumpsys
    "cpu-local": [],
}


def recorded(name):
    """A runner that answers probe commands from the adapter's recorded fixtures, and None (missing tool) otherwise."""
    calls = []

    def run(argv, timeout=None):
        calls.append(list(argv))
        joined = " ".join(argv)
        for needle, file in FIXTURES[name]:
            if needle in joined:
                return (FIX / name / file).read_text()
        return None
    run.calls = calls
    return run


def missing(argv, timeout=None):
    return None


class ConformanceTest(unittest.TestCase):
    def adapters(self):
        return [(n, platforms.get(n, runner=recorded(n))) for n in platforms.names()]

    def test_every_adapter_has_fixtures(self):
        self.assertEqual(sorted(FIXTURES), sorted(platforms.names()))

    def test_inventory_shape(self):
        for name, p in self.adapters():
            with self.subTest(name):
                inv = p.inventory()
                self.assertIsInstance(inv.get("usable"), bool)
                for d in inv["devices"]:
                    self.assertIsInstance(d["index"], int)
                    self.assertIn("name", d)
                    self.assertTrue(d["memory_total_mib"] is None or isinstance(d["memory_total_mib"], float))

    def test_telemetry_and_memory_shape(self):
        for name, p in self.adapters():
            with self.subTest(name):
                for row in p.telemetry():
                    self.assertIsInstance(row["index"], int)
                    for k in ("total_mib", "used_mib"):
                        self.assertIsInstance(row[k], float)
                    for k in ("util_pct", "temp_c", "power_w"):
                        self.assertTrue(row.get(k) is None or isinstance(row[k], float), (k, row))
                for row in p.memory():
                    self.assertEqual(set(row) >= {"index", "total_mib", "used_mib"}, True)
                self.assertTrue(all(isinstance(x, int) for x in p.compute_pids()))

    def test_missing_tools_degrade_to_empty(self):
        for name in platforms.names():
            with self.subTest(name):
                p = platforms.get(name, runner=missing)
                inv = p.inventory()
                self.assertFalse(inv["usable"])
                self.assertEqual(inv["devices"], [])
                self.assertEqual(p.telemetry(), [])
                self.assertEqual(p.memory(), [])
                self.assertEqual(p.compute_pids(), set())

    def test_describe_is_honest(self):
        for name, p in self.adapters():
            with self.subTest(name):
                d = p.describe()
                self.assertEqual(d["name"], name)
                self.assertIn(d["status"], ("implemented", "partial"))  # never "validated": that is VALIDATION.md's job
                self.assertTrue(d["evidence"])
                if p.evidence:
                    self.assertTrue(p.evidence.startswith("VALIDATION.md"))

    def test_run_goes_through_the_guard(self):
        for name, p in self.adapters():
            if p.remote:
                continue
            with self.subTest(name):
                g = p.run([sys.executable, "-c", "print(41 + 1)"], guard.budget(None, 0.5), timeout=30)
                self.assertEqual(g["returncode"], 0)
                self.assertIn("42", g["stdout"])
                self.assertFalse(g["guard"]["killed"])

    def test_profilers_are_known_tools(self):
        known = {"py-spy", "nsys", "ncu", "torch-profiler", "perf", "callgrind", "rocprof", "rocprofv3", "jax-profiler", "torch-xla-metrics",
                 "trtexec", "tflite-benchmark"}
        for name, p in self.adapters():
            with self.subTest(name):
                self.assertTrue(set(p.profilers) <= known, p.profilers)


class NvidiaLocalTest(unittest.TestCase):
    def setUp(self):
        self.p = platforms.get("nvidia-local", runner=recorded("nvidia-local"))

    def test_inventory_from_recorded_nvidia_smi(self):
        inv = self.p.inventory()
        self.assertTrue(inv["usable"])
        self.assertEqual([d["index"] for d in inv["devices"]], [0, 1])
        self.assertEqual(inv["devices"][0]["memory_total_mib"], 81559.0)
        self.assertEqual(inv["driver_cuda"], "12.6")
        self.assertIn("NV18", inv["topology"])

    def test_telemetry_keeps_na_as_none(self):
        rows = self.p.telemetry()
        self.assertEqual(rows[0]["util_pct"], 97.0)
        self.assertIsNone(rows[1]["power_w"])
        self.assertEqual(self.p.compute_pids(), {4242, 4243})

    def test_same_answer_as_the_original_code_path(self):
        run = recorded("nvidia-local")
        self.assertEqual(self.p.telemetry(), hwprobe.gpu_telemetry(run=run))
        self.assertEqual(self.p.memory(), hwprobe.gpu_memory(run=run))
        nv = hwprobe.nvidia_info(run=run)
        self.assertEqual({k: v for k, v in self.p.inventory().items() if k != "devices"}, nv)

    def test_guard_limits_match_vram_budget(self):
        inv = {"nvidia": {"usable": True, "gpus": [{"index": "0", "display_active": "Disabled"}]}, "display": {}}
        self.assertEqual(self.p.guard_limits(inv, 0), guard.vram_budget(inv, 0, self.p.memory()))


class DetectionTest(unittest.TestCase):
    def test_detects_from_content_not_a_stored_name(self):
        inv = {"platform": {"name": "cpu-local"}, "accelerator": {"status": "usable", "kind": "nvidia", "count": 1}}
        self.assertEqual(platforms.detect(inv), "nvidia-local")

    def test_cpu_only(self):
        self.assertEqual(platforms.detect({"accelerator": {"status": "none", "kind": "cpu"}}), "cpu-local")
        self.assertEqual(platforms.detect({}), "cpu-local")

    def test_unusable_nvidia_keeps_the_nvidia_path(self):
        self.assertEqual(platforms.detect({"accelerator": {"status": "present_unusable", "kind": "nvidia"}}), "nvidia-local")

    def test_unclaimed_accelerator_keeps_the_original_path(self):
        # Before an adapter exists for a vendor, the guard behaves exactly as it did before adapters.
        self.assertEqual(platforms.detect({"accelerator": {"status": "usable", "kind": "intel"}}), platforms.DEFAULT)

    def test_declared_platform_must_be_registered(self):
        self.assertEqual(platforms.detect({}, declared="no-such-platform"), "cpu-local")
        self.assertEqual(platforms.detect({}, declared="nvidia-local"), "nvidia-local")
        with self.assertRaises(KeyError):
            platforms.get("no-such-platform")

    def test_budget_without_a_platform_uses_the_original_path(self):
        self.assertEqual(platforms.get(None).name, "nvidia-local")

    def test_probe_records_the_platform(self):
        inv = hwprobe.probe()
        self.assertEqual(inv["platform"]["name"], platforms.detect(inv))


if __name__ == "__main__":
    unittest.main()
