"""Reference fix: vectorized, in float64, on centered points (differences are exact; no |a|^2+|b|^2-2ab)."""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N = 150 if SMOKE else 2400


def run(seed: int):
    rng = np.random.default_rng(seed)
    pts = 1.0e4 + rng.standard_normal((N, 3)) * 1.0e-2
    d = pts[:, None, :] - pts[None, :, :]
    return (d * d).sum(axis=(1, 2)).tolist()
