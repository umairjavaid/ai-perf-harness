"""Reference fix: three changes, largest first (each one its own contract in a mission).

1. the weight table is loop-invariant: compute it once (it was rebuilt for every row);
2. growing the output with np.concatenate copies it every row (quadratic): preallocate;
3. the per-element Python arithmetic: vectorize over the whole matrix.
"""
import math
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
ROWS, DIM = (300, 16) if SMOKE else (4000, 64)


def _weights(dim):
    w = []
    for j in range(dim):
        acc = 0.0
        for i in range(100):
            acc += math.sin(0.001 * (i + 1) * (j + 1)) * 1e-2
        w.append(1.0 + acc)
    return w


def run(seed: int):
    rng = np.random.default_rng(seed)
    x = rng.standard_normal((ROWS, DIM))
    t = np.asarray(_weights(DIM))
    mu = x.mean(axis=1, keepdims=True)
    var = ((x - mu) ** 2).mean(axis=1, keepdims=True)
    out = (x - mu) / np.sqrt(var + 1e-5) * t
    return out.sum(axis=0).tolist()
