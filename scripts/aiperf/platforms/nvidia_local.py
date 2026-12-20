"""This machine with NVIDIA GPUs, read through nvidia-smi. This is the harness's original code path, unchanged."""
from __future__ import annotations

from .. import hwprobe
from .base import Platform


def _mib(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class NvidiaLocal(Platform):
    name = "nvidia-local"
    summary = "this machine, NVIDIA GPUs (nvidia-smi)"
    status = "implemented"
    evidence = "VALIDATION.md: laptop RTX 3050 only; datacenter and multi-GPU not validated"
    roster_facts = ("nvidia_gpu",)
    profilers = ("nsys", "ncu", "torch-profiler", "py-spy", "perf", "callgrind")
    recipe_kinds = ("vllm", "sglang", "train", "script")

    @classmethod
    def detect(cls, inv):
        acc = inv.get("accelerator") or {}
        return acc.get("kind") == "nvidia" or bool((inv.get("nvidia") or {}).get("usable"))

    def _run_fn(self):
        return self.runner  # None means hwprobe's own runner

    def inventory(self):
        raw = hwprobe.nvidia_info(run=self._run_fn())
        return dict(raw, devices=self._devices(raw.get("gpus") or []))

    @staticmethod
    def _devices(gpus):
        out = []
        for g in gpus:
            try:
                idx = int(g.get("index", len(out)))
            except (TypeError, ValueError):
                idx = len(out)
            out.append({"index": idx, "name": g.get("name"), "memory_total_mib": _mib(g.get("memory.total"))})
        return out

    def devices(self, inv):
        return self._devices((inv.get("nvidia") or {}).get("gpus") or [])

    def memory(self):
        return hwprobe.gpu_memory(run=self._run_fn())

    def telemetry(self):
        return hwprobe.gpu_telemetry(run=self._run_fn())

    def compute_pids(self):
        return hwprobe.gpu_compute_pids(run=self._run_fn())

    def guard_limits(self, inv, device_index=0, live=None):
        from .. import guard
        return guard.vram_budget(inv, device_index, live if live is not None else self.memory())

    def parsers(self):
        from .. import profiler
        return {"telemetry": hwprobe.parse_gpu_telemetry, "memory": hwprobe.parse_gpu_memory,
                "nsys_kernel_csv": profiler.nsys_kernel_csv}
