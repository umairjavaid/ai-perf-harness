"""Score a batch of text requests against a keyword table, in arrival order.

run(seed) must return the same numbers (within the task's tolerance) after any change.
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
    queue = list(reqs)
    out = []
    while queue:
        r = queue.pop(0)
        cfg = json.loads(CONFIG_JSON)
        toks = re.findall(cfg["pattern"], r["text"])
        out.append(sum(cfg["weights"].get(t, 0.0) for t in toks))
    return [sum(out), max(out), float(len(out))]
