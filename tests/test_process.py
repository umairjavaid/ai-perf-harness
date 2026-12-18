"""The benchmark scores the method, not only the result: a mission run by perfctl passes the process audit,
and a mission with hand-typed profiles and runs (the synthetic demo) does not."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(ROOT / "scripts"))

import process  # noqa: E402

PERFCTL = [sys.executable, str(ROOT / "scripts" / "perfctl.py")]
HAS_PYSPY = shutil.which("py-spy") is not None

SLOW = "def run(seed):\n    s = 0\n    for i in range(30000000 + seed):\n        s += i * i\n    return [float(s)]\n"
FAST = "def run(seed):\n    n = 30000000 + seed\n    return [float((n - 1) * n * (2 * n - 1) // 6)]\n"


# Pin the timed runs to one core where the host allows it: shared CI runners migrate processes between cores,
# which alone can push run-to-run noise past the 3% bar. Pinning changes where it runs, not what is measured.
PIN = (["taskset", "-c", str(max(os.sched_getaffinity(0)))]
       if hasattr(os, "sched_getaffinity") and shutil.which("taskset") else [])


def perfctl(perf, *args, ok=True):
    r = subprocess.run(PERFCTL + ["--perf-dir", str(perf), *args], capture_output=True, text=True, timeout=600)
    if ok and r.returncode != 0:
        raise AssertionError(f"perfctl {' '.join(args)} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


def put(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2))


def real_mission(tmp: Path, after_code: str = FAST, profile_after: bool = True) -> Path:
    """One iteration of the book's loop on a tiny CPU workload, every step through perfctl."""
    perf, work = tmp / ".perf", tmp / "work"
    work.mkdir(parents=True)
    (work / "workload.py").write_text(SLOW)
    perfctl(perf, "init", "--title", "process audit test", "--mode", "quick")
    m = json.loads((perf / "mission.json").read_text())
    m.update(status="active", persona="ai_engineer", task_type="speed_up_training")
    m["slo"] = {"outcome_metric": "seconds", "direction": "lower", "target": 0.0001, "unit": "s"}
    m["guards"] = [{"name": "peak_rss_mb", "kind": "max", "limit": 4000}]
    m["budget"] = {"max_iterations": 4, "max_gpu_hours": 1, "deadline": None}
    m["thresholds"]["required_delegations"] = []  # no Claude Code hooks here to log delegations
    put(perf / "mission.json", m)
    perfctl(perf, "confirm-slo", "--by", "test")
    put(perf / "workload.json", {"hardware": "this host", "task": "training", "model": "toy", "workload": "sum of squares"})
    perfctl(perf, "inventory", ok=False)
    recipe = {"name": "toy", "device": "cpu", "limits": {"memory_gb": 1}, "timeout_s": 300,
              "command": PIN + [sys.executable, str(BENCH / "time_workload.py"), str(work / "workload.py"), "--trials", "7",
                          "--preimport", ""],
              "outcome_metric": "seconds", "unit": "s",
              "parse": {"outcome": "seconds", "aggregate": "median", "mechanism": {"run_seconds": "seconds"},
                        "guards": {"peak_rss_mb": "peak_rss_mb"}}}
    put(perf / "recipes" / "main.json", recipe)
    rh = json.loads(perfctl(perf, "recipe-hash", str(perf / "recipes" / "main.json")).stdout)["recipe_hash"]
    # As in a real mission: a baseline too noisy for the default 3% bar is measured again, never accepted with a
    # looser bar (shared CI runners are noisy).
    for attempt in range(6):
        perfctl(perf, "capture", "--recipe", str(perf / "recipes" / "main.json"), "--out", str(perf / "runs" / "base.json"))
        if perfctl(perf, "baseline", "set", "--run", str(perf / "runs" / "base.json"), ok=False).returncode == 0:
            break
    else:
        raise AssertionError("no baseline within the default 3% noise bar after 6 captures")
    perfctl(perf, "profile", "--iteration", "1", "--phase", "before", "--tool", "py-spy", "--memory-gb", "1", "--device", "cpu",
            "--", sys.executable, str(BENCH / "time_workload.py"), str(work / "workload.py"), "--trials", "1", "--preimport", "", "--inline", "--min-seconds", "1")
    put(perf / "breakdowns" / "001.json", {"iteration": 1, "attributed_share": 0.95, "items": [
        {"name": "python loop", "regime": "host_or_launch_bound", "share": 0.9, "effort": 1,
         "source_tool": "py-spy", "evidence_file": "profiles/001-before-py-spy.top.json"}]})
    put(perf / "contracts" / "001.json", {
        "iteration": 1, "owner_agent": "pytorch-hygiene",
        "bottleneck": {"name": "python loop", "regime": "host_or_launch_bound", "share": 0.9},
        "hypothesis": "the Python loop is the whole cost; a closed form removes it",
        "change": {"key": "workload.sum=closed_form", "summary": "closed-form sum of squares"},
        "outcome_metric": {"name": "seconds", "direction": "lower", "unit": "s"},
        "mechanism_metric": {"name": "run_seconds", "direction": "decrease", "predicted_after": 0.001},
        "predicted_effect": {"outcome_gain_pct_low": 50, "outcome_gain_pct_high": 99},
        "guards": [{"name": "peak_rss_mb", "kind": "max", "limit": 4000}], "recipe": {"hash": rh, "trials": 7, "warmup": 0},
        "acceptance_bar": {"noise_multiple": 2}, "rollback": "git checkout workload.py"})
    perfctl(perf, "contract", "check", str(perf / "contracts" / "001.json"))
    perfctl(perf, "capture", "--recipe", str(perf / "recipes" / "main.json"), "--out", str(perf / "runs" / "001-before.json"))
    (work / "workload.py").write_text(after_code)
    perfctl(perf, "capture", "--recipe", str(perf / "recipes" / "main.json"), "--out", str(perf / "runs" / "001-after.json"))
    perfctl(perf, "verdict", "--contract", str(perf / "contracts" / "001.json"), "--before", str(perf / "runs" / "001-before.json"),
            "--after", str(perf / "runs" / "001-after.json"), ok=False)
    if profile_after:
        perfctl(perf, "profile", "--iteration", "1", "--phase", "after", "--tool", "py-spy", "--memory-gb", "1", "--device", "cpu",
                "--", sys.executable, str(BENCH / "time_workload.py"), str(work / "workload.py"), "--trials", "1", "--preimport", "", "--inline", "--min-seconds", "1")
    return perf


@unittest.skipUnless(HAS_PYSPY, "py-spy is not installed")
class TestRealMission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        # A noisy shared runner can turn the verdict suspicious; the tests need one accepted change, so a fresh
        # mission is run (at most 3 times) until its change is accepted. Nothing is loosened.
        for attempt in range(3):
            cls.perf = real_mission(cls.tmp / str(attempt))
            v = json.loads((cls.perf / "verdicts" / "001.json").read_text()) if (cls.perf / "verdicts" / "001.json").exists() else {}
            if v.get("verdict") == "accept":
                break

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_followed_method_passes(self):
        v = json.loads((self.perf / "verdicts" / "001.json").read_text())
        self.assertEqual(v["verdict"], "accept", v)
        a = process.audit_mission(self.perf)
        self.assertTrue(a["method_followed"], [c for c in a["checks"] if not c["ok"]])
        self.assertEqual(a["accepted"], [1])

    def test_profile_is_registered_with_its_fingerprint(self):
        from aiperf import profiler
        before = profiler.find(self.perf, 1, "before")
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]["sha256"], profiler.sha256(self.perf / before[0]["file"]))

    def test_editing_a_profile_breaks_the_audit(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            perf = tmp / ".perf"
            shutil.copytree(self.perf, perf)
            f = perf / "profiles" / "001-before-py-spy.txt"
            f.write_text(f.read_text() + "made_up_frame 999\n")
            a = process.audit_mission(perf)
            self.assertFalse(a["method_followed"])
            self.assertIn("profiled_before", [c["check"] for c in a["checks"] if not c["ok"]])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_after_profile_of_an_accepted_change_is_the_next_before(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            perf = tmp / ".perf"
            shutil.copytree(self.perf, perf)
            c = json.loads((perf / "contracts" / "001.json").read_text())
            c.update(iteration=2, change={"key": "workload.other=1", "summary": "a second change"})
            put(perf / "contracts" / "002.json", c)

            def audit_with(evidence):
                bd = json.loads((perf / "breakdowns" / "001.json").read_text())
                bd["iteration"] = 2
                for i in bd["items"]:
                    i["evidence_file"] = evidence
                put(perf / "breakdowns" / "002.json", bd)
                return {x["check"]: x["ok"] for x in process.audit_mission(perf)["checks"]}

            ok = audit_with("profiles/001-after-py-spy.top.json")
            self.assertTrue(ok["profiled_before"] and ok["breakdown_cites"], ok)
            # also when iteration 2 took its own before profile: the earlier after profile is still the same code
            own = perf / "profiles" / "002-before-py-spy.txt"
            perfctl(perf, "profile", "--iteration", "2", "--phase", "before", "--tool", "py-spy", "--out", str(own),
                    "--memory-gb", "1", "--device", "cpu", "--", sys.executable, "-c",
                    f"open({str(own)!r}, 'w').write('process 1:main (a.py:1) 50\\n')")
            both = audit_with("profiles/001-after-py-spy.top.json")
            self.assertTrue(both["profiled_before"] and both["breakdown_cites"], both)
            stale = audit_with("profiles/001-before-py-spy.top.json")  # the code before change 1: not this iteration's
            self.assertFalse(stale["breakdown_cites"], stale)
            (perf / "profiles.jsonl").write_text("\n".join(l for l in (perf / "profiles.jsonl").read_text().splitlines()
                                                           if '"after"' not in l) + "\n")
            gone = audit_with("profiles/001-after-py-spy.top.json")
            self.assertFalse(gone["breakdown_cites"], gone)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_mechanism_from_a_registered_profile(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            perf = tmp / ".perf"
            shutil.copytree(self.perf, perf)
            run = perf / "runs" / "001-before.json"
            r = json.loads(perfctl(perf, "mechanism", "--run", str(run), "--name", "loop_share", "--iteration", "1",
                                   "--phase", "before", "--frame", "run (").stdout)
            got = json.loads(run.read_text())
            self.assertGreater(got["mechanism"]["loop_share"], 0.5, r)
            self.assertEqual(got["mechanism_source"]["loop_share"]["phase"], "before")
            from aiperf.state import run_digest
            self.assertEqual(run_digest(got), run_digest(dict(got, mechanism={})))  # timings untouched
            self.assertNotEqual(perfctl(perf, "mechanism", "--run", str(run), "--name", "x", "--iteration", "9",
                                        "--phase", "before", "--frame", "run (", ok=False).returncode, 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_profile_with_out_runs_the_given_profiler_command(self):
        # e.g. py-spy inside a container: the command after -- runs the profiler itself and writes --out
        tmp = Path(tempfile.mkdtemp())
        try:
            perf = tmp / ".perf"
            shutil.copytree(self.perf, perf)
            out = perf / "profiles" / "002-before-py-spy.txt"
            writer = f"open({str(out)!r}, 'w').write('process 1:main (app.py:3);hot (app.py:9) 90\\nprocess 1:main (app.py:3) 10\\n')"
            perfctl(perf, "profile", "--iteration", "2", "--phase", "before", "--tool", "py-spy", "--out", str(out),
                    "--memory-gb", "1", "--device", "cpu", "--", sys.executable, "-c", writer)
            from aiperf import profiler
            got = profiler.find(perf, 2, "before")
            self.assertEqual(len(got), 1)
            top = json.loads(out.with_suffix(".top.json").read_text())
            self.assertEqual(top["self"][0]["frame"], "hot (app.py:9)")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_mechanism_from_a_registered_callgrind_profile(self):
        # C++ apps: callgrind_annotate text gives instruction counts; a build-flag change moves the total
        tmp = Path(tempfile.mkdtemp())
        try:
            perf = tmp / ".perf"
            shutil.copytree(self.perf, perf)
            out = perf / "profiles" / "002-before-callgrind.txt"
            text = ("Ir\n14,000,000,000 (100.0%)  PROGRAM TOTALS\n\nIr  file:function\n"
                    "13,999,000,000 (99.99%)  ???:main [/src/build/rerank]\n"
                    " 7,000,000,000 (50.00%)  ???:score(float const*) [/src/build/rerank]\n")
            writer = f"open({str(out)!r}, 'w').write({text!r})"
            perfctl(perf, "profile", "--iteration", "2", "--phase", "before", "--tool", "callgrind", "--out", str(out),
                    "--memory-gb", "1", "--device", "cpu", "--", sys.executable, "-c", writer)
            top = json.loads(out.with_suffix(".top.json").read_text())
            self.assertEqual(top["samples"], 14000000000)
            run = perf / "runs" / "001-before.json"
            perfctl(perf, "mechanism", "--run", str(run), "--name", "score_share", "--iteration", "2",
                    "--phase", "before", "--frame", "score(")
            perfctl(perf, "mechanism", "--run", str(run), "--name", "gir", "--iteration", "2", "--phase", "before",
                    "--frame", "PROGRAM TOTALS", "--giga-instructions")
            got = json.loads(run.read_text())["mechanism"]
            self.assertEqual(got["score_share"], 0.5)
            self.assertEqual(got["gir"], 14.0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_mechanism_from_a_registered_gpu_kernel_table(self):
        # GPU apps: an nsys kernel summary (CSV) or a torch profiler trace gives GPU time per kernel
        tmp = Path(tempfile.mkdtemp())
        try:
            perf = tmp / ".perf"
            shutil.copytree(self.perf, perf)
            csv_out = perf / "profiles" / "002-before-nsys.csv"
            csv_text = ("Processing report\n"
                        "Time (%),Total Time (ns),Instances,Avg (ns),Med (ns),Min (ns),Max (ns),StdDev (ns),Name\n"
                        "75.0,3000000,10,300000,300000,1,1,0,\"void gemm_kernel<float, 128>(float*, int)\"\n"
                        "25.0,1000000,40,25000,25000,1,1,0,vectorized_elementwise_kernel\n")
            perfctl(perf, "profile", "--iteration", "2", "--phase", "before", "--tool", "nsys", "--out", str(csv_out),
                    "--memory-gb", "1", "--device", "cpu", "--", sys.executable, "-c",
                    f"open({str(csv_out)!r}, 'w').write({csv_text!r})")
            run = perf / "runs" / "001-before.json"
            perfctl(perf, "mechanism", "--run", str(run), "--name", "gemm_share", "--iteration", "2", "--phase", "before",
                    "--frame", "gemm_kernel", "--kind", "self")
            perfctl(perf, "mechanism", "--run", str(run), "--name", "kernel_ms", "--iteration", "2", "--phase", "before",
                    "--frame", "ALL KERNELS", "--kernel-ms")
            trace = perf / "profiles" / "002-after-torch.json"
            events = {"traceEvents": [{"ph": "X", "cat": "kernel", "name": "triton_fused", "dur": 500},
                                      {"ph": "X", "cat": "cpu_op", "name": "aten::add", "dur": 9000}]}
            perfctl(perf, "profile", "--iteration", "2", "--phase", "after", "--tool", "torch-profiler", "--out", str(trace),
                    "--memory-gb", "1", "--device", "cpu", "--", sys.executable, "-c",
                    f"import json; json.dump({events!r}, open({str(trace)!r}, 'w'))")
            after = perf / "runs" / "001-after.json"
            perfctl(perf, "mechanism", "--run", str(after), "--name", "kernel_ms", "--iteration", "2", "--phase", "after",
                    "--frame", "ALL KERNELS", "--kernel-ms")
            self.assertEqual(json.loads(run.read_text())["mechanism"], dict(json.loads(run.read_text())["mechanism"],
                                                                             gemm_share=0.75, kernel_ms=4.0))
            self.assertEqual(json.loads(after.read_text())["mechanism"]["kernel_ms"], 0.5)
            # copy-bound work: memory-copy time from nsys's cuda_gpu_mem_time_sum report
            mem = perf / "profiles" / "003-before-nsys.csv"
            mem_text = ("Time (%),Total Time (ns),Count,Avg (ns),Med (ns),Min (ns),Max (ns),StdDev (ns),Operation\n"
                        "60.0,6000000,10,1,1,1,1,0,[CUDA memcpy Host-to-Device]\n"
                        "40.0,4000000,10,1,1,1,1,0,[CUDA memcpy Device-to-Host]\n")
            perfctl(perf, "profile", "--iteration", "3", "--phase", "before", "--tool", "nsys", "--out", str(mem),
                    "--memory-gb", "1", "--device", "cpu", "--", sys.executable, "-c",
                    f"open({str(mem)!r}, 'w').write({mem_text!r})")
            perfctl(perf, "mechanism", "--run", str(run), "--name", "copy_ms", "--iteration", "3", "--phase", "before",
                    "--frame", "ALL", "--kind", "memcpy", "--kernel-ms")
            self.assertEqual(json.loads(run.read_text())["mechanism"]["copy_ms"], 10.0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_score_counts_only_with_the_method(self):
        a = process.audit_mission(self.perf)
        good = process.combine_workload({"score": 1.0}, a, budget=20)
        self.assertEqual(good["score"], 1.0)
        over = process.combine_workload({"score": 1.0, "overclaimed": True}, a, budget=20)
        self.assertAlmostEqual(over["score"], 1.0 - process.OVERCLAIM_PENALTY)
        tight = process.combine_workload({"score": 1.0}, a, budget=1)
        self.assertLess(tight["score"], 1.0)


@unittest.skipUnless(HAS_PYSPY, "py-spy is not installed")
class TestMissingAfterProfile(unittest.TestCase):
    def test_accept_without_after_profile_fails(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            # The check applies to accepted changes; on a noisy shared runner the verdict can come out suspicious,
            # so the mission is repeated (a fresh one each time) until its change is accepted.
            for attempt in range(3):
                a = process.audit_mission(real_mission(tmp / str(attempt), profile_after=False))
                if a["accepted"]:
                    break
            self.assertTrue(a["accepted"], "the change was never accepted in 3 missions")
            self.assertFalse(a["method_followed"])
            self.assertEqual([c["check"] for c in a["checks"] if c["required"] and not c["ok"]], ["profiled_after"])
            self.assertEqual(process.combine_workload({"score": 1.0}, a, budget=20)["score"], 0.0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestHandTypedMission(unittest.TestCase):
    def test_synthetic_demo_does_not_count(self):
        # The demo writes its profiles and runs by hand: right numbers, no method. It must not score.
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, str(ROOT / "examples" / "demo_mission.py"), "--keep", d],
                           capture_output=True, text=True, timeout=300, check=True)
            a = process.audit_mission(Path(d) / ".perf")
            failed = {c["check"] for c in a["checks"] if c["required"] and not c["ok"]}
            self.assertFalse(a["method_followed"])
            self.assertTrue({"profiled_before", "captured_runs", "baseline"} <= failed, failed)


class TestSimLog(unittest.TestCase):
    def task(self):
        return json.loads((BENCH / "sim" / "tasks" / "t-train-vision-starved.json").read_text())

    def measure(self, log, cfg):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(cfg, f)
        r = subprocess.run([sys.executable, str(BENCH / "sim" / "measure.py"), "--log", str(log), "t-train-vision-starved", f.name],
                           capture_output=True, text=True, timeout=120)
        Path(f.name).unlink()
        return r

    def test_measured_one_step_at_a_time_counts(self):
        t = self.task()
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.jsonl"
            base = t["baseline_config"]
            self.measure(log, base)
            step = dict(base, num_workers=8)
            self.measure(log, step)
            a = process.audit_sim_log(log, t, step)
            self.assertTrue(a["method_followed"], a)
            self.assertEqual(a["wide_steps"], 0)
            self.assertEqual(process.combine_sim({"normalized": 0.5}, a)["score"], 0.5)

    def test_unmeasured_or_baseline_skipped_does_not_count(self):
        t = self.task()
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.jsonl"
            guess = dict(t["baseline_config"], num_workers=8, pin_memory=True, precision="bf16")
            self.measure(log, guess)
            a = process.audit_sim_log(log, t, dict(guess, num_workers=16))
            failed = {c["check"] for c in a["checks"] if not c["ok"]}
            self.assertEqual(failed, {"baseline_first", "final_measured"})
            self.assertEqual(process.combine_sim({"normalized": 1.0}, a)["score"], 0.0)

    def test_budget_is_enforced_by_the_tool(self):
        t = self.task()
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.jsonl"
            log.write_text("".join(json.dumps({"task": t["id"], "cfg": {}, "result": {}}) + "\n" for _ in range(15)))
            r = self.measure(log, t["baseline_config"])
            self.assertEqual(r.returncode, 3)
            self.assertIn("budget_exhausted", r.stdout)


if __name__ == "__main__":
    unittest.main()
