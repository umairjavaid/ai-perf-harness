"""Edge devices (Jetson over ssh, Android over adb) and AMD GPUs, from recorded output. Not yet validated on real
devices or AMD GPUs."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from aiperf import guard, hwprobe, livecheck, platforms, preflight, profiler, recipes, roster  # noqa: E402
from aiperf.platforms import amd_local, edge_remote  # noqa: E402
from aiperf.state import Mission  # noqa: E402
from helpers import Project, perfctl, write  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "platforms"


def runner(folder, answers):
    calls = []

    def run(argv, timeout=None):
        calls.append(argv)
        joined = " ".join(argv)
        for needle, file in answers:
            if needle in joined:
                return (FIX / folder / file).read_text()
        return None
    run.calls = calls
    return run


JETSON = [("tegrastats", "tegrastats.txt"), ("nv_tegra_release", "nv_tegra_release.txt"), ("nvpmodel", "nvpmodel.txt")]
ANDROID = [("thermalservice", "thermal.txt"), ("dumpsys battery", "battery.txt")]


class JetsonTest(unittest.TestCase):
    def setUp(self):
        self.run = runner("edge-remote", JETSON)
        self.p = platforms.get("edge-remote", runner=self.run, cfg={"device": "jetson", "target": "me@jetson"})

    def test_reads_over_ssh_read_only(self):
        inv = self.p.inventory()
        self.assertTrue(inv["usable"])
        self.assertIn("R35", inv["l4t"])
        self.assertEqual(inv["power_mode"], "NV Power Mode: MODE_15W")
        self.assertTrue(all(c[0] == "ssh" and "me@jetson" in c for c in self.run.calls))
        self.assertFalse(any("-m" in " ".join(c).split() for c in self.run.calls))  # nvpmodel -q only, never -m

    def test_telemetry_from_the_last_tegrastats_line(self):
        row = self.p.telemetry()[0]
        self.assertEqual(row["util_pct"], 97.0)
        self.assertEqual(row["temp_c"], 55.3)
        self.assertAlmostEqual(row["power_w"], 9.8)
        self.assertEqual(row["used_mib"], 2400.0)

    def test_remote_command_and_thermal_guard(self):
        self.assertEqual(self.p.remote_argv(["./bench", "--n", "5"])[:4], ["ssh", "-o", "BatchMode=yes", "-tt"])
        b = guard.budget(None, 0.5)
        b.update(platform="edge-remote", edge={"device": "jetson", "target": "me@jetson"}, max_gpu_temp_c=50.0, gpu_throttle_temp_c=45.0)
        b["vram"] = self.p.guard_limits({}, 0)
        w = guard.Watchdog(type("P", (), {"pid": 1, "poll": lambda s: None})(), b)
        w.platform = self.p
        w._vram_at = 0
        why = w.check_vram()
        self.assertIn("55 C", why)  # 55.3 C on the device is above the 50 C limit: the run is stopped


class AndroidTest(unittest.TestCase):
    def test_android_temperature_from_the_current_hal_section(self):
        p = platforms.get("edge-remote", runner=runner("edge-remote", ANDROID), cfg={"device": "android", "target": "R5CT"})
        row = p.telemetry()[0]
        self.assertEqual(row["temp_c"], 41.0)  # GPU, not the 99 C cached value
        self.assertEqual(p.remote_argv(["ls"])[:4], ["adb", "-s", "R5CT", "shell"])
        self.assertEqual(edge_remote.parse_android_battery((FIX / "edge-remote/battery.txt").read_text())["temp_c"], 31.2)


class EdgeProfilersTest(unittest.TestCase):
    def test_trtexec_layers(self):
        t = profiler.trtexec_profile_top(FIX / "edge-remote/trtexec-profile.json")
        self.assertEqual(t["self"][0]["frame"], "attn_block_0")
        self.assertEqual(t["per"], "inference")

    def test_tflite_ops(self):
        t = profiler.tflite_op_profile_top(FIX / "edge-remote/tflite-ops.txt")
        self.assertEqual([r["frame"] for r in t["self"]], ["CONV_2D", "DEPTHWISE_CONV_2D", "ADD"])

    def test_recipe_kinds_for_edge(self):
        r = recipes.build("trtexec", hwprobe.probe())
        self.assertEqual(r["device"], "edge")
        self.assertEqual(r["parse"]["format"], "regex")


class EdgeSafetyTest(unittest.TestCase):
    def test_flashing_is_never_allowed_even_with_an_approval(self):
        p = Project()
        perfctl(p.perf, "approve", "--iteration", "1", "--command", "sudo ./flash.sh jetson-orin-nano-devkit internal", "--by", "human",
                "--rollback", "none")
        for c in ("sudo ./flash.sh jetson-orin-nano-devkit internal", "fastboot flash boot boot.img", "adb reboot bootloader"):
            self.assertFalse(livecheck.decide(c, Mission(p.perf))["allow"], c)

    def test_power_modes_and_installs_need_an_approval(self):
        p = Project()
        for c in ("nvpmodel -m 0", "jetson_clocks", "adb -s R5CT install app.apk", "adb shell settings put global window_animation_scale 0"):
            self.assertFalse(livecheck.decide(c, Mission(p.perf))["allow"], c)
        perfctl(p.perf, "approve", "--iteration", "1", "--command", "nvpmodel -m 0", "--by", "human", "--rollback", "nvpmodel -m 2")
        self.assertTrue(livecheck.decide("nvpmodel -m 0", Mission(p.perf))["allow"])
        self.assertTrue(livecheck.decide("jetson_clocks --show", Mission(p.perf))["allow"])

    def test_sandbox_host_does_not_cover_a_device(self):
        p = Project()
        perfctl(p.perf, "sandbox", "--by", "human", "--host", "on")
        self.assertFalse(livecheck.decide("nvpmodel -m 0", Mission(p.perf))["allow"])


class EdgeMissionTest(unittest.TestCase):
    def test_edge_recipe_needs_the_edge_inventory(self):
        p = Project()
        write(p.perf / "workload.json", {"platform": "edge-remote", "edge": {"device": "jetson", "target": "me@jetson", "max_temp_c": 80}})
        r = preflight.check(Mission(p.perf), {"device": "edge", "limits": {"memory_gb": 0.5}, "command": ["./bench"]})
        self.assertTrue(any("inventory --edge" in f for f in r["failures"]), r["failures"])
        self.assertFalse(any("not found" in f for f in r["failures"]))  # the command lives on the device
        write(p.perf / "inventory/edge.json", {"usable": True, "device": "jetson", "devices": [{"index": 0}]})
        r = preflight.check(Mission(p.perf), {"device": "edge", "limits": {"memory_gb": 0.5}, "command": ["./bench"]})
        self.assertTrue(r["ok"], r["failures"])
        self.assertEqual(r["budget"]["platform"], "edge-remote")
        self.assertEqual(r["budget"]["max_gpu_temp_c"], 80.0)


AMD_INV = {"accelerator": {"status": "usable", "kind": "amd", "count": 2, "summary": "AMD ROCm GPU(s)"},
           "amd": {"usable": True, "gpus": [{"card": "card0"}, {"card": "card1"}]}}


class AmdTest(unittest.TestCase):
    def setUp(self):
        self.p = platforms.get("amd-local", runner=runner("amd-local", [("--showpids", "pids.json"), ("--showuse", "telemetry.json"),
                                                                         ("rocm-smi", "product.json")]))

    def test_detected_and_read(self):
        self.assertEqual(platforms.detect(AMD_INV), "amd-local")
        inv = self.p.inventory()
        self.assertEqual([d["name"] for d in inv["devices"]], ["AMD Instinct MI300X"] * 2)
        self.assertAlmostEqual(inv["devices"][0]["memory_total_mib"], 206141652992 / 1024 ** 2)

    def test_telemetry_prefers_junction_temperature(self):
        row = self.p.telemetry()[1]
        self.assertEqual((row["util_pct"], row["temp_c"], row["power_w"]), (98.0, 78.0, 655.0))
        self.assertEqual(self.p.compute_pids(), {3829, 3830})

    def test_vram_budget_from_rocm_smi(self):
        v = self.p.guard_limits(AMD_INV, 1)
        self.assertAlmostEqual(v["used_gb"], 52613349376 / 1024 ** 3, places=1)

    def test_rocprof_stats(self):
        t = profiler.rocprof_stats_csv((FIX / "amd-local/kernel_stats.csv").read_text())
        self.assertTrue(t["self"][0]["frame"].startswith("Cijk_"))
        self.assertEqual(t["samples"], 124000000)

    def test_roster_on_amd(self):
        p = Project()
        write(p.perf / "inventory" / "hardware.json", dict(hwprobe.probe(), **AMD_INV))
        res = roster.applicable(Mission(p.perf))
        yes = {a["id"] for a in res["applicable"]}
        self.assertIn("amd_gpu", res["facts"]["has"])
        self.assertIn("kernel-optimizer", yes)
        self.assertNotIn("gpu-driver-runtime", yes)


if __name__ == "__main__":
    unittest.main()
