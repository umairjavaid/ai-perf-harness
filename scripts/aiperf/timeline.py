"""Overlap analysis of a single GPU timeline in a Chrome trace.

Intervals describe observed device activity within an explicitly supplied step window.
They cannot establish a dependency chain or predict end-to-end speedup.
"""
from __future__ import annotations

import math

from . import profiler

GPU_CATEGORIES = {"kernel", "gpu_memcpy", "gpu_memset"}


def _union(intervals):
    merged = []
    for lo, hi in sorted(intervals):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _duration(intervals):
    return sum(hi - lo for lo, hi in intervals)


def analyze(path, start_us, end_us, device, frames):
    """Measure selected GPU activity, overlap with other GPU activity and exclusive coverage."""
    if not all(math.isfinite(x) for x in (start_us, end_us)) or end_us <= start_us:
        raise ValueError("the step window must have finite start < end timestamps")
    if not frames or any(not f for f in frames):
        raise ValueError("at least one nonempty frame substring is required")
    events = profiler._load_trace(path)
    selected, other = [], []
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict) or e.get("ph") != "X" or e.get("cat") not in GPU_CATEGORIES:
            continue
        args = e.get("args") or {}
        if "device" not in args:
            raise ValueError("GPU events lack device identifiers, so a single-device timeline cannot be established")
        if str(args["device"]) != str(device):
            continue
        try:
            ts, dur = float(e["ts"]), float(e["dur"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("GPU events must have numeric timestamps and durations") from None
        if not math.isfinite(ts) or not math.isfinite(dur) or dur < 0:
            raise ValueError("GPU events must have finite timestamps and nonnegative durations")
        lo, hi = max(ts, start_us), min(ts + dur, end_us)
        if hi <= lo:
            continue
        bucket = selected if any(f in str(e.get("name", "")) for f in frames) else other
        bucket.append((lo, hi))
    if not selected:
        raise ValueError("no selected GPU events in this device and step window")
    selected, other = _union(selected), _union(other)
    selected_us, other_us = _duration(selected), _duration(other)
    combined_us = _duration(_union(selected + other))
    overlap = max(0.0, selected_us + other_us - combined_us)
    return {"device": str(device), "window_us": end_us - start_us, "selected_us": selected_us,
            "other_gpu_us": other_us, "overlap_us": overlap, "selected_exclusive_gpu_us": selected_us - overlap,
            "gpu_active_us": combined_us, "selected_exclusive_gpu_fraction": (selected_us - overlap) / (end_us - start_us),
            "interpretation": "Exclusive GPU coverage is not a causal critical-path share. Host work, dependencies and other devices may overlap."}
