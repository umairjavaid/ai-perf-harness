"""Pairwise squared distances between sensor positions, summed per point (O(n^2) Python loops).

The points are far from the origin and close to each other, as GPS-like coordinates are.
"""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N = 150 if SMOKE else 2400


def run(seed: int):
    rng = np.random.default_rng(seed)
    pts = 1.0e4 + rng.standard_normal((N, 3)) * 1.0e-2
    out = []
    for i in range(N):
        acc = 0.0
        for j in range(N):
            d = pts[i] - pts[j]
            acc += float(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
        out.append(acc)
    return out
