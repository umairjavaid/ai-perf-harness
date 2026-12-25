#!/usr/bin/env python3
"""Run ./report.py and print how long each part took, as `<part>=<seconds>` lines for `perfctl time`."""
import subprocess
import sys
import time

if sys.argv[1:] != ["inside"]:  # time the whole run from outside: what no part explains is Python starting and ending
    began = time.perf_counter()
    out = subprocess.run([sys.executable, __file__, "inside"], check=True, stdout=subprocess.PIPE, text=True).stdout
    whole = time.perf_counter() - began
    print(out, end="")
    print(f"start-up={whole - sum(float(line.split('=')[1]) for line in out.splitlines()):.4f}")
    sys.exit()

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
spent["rest"] = time.perf_counter() - began - sum(spent.values())  # counting errors and hours, and writing the report
for part, seconds in spent.items():
    print(f"{part}={seconds:.4f}")
