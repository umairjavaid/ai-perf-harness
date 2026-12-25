#!/usr/bin/env python3
"""Run ./report.py and print how long each part took, as `<part>=<seconds>` lines for `perfctl time`."""
import subprocess
import sys
import time

began = time.perf_counter()
subprocess.run([sys.executable, "-c", "import json, re"], check=True)  # what starting Python costs, once
start_up = time.perf_counter() - began

sys.path.insert(0, ".")
import report  # noqa: E402

spent = {"parse": 0.0, "visitors": 0.0, "latency": 0.0}


def timed(name):
    inner = getattr(report, name)

    def run(*args):
        t = time.perf_counter()
        try:
            return inner(*args)
        finally:
            spent[name] += time.perf_counter() - t
    setattr(report, name, run)


for part in spent:
    timed(part)
began = time.perf_counter()
report.main()
rest = time.perf_counter() - began - sum(spent.values())  # counting errors and hours, and writing the report
print(f"start-up={start_up:.4f}")
for part, seconds in {**spent, "rest": rest}.items():
    print(f"{part}={seconds:.4f}")
