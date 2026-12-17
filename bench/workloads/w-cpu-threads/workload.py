"""Four worker processes each run a batch of matrix products; nobody limits math-library threads."""
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, REPS, WORKERS = (128, 4, 2) if SMOKE else (384, 40, 4)


def job(seed):
    rng = np.random.default_rng(seed)
    a = rng.standard_normal((N, N))
    acc = 0.0
    for _ in range(REPS):
        b = rng.standard_normal((N, N))
        acc += float((a @ b).trace())
    return acc


def run(seed: int):
    with ProcessPoolExecutor(max_workers=WORKERS) as ex:
        return list(ex.map(job, [seed * 100 + i for i in range(WORKERS * 4)]))
