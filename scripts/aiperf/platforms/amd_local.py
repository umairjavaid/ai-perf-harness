"""This machine with AMD GPUs, read through rocm-smi. Not yet validated on a real AMD GPU.

The parsers follow rocm-smi's JSON output (`--json`), whose keys vary a little across ROCm releases, so values are
found by the start of their key ("GPU use", "Temperature (Sensor junction)", "Average Graphics Package Power", "VRAM
Total Memory"). Tested on recorded samples in tests/fixtures/platforms/amd-local/.
"""
from __future__ import annotations

import json
import re

from .. import hwprobe
from .base import Platform

MIB = 1024.0 * 1024.0


def _num(v):
    try:
        return float(str(v).strip().rstrip("%").split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def _find(d: dict, *prefixes):
    for p in prefixes:
        for k, v in d.items():
            if k.lower().startswith(p.lower()):
                return _num(v)
    return None


def parse_rocm_json(text: str) -> dict:
    """{card index: {field: value}} from `rocm-smi ... --json`; cards are keys like "card0"."""
    try:
        d = json.loads(text or "")
    except ValueError:
        return {}
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        m = re.match(r"card(\d+)$", k)
        if m and isinstance(v, dict):
            out[int(m.group(1))] = v
    return out


def rows_from(cards: dict) -> list:
    rows = []
    for i, c in sorted(cards.items()):
        total, used = _find(c, "VRAM Total Memory"), _find(c, "VRAM Total Used Memory")
        if total is None or used is None:
            continue
        rows.append({"index": i, "total_mib": total / MIB, "used_mib": used / MIB, "util_pct": _find(c, "GPU use"),
                     "temp_c": _find(c, "Temperature (Sensor junction)", "Temperature (Sensor edge)", "Temperature"),
                     "power_w": _find(c, "Average Graphics Package Power", "Current Socket Graphics Package Power", "Graphics Package Power")})
    return rows


def parse_pids(text: str) -> set:
    try:
        d = json.loads(text or "")
    except ValueError:
        return set()
    pids = set()
    for k in ((d.get("system") or {}) if isinstance(d, dict) else {}):
        m = re.match(r"PID(\d+)$", k)
        if m:
            pids.add(int(m.group(1)))
    return pids


class AmdLocal(Platform):
    name = "amd-local"
    summary = "this machine, AMD GPUs (rocm-smi)"
    status = "implemented"
    roster_facts = ("amd_gpu",)
    profilers = ("rocprof", "rocprofv3", "torch-profiler", "py-spy", "perf")
    recipe_kinds = ("vllm", "train", "script")

    @classmethod
    def detect(cls, inv):
        acc = inv.get("accelerator") or {}
        return acc.get("kind") == "amd" or bool((inv.get("amd") or {}).get("usable"))

    def _json(self, *flags):
        return self.sh(["rocm-smi", *flags, "--json"], timeout=15)

    def inventory(self):
        raw = hwprobe.amd_info(run=self.runner)
        cards = parse_rocm_json(self._json("--showproductname", "--showmeminfo", "vram"))
        devices = [{"index": i, "name": c.get("Card series") or c.get("Card Series") or c.get("Card model"),
                    "memory_total_mib": (_find(c, "VRAM Total Memory") or 0) / MIB or None} for i, c in sorted(cards.items())]
        return dict(raw, usable=bool(devices) or raw.get("usable", False), devices=devices)

    def devices(self, inv):
        out = []
        for i, g in enumerate((inv.get("amd") or {}).get("gpus") or []):
            out.append({"index": i, "name": g.get("Card series") or g.get("card"), "memory_total_mib": (_find(g, "VRAM Total Memory") or 0) / MIB or None})
        return out

    def memory(self):
        return [{k: r[k] for k in ("index", "total_mib", "used_mib")} for r in rows_from(parse_rocm_json(self._json("--showmeminfo", "vram")))]

    def telemetry(self):
        return rows_from(parse_rocm_json(self._json("--showuse", "--showtemp", "--showpower", "--showmeminfo", "vram")))

    def compute_pids(self):
        return parse_pids(self._json("--showpids"))

    def guard_limits(self, inv, device_index=0, live=None):
        from .. import guard
        rows = live if live is not None else self.memory()
        return guard.vram_budget(inv, device_index, rows) if rows else None

    def parsers(self):
        from .. import profiler
        return {"rocm_json": parse_rocm_json, "rocprof_stats": profiler.rocprof_stats_csv}
