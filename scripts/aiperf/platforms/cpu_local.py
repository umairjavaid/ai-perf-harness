"""This machine, no usable accelerator: CPU profilers, host memory guard only."""
from __future__ import annotations

from .base import Platform


class CpuLocal(Platform):
    name = "cpu-local"
    summary = "this machine, CPU only"
    status = "implemented"
    evidence = "VALIDATION.md: CPU real-problem tier (5 cases in Docker)"
    profilers = ("py-spy", "perf", "callgrind", "torch-profiler")
    recipe_kinds = ("script", "train")

    @classmethod
    def detect(cls, inv):
        return (inv.get("accelerator") or {}).get("status") in (None, "none")

    def inventory(self):
        return {"usable": False, "devices": []}
