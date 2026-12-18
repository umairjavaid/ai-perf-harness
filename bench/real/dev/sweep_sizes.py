#!/usr/bin/env python3
"""Case-design tool (not part of the benchmark): time a case's original against its reference fix at other sizes,
to pick sizes where the problem shows on a given machine. Edits copies only.

    python3 bench/real/dev/sweep_sizes.py g-host-sync-per-step train_lm.py "VOCAB, D, LAYERS, SEQ, BATCH, STEPS = " \
        "96, 128, 2, 64, 8, 1500" "96, 256, 2, 64, 16, 1500" ...
Each value set replaces the rest of the line that starts with the prefix, in both copies; prints seconds and outputs.
"""
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(d, f):
    t = time.perf_counter()
    r = subprocess.run([sys.executable, f], cwd=d, capture_output=True, text=True, timeout=1800)
    return time.perf_counter() - t, (r.stdout.strip().splitlines() or [r.stderr[-300:]])[-1]


def main():
    cid, fname, prefix, *values = sys.argv[1:]
    for v in values:
        with tempfile.TemporaryDirectory() as tmp:
            res = {}
            for kind, src in (("orig", ROOT / "cases" / cid / "app"), ("fix", ROOT / "solutions" / cid)):
                d = Path(tmp) / kind
                shutil.copytree(src, d)
                p = d / fname
                lines = [prefix + v if l.startswith(prefix) else l for l in p.read_text().splitlines()]
                p.write_text("\n".join(lines) + "\n")
                res[kind] = [run(d, fname) for _ in range(2)]
            o = min(s for s, _ in res["orig"]); x = min(s for s, _ in res["fix"])
            print(f"{v}: orig {o:.2f}s fix {x:.2f}s speedup {o / x:.2f}x | {res['orig'][0][1]} | {res['fix'][0][1]}", flush=True)


if __name__ == "__main__":
    main()
