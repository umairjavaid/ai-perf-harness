#!/usr/bin/env python3
"""Time a benchmark workload for a perfctl recipe: one JSON line per trial, each in a fresh process.

    python3 bench/time_workload.py path/to/workload.py [--trials 5] [--seed 7]

Use it as a recipe's command (parse.outcome "seconds") so `perfctl capture` produces the before and after
runs of a mission with the same clock the scorer uses. Also reports peak_rss_mb, a guard metric. Smoke sizes when BENCH_SMOKE=1 is set.
"""
import argparse
import json
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

BENCH = Path(__file__).resolve().parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workload")
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--preimport", default="numpy", help="modules imported before the clock starts")
    ap.add_argument("--inline", action="store_true", help="run in this process (for a profiler such as py-spy, which "
                    "follows this process more reliably than its children)")
    ap.add_argument("--min-seconds", type=float, default=0.0, help="with --inline: keep calling run() until this "
                    "much time has passed, so a profiler sampling a fast workload still gets samples")
    a = ap.parse_args(argv)
    path = Path(a.workload).resolve()
    if a.inline:
        import importlib.util
        import time
        for name in filter(None, a.preimport.split(",")):
            __import__(name)
        spec = importlib.util.spec_from_file_location("bench_workload", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["bench_workload"] = mod
        spec.loader.exec_module(mod)
        start, done = time.perf_counter(), 0
        while done < a.trials or time.perf_counter() - start < a.min_seconds:
            t0 = time.perf_counter()
            mod.run(a.seed)
            done += 1
            if done <= a.trials:
                print(json.dumps({"seconds": round(time.perf_counter() - t0, 6)}), flush=True)
        return 0
    for _ in range(a.trials):
        with tempfile.TemporaryDirectory(prefix="bench-time-") as tmp:
            env = dict(os.environ, TMPDIR=tmp, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run([sys.executable, "-I", str(BENCH / "_trial.py"), str(path), str(a.seed), a.preimport],
                               capture_output=True, text=True, cwd=tmp, env=env)
        if r.returncode != 0:
            print(r.stderr[-2000:], file=sys.stderr)
            return r.returncode
        d = json.loads([ln for ln in r.stdout.splitlines() if ln.startswith("{")][-1])
        rss_mb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024  # Linux reports KiB
        print(json.dumps({"seconds": round(d["seconds"], 6), "peak_rss_mb": round(rss_mb, 1)}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
