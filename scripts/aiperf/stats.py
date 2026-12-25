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


# Student's t by the number of rounds: how many standard errors the mean gain must stand above zero.
T_ONCE = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262, 11: 2.228, 12: 2.201, 15: 2.145, 20: 2.093, 30: 2.045}
# For a rule that looks at the rounds several times (light.LOOKS): stricter each time (half a percent at the early looks, one at the last), so that
# all looks together keep an equal version in about 2% of tries or fewer, also on uneven programs.
T_LOOKS = {2: 63.657, 3: 9.925, 4: 5.841, 5: 4.604, 6: 4.032, 7: 3.707, 8: 3.499, 9: 3.355, 10: 3.25, 11: 3.169, 12: 2.718}


def round_interval(gains: list[float], table: dict, wider: float = 1.0) -> tuple[float, float, float]:
    """(low, mean, high) of the gain over rounds in turn. More rounds make it narrower; the spread of single runs plays no part."""
    mean = statistics.mean(gains)
    if len(gains) < 2:
        return float("-inf"), mean, float("inf")
    t = table[max(k for k in table if k <= len(gains))]
    half = t * wider * statistics.stdev(gains) / len(gains) ** 0.5
    return mean - half, mean, mean + half


def amdahl_ceiling(share: float) -> float:
    """Max speedup from removing a cost that takes `share` (0..1) of total time."""
    if share >= 1:
        return float("inf")
    return 1.0 / (1.0 - share)
