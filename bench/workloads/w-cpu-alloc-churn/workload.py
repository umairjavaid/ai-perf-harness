"""An iterative smoother that allocates fresh large temporaries every iteration."""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, ITERS = (256, 20) if SMOKE else (2048, 60)


def run(seed: int):
    rng = np.random.default_rng(seed)
    u = rng.standard_normal((N, N))
    for _ in range(ITERS):
        padded = np.zeros((N + 2, N + 2))
        padded[1:-1, 1:-1] = u
        up = padded[:-2, 1:-1].copy()
        down = padded[2:, 1:-1].copy()
        left = padded[1:-1, :-2].copy()
        right = padded[1:-1, 2:].copy()
        u = 0.5 * u + 0.125 * (up + down + left + right)
        u = u - u.mean()
    return [float(u.sum()), float((u * u).sum()), float(u[0, :8].sum())]
