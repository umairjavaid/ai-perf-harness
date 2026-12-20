"""Platform adapters (see base.py). `detect(inv)` picks the one that fits an inventory; `get(name)` builds one.

Detection always reads the inventory's content, so an inventory edited or merged by hand cannot carry a stale name.
A mission whose workload runs elsewhere (a TPU VM, a cluster, an edge device) declares it in workload.json as
"platform"; that adapter is used only when it is registered here.
"""
from __future__ import annotations

from .base import Platform
from .cpu_local import CpuLocal
from .nvidia_local import NvidiaLocal

# Detection order: specific before general. cpu-local is the last resort.
ORDER = [NvidiaLocal, CpuLocal]
REGISTRY = {cls.name: cls for cls in ORDER}

# Named in docs/ROADMAP.md and the capability plan, not built yet. Listed so `perfctl platform` is honest about gaps.
PLANNED = {
    "tpu-vm": "Cloud TPU VM or Colab TPU through JAX and PyTorch/XLA",
    "cluster": "one distributed workload across nodes, through Slurm, torchrun or a Kubernetes Job",
    "edge-remote": "Jetson boards and Android phones over ssh or adb",
    "amd-local": "this machine, AMD GPUs through rocm-smi",
}

DEFAULT = "nvidia-local"  # what the guard assumed before adapters existed, kept for budgets that name no platform


def names() -> list:
    return list(REGISTRY)


def get(name: str | None = None, runner=None) -> Platform:
    cls = REGISTRY.get(name or DEFAULT)
    if cls is None:
        known = ", ".join(REGISTRY)
        planned = f" ({name} is planned, not built)" if name in PLANNED else ""
        raise KeyError(f"unknown platform '{name}'{planned}; registered: {known}")
    return cls(runner=runner)


def detect(inv: dict | None, declared: str | None = None) -> str:
    """The adapter name for an inventory. A declared platform wins when it is registered."""
    if declared and declared in REGISTRY:
        return declared
    inv = inv or {}
    for cls in ORDER:
        if cls is not CpuLocal and cls.detect(inv):
            return cls.name
    acc = inv.get("accelerator") or {}
    if acc.get("status") in ("usable", "present_unusable"):
        # An accelerator no adapter claims yet (for example AMD before amd-local): keep the original NVIDIA path,
        # whose probes find nothing, so the guard and preflight behave exactly as before.
        return DEFAULT
    return CpuLocal.name


def for_inventory(inv: dict | None, declared: str | None = None, runner=None) -> Platform:
    return get(detect(inv, declared), runner=runner)


def catalog(inv: dict | None = None) -> dict:
    active = detect(inv) if inv is not None else None
    return {"active": active,
            "registered": [get(n).describe(inv if n == active else None) for n in REGISTRY],
            "planned": [{"name": n, "summary": s, "status": "planned"} for n, s in PLANNED.items() if n not in REGISTRY]}
