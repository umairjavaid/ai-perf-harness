"""A chain of large matrix products that already runs in the BLAS library."""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, REPS = (256, 3) if SMOKE else (1536, 48)


def run(seed: int):
    rng = np.random.default_rng(seed)
    a = rng.standard_normal((N, N)) / N ** 0.5
    x = rng.standard_normal((N, N))
    for _ in range(REPS):
        x = np.tanh(a @ x)
    return [float(x.sum()), float(np.abs(x).sum())]
