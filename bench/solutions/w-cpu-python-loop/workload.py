"""Reference fix: vectorize the per-row Python loop (same math, one pass over the array)."""
import os

import numpy as np

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
ROWS, DIM = (2000, 64) if SMOKE else (40000, 256)


def run(seed: int):
    rng = np.random.default_rng(seed)
    x = rng.standard_normal((ROWS, DIM))
    w = rng.standard_normal(DIM)
    mu = x.mean(axis=1, keepdims=True)
    var = ((x - mu) ** 2).mean(axis=1, keepdims=True)
    logits = (x - mu) / np.sqrt(var + 1e-5) * w
    e = np.exp(logits - logits.max(axis=1, keepdims=True))
    out = e / e.sum(axis=1, keepdims=True)
    return out.sum(axis=0).tolist()
