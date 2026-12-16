"""Robust statistics for small benchmark samples."""
from __future__ import annotations

import statistics


def median(xs: list[float]) -> float:
    return float(statistics.median(xs))


def noise_pct(xs: list[float]) -> float:
    """Robust run-to-run noise as a percentage of the median.

    Uses the median absolute deviation scaled to a normal sigma (x1.4826).
    One sample has unknown noise, reported as infinity so it can never pass a noise gate.
    """
    if len(xs) < 2:
        return float("inf")
    m = median(xs)
    if m == 0:
        return float("inf")
    mad = statistics.median([abs(x - m) for x in xs])
    sigma = 1.4826 * mad
    if sigma == 0:
        # all-equal or near-equal: fall back to half the range so a lucky sample is not "zero noise"
        sigma = (max(xs) - min(xs)) / 2
    return abs(sigma / m) * 100.0


def summarize(xs: list[float]) -> dict:
    return {"n": len(xs), "median": median(xs), "noise_pct": noise_pct(xs), "min": min(xs), "max": max(xs)}


def gain_pct(before: float, after: float, direction: str) -> float:
    """Improvement in percent; positive is better. direction: 'lower' or 'higher' is better."""
    if before == 0:
        return 0.0
    if direction == "lower":
        return (before - after) / abs(before) * 100.0
    if direction == "higher":
        return (after - before) / abs(before) * 100.0
    raise ValueError(f"direction must be 'lower' or 'higher', got {direction!r}")


def amdahl_ceiling(share: float) -> float:
    """Max speedup from removing a cost that takes `share` (0..1) of total time."""
    if share >= 1:
        return float("inf")
    return 1.0 / (1.0 - share)
