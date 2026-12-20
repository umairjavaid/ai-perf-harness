"""Cloud TPU VM or Colab TPU, read through `tpu-info` and the JAX device list. Not yet validated on a real TPU.

Inventory: chips from `tpu-info` (no device lock), else from a short JAX probe (`jax.devices()`), which holds the
TPU only while it runs. Telemetry: HBM use and duty cycle per chip from `tpu-info`'s runtime table, which reads the
TPU runtime's metrics port; temperature and power are not reported on TPU VMs, so they stay None. A recipe runs on
this machine inside the resource guard, as on a GPU host.

The parsers follow the documented output of `tpu-info` (https://github.com/AI-Hypercomputer/cloud-accelerator-diagnostics)
and of JAX's profiler. They are tested on recorded samples in tests/fixtures/platforms/tpu-vm/.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from .base import Platform

GIB_TO_MIB = 1024.0
JAX_PROBE = ("import json, jax; d = jax.devices(); print(json.dumps({'backend': jax.default_backend(), "
             "'version': jax.__version__, 'devices': [{'id': x.id, 'kind': x.device_kind, 'platform': x.platform, "
             "'coords': list(getattr(x, 'coords', []) or []), 'core': getattr(x, 'core_on_chip', None)} for x in d]}))")


def hints(env=None, dev=Path("/dev")) -> bool:
    """Cheap signs of a TPU host, so the inventory only starts the JAX probe where a TPU can be."""
    env = os.environ if env is None else env
    if any(env.get(k) for k in ("TPU_ACCELERATOR_TYPE", "TPU_NAME", "TPU_WORKER_ID", "COLAB_TPU_ADDR", "TPU_SKIP_MDS_QUERY")):
        return True
    try:
        if any(dev.glob("accel*")):
            return True
    except OSError:
        pass
    return shutil.which("tpu-info") is not None


def _cells(line: str) -> list:
    return [c.strip() for c in re.split(r"[│┃|]", line)[1:-1]]


def parse_tpu_info(text: str) -> dict:
    """{"chips": [{"chip", "type", "devices", "pid"}], "runtime": [{"index", "total_mib", "used_mib", "util_pct"}]}."""
    chips, runtime, section = [], [], None
    for line in (text or "").splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("tpu chips"):
            section = "chips"
            continue
        if low.startswith("tpu runtime utilization"):
            section = "runtime"
            continue
        if low.startswith("tpu ") and not s.startswith(("│", "┃", "|")):
            section = None  # another table (TensorCore utilization, buffer transfer latency)
            continue
        if not s.startswith(("│", "|")):
            continue
        cells = _cells(s)
        if section == "chips" and len(cells) >= 2 and cells[0].startswith("/dev/"):
            pid = cells[3] if len(cells) > 3 else ""
            chips.append({"chip": cells[0], "type": cells[1], "devices": int(cells[2]) if len(cells) > 2 and cells[2].isdigit() else None,
                          "pid": int(pid) if pid.isdigit() else None})
        elif section == "runtime" and len(cells) >= 3 and cells[0].isdigit():
            m = re.search(r"([\d.]+)\s*GiB\s*/\s*([\d.]+)\s*GiB", cells[1])
            d = re.search(r"([\d.]+)\s*%", cells[2])
            if m:
                runtime.append({"index": int(cells[0]), "used_mib": float(m.group(1)) * GIB_TO_MIB,
                                "total_mib": float(m.group(2)) * GIB_TO_MIB, "util_pct": float(d.group(1)) if d else None})
    return {"chips": chips, "runtime": runtime}


def parse_jax_devices(text: str) -> dict | None:
    for line in (text or "").splitlines()[::-1]:
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                return None
    return None


def chip_hbm_gib(kind: str) -> float | None:
    """HBM per chip by generation, from Google's published specs, for when the runtime table is not available."""
    k = (kind or "").lower()
    for key, gib in (("v6", 32.0), ("v5p", 95.0), ("v5 lite", 16.0), ("v5e", 16.0), ("v5", 16.0), ("v4", 32.0), ("v3", 32.0), ("v2", 16.0)):
        if key in k:
            return gib
    return None


class TpuVm(Platform):
    name = "tpu-vm"
    summary = "Cloud TPU VM or Colab TPU (JAX, PyTorch/XLA), through tpu-info and the JAX device list"
    status = "implemented"
    roster_facts = ("tpu",)
    profilers = ("jax-profiler", "torch-xla-metrics", "py-spy", "perf")
    recipe_kinds = ("jax", "torch_xla", "script")
    # The verb must follow the resource directly, so `tpu-vm ssh ... --command "python3 start.py"` is not mistaken for one.
    risky_commands = (
        (r"\bgcloud\b(?:\s+\S+)*?\s+compute\s+tpus\s+(?:tpu-vm\s+|queued-resources\s+)?(?:create|delete|stop|start|update|reset|reimage)\b",
         "cluster", "TPU VM or queued resource change (gcloud compute tpus)"),
        (r"\bgcloud\b(?:\s+\S+)*?\s+container\s+(?:clusters|node-pools)\s+(?:create|delete|resize|update|upgrade)\b",
         "cluster", "GKE cluster or TPU node pool change"),
    )

    @classmethod
    def detect(cls, inv):
        acc = inv.get("accelerator") or {}
        return acc.get("kind") == "tpu" or bool((inv.get("tpu") or {}).get("usable"))

    def _info(self):
        out = self.sh(["tpu-info"], timeout=20)
        return parse_tpu_info(out) if out else {"chips": [], "runtime": []}

    def inventory(self):
        info = self._info()
        devices, source = [], None
        if info["chips"]:
            source = "tpu-info"
            run = {r["index"]: r for r in info["runtime"]}
            for i, c in enumerate(info["chips"]):
                total = (run.get(i) or {}).get("total_mib")
                if total is None and chip_hbm_gib(c["type"]):
                    total = chip_hbm_gib(c["type"]) * GIB_TO_MIB
                devices.append({"index": i, "name": c["type"], "memory_total_mib": total, "chip": c["chip"]})
        jax_doc = None
        if not devices:
            jax_doc = parse_jax_devices(self.sh([sys.executable, "-c", JAX_PROBE], timeout=90) or "")
            tpus = [d for d in (jax_doc or {}).get("devices", []) if str(d.get("platform")).lower() == "tpu"]
            if tpus:
                source = "jax"
                for d in tpus:
                    gib = chip_hbm_gib(d.get("kind"))
                    devices.append({"index": int(d["id"]), "name": d.get("kind"), "memory_total_mib": gib * GIB_TO_MIB if gib else None,
                                    "coords": d.get("coords"), "core": d.get("core")})
        accel_type = os.environ.get("TPU_ACCELERATOR_TYPE") if self.runner is None else None
        return {"usable": bool(devices), "devices": devices, "source": source, "accelerator_type": accel_type,
                "jax": {k: jax_doc.get(k) for k in ("backend", "version")} if jax_doc else None}

    def devices(self, inv):
        return list((inv.get("tpu") or {}).get("devices") or [])

    def memory(self):
        return [{"index": r["index"], "total_mib": r["total_mib"], "used_mib": r["used_mib"]} for r in self._info()["runtime"]]

    def telemetry(self):
        return [dict(r, temp_c=None, power_w=None) for r in self._info()["runtime"]]

    def compute_pids(self):
        return {c["pid"] for c in self._info()["chips"] if c.get("pid")}

    def guard_limits(self, inv, device_index=0, live=None):
        """HBM a job may use on one chip. A TPU VM has no display, so only a small reserve is kept."""
        from .. import guard
        rows = live if live is not None else self.memory()
        if not rows:
            dev = next((d for d in self.devices(inv) if d.get("index") == device_index), None)
            if dev and dev.get("memory_total_mib"):
                rows = [{"index": device_index, "total_mib": float(dev["memory_total_mib"]), "used_mib": 0.0}]
        return guard.vram_budget({"display": {"graphical_session": False}}, device_index, rows) if rows else None

    def parsers(self):
        from .. import profiler
        return {"tpu_info": parse_tpu_info, "jax_devices": parse_jax_devices, "xla_trace": profiler.xla_trace_top,
                "torch_xla_metrics": profiler.torch_xla_metrics_top}
