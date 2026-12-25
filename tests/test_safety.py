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


class DesktopTest(unittest.TestCase):
    """The 6 GB reserve is for a screen someone uses on this machine, not for whoever came in over ssh."""

    def test_an_ssh_login_is_not_a_desktop(self):
        self.assertEqual(hwprobe.desktop_env({"XDG_SESSION_TYPE": "tty", "SSH_TTY": "/dev/pts/0"}), {})
        for d in ("localhost:10.0", "10.0.0.5:0"):
            self.assertEqual(hwprobe.desktop_env({"DISPLAY": d, "XDG_SESSION_TYPE": "tty"}), {})

    def test_a_local_desktop_is_still_found(self):
        for env in ({"DISPLAY": ":0"}, {"DISPLAY": "unix:1"}, {"WAYLAND_DISPLAY": "wayland-0"}, {"XDG_SESSION_TYPE": "x11"},
                    {"XDG_SESSION_TYPE": "wayland"}, {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "tty"}):
            self.assertTrue(hwprobe.desktop_env(env), env)

    def test_a_desktop_used_by_someone_else_is_found_over_ssh(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "1").write_text("UID=1000\nACTIVE=1\nTYPE=tty\nCLASS=user\n")
            self.assertEqual(hwprobe.desktop_logins(d), [])
            (Path(d) / "2").write_text("UID=1000\nACTIVE=1\nTYPE=wayland\nCLASS=user\n")
            self.assertEqual(hwprobe.desktop_logins(d), ["wayland"])
        self.assertEqual(hwprobe.desktop_logins("/nonexistent"), [])
        with mock.patch.object(hwprobe, "desktop_logins", return_value=["wayland"]):
            self.assertTrue(hwprobe.display_info()["graphical_session"])

    def test_a_small_server_can_measure_and_a_small_desktop_keeps_its_reserve(self):
        five = {"MemTotal": 5 * guard.GIB, "MemAvailable": int(4.32 * guard.GIB), "SwapTotal": 0, "SwapFree": 0}
        host = {"cgroup_limits": {}, "x": 1}
        with mock.patch.object(hwprobe, "meminfo", return_value=five), mock.patch.object(hwprobe, "host_info", return_value=host):
            server = guard.budget({"display": {"graphical_session": False}})
            self.assertEqual((server["reserve_gb"], server["memory_cap_gb"]), (2.0, 2.32))
            desk = guard.budget({"display": {"graphical_session": True}})
            self.assertEqual((desk["reserve_gb"], desk["memory_cap_gb"]), (6.0, 0.0))

    def test_a_memory_refusal_says_what_claude_can_do_alone(self):
        some, none = preflight.memory_ways(2.32), preflight.memory_ways(0.0)
        self.assertIn("without the user", some)
        self.assertIn("at most 2.32", some)
        self.assertNotIn("without the user", none)
        self.assertIn("tell the user", none)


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

    def test_a_script_outside_cwd_is_reported_with_the_folder_and_the_fix(self):
        root = self.m.root.parent
        (root / "measure.py").write_text("print('{\"seconds\": 1.0}')\n")
        path = self.m.root / "recipes" / "main.json"
        path.parent.mkdir(exist_ok=True)
        def failures(**kw):
            return " ".join(preflight.check(self.m, dict(self.recipe, **kw), path)["failures"])
        for cmd in (["python3", "measure.py"], "python3 measure.py --trials 5"):
            f = failures(command=cmd)
            self.assertIn(str(path.parent.resolve()), f)
            self.assertIn('"../.."', f)
            self.assertNotIn("not found", failures(command=cmd, cwd="../.."))
        self.assertIn("is not a folder", failures(command=["python3", "measure.py"], cwd="nowhere"))
        for cmd in (["python3", "-m", "timeit"], ["python3", "-c", "print(1)"], ["python3"]):
            self.assertNotIn("not found", failures(command=cmd))

    def test_the_recipe_in_the_help_text_runs(self):
        from aiperf import recipes
        doc = json.loads(recipes.HELP[recipes.HELP.index("{\n"):recipes.HELP.index("\n  }\n") + 4])
        self.assertIn('"cwd": "../.."', perfctl(self.m.root, "capture", "--help").stdout)
        props = json.loads((ROOT / "schemas/recipe.schema.json").read_text())["properties"]
        self.assertLessEqual(set(doc), set(props))
        self.assertLessEqual(set(recipes.build("train", {})) - {"_notes", "name"}, set(props))
        (self.m.root / "bench").mkdir()
        (self.m.root / "bench/measure.py").write_text("print('{\"seconds\": 1.0, \"errors\": 0}')\n")
        write(self.m.root / "recipes/main.json", dict(doc, limits={"memory_gb": 0.2}))
        perfctl(self.m.root, "capture", "--recipe", str(self.m.root / "recipes/main.json"), "--out", str(self.m.root / "runs/try.json"))
        self.assertEqual(json.loads((self.m.root / "runs/try.json").read_text())["guards"], {"errors": 0.0})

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

    def test_stopping_the_guard_stops_the_job(self):
        # Found on the laptop run: killing the guard left the vLLM server running and holding the GPU.
        import os
        import signal
        import subprocess
        import tempfile
        p = Project()
        self.addCleanup(p.cleanup)
        write(p.perf / "inventory" / "hardware.json", hwprobe.probe())
        pidfile = Path(tempfile.mkdtemp()) / "child.pid"
        job = f"import os,time; open({str(pidfile)!r},'w').write(str(os.getpid())); time.sleep(120)"
        g = subprocess.Popen([sys.executable, str(ROOT / "scripts/perfctl.py"), "--perf-dir", str(p.perf), "guard", "--memory-gb", "0.3",
                              "--device", "cpu", "--", sys.executable, "-c", job], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text():
                break
            time.sleep(0.1)
        child = int(pidfile.read_text())
        g.send_signal(signal.SIGTERM)
        g.wait(timeout=20)
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(child, signal.SIGKILL)
            self.fail("the job outlived the guard")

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
        self.assertIn("--device", r.stderr)

    def test_perfctl_guard_needs_an_inventory_and_runs_preflight(self):
        import os, subprocess, tempfile
        from helpers import PERFCTL
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AIPERF_HOME=home)
            base = [sys.executable, str(PERFCTL), "--perf-dir", "/nonexistent/.perf"]
            job = ["guard", "--memory-gb", "0.5", "--device", "cpu", "--", sys.executable, "-c", "print(1)"]
            r = subprocess.run(base + job, capture_output=True, text=True, env=env)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("perfctl inventory", r.stderr)
            subprocess.run(base + ["inventory"], capture_output=True, text=True, env=env)
            self.assertTrue((Path(home) / "inventory" / "hardware.json").exists())
            r = subprocess.run(base + job, capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(base + ["guard", "--memory-gb", "100000", "--device", "cpu", "--", "true"], capture_output=True, text=True, env=env)
            self.assertIn("can be used safely", r.stderr)


GPU6 = {"nvidia": {"usable": True, "gpus": [{"index": "0", "memory.total": "6144", "memory.used": "820", "display_active": "Enabled"}]},
        "display": {"graphical_session": True}, "findings": []}


class VramTest(unittest.TestCase):
    """A 6 GB laptop GPU that also drives the display (the machine this harness crashed once)."""

    def live(self, used=820):
        return [{"index": 0, "total_mib": 6144.0, "used_mib": float(used)}]

    def test_budget_keeps_a_reserve_for_the_display(self):
        v = guard.vram_budget(GPU6, 0, self.live())
        self.assertTrue(v["drives_display"])
        self.assertEqual(v["reserve_gb"], 1.0)
        self.assertAlmostEqual(v["vram_cap_gb"], 6.0 - 0.8 - 1.0, places=1)
        self.assertLessEqual(v["fraction"], 0.70)
        self.assertEqual(v["kill_used_gb"], 5.5)

    def test_headless_gpu_keeps_a_small_reserve(self):
        inv = {"nvidia": {"usable": True, "gpus": [{"index": "0", "display_active": "Disabled"}]}, "display": {"graphical_session": False}}
        self.assertEqual(guard.vram_budget(inv, 0, [{"index": 0, "total_mib": 81920.0, "used_mib": 0.0}])["reserve_gb"], 0.3)

    def check(self, limits):
        p = Project()
        inv = hwprobe.probe()
        inv.update(GPU6, accelerator={"status": "usable", "kind": "nvidia", "count": 1, "summary": "RTX 3050"})
        write(p.perf / "inventory" / "hardware.json", inv)
        with mock.patch.object(hwprobe, "gpu_memory", return_value=self.live()):
            return preflight.check(Mission(p.perf), {"device": "gpu", "limits": dict({"memory_gb": 0.5}, **limits), "command": ["python3"]})

    def test_gpu_recipe_must_declare_vram(self):
        r = self.check({})
        self.assertFalse(r["ok"])
        self.assertTrue(any("limits.vram_gb" in f for f in r["failures"]))

    def test_job_larger_than_the_free_card_is_refused(self):
        r = self.check({"vram_gb": 5.5})
        self.assertFalse(r["ok"])
        self.assertTrue(any("GPU memory" in f and "display" in f for f in r["failures"]), r["failures"])

    def test_job_that_fits_passes_and_gets_a_fraction(self):
        r = self.check({"vram_gb": 4.0})
        self.assertTrue(r["ok"], r["failures"])
        self.assertEqual(r["budget"]["vram"]["gpu_index"], 0)

    def test_declared_gpu_memory_becomes_the_limit(self):
        # Found on the laptop run: --vram-gb 4 was only checked, and vLLM was told it could take 94% of the card.
        v = self.check({"vram_gb": 3.0})["budget"]["vram"]
        self.assertEqual(v["vram_cap_gb"], 3.0)
        self.assertEqual(v["fraction"], 0.5)                      # 3 of 6 GB, what vLLM gets as --gpu-memory-utilization
        self.assertAlmostEqual(v["kill_used_gb"], 0.8 + 3.75, places=1)  # in use before + need + 25%
        self.assertGreater(v["physical_cap_gb"], 3.0)

    def test_watchdog_stops_a_job_when_the_card_fills(self):
        import subprocess
        b = guard.budget(None, 1.0)
        b["vram"] = guard.vram_budget(GPU6, 0, self.live())
        with mock.patch.object(hwprobe, "gpu_telemetry", return_value=self.live(used=5900)), \
                mock.patch.object(hwprobe, "gpu_compute_pids", return_value=set()):
            g = guard.run([sys.executable, "-c", "import time; time.sleep(30)"], b, timeout=20)
        self.assertTrue(g["guard"]["killed"])
        self.assertIn("GPU 0 memory", g["guard"]["reason"])

    def guarded(self, row, seconds=30):
        b = guard.budget(None, 1.0)
        b["vram"] = guard.vram_budget(GPU6, 0, self.live())
        with mock.patch.object(hwprobe, "gpu_telemetry", return_value=[dict(self.live()[0], **row)]), \
                mock.patch.object(hwprobe, "gpu_compute_pids", return_value=set()):
            return guard.run([sys.executable, "-c", f"import time; time.sleep({seconds})"], b, timeout=20)["guard"]

    def test_watchdog_stops_a_job_when_the_gpu_overheats(self):
        g = self.guarded({"temp_c": 94.0, "util_pct": 99.0})
        self.assertTrue(g["killed"])
        self.assertIn("94 C", g["reason"])

    def test_telemetry_reports_a_job_that_never_touched_the_gpu(self):
        t = self.guarded({"temp_c": 55.0, "util_pct": 0.0}, seconds=3.5)["telemetry"]
        self.assertFalse(t["job_seen_on_gpu"])
        self.assertFalse(t["thermal_throttle_likely"])
        self.assertGreaterEqual(t["samples"], 3)

    def test_telemetry_flags_a_hot_run(self):
        t = self.guarded({"temp_c": 88.0, "util_pct": 97.0}, seconds=3.5)["telemetry"]
        self.assertTrue(t["thermal_throttle_likely"])


class ContainerTest(unittest.TestCase):
    B = {"memory_cap_gb": 8.0, "cpus": [0, 1]}

    def test_limits_are_injected(self):
        cmd, cid = guard.contain_container(["docker", "run", "--rm", "--gpus", "all", "vllm/vllm-openai", "--model", "x", "-d"], self.B)
        self.assertIn("--memory=8192m", cmd)
        self.assertIn("--memory-swap=8192m", cmd)
        self.assertTrue(any(t.startswith("--cidfile=") for t in cmd))
        self.assertTrue(cid)
        self.assertEqual(cmd[-4:], ["vllm/vllm-openai", "--model", "x", "-d"])  # the container's own arguments are untouched

    def test_detached_or_oversized_container_is_refused(self):
        with self.assertRaises(guard.GuardRefused):
            guard.contain_container(["docker", "run", "-d", "--gpus", "all", "img"], self.B)
        with self.assertRaises(guard.GuardRefused):
            guard.contain_container(["podman", "run", "--memory", "64g", "img"], self.B)
        cmd, _ = guard.contain_container(["docker", "run", "-m", "4g", "img"], self.B)
        self.assertIn("--memory-swap=4g", cmd)

    def test_other_commands_untouched(self):
        self.assertEqual(guard.contain_container(["python3", "x.py"], self.B), (["python3", "x.py"], None))

    def test_guard_kills_the_container_by_id(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "docker"
            fake.write_text("#!/bin/sh\necho \"$@\" >> %s/calls\nif [ \"$1\" = run ]; then for a in \"$@\"; do case $a in --cidfile=*) echo abc123 > ${a#--cidfile=};; esac; done; sleep 30; fi\n" % d)
            fake.chmod(0o755)
            b = guard.budget(None, 1.0)
            g = guard.run([str(fake), "run", "--gpus", "all", "img"], b, timeout=2)
            self.assertTrue(g["guard"]["killed"])
            self.assertIn("kill abc123", (Path(d) / "calls").read_text())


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
