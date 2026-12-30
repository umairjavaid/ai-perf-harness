"""Exploratory 2x2 interaction analysis for matched experimental blocks."""
from __future__ import annotations

import math

from . import stats


def analyze(blocks, direction):
    """Positive interaction means the joint benefit exceeds the sum of individual benefits."""
    if direction not in ("lower", "higher") or not isinstance(blocks, list) or len(blocks) < 3:
        raise ValueError("provide at least three matched blocks and a lower or higher direction")
    contrasts = []
    for block in blocks:
        try:
            base, a, b, both = [float(block[k]) for k in ("baseline", "a", "b", "both")]
        except (KeyError, TypeError, ValueError):
            raise ValueError("each block needs numeric baseline, a, b and both") from None
        if not all(math.isfinite(x) for x in (base, a, b, both)):
            raise ValueError("measurements must be finite")
        contrasts.append((both - a - b + base) * (1 if direction == "higher" else -1))
    low, mean, high = stats.round_interval(contrasts, stats.T_ONCE)
    return {"blocks": len(contrasts), "interaction_by_block": contrasts, "mean_interaction": mean,
            "approx_95pct_interval": [low, high],
            "interpretation": "Positive means the joint change beats the sum of individual gains in metric units. "
                              "This exploratory interval assumes independent matched blocks."}
