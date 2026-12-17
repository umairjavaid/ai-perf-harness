"""Feature normalization for a batch of embeddings, written row by row in Python.

run(seed) must return the same numbers (within the task's tolerance) after any change.
"""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
ROWS, DIM = (2000, 64) if SMOKE else (40000, 256)


def run(seed: int):
    rng = np.random.default_rng(seed)
    x = rng.standard_normal((ROWS, DIM))
    w = rng.standard_normal(DIM)
    out = np.empty_like(x)
    for i in range(ROWS):
        row = x[i]
        mu = sum(row) / DIM
        var = sum((v - mu) ** 2 for v in row) / DIM
        z = [(v - mu) / (var + 1e-5) ** 0.5 for v in row]
        logits = [zi * wi for zi, wi in zip(z, w)]
        m = max(logits)
        e = [np.exp(l - m) for l in logits]
        s = sum(e)
        out[i] = [ei / s for ei in e]
    return out.sum(axis=0).tolist()
