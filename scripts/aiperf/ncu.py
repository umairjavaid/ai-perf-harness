"""Read Nsight Compute counters and name a kernel's regime from them, citing the metrics used.

Input is a CSV export, either the details page (`ncu --import R.ncu-rep --csv --page details`) or the raw
page (`ncu --import R.ncu-rep --csv --page raw`). The rule is the table in the roofline-and-warp-stalls
skill, applied by code so the label does not depend on who reads the report:

    compute >= 70% of peak                      compute_bound
    memory  >= 70% of peak                      memory_bound
    top stall waits on memory, memory < 70%     latency_bound
    compute < 40% and memory < 40%              underutilized
    anything else                               no label (moderate on both: profile further)
"""
from __future__ import annotations

import csv
import io
import re
import statistics as st
from pathlib import Path

HIGH, LOW = 70.0, 40.0
KERNEL_REGIMES = ("compute_bound", "memory_bound", "latency_bound", "underutilized")
MEMORY_STALLS = ("long_scoreboard", "lg_throttle", "drain", "imc_miss")

# details-page metric name -> field, raw-page metric -> field
DETAILS = {"compute (sm) throughput": "compute_pct", "sm throughput": "compute_pct", "memory throughput": "memory_pct",
           "dram throughput": "dram_pct", "achieved occupancy": "occupancy_pct", "duration": "duration"}
RAW = {"sm__throughput.avg.pct_of_peak_sustained_elapsed": "compute_pct",
       "gpu__compute_memory_throughput.avg.pct_of_peak_sustained_elapsed": "memory_pct",
       "dram__throughput.avg.pct_of_peak_sustained_elapsed": "dram_pct",
       "sm__warps_active.avg.pct_of_peak_sustained_active": "occupancy_pct",
       "gpu__time_duration.sum": "duration"}
STALL_RE = re.compile(r"smsp__(?:average_warp_latency_issue_stalled|warp_issue_stalled|pcsamp_warps_issue_stalled)_([a-z_]+?)"
                      r"(?:_per_warp_active)?(?:\.(?:ratio|pct|sum|avg))?$")


def _num(s) -> float | None:
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return None


def _add(k: dict, field: str, metric: str, value, unit: str = "") -> None:
    v = _num(value)
    if v is None:
        return
    if field == "duration" and unit.lower() in ("usecond", "us"):
        v *= 1000.0  # durations are compared, so keep one unit (ns)
    elif field == "duration" and unit.lower() in ("msecond", "ms"):
        v *= 1e6
    k.setdefault("values", {}).setdefault(field, []).append(v)
    k.setdefault("metrics", {})[field] = metric


def parse(text: str) -> dict:
    """{kernel name: {"values": {field: [..]}, "metrics": {field: metric name}, "stalls": {reason: [..]}}}"""
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    rows = [r for r in rows if r and not r[0].startswith("==")]
    if not rows:
        return {}
    head = [h.strip() for h in rows[0]]
    low = [h.lower() for h in head]
    kernels: dict = {}
    if "metric name" in low and "metric value" in low:  # details page: one metric per row
        ki, mi, ui, vi = low.index("kernel name"), low.index("metric name"), low.index("metric unit"), low.index("metric value")
        for r in rows[1:]:
            if len(r) <= max(ki, mi, vi):
                continue
            k = kernels.setdefault(r[ki], {})
            name = r[mi].strip()
            field = DETAILS.get(name.lower())
            if field:
                _add(k, field, name, r[vi], r[ui] if ui < len(r) else "")
            m = STALL_RE.match(name)
            if m:
                k.setdefault("stalls", {}).setdefault(m.group(1), []).append(_num(r[vi]) or 0.0)
        return kernels
    if "kernel name" in low:  # raw page: one kernel per row, metrics as columns, second row holds units
        ki = low.index("kernel name")
        units = rows[1] if len(rows) > 1 and (ki >= len(rows[1]) or not rows[1][ki].strip()) else None  # units row has no kernel
        for r in rows[2 if units else 1:]:
            if len(r) <= ki:
                continue
            k = kernels.setdefault(r[ki], {})
            for i, name in enumerate(head):
                if i >= len(r):
                    break
                field = RAW.get(name)
                if field:
                    _add(k, field, name, r[i], units[i] if units and i < len(units) else "")
                m = STALL_RE.match(name)
                if m and _num(r[i]) is not None:
                    k.setdefault("stalls", {}).setdefault(m.group(1), []).append(_num(r[i]))
        return kernels
    return {}


def _med(xs):
    return round(st.median(xs), 2) if xs else None


def label_one(name: str, k: dict) -> dict:
    vals = {f: _med(v) for f, v in (k.get("values") or {}).items()}
    stalls = sorted(((r, _med(v)) for r, v in (k.get("stalls") or {}).items() if r not in ("selected", "not_selected")),
                    key=lambda x: -(x[1] or 0))
    comp, mem = vals.get("compute_pct"), vals.get("memory_pct")
    top = stalls[0][0] if stalls else None
    evidence = [{"metric": k["metrics"][f], "value": vals[f]} for f in ("compute_pct", "memory_pct", "dram_pct", "occupancy_pct")
                if vals.get(f) is not None]
    evidence += [{"metric": f"stall:{r}", "value": v} for r, v in stalls[:3]]
    if comp is None or mem is None:
        regime, why = None, "the export lacks compute or memory throughput (use --set full or the SpeedOfLight section)"
    elif comp >= HIGH:
        regime, why = "compute_bound", f"compute at {comp}% of peak (>= {HIGH:g}%)"
    elif mem >= HIGH:
        regime, why = "memory_bound", f"memory at {mem}% of peak (>= {HIGH:g}%) with compute at {comp}%"
    elif top in MEMORY_STALLS:
        regime, why = "latency_bound", f"memory at {mem}% (< {HIGH:g}%) and the top stall is {top}: waiting on memory, not saturating it"
    elif comp < LOW and mem < LOW:
        regime, why = "underutilized", f"compute {comp}% and memory {mem}% both under {LOW:g}%: check grid size, occupancy, tails"
    else:
        regime, why = None, f"compute {comp}% and memory {mem}% are both moderate and no memory stall dominates: profile further"
    return {"kernel": name, "regime": regime, "why": why, "efficiency_pct": max(comp or 0, mem or 0) if comp is not None else None,
            "duration_ns": vals.get("duration"), "top_stall": top, "evidence": evidence}


def label(text: str, kernel: str | None = None) -> dict:
    ks = parse(text)
    rows = [label_one(n, k) for n, k in ks.items() if not kernel or re.search(kernel, n)]
    rows.sort(key=lambda r: -(r["duration_ns"] or 0))
    return {"kernels": rows, "primary": rows[0] if rows else None,
            "rule": f"compute>={HIGH:g}% compute_bound; memory>={HIGH:g}% memory_bound; memory stall on top latency_bound; "
                    f"both<{LOW:g}% underutilized"}


def label_file(path: Path, kernel: str | None = None) -> dict:
    return label(Path(path).read_text(encoding="utf-8", errors="replace"), kernel)
