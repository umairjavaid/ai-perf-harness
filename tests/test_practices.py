"""The working practices of the book's key takeaways (D-041): which apply, whether the record shows them, and what is asked for."""
import json
import re
import unittest
from pathlib import Path

from test_proof import LAST, ProofBase
from test_trace import p95

from aiperf import checklist, practices, proof, settings, steps

WHY = "The queue wait is the largest part, 300 of 400 ms, because requests wait for a free slot, so I raise the batch limit first. The tokenizer (40 ms) stays for later."
SPLIT = "queue wait: 300 ms\ntokenizer: 40 ms\ndecode: 60 ms"
SMI = "0, Test GPU, 00000000:01:00.0, 550.1, 24000, 100, 8.9, Enabled, Disabled, Disabled, 2500, 2500, 300, 300, 50, 4, 4, 16, 16, Disabled, Default"  # what `nvidia-smi --query-gpu` says about one GPU
GPU_PROGRAM = "import time, torch\nx = torch.ones(9).cuda()\nt = time.perf_counter()\ny = x @ x\n{wait}print('step_ms:', 1000 * (time.perf_counter() - t))\n"


class PracticeBase(ProofBase):
    def with_gpu(self):
        tools = self.p.parent / "bin"
        tools.mkdir()
        (tools / "nvidia-smi").write_text(f"#!/bin/sh\ncase \"$*\" in *index,name*) echo '{SMI}';; *) exit 0;; esac\n")
        (tools / "nvidia-smi").chmod(0o755)
        self.env["PATH"] = f"{tools}:{self.env['PATH']}"

    def now(self):
        doc = json.loads(self.perfctl("--json", "steps").stdout)
        self.assertEqual([x["practice"] for x in doc["practices"]], list(practices.NAMES))
        self.assertTrue(all(x["state"] in steps.STATES for x in doc["practices"]))
        return {x["practice"]: x for x in doc["practices"]}

    def state(self, name):
        return self.now()[name]["state"]


class SystemTest(PracticeBase):
    def job(self, goal="p95 must be under 200 ms", change="./ctl set batch 8", before=None, after=None, why=WHY):
        self.perf(goal)
        self.bash("./ctl bench --json", p95(400, **(before or {})))
        self.bash("./ctl profile", SPLIT)
        r = self.bash(change, "ok", why=why)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.bash("./ctl bench --json", p95(150, **(after or {})))

    def test_an_ordinary_job_is_asked_nothing_more(self):
        self.job()
        self.assertEqual(self.stop("p95 fell from 400 ms to 150 ms." + LAST).returncode, 0)
        now = self.now()
        self.assertEqual({k: x["state"] for k, x in now.items()}, {"limit": "stated", "confirmed": "missing", "fallback": "done", "precision": "not_applicable", "timing": "not_applicable", "tail": "done", "kernel": "not_applicable", "scaling": "not_applicable", "checks": "not_applicable"})
        self.assertIn("waiting", now["limit"]["reason"])
        self.assertIn("| The part that a change went after was measured again | **missing** |", self.report())

    def test_the_part_is_measured_again(self):
        self.job()
        self.bash("./ctl profile", SPLIT.replace("300", "50"))
        got = self.now()["confirmed"]
        self.assertEqual((got["state"], got["evidence"]["how"]), ("done", "change 1: queue_wait 300 ms before, 50 ms after"))
        self.assertNotIn("reason", got)

    def test_a_part_that_did_not_shrink_is_named(self):
        self.job()
        self.bash("./ctl profile", SPLIT)
        self.assertIn("did not get smaller: queue_wait (change 1)", self.now()["confirmed"]["reason"])

    def test_the_limit_is_asked_for_only_with_something_else(self):
        self.perf("p95 must be under 200 ms")
        r = self.bash("./ctl set batch 8", "ok", why="Batch first, it is the largest part.")
        self.assertIn("`limit:`", r.stderr)
        self.assertIn("`split:`", r.stderr)

    def test_a_change_without_a_reason_is_still_sent_back_and_asked_what_limits_it(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl profile", SPLIT)
        self.bash("./ctl set batch 8", "ok", why=WHY)
        r = self.bash("./ctl set batch 9", "ok")
        self.assertEqual(r.returncode, 2)
        self.assertIn("what limits it", r.stderr)

    def test_lower_precision_without_an_accuracy_is_asked_for_once_and_then_missing(self):
        self.job(change="./ctl set --dtype fp8")
        r = self.stop("p95 fell from 400 ms to 150 ms." + LAST)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(re.findall(r"`(\w+):`", r.stderr), ["precision"])  # `confirmed` alone would not be asked for, and is no use without a command
        self.assertEqual(self.stop("done", again=True).returncode, 0)
        self.assertEqual(self.state("precision"), "missing")

    def test_lower_precision_with_an_accuracy_before_and_after(self):
        self.job(change="./ctl set --dtype fp8", before={"accuracy": 0.81}, after={"accuracy": 0.80})
        got = self.now()["precision"]
        self.assertEqual(got["state"], "done")
        self.assertIn("accuracy 0.81 before and 0.8 after", got["evidence"]["how"])

    def test_a_line_of_claude_goes_before_missing_and_keeps_what_code_found(self):
        self.job(change="./ctl set --dtype fp8")
        r = self.perfctl("--json", "step", "tail", "--says", "the slowest requests come from one customer")
        self.assertEqual(json.loads(r.stdout)["state"], "done", r.stderr)  # what was printed goes before words
        self.stop("done" + LAST + "\nprecision: could not be measured, the service returns no scores")
        got = self.now()["precision"]
        self.assertEqual((got["state"], got["by"]), ("not_measured", "claude"))
        self.assertIn("lowers the precision", got["evidence"]["code_found"])

    def test_a_language_model_service_needs_first_and_later_tokens(self):
        self.job(goal="the vllm service is slow, p95 must be under 200 ms")
        self.assertIn("the time to the first token, the time per later token", self.now()["tail"]["reason"])
        self.bash("./ctl bench --json", p95(150, ttft_p99_ms=90, itl_p99_ms=12))
        self.assertEqual(self.state("tail"), "done")

    def test_an_average_alone_hides_slow_requests(self):
        self.perf("raise the requests per second that ./ctl serves")
        self.bash("./ctl bench --json", json.dumps({"rps": 100, "mean_ms": 20}))
        self.assertIn("p95 or p99", self.now()["tail"]["reason"])

    def test_several_gpus_need_communication_and_the_slowest(self):
        self.job(goal="training on 8 GPUs is slow, p95 must be under 200 ms")
        self.assertEqual(self.state("scaling"), "missing")
        self.bash("./ctl ranks", "time (ms): rank fwd  allreduce  total   (world size 2)\n  r0   180.0   60.0   240.0\n  r1   180.0   62.0   242.0")
        self.assertEqual(self.state("scaling"), "done")
        self.assertEqual([x for x in ("1 GPU", "8 CPUs", "--nproc-per-node 1", "a 4090 GPU") if practices.MANY.search(x)], [])

    def test_a_slow_path_is_named_once_and_gone_when_the_same_command_no_longer_says_it(self):
        self.perf("training on 2 GPUs is slow, make ./ctl faster")
        line = "node1:77 NCCL INFO Channel 00/0 : 0[0] -> 1[1] [send] via NET/Socket/0"
        r = self.bash("./ctl bench --json", p95(400) + "\n" + line)
        self.assertIn("NCCL sends data over plain network sockets", r.stdout)
        self.assertNotIn("NCCL", self.bash("./ctl bench --json", p95(400) + "\n" + line).stdout)
        self.assertEqual(self.state("fallback"), "missing")
        self.bash("./ctl bench --json", p95(200))
        self.assertEqual(self.state("fallback"), "done")
        self.assertIn("gone in the last run", self.now()["fallback"]["evidence"]["how"])

    def test_the_flag_switches_all_of_it_off(self):
        self.env["AIPERF_FLAG_PRACTICES"] = "off"
        self.job(change="./ctl set --dtype fp8")
        self.assertNotIn("sockets", self.bash("./ctl bench", p95(150) + "\nvia NET/Socket/0").stdout)
        self.assertEqual(self.stop("done" + LAST).returncode, 0)
        self.assertNotIn("practices", json.loads(self.perfctl("--json", "steps").stdout))
        self.assertNotIn("working practices", self.report())


class ProgramTest(PracticeBase):
    def program(self, old, new, why="The matmul is the largest part, 80%, and limited by computing, so it goes first.", goal="lower step_ms of python3 app.py"):
        (self.p / "app.py").write_text(old)
        self.perf(goal)
        self.bash("python3 app.py", "step_ms: 40.0 ms")
        if new:
            self.edit("app.py", new, why=why)
            self.edit("app.py", new, why=why)
            self.bash("python3 app.py", "step_ms: 20.0 ms")

    def test_a_clock_that_does_not_wait_for_the_gpu(self):
        self.with_gpu()
        self.program(GPU_PROGRAM.format(wait=""), None)
        got = self.now()["timing"]
        self.assertEqual(got["state"], "missing")
        self.assertIn("app.py reads the clock around GPU work", got["reason"])

    def test_a_clock_that_waits(self):
        self.with_gpu()
        self.program(GPU_PROGRAM.format(wait="torch.cuda.synchronize()\n"), None)
        self.assertEqual(self.state("timing"), "done")

    def test_without_a_gpu_neither_the_clock_nor_a_missing_one_is_a_finding(self):
        self.env["PATH"] = "/usr/bin:/bin"
        self.program(GPU_PROGRAM.format(wait=""), None)
        self.bash("python3 app.py", "UserWarning: CUDA initialization: no driver\nstep_ms: 40 ms")
        self.assertEqual((self.state("timing"), self.state("fallback")), ("not_applicable", "done"))

    def test_code_that_lowers_the_precision(self):
        self.program("step = 'float32'\n", "import torch\nwith torch.autocast('cuda', dtype=torch.bfloat16):\n    pass\n")
        self.assertIn("app.py lowers the precision", self.now()["precision"]["reason"])

    def test_a_precision_that_was_there_before_or_stands_in_a_comment_is_no_change(self):
        self.program("a = 'int8'\nb = 1\n", "a = 'int8'\n# fp16 would be next\nb = 2\n")
        self.assertEqual(self.state("precision"), "not_applicable")

    def test_an_own_kernel_needs_a_trial_of_the_built_in_one(self):
        new = "import triton\n@triton.jit\ndef k(x): pass\n"
        self.program("x = 1\n", new)
        self.assertEqual(self.state("kernel"), "missing")

    def test_an_own_kernel_after_the_compiler_was_tried(self):
        self.program("x = 1\n", "import triton\n@triton.jit\ndef k(x): pass\n", why="torch.compile left the matmul at 80%, and it is limited by memory bandwidth, so an own kernel comes first.")
        got = self.now()["kernel"]
        self.assertEqual(got["state"], "stated")
        self.assertIn("torch.compile", got["evidence"]["how"])


class SettingsTest(PracticeBase):
    """The machine is read once, and what fits the largest measured part is shown with it."""
    SPLIT = "step_ms: 100 ms\ndata_wait: 60 ms\nforward: 40 ms"

    def begin(self, source="import torch\nloader = torch.utils.data.DataLoader(data)\n", goal="python3 train.py is slow on the GPU"):
        self.with_gpu()
        (self.p / "train.py").write_text(source)
        self.perf(goal)

    def shown(self):
        return json.loads(next((self.p / ".perf/trace").glob("*/settings.json")).read_text())

    def said(self, r):
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else ""

    def test_shown_at_the_first_split_with_the_guides_and_once(self):
        self.begin()
        first = self.said(self.bash("python3 train.py", self.SPLIT))
        self.assertIn("the largest measured part is data_wait, 60 ms", first)
        self.assertIn("worth a check for data_wait", first)
        ids = [x["id"] for x in self.shown()["shown"]]
        self.assertTrue(0 < len(ids) <= settings.MOST, ids)
        self.assertTrue(all(f"`{x}`" in first for x in ids))
        self.assertTrue((next((self.p / ".perf/trace").glob("*")) / "machine.json").exists())
        self.assertNotIn("worth a check", self.said(self.bash("python3 train.py", self.SPLIT)))

    def test_what_the_code_already_sets_is_not_shown(self):
        self.begin("import torch\nloader = torch.utils.data.DataLoader(data, num_workers=8, pin_memory=True, prefetch_factor=4, persistent_workers=True)\n")
        self.bash("python3 train.py", self.SPLIT)
        doc = self.shown()
        self.assertIn("dataloader-workers", doc["already"])
        self.assertNotIn("dataloader-workers", [x["id"] for x in doc["shown"]])

    def test_each_one_needs_an_answer_and_a_change_that_names_it_is_one(self):
        self.begin()
        self.bash("python3 train.py", self.SPLIT)
        ids = [x["id"] for x in self.shown()["shown"]]
        self.edit("train.py", "import torch\nloader = torch.utils.data.DataLoader(data, num_workers=8)\n", why="data_wait is the largest part, 60 of 100 ms, because the loader waits for data on one worker.")
        self.bash("python3 train.py", self.SPLIT.replace("60", "10").replace("100", "50"))
        got = self.now()["checks"]
        self.assertEqual(got["state"], "missing")
        self.assertEqual({x["id"]: x["state"] for x in got["evidence"]["settings"]}["dataloader-workers"], "tried")
        ids = [x["id"] for x in self.shown()["shown"]]  # the next largest part brought up its own
        r = self.stop("Faster." + LAST)
        self.assertIn("checks", r.stdout + r.stderr)
        ids = [x["id"] for x in self.shown()["shown"]]  # the forward pass became the largest part after the change, so its own checks came too
        self.stop("Faster." + LAST + "\nchecks: " + "; ".join(f"{x}: left, because no measurement points to it" for x in ids if x != "dataloader-workers"), again=True)
        got = self.now()["checks"]
        self.assertEqual(got["state"], "stated", got)
        self.assertEqual({x["state"] for x in got["evidence"]["settings"]}, {"tried", "left"} if len(ids) > 1 else {"tried"})
        self.assertIn("## The machine", settings.section(next((self.p / ".perf/trace").glob("0*"))))

    def test_an_ordinary_program_is_shown_nothing(self):
        (self.p / "main.py").write_text("print(1)\n")
        self.perf("python3 main.py is slow")
        self.assertNotIn("worth a check", self.said(self.bash("python3 main.py", "load: 300 ms\nparse: 40 ms\nwrite: 60 ms")))

    def test_the_sum_of_the_parts_is_no_part_however_it_is_read(self):
        rows = lambda **k: [{"name": n, "s": s} for n, s in k.items()]  # noqa: E731
        names = lambda r: [x["name"] for x in proof.without_the_sum(r)]  # noqa: E731
        self.assertEqual(names(rows(step_ms=0.1, data_wait=0.06, forward=0.04)), ["data_wait", "forward"])
        self.assertEqual(names(rows(step_ms=0.1, data_wait=0.03, forward=0.02)), ["step_ms", "data_wait", "forward"])
        self.assertEqual(names(rows(decode=0.1, prefill=0.06, queue=0.04)), ["decode", "prefill", "queue"])

    def test_the_field_of_a_part(self):
        for name, want in {"data_wait_ms": "data", "h2d_copy": "copy", "all_reduce": "network", "tokenizer": "cpu", "queue_wait": "queue", "forward": "compute", "load weights": "start", "grandchild": None}.items():
            with self.subTest(name):
                self.assertTrue(want in settings.field(name) if want else not settings.field(name), settings.field(name))

    def test_answers_are_told_apart(self):
        d = Path(self.p) / "x"
        d.mkdir()
        (d / "settings.json").write_text(json.dumps({"shown": [{"id": x} for x in ("a-b", "c-d", "e-f", "g-h", "i-j")]}))
        got, _ = settings.states(d, [], "", "a-b: tried, no gain; c-d already set; e-f: does not apply; g-h left, because it needs your yes")
        self.assertEqual([x["state"] for x in got], ["tried", "already set", "does not apply", "left", "missing"])

    def test_every_item_and_finding_has_known_fields(self):
        for x in checklist.items():
            self.assertLessEqual(set(x.get("fits") or []), set(settings.FIELDS) | {"any"}, x["id"])
            self.assertFalse("any" in (x.get("fits") or []) and not x.get("sign"), x["id"])
            for k in ("seen", "only", "sign", "hint"):
                re.compile(x.get(k) or "")
        for v in settings.FINDINGS.values():
            self.assertLessEqual(set(v.split()) - {"any"}, set(settings.FIELDS))
        self.assertLessEqual(set(settings.INSTEAD), {x["id"] for x in checklist.items()})


class SpecTest(unittest.TestCase):
    def test_every_pattern_finds_the_message_it_is_for_and_no_ordinary_line(self):
        real = {"cpu-not-gpu": "UserWarning: CUDA initialization: Found no NVIDIA driver", "gloo": "backend='gloo'", "sockets": "Channel 01 : 0[0] -> 1[0] [receive] via NET/Socket/1",
                "no-peer-to-peer": "unable to enable P2P, falling back to copy", "recompiling": "Recompiling function f in a.py:3", "recompile-limit": "torch._dynamo hit config.recompile_limit (8)",
                "graph-break": "Graph break in user code at a.py:4", "slow-attention": "Flash attention kernel not used because:", "tensor-cores": "TensorFloat32 tensor cores for float32 matrix multiplication available but not enabled.",
                "offloaded": "Some parameters are on the meta device because they were offloaded to the cpu.", "preempted": "Sequence group 9 is preempted by PreemptionMode.RECOMPUTE mode because there is not enough KV cache space.",
                "throttled": "        SW Thermal Slowdown               : Active", "too-many-workers": "This DataLoader will create 16 worker processes in total. Our suggested max number of worker in current system is 4",
                "tokenizer-serial": "The current process just got forked, after parallelism has already been used. Disabling parallelism to avoid deadlocks", "other": "WARNING: falling back to CPU"}
        fine = ["SW Power Cap : Active", "SW Thermal Slowdown : Not Active", "backend=nccl", "NCCL INFO NET/Socket : Using [0]eth0", "Graph breaks: 0", "sales are falling back to normal", "p95: 400 ms", "cuda is available"]
        paths = practices.spec()["slow_paths"]
        self.assertEqual({x["id"] for x in paths}, set(real))
        for x in paths:
            self.assertRegex(real[x["id"]], re.compile(x["find"], re.I))
            self.assertEqual([f for f in fine if re.search(x["find"], f, re.I)], [], x["id"])

    def test_names_are_free_and_documented(self):
        self.assertFalse(set(practices.NAMES) & set(steps.NAMES))
        text = (Path(practices.SPEC).parents[1] / "docs/COMPONENTS.md").read_text()
        for k in practices.NAMES:
            self.assertIn(f"| `{k}` |", text)


if __name__ == "__main__":
    unittest.main()
