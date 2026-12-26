#!/usr/bin/env python3
"""Run ./generate.py and print how long each part took, as `<part>=<seconds>` lines for `perfctl time`."""
import subprocess
import sys
import time

began = time.perf_counter()
subprocess.run([sys.executable, "-c", "import torch"], check=True)  # what starting Python and PyTorch costs, once
start_up = time.perf_counter() - began

sys.path.insert(0, ".")
import generate  # noqa: E402

spent = {"load": 0.0, "generate": 0.0}


def timed(name):
    inner = getattr(generate, name)

    def run(*args):
        t = time.perf_counter()
        try:
            return inner(*args)
        finally:
            spent[name] += time.perf_counter() - t
    setattr(generate, name, run)


timed("load")
timed("generate")
generate.main()
print(f"start-up={start_up:.4f}")
for part, seconds in spent.items():
    print(f"{part}={seconds:.4f}")
