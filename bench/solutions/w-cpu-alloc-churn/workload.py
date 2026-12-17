"""Reference fix: one padded buffer reused in place; neighbour sums from views, no copies."""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, ITERS = (256, 20) if SMOKE else (2048, 60)


def run(seed: int):
    rng = np.random.default_rng(seed)
    u = rng.standard_normal((N, N))
    padded = np.zeros((N + 2, N + 2))
    acc = np.empty((N, N))
    for _ in range(ITERS):
        padded[1:-1, 1:-1] = u
        np.add(padded[:-2, 1:-1], padded[2:, 1:-1], out=acc)
        acc += padded[1:-1, :-2]
        acc += padded[1:-1, 2:]
        acc *= 0.125
        u *= 0.5
        u += acc
        u -= u.mean()
    return [float(u.sum()), float((u * u).sum()), float(u[0, :8].sum())]
