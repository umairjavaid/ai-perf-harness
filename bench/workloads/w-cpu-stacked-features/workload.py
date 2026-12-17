"""Per-row feature scaling with a learned-looking weight table.

run(seed) must return the same numbers (within the task's tolerance) after any change.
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
    out = np.empty((0, DIM))
    for i in range(ROWS):
        t = _weights(DIM)
        row = x[i]
        mu = sum(row) / DIM
        var = sum((v - mu) ** 2 for v in row) / DIM
        z = [(v - mu) / (var + 1e-5) ** 0.5 * t[j] for j, v in enumerate(row)]
        out = np.concatenate([out, [z]])
    return out.sum(axis=0).tolist()
