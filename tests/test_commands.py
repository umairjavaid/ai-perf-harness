"""doctor, recipe init, result-file parsing, checklist, roster filter, quick mode, report, sweep, regress, baseline reuse."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, Project, hook, perfctl, write, write_as_perfctl

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import checklist, doctor, hwprobe, nextstep, preflight, recipes, roster  # noqa: E402
from aiperf.state import Mission, recipe_hash  # noqa: E402

LIVE6 = [{"index": 0, "total_mib": 6144.0, "used_mib": 820.0}]
LAPTOP = {"accelerator": {"status": "usable", "kind": "nvidia", "count": 1, "summary": "RTX 3050 6GB"},
          "nvidia": {"usable": True, "gpus": [{"index": "0", "name": "RTX 3050", "driver_version": "560.35", "memory.total": "6144",
                                               "memory.used": "820", "display_active": "Enabled"}]},
          "display": {"graphical_session": True}, "findings": [],
          "tools": {"nsys": False, "ncu": False, "perf": True, "py-spy": False, "docker": False, "kubectl": False}}
FLAT = [100, 101, 99, 100, 100.5]


def laptop(p, **over):
    inv = dict(hwprobe.probe(), **LAPTOP)
    inv.update(over)
    write(p.perf / "inventory/hardware.json", inv)
    write(p.perf / "workload.json", {"model": "qwen-1.5b", "engine": "vllm", "gpus": 1, "nodes": 1})
    return inv


class DoctorTest(unittest.TestCase):
    def run_doctor(self, inv):
        with mock.patch.object(hwprobe, "gpu_memory", return_value=LIVE6):
            return doctor.run(dict(hwprobe.probe(), **inv))

    def test_healthy_laptop_is_ready_in_light_mode(self):
        res = self.run_doctor(LAPTOP)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "light")
        by = {c["check"]: c for c in res["checks"]}
        self.assertEqual(by["accelerator"]["status"], "ok")
        self.assertIn("560.35", by["accelerator"]["detail"])
        self.assertIn("display", by["gpu 0 memory"]["detail"])
        self.assertIn("missing: nsys, ncu, py-spy", by["profilers"]["detail"])
        self.assertIn("ready", doctor.render(res))

    def test_unusable_gpu_fails_with_the_fix(self):
        res = self.run_doctor({"accelerator": {"status": "present_unusable", "summary": "NVIDIA GPU bound to nouveau", "fix": "install the driver"},
                               "nvidia": {"usable": False, "gpus": []}, "findings": []})
        self.assertFalse(res["ok"])
        acc = res["checks"][0]
        self.assertEqual((acc["status"], acc["fix"]), ("fail", "install the driver"))
        self.assertIn("NOT READY", doctor.render(res))

    def test_many_gpus_suggest_full_mode(self):
        self.assertFalse(doctor.small({"accelerator": {"status": "usable", "count": 8}}))

    def test_battery_is_a_finding_and_blocks_gpu_recipes(self):
        inv = dict(LAPTOP, power={"on_battery": True, "profile": "power-saver"})
        codes = {f["code"] for f in hwprobe.findings(dict(hwprobe.probe(), **inv))}
        self.assertTrue({"ON_BATTERY", "POWER_SAVER"} <= codes)
        p = Project()
        self.addCleanup(p.cleanup)
        laptop(p, power={"on_battery": True})
        with mock.patch.object(hwprobe, "gpu_memory", return_value=LIVE6):
            r = preflight.check(Mission(p.perf), {"device": "gpu", "limits": {"memory_gb": 1, "vram_gb": 2}, "command": ["python3"]})
        self.assertTrue(any("battery" in f for f in r["failures"]), r["failures"])


class RecipeInitTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def test_every_kind_passes_preflight_on_a_small_gpu(self):
        inv = laptop(self.p)
        for kind in [k for k in recipes.KINDS if k not in recipes.EDGE_KINDS]:  # edge kinds run on a device: test_edge_amd.py
            # Fake live memory and disk too: the recipe is sized for the fake laptop, not for the machine running the tests.
            usage = mock.Mock(free=200 * 2**30, total=500 * 2**30, used=300 * 2**30)
            with mock.patch.object(hwprobe, "gpu_memory", return_value=LIVE6), \
                    mock.patch.object(hwprobe, "meminfo", return_value={"MemTotal": 16 * 2**30, "MemAvailable": 12 * 2**30, "SwapTotal": 0, "SwapFree": 0}), \
                    mock.patch.object(preflight.shutil, "disk_usage", return_value=usage):
                r = recipes.build(kind, inv, model="m", live=LIVE6)
                self.assertEqual(r["device"], "gpu")
                self.assertLessEqual(r["limits"]["vram_gb"], 4.5, kind)  # 6 GB card, 0.8 used, 1 GB kept for the display
                r["command"] = [sys.executable, "-c", "pass"]
                pf = preflight.check(Mission(self.p.perf), r)
            self.assertTrue(pf["ok"], (kind, pf["failures"]))

    def test_cpu_machine_gets_a_cpu_recipe(self):
        r = recipes.build("train", {"accelerator": {"status": "none"}, "display": {"graphical_session": False}})
        self.assertEqual(r["device"], "cpu")
        self.assertNotIn("vram_gb", r["limits"])

    def test_command_writes_the_file(self):
        out = json.loads(perfctl(self.p.perf, "recipe", "init", "--kind", "script").stdout)
        self.assertTrue(Path(out["written"]).exists())
        self.assertNotEqual(perfctl(self.p.perf, "recipe", "init", "--kind", "script", check=False).returncode, 0)  # no silent overwrite


class ResultFileTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def capture(self, code, parse):
        recipe = {"device": "cpu", "limits": {"memory_gb": 0.2}, "command": [sys.executable, "-c", code], "cwd": str(self.p.dir),
                  "outcome_metric": "ms", "parse": parse}
        write(self.p.perf / "recipes/f.json", recipe)
        perfctl(self.p.perf, "capture", "--recipe", str(self.p.perf / "recipes/f.json"), "--out", str(self.p.perf / "runs/f.json"))
        return json.loads((self.p.perf / "runs/f.json").read_text())

    def test_json_result_file(self):
        run = self.capture("import json;json.dump({'summary': {'p95_ms': 41.5, 'errors': 0}}, open('res.json','w'))",
                           {"file": "res.json", "outcome": "summary.p95_ms", "guards": {"errors": "summary.errors"}})
        self.assertEqual(run["outcome"]["values"], [41.5])
        self.assertEqual(run["guards"]["errors"], 0)

    def test_csv_and_regex_result_files(self):
        run = self.capture("open('r.csv','w').write('trial,ms\\n1,10.5\\n2,11.5\\n')", {"file": "r.csv", "outcome": "ms"})
        self.assertEqual(run["outcome"]["values"], [10.5, 11.5])
        run = self.capture("open('log.txt','w').write('step time: 12.0 ms\\nstep time: 14.0 ms\\n')",
                           {"file": "log.txt", "format": "regex", "pattern": r"step time: (?P<ms>[\d.]+) ms", "outcome": "ms"})
        self.assertEqual(run["outcome"]["values"], [12.0, 14.0])

    def test_missing_result_file_is_an_error(self):
        write(self.p.perf / "recipes/f.json", {"device": "cpu", "limits": {"memory_gb": 0.2}, "command": [sys.executable, "-c", "pass"],
                                               "cwd": str(self.p.dir), "outcome_metric": "ms", "parse": {"file": "nope.json", "outcome": "ms"}})
        r = perfctl(self.p.perf, "capture", "--recipe", str(self.p.perf / "recipes/f.json"), "--out", str(self.p.perf / "runs/f.json"), check=False)
        self.assertIn("was not written", r.stderr)


class TeamFilterTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        laptop(self.p)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["task_type"] = "speed_up_inference"
        self.p.put_mission(m)

    def test_one_gpu_inference_excludes_multi_gpu_and_training_agents(self):
        res = roster.applicable(Mission(self.p.perf))
        out = {x["id"] for x in res["excluded"]}
        self.assertTrue({"collectives-network", "distributed-training", "scale-out-inference", "container-cluster"} <= out, out)
        ok = {x["id"] for x in res["applicable"]}
        self.assertTrue({"engine-tuning", "quantization", "deployment", "kernel-analyst", "pytorch-hygiene", "code-intelligence",
                         "autotuning-loop", "research-scout"} <= ok)

    def test_hook_blocks_an_agent_that_does_not_apply(self):
        call = lambda name: hook("pre_agent.py", {"cwd": str(self.p.dir), "tool_input": {"subagent_type": name}})
        r = call("aiperf:collectives-network")
        self.assertEqual(r.returncode, 2)
        self.assertIn("at least 2 GPUs", r.stderr)
        self.assertEqual(call("aiperf:measurement-lab").returncode, 2)  # removed agent
        self.assertEqual(call("aiperf:engine-tuning").returncode, 0)
        self.assertEqual(call("general-purpose").returncode, 0)

    def test_checklist_filters_by_machine_task_and_engine(self):
        res = checklist.listing(Mission(self.p.perf))
        todo = {i["id"] for i in res["todo"]}
        skipped = {i["id"] for i in res["not_applicable_here"]}
        self.assertTrue({"prefix-caching", "gpu-memory-fraction", "quantized-when-vram-bound", "concurrency-limit"} <= todo)
        self.assertTrue({"nccl-path", "ddp-not-dataparallel", "dataloader-workers", "fused-optimizer", "container-gpu-stack"} <= skipped)
        perfctl(self.p.perf, "checklist", "--set", "prefix-caching=met", "--set", "streaming=na")
        todo = {i["id"] for i in checklist.listing(Mission(self.p.perf))["todo"]}
        self.assertFalse({"prefix-caching", "streaming"} & todo)
        self.assertNotEqual(perfctl(self.p.perf, "checklist", "--set", "nope=met", check=False).returncode, 0)

    def test_every_checklist_item_is_complete(self):
        ids = [i["id"] for i in checklist.items()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 30)
        for i in checklist.items():
            for k in ("title", "how_to_check", "change_key", "book_ref"):
                self.assertTrue(i.get(k), (i["id"], k))


class QuickModeTest(unittest.TestCase):
    def test_init_picks_light_on_one_machine_quick_on_request_and_full_on_many_gpus(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            perf = Path(d) / ".perf"
            write(perf / "inventory/hardware.json", dict(hwprobe.probe(), **LAPTOP))
            perfctl(perf, "init", "--title", "t")
            self.assertEqual(json.loads((perf / "mission.json").read_text())["mode"], "light")
        with tempfile.TemporaryDirectory() as d:
            perf = Path(d) / ".perf"
            write(perf / "inventory/hardware.json", dict(hwprobe.probe(), **LAPTOP))
            perfctl(perf, "init", "--title", "t", "--mode", "quick")
            m = json.loads((perf / "mission.json").read_text())
            self.assertEqual(m["mode"], "quick")
            self.assertEqual(m["thresholds"]["required_delegations"], ["diagnosis", "optimization-planner", "verification"])
        with tempfile.TemporaryDirectory() as d:
            perf = Path(d) / ".perf"
            write(perf / "inventory/hardware.json", dict(hwprobe.probe(), accelerator={"status": "usable", "kind": "nvidia", "count": 8}))
            said = perfctl(perf, "init", "--title", "t").stdout
            self.assertEqual(json.loads((perf / "mission.json").read_text())["mode"], "full")
            self.assertIn("8 usable GPUs here; for the other route: `init --mode light`", said)

    def test_start_names_the_other_route_only_where_there_is_a_choice(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import contextlib
        import io
        import tempfile
        import perfctl as engine
        real = hwprobe.probe()
        for count, device, want in ((2, "gpu", True), (2, "cpu", False), (1, "gpu", False)):
            inv = dict(real, **dict(LAPTOP, accelerator=dict(LAPTOP["accelerator"], count=count), nvidia={"usable": True, "gpus": LAPTOP["nvidia"]["gpus"] * count}))
            with self.subTest(count=count, device=device), tempfile.TemporaryDirectory() as d, mock.patch.object(engine.hwprobe, "probe", return_value=inv), \
                    mock.patch("aiperf.doctor.run", return_value={"ok": True, "checks": []}), contextlib.redirect_stdout(io.StringIO()) as said:
                Path(d, "app.py").write_text("print(1)\n")
                engine.main(["--perf-dir", str(Path(d) / ".perf"), "start", "faster", "--keep", "all of it", "--run", "python3 app.py", "--output", "-", "--device", device, "--memory-gb", "0.5",
                             *(["--vram-gb", "1"] if device == "gpu" else [])])
            self.assertEqual("several_gpus" in said.getvalue(), want, said.getvalue())

    def test_solo_tier_until_a_fix_is_rejected(self):
        th = {"effort_high_ceiling_pct": 30.0, "effort_low_ceiling_pct": 10.0}
        item = {"share": 0.4}
        self.assertEqual(nextstep.effort(item, 0, th, "quick")["tier"], "solo")
        self.assertEqual(nextstep.effort(item, 0, th, "quick")["one_call"], "diagnosis")
        self.assertEqual(nextstep.effort(item, 1, th, "quick")["tier"], "high")
        self.assertEqual(nextstep.effort(item, 0, th, "full")["tier"], "high")

    def test_changing_the_mode_needs_a_new_confirmation(self):
        p = Project()
        self.addCleanup(p.cleanup)
        m = json.loads((p.perf / "mission.json").read_text())
        m["mode"] = "quick"
        p.put_mission(m, confirm=False)
        self.assertIn("CHANGED SINCE CONFIRMATION", perfctl(p.perf, "status").stdout)


class LoopCommandsTest(unittest.TestCase):
    """sweep, regress, baseline reuse and report on a tiny CPU recipe whose timing comes from a file or a variable."""

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        code = ("import os, json\n"
                "w = os.environ.get('WORKERS')\n"
                "vals = json.load(open('times.json'))[w] if w else json.load(open('times.json'))['base']\n"
                "n = int(os.environ.get('AIPERF_SWEEP_TRIALS', len(vals)))\n"
                "[print(json.dumps({'t': v, 'bw': 60, 'mem': 70})) for v in vals[:n]]")
        self.recipe = self.p.perf / "recipes/main.json"
        r = {"device": "cpu", "limits": {"memory_gb": 0.2}, "command": [sys.executable, "-c", code], "cwd": str(self.p.dir),
             "outcome_metric": "step_time_ms", "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}, "mechanism": {"link_bw_gbs": "bw"}}}
        write(self.recipe, r)
        self.hash = recipe_hash(r)
        self.times({"base": FLAT})
        self.cap("base")
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))

    def times(self, d):
        write(self.p.dir / "times.json", d)

    def cap(self, name):
        perfctl(self.p.perf, "capture", "--recipe", str(self.recipe), "--out", str(self.p.perf / f"runs/{name}.json"))
        return self.p.perf / f"runs/{name}.json"

    def test_regress_exit_codes(self):
        r = perfctl(self.p.perf, "regress", "--recipe", str(self.recipe), check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(json.loads(r.stdout)["regressed"])
        self.times({"base": [112, 113, 111, 112, 112.5]})
        r = perfctl(self.p.perf, "regress", "--recipe", str(self.recipe), check=False)
        self.assertEqual(r.returncode, 3)
        self.assertIn("REGRESSION", json.loads(r.stdout)["summary"])

    def test_sweep_picks_the_best_value_of_one_parameter(self):
        self.times({"base": FLAT, "2": [100, 100.2, 99.9], "4": [90, 90.3, 89.8], "8": [84, 84.2, 83.9], "16": [88, 88.1, 87.9]})
        c = json.loads(self.p.contract(1, key="dataloader.num_workers", recipe=self.hash).read_text())
        c["change"]["sweep"] = {"param": "dataloader.num_workers", "env": "WORKERS", "values": [2, 4, 8, 16]}
        cp = write(self.p.perf / "contracts/001.json", c)
        res = json.loads(perfctl(self.p.perf, "sweep", "--contract", str(cp), "--recipe", str(self.recipe)).stdout)
        self.assertEqual(res["best"], 8)
        self.assertTrue(res["clear_winner"])
        self.assertEqual([r["n"] for r in res["rows"]], [2, 2, 2, 2])  # two trials per value
        c["change"]["sweep"]["param"] = ["a", "b"]
        write(cp, c)
        self.assertIn("one parameter", perfctl(self.p.perf, "sweep", "--contract", str(cp), "--recipe", str(self.recipe), check=False).stderr)

    def test_baseline_stands_in_for_the_before_run_after_a_drift_check(self):
        cp = self.p.contract(1, recipe=self.hash)
        self.times({"base": [100.3, 99.9]})
        chk = self.cap("001-check")
        self.times({"base": [80, 81, 79.5, 80.2, 80.1]})
        aft = self.cap("001-after")
        # the recipe prints bw 60 in both, so judge only that reuse is allowed: the verdict is not refused
        args = ["verdict", "--contract", str(cp), "--before", "baseline", "--after", str(aft)]
        self.assertIn("--check-run", perfctl(self.p.perf, *args, check=False).stderr)
        r = perfctl(self.p.perf, *args, "--check-run", str(chk), check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(json.loads(r.stdout)["verdict"], ("suspicious", "accept"))

    def test_baseline_reuse_refused_after_reboot(self):
        cp = self.p.contract(1, recipe=self.hash)
        chk = self.cap("001-check")
        aft = self.cap("001-after")
        b = json.loads((self.p.perf / "baseline.json").read_text())
        write_as_perfctl(self.p.perf / "baseline.json", dict(b, boot_id="earlier"))  # as set before a reboot
        r = perfctl(self.p.perf, "verdict", "--contract", str(cp), "--before", "baseline", "--after", str(aft), "--check-run", str(chk), check=False)
        self.assertIn("reboot", r.stderr)

    def test_report_states_before_after_and_each_change(self):
        cp = self.p.contract(1, recipe=self.hash)
        b = self.p.run("001-before", FLAT, mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70}, recipe=self.hash)
        a = self.p.run("001-after", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70}, recipe=self.hash)
        perfctl(self.p.perf, "verdict", "--contract", str(cp), "--before", str(b), "--after", str(a))
        self.p.contract(2, key="other.setting=1", recipe=self.hash)
        b2 = self.p.run("002-before", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70}, recipe=self.hash)
        perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/002.json"), "--before", str(b2), "--after", str(b2))
        perfctl(self.p.perf, "report")
        text = (self.p.perf / "reports/report.md").read_text()
        for needle in ("## Changes kept", "`nccl.algo=tree`", "To undo: restore last-known-good env", "## Changes tried and dropped",
                       "`other.setting=1`", "**Not rolled back**: perfctl has no copy", "100 ms before", "Guard peak_mem_gb"):
            self.assertIn(needle, text)


class ApproveLastTest(unittest.TestCase):
    def test_refuses_without_a_terminal(self):
        p = Project()
        self.addCleanup(p.cleanup)
        write(p.perf / "approval-requests/003.json", {"iteration": 3, "command": "kubectl apply -f deploy.yaml", "reason": "roll out",
                                                      "blast_radius": "one deployment", "rollback": "kubectl rollout undo deploy/web"})
        r = perfctl(p.perf, "approve", "--last", "--by", "me", check=False)  # stdin is a pipe here, as it is for an agent
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("kubectl apply -f deploy.yaml", r.stdout)
        self.assertIn("terminal", r.stderr)
        self.assertFalse((p.perf / "approvals/003.json").exists())


if __name__ == "__main__":
    unittest.main()
