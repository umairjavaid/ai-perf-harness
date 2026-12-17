"""Reference fix: give each worker process exactly one BLAS thread, set before numpy loads in that worker."""
import json
import os
import subprocess
import sys

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, REPS, WORKERS = (128, 4, 2) if SMOKE else (384, 40, 4)

WORKER = """
import json, sys
import numpy as np
N, REPS = int(sys.argv[1]), int(sys.argv[2])
res = []
for seed in map(int, sys.argv[3:]):
    rng = np.random.default_rng(seed)
    a = rng.standard_normal((N, N))
    acc = 0.0
    for _ in range(REPS):
        b = rng.standard_normal((N, N))
        acc += float((a @ b).trace())
    res.append(acc)
print(json.dumps(res))
"""


def run(seed: int):
    seeds = [seed * 100 + i for i in range(WORKERS * 4)]
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    procs = [subprocess.Popen([sys.executable, "-c", WORKER, str(N), str(REPS), *map(str, seeds[w::WORKERS])],
                              env=env, stdout=subprocess.PIPE, text=True) for w in range(WORKERS)]
    parts = [json.loads(p.communicate()[0]) for p in procs]
    out = [None] * len(seeds)
    for w, part in enumerate(parts):
        out[w::WORKERS] = part
    return out
