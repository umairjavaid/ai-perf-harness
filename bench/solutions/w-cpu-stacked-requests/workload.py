"""Reference fix: two changes, largest first.

1. the configuration is parsed again for every request (loop-invariant): parse once;
2. queue.pop(0) on a list moves every element (quadratic): iterate in order (or use collections.deque).
"""
import json
import os
import random
import re

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N = 3000 if SMOKE else 60000
WORDS = [f"w{i}" for i in range(800)]
CONFIG_JSON = json.dumps({"pattern": r"w\d+", "weights": {w: (i % 17) / 16.0 for i, w in enumerate(WORDS)},
                          "notes": ["x" * 40] * 60})


def run(seed: int):
    rnd = random.Random(seed)
    reqs = [{"id": i, "text": " ".join(rnd.choice(WORDS) for _ in range(12))} for i in range(N)]
    cfg = json.loads(CONFIG_JSON)
    pat = re.compile(cfg["pattern"])
    weights = cfg["weights"]
    out = [sum(weights.get(t, 0.0) for t in pat.findall(r["text"])) for r in reqs]
    return [sum(out), max(out), float(len(out))]
