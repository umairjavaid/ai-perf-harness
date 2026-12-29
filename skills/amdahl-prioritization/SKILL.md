---
name: amdahl-prioritization
description: Ranking bottlenecks by Amdahl ceiling to pick the single fix for this iteration, and estimating predicted gains. Use when choosing what to fix next or sizing a predicted effect.
disable-model-invocation: true
---

# Amdahl prioritization

If a bottleneck takes share p of the time, removing it entirely gives at most 1 / (1 - p) speedup. A 38% bottleneck caps at about 1.6x; a 4% one caps at about 1.04x.

## Procedure

1. Take the latest breakdown. Run `perfctl rank .perf/breakdowns/NNN.json`.
2. Pick the largest share that is not parked. Effort (1 low to 5 high) is a guess: it only decides between equal shares. To take a smaller part first, give the reason in `bottleneck.why_not_top`.
3. Predict realistically: a fix rarely removes the whole cost. Predicted gain % = share x expected fraction removed / (1 - share x expected fraction removed) x 100. Give a low and high bound.
4. Calibrate: read your past prediction errors in `.perf/ledger.jsonl` (`predicted_mid_pct` against `gain_pct`). If you are consistently high, shrink your range.
5. After an accept, re-profile. The ranking has changed.

## Quick table

| Share | Max speedup | Removing half of it |
| --- | --- | --- |
| 5% | 1.05x | 2.6% |
| 10% | 1.11x | 5.3% |
| 20% | 1.25x | 11.1% |
| 38% | 1.61x | 23.5% |
| 50% | 2.0x | 33.3% |
