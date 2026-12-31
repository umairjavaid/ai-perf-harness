"""What has to hold before /perf is called ready by the owner's words, "able to use all the best practices from the book when and where needed" (D-042).

Ten whole jobs with stand-ins, every line of spec/takeaways.json with a way into a job that a job where it is needed takes and one where it is not needed does not, and a test for
each fault that was repaired on the way. Everything here runs by script, without Claude and without a GPU."""
import json
import re
import subprocess
import unittest
from pathlib import Path

from test_practices import PracticeBase
from test_proof import LAST, ROOT
from test_proof import GpuProfileTest as _Gpu
from test_trace import FAST, SLOW

from aiperf import checklist, hwprobe, practices, scenarios, settings, steps, takeaways

try:
    import re._constants as _sc
    import re._parser as _sp
except ImportError:  # Python 3.9 and 3.10
    import sre_constants as _sc
    import sre_parse as _sp

GPU_WORDS = re.compile(r"\b(?:gpus?|cuda|nvidia\w*|nsight|vram|nccl|kernels?)\b", re.I)
DATA = "The data wait is the largest part, 300 of 470 ms, because the GPU waits for the loader, so I raise the workers first."


def example(pattern: str) -> str:
    """A short text that the pattern finds: the first branch of each choice, each repeat as few times as it allows, or once."""
    one = [0]

    def walk(tree) -> str:
        out = ""
        for op, av in tree:
            if op is _sc.LITERAL:
                out += chr(av)
            elif op is _sc.NOT_LITERAL:
                out += "y" if chr(av) == "x" else "x"
            elif op is _sc.ANY:
                out += " "
            elif op is _sc.IN:
                got = next((chr(a) if o is _sc.LITERAL else chr(a[0]) if o is _sc.RANGE else {_sc.CATEGORY_DIGIT: "1", _sc.CATEGORY_SPACE: " "}.get(a, "a") for o, a in av if o in (_sc.LITERAL, _sc.RANGE, _sc.CATEGORY)), "a")
                out += got
            elif op in (_sc.MAX_REPEAT, _sc.MIN_REPEAT):
                lo, _, sub = av
                out += walk(sub) * (lo or one[0])
            elif op is _sc.SUBPATTERN:
                out += walk(av[-1])
            elif op is _sc.BRANCH:
                out += walk(av[1][0])
        return out
    got = ""
    for one[0] in (0, 1):
        got = walk(_sp.parse(pattern))
        if re.search(pattern, f" {got} ", re.I):
            break
    return got


def inventory(**more) -> dict:
    """A machine on which nothing stands out, with one GPU."""
    gpu = {"index": "0", "name": "NVIDIA H100 80GB HBM3", "memory.total": "81559", "memory.used": "1", "persistence_mode": "Enabled", "mig.mode.current": "Disabled", "ecc.mode.current": "Enabled", "temperature.gpu": "40"}
    inv = {"accelerator": {"status": "usable", "kind": "nvidia", "count": 1}, "memory": {"total_gb": 512, "available_gb": 480, "swap_total_gb": 0, "swap_free_gb": 0, "thp": "madvise", "memlock_limit": "unlimited"},
           "cpu": {"governor": "performance"}, "numa": {"count": 1}, "nvidia": {"gpus": [gpu], "nvlink": ""}, "network": {"nics": []}, "storage": {"filesystems": []}, "host": {}, "power": {}}
    for k, v in more.items():
        inv[k] = {**inv.get(k, {}), **v} if isinstance(v, dict) else v
    return inv


class EveryLineTest(unittest.TestCase):
    """Section 9 of the brief: each line has a way into a job, a job that needs it takes that way, and one that does not need it stays clear of it."""

    def facts(self, item: dict) -> dict:
        w = item["applies_when"]
        return {"gpus": 99, "nodes": 99, "has": [*(w.get("needs") or ["nvidia_gpu"]), "container"], "task": (w.get("task") or [None])[0], "inventory": True, "model_type": None}

    def picked(self, item: dict, fits: set, said: str) -> bool:
        return item["id"] in [x["id"] for x in settings.pick(fits, self.facts(item), set(), False, "", "", said, False)[0]]

    def test_each_item_comes_up_where_it_is_needed_and_not_elsewhere(self):
        fields = set(settings.FIELDS)
        for line in takeaways.load():
            for name in line.get("item") or []:
                x = next(i for i in checklist.items() if i["id"] == name)
                if not x.get("fits"):
                    continue  # one of the items that every job of the team routes checks, outside this map
                main = {x["fits"][0]} if x["fits"][0] != "any" else {"compute"}
                said = " ".join([*(x["applies_when"].get("engine") or []), *(["docker"] if x.get("container") else []), example(x["sign"]) if x.get("sign") else ""])
                with self.subTest(line=line["id"], item=name):
                    self.assertTrue(self.picked(x, main, said), said)
                    other = fields - set(x["fits"])
                    if "any" in x["fits"]:
                        self.assertTrue(x.get("sign"), "an item for any field needs a sign, or it would come up in every job")
                        self.assertFalse(self.picked(x, {"compute"}, ""))
                    else:
                        self.assertFalse(self.picked(x, other, said), "shown for a field it does not fit")

    def test_each_finding_comes_from_the_machine_that_has_it_and_not_from_one_without(self):
        made = {
            "MULTI_NUMA": inventory(numa={"count": 2}), "GPU_PERSISTENCE_OFF": inventory(nvidia={"gpus": [dict(inventory()["nvidia"]["gpus"][0], persistence_mode="Disabled")]}),
            "MIG_ENABLED": inventory(nvidia={"gpus": [dict(inventory()["nvidia"]["gpus"][0], **{"mig.mode.current": "Enabled"})]}), "THP_ALWAYS": inventory(memory={"thp": "always"}),
            "MEMLOCK_LOW": inventory(memory={"memlock_limit": 65536}), "CGROUP_LIMITS": inventory(host={"cgroup_limits": {"memory_gb": 8}}), "CPU_GOVERNOR": inventory(cpu={"governor": "powersave"}),
            "GPU_HOT": inventory(nvidia={"gpus": [dict(inventory()["nvidia"]["gpus"][0], **{"temperature.gpu": "86"})]}),
            "ECC_OFF": inventory(nvidia={"gpus": [dict(inventory()["nvidia"]["gpus"][0], **{"ecc.mode.current": "Disabled"})]}),
            "NVLINK_INACTIVE": inventory(nvidia={"gpus": [inventory()["nvidia"]["gpus"][0]] * 2, "nvlink": "GPU 0: Link 0: <inactive>"}),
            "MTU_SMALL": inventory(network={"nics": [{"name": "ib0", "speed_mbps": 200000, "mtu": 1500, "virtual": False}]}),
            "SWAP_IN_USE": inventory(memory={"swap_total_gb": 8, "swap_free_gb": 2}), "MEMORY_PRESSURE": inventory(memory={"pressure_some_avg10": 25}),
        }
        clean = {x["code"] for x in hwprobe.findings(inventory())}
        self.assertEqual(clean, set())
        for line in takeaways.load():
            for code in line.get("finding") or []:
                with self.subTest(line=line["id"], finding=code):
                    self.assertIn(code, list(made), "add a made-up machine for it here")
                    self.assertIn(code, {x["code"] for x in hwprobe.findings(made[code])})
                    self.assertIn(code, settings.FINDINGS)
        desktop = inventory(nvidia={"gpus": [dict(inventory()["nvidia"]["gpus"][0], name="NVIDIA GeForce RTX 4090", **{"ecc.mode.current": "Disabled"})]})
        self.assertNotIn("ECC_OFF", {x["code"] for x in hwprobe.findings(desktop)}, "a desktop card has no error correction to keep on")
        self.assertIn("SMALL_SHM", {x["code"] for x in hwprobe.findings(inventory(host={"container": True}, memory={"shm_mb": 64}))})
        self.assertNotIn("SMALL_SHM", {x["code"] for x in hwprobe.findings(inventory(host={"container": False}, memory={"shm_mb": 64}))})
        self.assertIn("DEBUG_ENV_SET", {x["code"] for x in hwprobe.findings(inventory(env={"CUDA_LAUNCH_BLOCKING": "1"}))})
        self.assertIn("NCCL_ENV_OVERRIDE", {x["code"] for x in hwprobe.findings(inventory(env={"NCCL_P2P_DISABLE": "1"}))})
        self.assertIn("NCCL_ENV_OVERRIDE", {x["code"] for x in hwprobe.findings(inventory(env={"NCCL_DEBUG": "INFO"}))})

    def test_steps_practices_guides_and_reasons(self):
        guides = {s["id"] for s in scenarios.load()["scenarios"]}
        for line in takeaways.load():
            with self.subTest(line["id"]):
                self.assertLessEqual(set(line.get("step") or []), set(steps.NAMES))
                self.assertLessEqual(set(line.get("practice") or []), set(practices.NAMES))
                self.assertLessEqual(set(line.get("guide") or []), guides)
                level = takeaways.level(line)
                if level == "known":
                    self.assertTrue(line.get("stays"), "a line that stays in a guide says why")
                if level == "left out":
                    self.assertGreater(len(line["left_out"].split()), 3)

    def test_the_counts_of_the_list(self):
        rows = takeaways.load()
        chapters = [x for x in rows if not x["id"].startswith("A.")]
        self.assertEqual((len(chapters), len(rows) - len(chapters)), (163, 180))
        self.assertEqual([x["id"] for x in rows if takeaways.level(x) == "known"], ["A.21"])
        self.assertEqual(sorted(x["id"] for x in rows if takeaways.level(x) == "left out"), sorted(["2.8", "20.1", "20.2", "20.4", "20.5", "A.12", "A.43", "A.174", "A.176"]))

    def test_every_guide_can_be_reached_from_a_job_that_fits_it(self):
        for s in scenarios.load()["scenarios"]:
            with self.subTest(s["id"]):
                got = [x["id"] for x in scenarios.candidates(s["seen_as"][0], s["seen_as"][0], 3)]  # a part of the time and the user's words
                self.assertIn(s["id"], got)


class WholeJobTest(PracticeBase):
    """The jobs that section 8 of the brief names, through commands of a system (`./ctl`) with a stand-in for nvidia-smi. The GPU programs are in GpuProgramTest."""

    def job(self, goal, *commands, files=None, gpu=True, last=LAST):
        for f, t in (files or {}).items():
            (self.p / f).write_text(t)
        if gpu:
            self.with_gpu()
        self.perf(goal)
        self.said = ""
        for c in commands:
            r = self.bash(c[0], c[1], why=c[2] if len(c) > 2 else None)
            self.said += r.stdout + r.stderr
        r = self.stop("done." + last + self.checks())
        self.said += r.stdout + r.stderr
        if r.returncode == 2:
            self.stop("done", again=True)
        doc = json.loads(self.perfctl("--json", "steps").stdout)
        self.assertEqual([x["step"] for x in doc["steps"]], list(steps.NAMES))
        self.assertTrue(all(x["state"] in steps.STATES for x in [*doc["steps"], *doc["practices"]]))
        shown = list((self.p / ".perf/trace").glob("0*/settings.json"))
        self.shown = [x["id"] for x in json.loads(shown[0].read_text())["shown"]] if shown else []
        self.guides = [g for p in (self.p / ".perf/trace").glob("0*/shown.json") for x in json.loads(p.read_text()) for g in x["guides"]]
        return {x["step"]: x for x in doc["steps"]}, {x["practice"]: x for x in doc["practices"]}

    def test_training_that_waits_for_data(self):
        st, pr = self.job("training on one GPU is slow, step time must drop", ("./ctl train --steps 50", "step_ms: 470\nsamples_per_s: 68"), ("./ctl profile", "data wait: 300 ms\nforward: 90 ms\nbackward: 80 ms"),
                          ("./ctl set workers 8", "ok", DATA), ("./ctl train --steps 50", "step_ms: 200\nsamples_per_s: 160"))
        self.assertEqual(st["split"]["state"], "done")
        self.assertEqual(st["ranking"]["evidence"]["largest"], "data_wait")
        self.assertLessEqual({"dataloader-workers", "prefetch"}, set(self.shown))
        self.assertFalse({"nccl-path", "kernel-regime", "slowest-rank", "prefix-caching"} & set(self.shown))
        self.assertIn("gpu-waits-for-data", self.guides)
        self.assertNotIn("straggler", self.guides)
        self.assertEqual(pr["confirmed"]["state"], "missing", "the data wait was not measured again after the change")
        self.assertFalse(list((self.p / ".perf/trace").glob("0*/machine.json")), "a system reached through commands: this machine is not the one that matters, so only the checklist is used")

    def test_out_of_memory(self):
        self.job("training on one GPU runs out of memory at batch 64", ("./ctl train --steps 50", "RuntimeError: CUDA out of memory. Tried to allocate 2.00 GiB"), ("./ctl profile", "activations: 300 ms\nforward: 90 ms\noptimizer: 80 ms"))
        self.assertTrue({"gradient-accumulation", "recompute-activations", "steady-allocations", "offload-cold-tensors"} & set(self.shown), self.shown)
        self.assertFalse({"dataloader-workers", "nccl-path", "prefix-caching"} & set(self.shown))
        self.assertIn("out-of-memory", self.guides)

    def test_serving_with_a_slow_first_token(self):
        st, pr = self.job("our vllm service has a slow first token, 1 GPU", ("./ctl bench --json", json.dumps({"ttft_p99_ms": 900, "itl_p99_ms": 30, "completed": 200})), ("./ctl profile", "prefill: 300 ms\nqueue: 90 ms\ndecode: 80 ms"))
        self.assertEqual(st["goal"]["evidence"]["metric"], "ttft_p99_ms")
        self.assertEqual(pr["tail"]["state"], "done")
        self.assertIn("chunked-prefill", self.shown)
        self.assertFalse({"dataloader-workers", "split-prefill-decode", "nccl-path"} & set(self.shown), "one GPU: no split over several")
        self.assertIn("slow-first-token", self.guides)

    def test_a_slow_container(self):
        self.job("inference in a docker container on one GPU is slower than on the host", ("docker exec web ./bench", "step_ms: 470"), ("docker exec web ./profile", "data loading: 300 ms\nforward: 90 ms\nbackward: 80 ms"))
        self.assertIn("container-overhead", self.shown)
        self.assertIn("container-slower", self.guides)
        self.assertFalse({"straggler", "weak-multi-gpu-scaling"} & set(self.guides))

    def test_several_gpus_with_a_slow_rank(self):
        st, pr = self.job("training on 8 GPUs, one rank is slow", ("./ctl train", "step_ms: 470"), ("./ctl ranks", "time (ms): rank fwd  allreduce  total   (world size 8)\n  r0   180.0   60.0   240.0\n  r1   380.0   62.0   442.0"))
        self.assertEqual(pr["scaling"]["state"], "done")
        self.assertEqual(self.shown[0], "slowest-rank")
        self.assertIn("straggler", self.guides)

    def test_a_slow_kernel(self):
        self.job("my CUDA kernel is slow on the GPU", ("./work", "kernel: 300 ms\nsetup: 20 ms\ncheck: 10 ms"), ("ncu --import work.ncu-rep --page details", "achieved occupancy: 12%"), files={"work.cu": "__global__ void work(float* a) { a[0] = 1; }\n"})
        self.assertLessEqual({"kernel-regime", "kernel-launch-size"}, set(self.shown))
        self.assertFalse({"dataloader-workers", "torch-compile", "prefix-caching"} & set(self.shown))
        self.assertIn("slow-kernel", self.guides)

    def test_an_ordinary_cpu_program_hears_nothing_about_gpus(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        out = [self.bash("python3 app.py"), self.bash("python3 phases.py", "read: 0.10 s\nsum: 0.48 s\nwrite: 0.11 s"),
               self.edit("app.py", FAST, why="The sum is the largest part, 0.48 of 0.69 s, because a Python loop adds one number at a time, so I use the built-in sum."), self.edit("app.py", FAST),
               self.bash("python3 app.py"), self.stop("app.py is faster now."), self.stop("done", again=True)]
        said = "\n".join(r.stdout + r.stderr for r in out) + self.report()
        self.assertIn("`goodput:`", said, "the step is still asked for")
        self.assertIsNone(GPU_WORDS.search(said), GPU_WORDS.search(said) and said[max(0, GPU_WORDS.search(said).start() - 200):GPU_WORDS.search(said).end() + 100])
        self.assertFalse(list((self.p / ".perf/trace").glob("0*/machine.json")))


class GpuProgramTest(_Gpu):
    """GPU programs that AIPERF runs itself: one real profile before the first change (here a stand-in for Nsight Systems), and what it shows decides the checks."""

    @staticmethod
    def tables(kernels, copies=(), names=()):
        s = "create table StringIds(id, value); create table CUPTI_ACTIVITY_KIND_KERNEL(deviceId, start, end, shortName); create table CUPTI_ACTIVITY_KIND_MEMCPY(deviceId, start, end); create table OSRT_API(nameId, start, end);"
        s += "".join(f"insert into StringIds values ({i}, '{n}');" for i, n in enumerate(names, 1))
        s += "".join(f"insert into CUPTI_ACTIVITY_KIND_KERNEL values (0, {a}000000, {b}000000, {n});" for n, a, b in kernels)
        return s + "".join(f"insert into CUPTI_ACTIVITY_KIND_MEMCPY values (0, {a}000000, {b}000000);" for a, b in copies)

    def job(self, tables, model, *more):
        self.nsys(tables)
        (self.p / "model.py").write_text(model)
        self.perf("training with train.py is slow")
        self.bash("python3 train.py")
        r = self.edit("model.py", model.replace("0.05", "0.01"), why="The largest part goes first, because the profile shows it.")
        self.assertEqual(r.returncode, 2, "the first change waits for a profile")
        go = re.search(r"`(python3 \S+ profile --device gpu -- python3 train.py)`", r.stderr).group(1)
        got = subprocess.run(["bash", "-c", go], cwd=self.p, env=self.env, capture_output=True, text=True)
        self.told = self.hook("post_bash", tool_name="Bash", tool_use_id="p", tool_input={"command": go}, tool_response={"stdout": got.stdout, "stderr": got.stderr}).stdout
        for cmd, out in more:
            self.told += self.bash(cmd, out).stdout
        r = self.edit("model.py", model.replace("0.05", "0.01"), why="The kernels are the largest part, because the GPU computes all the time, so I cut the work there.")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = {x["step"]: x for x in steps.evaluate(self.m)["steps"]}
        self.shown = [x["id"] for x in json.loads(next((self.p / ".perf/trace").glob("0*/settings.json")).read_text())["shown"]]
        return got.stdout, doc

    def test_a_slow_model_step(self):
        out, doc = self.job(self.tables([(1, 100, 900)], names=["gemm_kernel"]), self.MODEL.replace("import time", "import time\nimport torch"))
        self.assertIn("gpu_working_share_pct=100.0", out)
        self.assertEqual((doc["goodput"]["state"], doc["split"]["state"]), ("done", "done"), "one kernel that has all the time is a split of the GPU's time")
        self.assertNotIn("a_sample_of_at_most", json.dumps(doc), "the length of the sample is no part")
        self.assertIn("mixed-precision", self.shown)
        self.assertNotIn("dataloader-workers", self.shown)

    def test_copies_between_cpu_and_gpu(self):
        model = self.MODEL.replace("import time", "import time\nimport torch\nfrom torch.utils.data import DataLoader")
        out, doc = self.job(self.tables([(1, 0, 100)], copies=[(100, 800)], names=["relu"]), model)
        self.assertIn("gpu_copy_share_pct=87.5", out)
        self.assertEqual(doc["ranking"]["evidence"]["largest"], "gpu_copy_share_pct")
        self.assertIn("pin-memory", self.shown)
        self.assertFalse({"mixed-precision", "kernel-regime"} & set(self.shown))

    def test_torch_compile_that_compiles_again(self):
        model = self.MODEL.replace("import time", "import time\nimport torch\nmodel = torch.compile(model)")
        self.job(self.tables([(1, 0, 600)], names=["triton_poi_fused"]), model, ("TORCH_LOGS=recompiles python3 train.py", "step_ms: 50\n" + "Recompiling function forward in model.py\n" * 4))
        self.assertIn("the compiler starts again and again", self.told)
        self.assertIn("no-recompiles", self.shown, "the compiler's message is a sign of something new")
        self.assertEqual(next(x for x in steps.evaluate(self.m)["practices"] if x["practice"] == "fallback")["state"], "missing")


for _k in [k for k in dir(_Gpu) if k.startswith("test_")]:  # they run in test_proof
    setattr(GpuProgramTest, _k, None)


class RepeatTest(PracticeBase):
    """Section 6 A: `perfctl reproduce` writes a script that does the work again, and a step that failed then too is no new error."""

    def failed(self, cmd, said):
        self.n += 1
        call = {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": str(self.n)}
        self.says({"type": "tool_use", "id": str(self.n), "name": "Bash", "input": {"command": cmd}})
        self.hook("pre_bash", **call)
        self.hook("post_bash", hook_event_name="PostToolUseFailure", error=said, **call)

    def test_a_step_that_failed_in_the_job_too_is_no_new_error(self):
        from test_trace import p95
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl profile", "queue wait: 300 ms\ntokenizer: 40 ms\ndecode: 60 ms")
        self.failed("./ctl compare --json dropped", "Error: the version dropped is gone")  # broke: it measured nothing, so it is not done again
        self.failed("./ctl bench --json --check", p95(390) + "\nError: p95 is above the goal")  # measured, and ended with an error then too
        why = "The queue wait is the largest part, 300 of 400 ms, because requests wait for a free slot, so I raise the batch limit first.\nlimit: waiting, the queue holds requests back"
        self.assertEqual(self.bash("./ctl set batch 8", "ok", why=why).returncode, 0)
        self.bash("./ctl bench --json", p95(150))
        self.stop("done" + LAST, again=True)
        to = self.p.parent / "again"
        self.assertEqual(self.perfctl("reproduce", "--to", str(to)).returncode, 0)
        (self.p / "ctl").write_text("#!/bin/sh\necho \"$@\" >> calls\ncase \"$*\" in *--check*|compare*) exit 1;; esac\nexit 0\n")
        (self.p / "ctl").chmod(0o755)
        r = subprocess.run(["bash", str(to / "steps.sh"), "yes"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ended with code 1, and with an error then too", r.stdout)
        self.assertNotIn("These steps ended with an error", r.stdout)
        self.assertEqual((self.p / "calls").read_text().splitlines(), ["bench --json", "profile", "bench --json --check", "set batch 8", "bench --json"])


class RepairTest(PracticeBase):
    """One test for each fault that the work of D-042 found and repaired."""

    def test_guides_fit_the_kind_of_job(self):
        by = {s["id"]: s for s in scenarios.load()["scenarios"]}
        self.assertFalse(scenarios.fits(by["gpu-waits-for-data"], False, False, False), "a program without a GPU")
        self.assertFalse(scenarios.fits(by["straggler"], True, False, True), "one GPU")
        self.assertFalse(scenarios.fits(by["tail-latency"], False, False, False), "no requests")
        self.assertTrue(scenarios.fits(by["tail-latency"], False, False, True))
        self.assertTrue(scenarios.fits(by["ordinary-program"], False, False, False))
        self.assertEqual([s["id"] for s in scenarios.candidates("loading data", "make main.py faster", 2, False, False, False) if s["id"] in scenarios.FOR_SEVERAL or s["area"] in scenarios.FOR_ACCELERATORS], [])

    def test_a_service_is_one_by_its_engine_or_its_name(self):
        for words in ("our vllm service", "the inference server", "an sglang endpoint", "slow first token"):
            self.assertTrue(practices.SERVES.search(words), words)
        self.assertFalse(practices.SERVES.search("make main.py faster"))

    def test_counters_that_may_not_be_read_are_quoted_once_with_the_setting(self):
        self.with_gpu()
        self.perf("my CUDA kernel is slow on the GPU")
        ncu = f"python3 {ROOT}/scripts/perfctl.py guard --memory-gb 4 --device gpu -- ncu --set full ./work"  # under the guard, as every heavy job
        r = self.bash(ncu, "==PROF== Connected to process 1\n==ERROR== ERR_NVGPUCTRPERM - The user does not have permission to access NVIDIA GPU Performance Counters on the target device 0.")
        self.assertIn("NVreg_RestrictProfilingToAdminUsers=0", r.stdout)
        self.assertIn("needs the user's yes", r.stdout)
        self.assertIn("Go on now without the counters", r.stdout)
        self.assertNotIn("NVreg", self.bash(ncu, "==ERROR== ERR_NVGPUCTRPERM").stdout, "once")
        self.stop("done" + LAST, again=True)
        self.assertIn("## The GPU's counters", self.report())

    def test_the_length_of_a_sample_is_no_part(self):
        from aiperf import fields, proof
        text = "Largest kernels, time on the GPU:\ngemm: 0.8 s\nrelu: 0.1 s\nA sample of at most 20 s by Nsight Systems, kept in x.sqlite."
        self.assertEqual([p["name"] for p in proof.parts(text, fields.read(text), None)], ["gemm", "relu"])

    def test_a_sign_in_a_later_output_brings_its_own_field(self):
        self.with_gpu()
        (self.p / "train.py").write_text("import torch\nmodel = torch.compile(model)\n")
        self.perf("python3 train.py is slow on the GPU")
        self.bash("python3 train.py", "forward: 300 ms\nbackward: 90 ms\ndata: 10 ms")
        r = self.bash("TORCH_LOGS=recompiles python3 train.py", "step_ms: 400\n" + "Recompiling function forward\n" * 4)
        self.assertIn("`no-recompiles`", r.stdout)

    def test_an_error_about_memory_points_to_memory(self):
        self.assertEqual(settings.field("activations"), {"memory"})
        self.assertTrue(re.search(settings.SIGNS["memory"], "torch.OutOfMemoryError: CUDA out of memory."))

    def test_a_straggler_in_the_words_is_waiting(self):
        for words in ("one rank is slow", "a straggler holds the others back", "the slowest GPU", "node 3 is behind"):
            self.assertTrue(settings.STRAGGLER.search(words) or re.search(r"\bslowest\b", words), words)
        self.assertFalse(settings.STRAGGLER.search("training on one GPU is slow"))

    def test_the_first_token_is_the_ttft(self):
        from aiperf import fields
        self.assertIn("ttft", fields.tokens(re.sub(*fields.SAME[1], "slow first token")))

    def test_lines_added_or_changed_against_the_book(self):
        by = {x["id"]: x for x in takeaways.load()}
        self.assertIn("tensor-cores-used", by["8.8"]["item"])
        self.assertEqual((by["A.139"].get("practice"), takeaways.level(by["A.139"])), (["precision"], "ensured"))
        self.assertIn("separate product", by["A.12"]["left_out"])


if __name__ == "__main__":
    unittest.main()
