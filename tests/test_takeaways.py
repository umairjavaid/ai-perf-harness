"""Every key takeaway of the book has a way into a job, and one made-up case for each chapter: the right ones come up, wrong ones stay away (D-041)."""
import json
import re
import unittest
from pathlib import Path

from test_practices import PracticeBase
from test_proof import GpuProfileTest as _Gpu

from aiperf import checklist, hwprobe, practices, scenarios, settings, steps, takeaways

ROOT = Path(__file__).resolve().parents[1]
TORCH = "import torch\nfrom torch.utils.data import DataLoader\nloader = DataLoader(data)\nfor x, y in loader:\n    loss = model(x.cuda(), y).backward()\n    opt.step()\n"
KERNEL = "__global__ void work(float* a) { a[0] = 1; }\n"
# chapter: (goal, files, command, what it prints, must be shown, must not be shown). Without files the system is reached through commands.
CASES = {
    "2 superchip": ("training on a GH200 superchip is slow, we have one GPU", {}, "./ctl profile", "optimizer offload: 300 ms\nforward: 90 ms\nbackward: 80 ms", {"superchip-memory", "offload-cold-tensors"}, {"numa-pinning", "nccl-path", "kernel-regime", "prefix-caching"}),
    "2 heat": ("training on one GPU gets slower over time", {}, "./ctl profile", "throttled: 300 ms\nforward: 90 ms\nbackward: 80 ms\ngpu temperature 87 C", {"clocks-and-heat"}, {"nccl-path", "prefetch", "prefix-caching"}),
    "3 host": ("training on one GPU server is slow", {}, "./ctl profile", "copy to gpu: 300 ms\nforward: 90 ms\nbackward: 80 ms", {"pin-memory"}, {"prefix-caching", "nccl-path", "kernel-regime"}),
    "4 network": ("training on 4 nodes with 32 GPUs is slow, infiniband", {}, "./ctl profile", "all_reduce: 300 ms\nforward: 90 ms\nbackward: 80 ms", {"nccl-path", "overlap-communication"}, {"dataloader-workers", "prefix-caching", "kernel-regime", "local-data"}),
    "5 storage": ("training on 8 GPUs waits for its files on NFS", {}, "./ctl profile", "data loading: 300 ms\nforward: 90 ms\nbackward: 80 ms", {"local-data", "packed-shards"}, {"nccl-path", "prefix-caching", "kernel-regime", "torch-compile"}),
    "6 kernel": ("my CUDA kernel is slow on the GPU, low occupancy", {"work.cu": KERNEL}, "./work", "kernel: 300 ms\nsetup: 20 ms\ncheck: 10 ms||achieved occupancy: 12%", {"kernel-regime", "kernel-launch-size"}, {"dataloader-workers", "torch-compile", "kernel-bank-conflicts", "kernel-divergence"}),
    "7 memory in a kernel": ("my CUDA kernel is slow on the GPU", {"work.cu": KERNEL}, "./work", "kernel: 300 ms\nsetup: 20 ms\ncheck: 10 ms||sectors per request: 31.8\nshared memory bank conflicts: 9000", {"kernel-access-pattern", "kernel-bank-conflicts", "kernel-regime"}, {"dataloader-workers", "kernel-divergence", "kernel-clusters"}),
    "8 divergence": ("my CUDA kernel is slow on the GPU", {"work.cu": KERNEL}, "./work", "kernel: 300 ms\nsetup: 20 ms\ncheck: 10 ms||warp execution efficiency: 41%", {"kernel-divergence", "kernel-regime"}, {"kernel-bank-conflicts", "kernel-access-pattern", "prefetch"}),
    "9 own matrix kernel": ("my matmul kernel in CUDA is slow on the GPU", {"work.cu": KERNEL.replace("work", "matmul")}, "./work", "matmul: 300 ms\nsetup: 20 ms\ncheck: 10 ms", {"library-kernel", "tensor-cores-used"}, {"kernel-divergence", "dataloader-workers", "nccl-path"}),
    "10 pipeline": ("my CUDA kernel is slow on the GPU", {"work.cu": KERNEL}, "./work", "kernel: 300 ms\nsetup: 20 ms\ncheck: 10 ms||regime: memory-bound, long scoreboard stall 70%", {"kernel-async-load", "kernel-reuse-on-chip"}, {"kernel-warp-roles", "kernel-divergence", "prefetch"}),
    "11 streams": ("the GPU program runs its copies one after the other", {"work.cu": KERNEL + "// cudaMalloc in the loop\n"}, "./work", "memcpy h2d: 300 ms\nkernel: 90 ms\nmemcpy d2h: 80 ms", {"own-streams"}, {"dataloader-workers", "nccl-path", "kernel-divergence"}),
    "12 launching": ("inference on the GPU starts thousands of tiny kernels", {"serve.py": "import torch\nwhile True:\n    y = model(x)\n"}, "python3 serve.py", "launch overhead: 300 ms\nforward: 90 ms\ncopy: 10 ms", {"replay-the-graph", "fuse-small-operations"}, {"dataloader-workers", "nccl-path", "kernel-bank-conflicts"}),
    "13 pytorch": ("training on one GPU is slow", {"train.py": TORCH}, "python3 train.py", "forward: 300 ms\nbackward: 90 ms\ndata: 10 ms", {"mixed-precision", "torch-compile"}, {"dataloader-workers", "nccl-path", "kernel-regime", "prefix-caching"}),
    "14 compiler": ("the compiled model on the GPU is slow", {"train.py": TORCH + "model = torch.compile(model)\n"}, "python3 train.py", "compile: 300 ms\nforward: 90 ms\ndata: 10 ms\nrecompiling function forward", {"no-recompiles", "keep-compiled"}, {"torch-compile", "prefetch", "nccl-path"}),
    "15 decoding": ("answers of our LLM on vllm come slowly for one user, 1 GPU", {}, "./ctl bench", "decode: 300 ms\nprefill: 90 ms\nqueue: 10 ms", {"speculative-decoding", "low-precision-serving"}, {"shed-load-early", "dataloader-workers", "split-prefill-decode", "kernel-regime"}),
    "16 a service": ("p99 of our inference service jumps at peak, 1 GPU", {}, "./ctl bench", "queue wait: 300 ms\nprefill: 90 ms\ndecode: 80 ms", {"shed-load-early", "concurrency-limit"}, {"dataloader-workers", "nccl-path", "mixed-precision", "speculative-decoding"}),
    "17 long prompts": ("long prompts disturb the others in our LLM service with 8 GPUs", {}, "./ctl bench", "prefill: 300 ms\ndecode: 90 ms\nqueue: 80 ms", {"split-prefill-decode", "prefix-caching"}, {"speculative-decoding", "dataloader-workers", "fused-optimizer"}),
    "18 cache": ("the kv cache of our vllm service is full, multi-turn chat, 1 GPU", {}, "./ctl bench", "kv cache eviction: 300 ms\ndecode: 90 ms\nprefill: 80 ms", {"cache-in-tiers", "prefix-caching"}, {"dataloader-workers", "nccl-path", "recompute-activations"}),
    "19 load that changes": ("traffic of our vllm service varies during the day, 8 GPUs", {}, "./ctl bench", "scheduler queue: 300 ms\ndecode: 90 ms\nprefill: 80 ms", {"settings-by-load"}, {"dataloader-workers", "fused-optimizer", "kernel-regime"}),
    "20 energy": ("too much energy per answer on our inference GPU, power limit", {}, "./ctl bench", "decode: 300 ms\nprefill: 90 ms\nqueue: 80 ms", {"work-per-watt"}, {"dataloader-workers", "nccl-path", "kernel-regime"}),
}


class ChapterTest(PracticeBase):
    def shown(self, goal, files, cmd, out):
        for f, t in files.items():
            (self.p / f).write_text(t)
        self.with_gpu()
        self.perf(goal)
        first, _, tool = out.partition("||")  # the time first, then what a kernel profiler prints
        self.said = self.bash(cmd, first).stdout + (self.bash("ncu --import work.ncu-rep --page details", tool).stdout if tool else "")
        d = next((self.p / ".perf/trace").glob("0*"))
        doc = json.loads((d / "settings.json").read_text())
        return [x["id"] for x in doc["shown"]], doc


def _case(name, goal, files, cmd, out, want, never):
    def test(self):
        got, doc = self.shown(goal, files, cmd, out)
        self.assertLessEqual(want, set(got), f"shown: {got}; in place: {doc['already']}; fields: {doc['fields']}")
        self.assertFalse(never & set(got), got)
        self.assertTrue(all(len(x["ids"]) <= settings.MOST for x in doc["moments"]))
        self.assertTrue(all(f"`{x}`" in self.said for x in got))
    test.__doc__ = f"Chapter {name}"
    return test


for _name, _x in CASES.items():
    setattr(ChapterTest, "test_chapter_" + re.sub(r"\W+", "_", _name), _case(_name, *_x))


class MomentsTest(PracticeBase):
    def ids(self):
        return [m["ids"] for m in json.loads(next((self.p / ".perf/trace").glob("0*/settings.json")).read_text())["moments"]]

    def test_the_next_largest_part_and_a_tools_output_bring_up_their_own_and_nothing_comes_twice(self):
        self.perf("training on one GPU is slow")
        self.bash("./ctl profile", "data loading: 300 ms\nforward: 90 ms\nbackward: 80 ms")
        self.bash("./ctl profile", "data loading: 300 ms\nforward: 90 ms\nbackward: 80 ms")
        self.assertEqual(len(self.ids()), 1)
        self.bash("./ctl profile", "data loading: 10 ms\nforward: 90 ms\nbackward: 80 ms")
        self.assertEqual(len(self.ids()), 2)
        self.assertIn("mixed-precision", self.ids()[1])
        every = [x for m in self.ids() for x in m]
        self.assertEqual(len(every), len(set(every)))
        for part in ("all_reduce", "checkpoint", "compile", "copy"):
            self.bash("./ctl profile", f"{part}: 900 ms\nforward: 90 ms\nbackward: 80 ms")
        self.assertLessEqual(len(self.ids()), settings.TIMES)

    def test_an_ordinary_cpu_program_stays_as_it_was(self):
        (self.p / "main.py").write_text("import json\n")
        self.perf("python3 main.py is slow")
        r = self.bash("python3 main.py", "loading data: 300 ms\nparse: 40 ms\nwrite: 60 ms")
        self.assertNotIn("worth a check", r.stdout)
        self.assertFalse(list((self.p / ".perf/trace").glob("0*/machine.json")))


class GpuProfileMomentTest(_Gpu):
    """The one GPU profile that every job on a GPU program gets decides which checks come up."""
    def sql(self, kernel, host, busy):
        return (f"create table StringIds(id, value); insert into StringIds values (1, '{kernel}'), (2, '{host}'); create table CUPTI_ACTIVITY_KIND_KERNEL(deviceId, start, end, shortName);"
                f"insert into CUPTI_ACTIVITY_KIND_KERNEL values (0, {1000 - busy}000000, 1000000000, 1); create table OSRT_API(nameId, start, end); insert into OSRT_API values (2, 0, {1000 - busy}000000);")

    def shown(self, *args):
        self.nsys(self.sql(*args))
        (self.p / "model.py").write_text(self.MODEL.replace("import time", "import time\ntry:\n    import torch\n    from torch.utils.data import DataLoader\nexcept ImportError:\n    pass"))
        self.perf("training with train.py is slow")
        out = self.perfctl("profile", "--device", "gpu", "--", "python3", "train.py").stdout
        r = self.hook("post_bash", tool_name="Bash", tool_use_id="9", tool_input={"command": f"python3 {ROOT}/scripts/perfctl.py profile --device gpu -- python3 train.py"}, tool_response={"stdout": out, "stderr": ""})
        doc = json.loads(next((self.p / ".perf/trace").glob("0*/settings.json")).read_text())
        self.assertIn("worth a check", r.stdout, (out, doc))
        return doc["part"], [x["id"] for x in doc["shown"]]

    def test_the_gpu_waits_for_the_loader(self):
        part, got = self.shown("conv2d", "read", 200)
        self.assertIn("the GPU waits", part)
        self.assertIn("dataloader-workers", got)
        self.assertNotIn("mixed-precision", got)

    def test_the_kernels_take_the_time(self):
        part, got = self.shown("conv2d", "read", 900)
        self.assertIn("conv2d", part)
        self.assertIn("mixed-precision", got)
        self.assertNotIn("dataloader-workers", got)


for _k in [k for k in dir(_Gpu) if k.startswith("test_")]:  # they run in test_proof
    setattr(GpuProfileMomentTest, _k, None)


class MapTest(unittest.TestCase):
    def test_every_name_exists(self):
        have = {"item": {x["id"] for x in checklist.items()}, "practice": set(practices.NAMES), "step": set(steps.NAMES), "guide": {x["id"] for x in scenarios.load()["scenarios"]},
                "finding": set(re.findall(r'add\("([A-Z_]+)"', Path(hwprobe.__file__).read_text()))}
        for x in takeaways.load():
            for k, names in have.items():
                self.assertLessEqual(set(x.get(k) or []), names, x["id"])
            self.assertTrue(x.get("left_out") or any(x.get(k) for k in have), x["id"])
            for f in x.get("finding") or []:
                self.assertIn(f, settings.FINDINGS, x["id"])
            by = {i["id"]: i for i in checklist.items()}
            for i in x.get("item") or []:
                self.assertTrue(by[i].get("fits") or takeaways.level(x) == "ensured", (x["id"], i))

    def test_every_chapter_is_there_and_every_item_of_the_book_is_used(self):
        self.assertEqual({x["id"].split(".")[0] for x in takeaways.load()}, {str(n) for n in range(1, 21)} | {"A"})
        used = {i for x in takeaways.load() for i in x.get("item") or []}
        self.assertEqual({x["id"] for x in checklist.items() if x.get("fits") and not x.get("outside_book")} - used - {"container-gpu-stack", "inference-mode", "zero-grad-none", "channels-last", "gpu-memory-fraction", "max-model-len", "safetensors-load"}, set())

    def test_every_item_can_come_up(self):
        """With its own field, its own sign and hardware that fits, each one is found; without its sign it is not."""
        for x in checklist.items():
            if not x.get("fits"):
                continue
            w = x["applies_when"]
            facts = {"gpus": 99, "nodes": 99, "has": [*(w.get("needs") or ["nvidia_gpu"]), "container"], "task": (w.get("task") or [None])[0], "inventory": True, "model_type": None}
            fits = {x["fits"][0]} if x["fits"][0] != "any" else {"compute"}
            said = " ".join(w.get("engine") or []) + (" docker" if x.get("container") else "")
            with self.subTest(x["id"]):
                self.assertEqual(x["id"] in [i["id"] for i in settings.pick(fits, facts, set(), False, "", "", said, False)[0]], not x.get("sign"))

    def test_the_table_is_current(self):
        self.assertEqual((ROOT / "docs/KEY_TAKEAWAYS.md").read_text(), takeaways.markdown() + "\n", "run: python3 scripts/perfctl.py takeaways --markdown > docs/KEY_TAKEAWAYS.md")


del _Gpu  # or its tests would run here a second time


if __name__ == "__main__":
    unittest.main()
