"""Hardware inventory, preflight, resource guard and the heavy/system gates."""
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, Project, hook, perfctl, write

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import guard, hwprobe, preflight  # noqa: E402
from aiperf.state import Mission  # noqa: E402

NOUVEAU_LAPTOP = {
    "pci_accelerators": [
        {"pci": "0000:00:02.0", "vendor": "Intel", "class": "0x0300", "driver": "i915", "boot_vga": True},
        {"pci": "0000:01:00.0", "vendor": "NVIDIA", "class": "0x0300", "driver": "nouveau", "boot_vga": False,
         "link_width": 8, "link_width_max": 16}],
    "nvidia": {"usable": False, "gpus": []},
    "display": {"graphical_session": True}, "memory": {"total_gb": 30, "available_gb": 25, "swap_total_gb": 2},
    "cpu": {"governor": "powersave"}, "numa": {"count": 1}, "storage": {"filesystems": []}, "host": {}}


class InventoryTest(unittest.TestCase):
    def test_probe_runs_here_and_has_every_section(self):
        inv = hwprobe.probe()
        for k in ("host", "cpu", "numa", "memory", "pci_accelerators", "nvidia", "display", "storage", "network",
                  "software", "accelerator", "findings"):
            self.assertIn(k, inv)
        self.assertGreater(inv["cpu"]["logical_cpus"], 0)
        self.assertTrue(inv["host"]["boot_id"])

    def test_gpu_on_nouveau_is_present_but_unusable_and_blocks(self):
        acc = hwprobe.accelerator_status(NOUVEAU_LAPTOP)
        self.assertEqual(acc["status"], "present_unusable")
        self.assertIn("nouveau", acc["summary"])
        codes = {f["code"]: f["severity"] for f in hwprobe.findings(dict(NOUVEAU_LAPTOP, accelerator=acc))}
        self.assertEqual(codes["GPU_PRESENT_UNUSABLE"], "block")
        self.assertIn("SHARED_DESKTOP", codes)
        self.assertIn("SWAP_THRASH_RISK", codes)
        self.assertIn("PCIE_LINK_DEGRADED", codes)

    def test_integrated_graphics_alone_is_cpu_only(self):
        inv = dict(NOUVEAU_LAPTOP, pci_accelerators=NOUVEAU_LAPTOP["pci_accelerators"][:1])
        self.assertEqual(hwprobe.accelerator_status(inv)["status"], "none")

    def test_usable_nvidia(self):
        inv = dict(NOUVEAU_LAPTOP, nvidia={"usable": True, "gpus": [{"name": "RTX 4070"}]})
        self.assertEqual(hwprobe.accelerator_status(inv)["status"], "usable")

    def test_perfctl_inventory_writes_file(self):
        p = Project()
        self.assertTrue((p.perf / "inventory" / "hardware.json").exists())
        r = perfctl(p.perf, "inventory", check=False)
        self.assertIn("accel", r.stdout)


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.m = Mission(self.p.perf)
        self.recipe = {"device": "cpu", "limits": {"memory_gb": 0.5}, "command": ["python3", "-c", "print(1)"]}

    def test_ok(self):
        r = preflight.check(self.m, self.recipe)
        self.assertTrue(r["ok"], r["failures"])

    def test_requires_device_and_memory(self):
        r = preflight.check(self.m, {"command": ["python3"]})
        self.assertFalse(r["ok"])
        self.assertTrue(any("device" in f for f in r["failures"]))
        self.assertTrue(any("memory_gb" in f for f in r["failures"]))

    def test_memory_over_budget_refused(self):
        r = preflight.check(self.m, dict(self.recipe, limits={"memory_gb": 10000}))
        self.assertFalse(r["ok"])
        self.assertTrue(any("can be used safely" in f for f in r["failures"]))

    def test_missing_or_stale_inventory_refused(self):
        (self.p.perf / "inventory" / "hardware.json").unlink()
        self.assertTrue(any("inventory" in f for f in preflight.check(self.m, self.recipe)["failures"]))
        inv = hwprobe.probe()
        inv["host"]["boot_id"] = "old-boot"
        write(self.p.perf / "inventory" / "hardware.json", inv)
        self.assertTrue(any("previous boot" in f for f in preflight.check(self.m, self.recipe)["failures"]))

    def test_gpu_present_unusable_blocks_until_human_fallback(self):
        inv = hwprobe.probe()
        inv["accelerator"] = hwprobe.accelerator_status(NOUVEAU_LAPTOP)
        write(self.p.perf / "inventory" / "hardware.json", inv)
        r = preflight.check(self.m, self.recipe)
        self.assertFalse(r["ok"])
        self.assertTrue(any("nouveau" in f for f in r["failures"]))
        perfctl(self.p.perf, "approve-fallback", "--by", "umair", "--reason", "driver later")
        r = preflight.check(self.m, self.recipe)
        self.assertTrue(r["ok"], r["failures"])
        self.assertTrue(any("approved by umair" in w for w in r["warnings"]))

    def test_gpu_recipe_without_gpu_refused(self):
        r = preflight.check(self.m, dict(self.recipe, device="gpu"))
        if hwprobe.probe()["accelerator"]["status"] != "usable":
            self.assertFalse(r["ok"])

    def test_port_in_use_refused(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen()
        try:
            r = preflight.check(self.m, dict(self.recipe, ports=[s.getsockname()[1]]))
            self.assertTrue(any("already in use" in f for f in r["failures"]))
        finally:
            s.close()

    def test_capture_refuses_on_preflight(self):
        rp = write(self.p.perf / "recipes" / "x.json", {"command": ["python3", "-c", "print('{\"step_time_ms\": 1}')"],
                                                         "outcome_metric": "step_time_ms", "parse": {"outcome": "step_time_ms"}})
        r = perfctl(self.p.perf, "capture", "--recipe", str(rp), "--out", str(self.p.perf / "runs/x.json"), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("preflight refused", r.stderr)


class GuardTest(unittest.TestCase):
    def test_kills_a_job_that_overruns_its_cap(self):
        b = guard.budget(None, 0.15)
        hog = "import time\nx=[]\nfor i in range(60):\n    x.append(bytearray(32*1024*1024)); time.sleep(0.05)\ntime.sleep(5)"
        t0 = time.time()
        r = guard.run([sys.executable, "-c", hog], b, timeout=60)
        self.assertTrue(r["guard"]["killed"], r)
        self.assertIn("exceeded its cap", r["guard"]["reason"])
        self.assertLess(time.time() - t0, 30)

    def test_kills_children_too(self):
        b = guard.budget(None, 0.15)
        child = "import time\nx=[bytearray(32*1024*1024) for _ in range(20)]\ntime.sleep(30)"
        parent = f"import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c',{child!r}])\ntime.sleep(30)"
        r = guard.run([sys.executable, "-c", parent], b, timeout=60)
        self.assertTrue(r["guard"]["killed"], r)

    def test_job_stopped_by_systemd_is_reported_as_killed(self):
        job = [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"]
        b = guard.budget(None, 0.5)
        popen = guard.subprocess.Popen
        with mock.patch.object(guard, "wrap_command", lambda cmd, b: ["systemd-run", *cmd]), \
                mock.patch.object(guard.subprocess, "Popen", side_effect=lambda full, **kw: popen(full[1:], **kw)):
            r = guard.run(job, b, timeout=30)["guard"]
        self.assertTrue(r["killed"])
        self.assertIn("memory cap", r["reason"])

    def test_reads_kernel_oom_kills(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "memory.events").write_text("low 0\nmax 12\noom 1\noom_kill 2\noom_group_kill 0\n")
            self.assertEqual(guard.oom_kills(Path(t)), 2)
        self.assertEqual(guard.oom_kills(Path("/nonexistent")), 0)
        self.assertEqual(guard.oom_kills(None), 0)

    def test_normal_job_passes_and_reports_peak(self):
        b = guard.budget(None, 1.0)
        r = guard.run([sys.executable, "-c", "x=bytearray(50*1024*1024); print('ok')"], b, timeout=60)
        self.assertEqual(r["returncode"], 0)
        self.assertFalse(r["guard"]["killed"])
        self.assertIn("ok", r["stdout"])

    def test_cpu_affinity_leaves_cores_free(self):
        b = guard.budget({"display": {"graphical_session": True}, "host": {}})
        import os
        if len(os.sched_getaffinity(0)) > 2:
            self.assertGreaterEqual(len(b["reserved_cpus"]), 2)
        self.assertGreaterEqual(b["reserve_gb"], 6)

    def test_perfctl_guard_requires_memory_estimate(self):
        r = perfctl("/nonexistent/.perf", "guard", "--", sys.executable, "-c", "print(1)", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--memory-gb", r.stderr)
        r = perfctl("/nonexistent/.perf", "guard", "--memory-gb", "0.5", "--", sys.executable, "-c", "print(1)", check=False)
        self.assertEqual(r.returncode, 0, r.stderr)


class GateTest(unittest.TestCase):
    def bash(self, cmd, cwd="/tmp", env=None):
        return hook("pre_bash.py", {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd}, env)

    def test_unguarded_model_server_blocked_even_without_mission(self):
        r = self.bash("vllm serve Qwen/Qwen2.5-Coder-1.5B-Instruct --port 8000")
        self.assertEqual(r.returncode, 2)
        self.assertIn("resource gate", r.stderr)
        self.assertEqual(self.bash("python3 serve_bench.py --serve serve.json").returncode, 2)
        self.assertEqual(self.bash("nohup perfctl guard --memory-gb 8 -- vllm serve x &").returncode, 2)

    def test_guarded_server_allowed(self):
        self.assertEqual(self.bash("python3 scripts/perfctl.py guard --memory-gb 8 -- vllm serve x").returncode, 0)
        self.assertEqual(self.bash("perfctl capture --recipe .perf/recipes/serve.json --out .perf/runs/b.json").returncode, 0)

    def test_guard_covers_only_its_own_command(self):
        for c in ("perfctl guard --memory-gb 1 -- true; vllm serve x", "vllm serve x # perfctl guard", "ls\nvllm serve x",
                  "bash -c 'perfctl guard --memory-gb 1 -- true; vllm serve x'"):
            self.assertEqual(self.bash(c).returncode, 2, c)
        for c in ("cd bench && python3 /opt/h/scripts/perfctl.py --perf-dir .perf guard --memory-gb 8 -- bash -c 'cd m && vllm serve x'",
                  "CUDA_VISIBLE_DEVICES=0 perfctl guard --memory-gb 8 -- vllm serve x 2>&1 | tail -5"):
            self.assertEqual(self.bash(c).returncode, 0, c)

    def test_heavy_gate_can_be_turned_off(self):
        self.assertEqual(self.bash("vllm serve x", env={"AIPERF_HEAVY_GATE": "off"}).returncode, 0)

    def test_sudo_driver_reboot_blocked_without_mission(self):
        for c in ("sudo ubuntu-drivers install", "reboot", "sudo modprobe nvidia", "apt-get install -y nvidia-driver-550",
                  "perfctl approve-fallback --by me --reason x"):
            self.assertEqual(self.bash(c).returncode, 2, c)
        for c in ("grep reboot /var/log/syslog", "echo shutdown", "pip install vllm", "lspci -nn"):
            self.assertEqual(self.bash(c).returncode, 0, c)

    def test_inventory_file_protected(self):
        p = Project()
        r = hook("pre_edit.py", {"tool_name": "Write", "tool_input": {"file_path": str(p.perf / "inventory" / "hardware.json")},
                                 "cwd": str(p.dir)})
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
