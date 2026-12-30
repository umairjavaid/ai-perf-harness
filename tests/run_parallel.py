#!/usr/bin/env python3
"""Run the unittest suite across worker processes without changing test semantics.

  python3 tests/run_parallel.py                 # auto workers (up to CPU count)
  python3 tests/run_parallel.py --workers 4     # explicit worker count
  python3 tests/run_parallel.py -p 'test_light*'

Standard library only (Python 3.9+). Uses the exact same unittest.TestLoader
discovery as `python3 -m unittest discover -s tests`, fails on any import
error, test failure, or count mismatch, and runs load/cgroup-sensitive modules
serially after the parallel wave so workers do not interfere with them.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
# Modules that measure machine-wide CPU load, stress memory/cgroups, or run real timing checks sensitive to sibling CPU load.
SERIAL_MODULES = {"test_window", "test_guard_tree", "test_journal"}
# Heavy modules started first so workers stay balanced (LPT scheduling).
PRIORITY_MODULES = (
    "test_light",
    "test_proof",
    "test_journal",
    "test_undo_outputs_pairs",
    "test_rollback_cover",
    "test_vllm_bench",
    "test_false_gains",
    "test_trace",
    "test_integrity",
    "test_hooks",
    "test_ownership",
    "test_evals",
    "test_perfctl",
)
CHUNK_SIZE = 12
RAN_RE = re.compile(r"^Ran (\d+) tests? in ", re.M)
SKIP_RE = re.compile(r"skipped=(\d+)")


def _flatten(suite: unittest.TestSuite) -> list[unittest.TestCase]:
    out: list[unittest.TestCase] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            out.extend(_flatten(item))
        else:
            out.append(item)
    return out


def discover(tests_dir: Path = TESTS, pattern: str = "test*.py") -> tuple[list[str], list[tuple[str, str]]]:
    """Return (test_ids, import_errors) using unittest's standard discovery."""
    tdir = str(tests_dir.resolve())
    added = tdir not in sys.path
    if added:
        sys.path.insert(0, tdir)
    try:
        suite = unittest.TestLoader().discover(tdir, pattern=pattern)
    finally:
        if added and tdir in sys.path:
            sys.path.remove(tdir)
    ids: list[str] = []
    errors: list[tuple[str, str]] = []
    for case in _flatten(suite):
        if isinstance(case, unittest.loader._FailedTest):  # noqa: SLF001
            exc = getattr(case, "_exception", None)
            errors.append((case.id(), str(exc) if exc else case.id()))
        else:
            ids.append(case.id())
    return ids, errors


def _has_module_hooks(mod_name: str) -> bool:
    mod = sys.modules.get(mod_name)
    return bool(mod and (hasattr(mod, "setUpModule") or hasattr(mod, "tearDownModule")))


def plan(ids: list[str], chunk_size: int = CHUNK_SIZE, serial: set[str] | None = None) -> tuple[list[tuple[str, list[str]]], list[tuple[str, list[str]]]]:
    """Split discovered test IDs into (parallel_units, serial_units)."""
    serial_set = SERIAL_MODULES if serial is None else serial
    by_mod: dict[str, list[str]] = {}
    for tid in ids:
        mod = tid.split(".", 1)[0]
        by_mod.setdefault(mod, []).append(tid)

    par_units: list[tuple[str, list[str]]] = []
    ser_units: list[tuple[str, list[str]]] = []
    for mod, tids in by_mod.items():
        if mod in serial_set:
            ser_units.append((mod, tids))
            continue
        if len(tids) > chunk_size and not _has_module_hooks(mod):
            # Strided chunks spread slow methods in the same class evenly across workers.
            n_chunks = (len(tids) + chunk_size - 1) // chunk_size
            for i in range(n_chunks):
                chunk = tids[i::n_chunks]
                par_units.append((f"{mod}[{i + 1}/{n_chunks}]", chunk))
        else:
            par_units.append((mod, tids))

    rank = {m: i for i, m in enumerate(PRIORITY_MODULES)}
    par_units.sort(key=lambda u: (rank.get(u[0].split("[", 1)[0], len(rank)), -len(u[1]), u[0]))
    ser_units.sort(key=lambda u: u[0])
    return par_units, ser_units


def _run_unit(label: str, tids: list[str], tests_dir: Path, verbose: bool) -> dict:
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="aiperf-test-lock-") as lock_dir:
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(tests_dir.resolve()) + (os.pathsep + existing if existing else "")
        env["AIPERF_LOCK_DIR"] = lock_dir
        cmd = [sys.executable, "-m", "unittest"]
        if verbose:
            cmd.append("-v")
        cmd.extend(tids)
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    elapsed = time.monotonic() - start
    ran_matches = RAN_RE.findall(proc.stderr)
    ran = int(ran_matches[-1]) if ran_matches else 0
    skip_matches = SKIP_RE.findall(proc.stderr)
    skipped = int(skip_matches[-1]) if skip_matches else 0
    ok = proc.returncode == 0 and ran == len(tids)
    return {
        "label": label,
        "expected": len(tids),
        "ran": ran,
        "skipped": skipped,
        "returncode": proc.returncode,
        "ok": ok,
        "elapsed": elapsed,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def run(tests_dir: Path = TESTS, pattern: str = "test*.py", workers: int | None = None, verbose: bool = False, stream=sys.stdout, err_stream=sys.stderr) -> int:
    t0 = time.monotonic()
    ids, import_errors = discover(tests_dir, pattern=pattern)
    if import_errors:
        for name, msg in import_errors:
            print(f"IMPORT ERROR: {name}: {msg}", file=err_stream)
        return 1
    if not ids:
        print(f"No tests found in {tests_dir} matching {pattern!r}", file=err_stream)
        return 1

    par_units, ser_units = plan(ids)
    max_workers = max(1, workers or min(os.cpu_count() or 4, 8))
    results: list[dict] = []

    if par_units:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(par_units))) as pool:
            futs = [pool.submit(_run_unit, label, tids, tests_dir, verbose) for label, tids in par_units]
            for fut in as_completed(futs):
                res = fut.result()
                results.append(res)
                status = "OK" if res["ok"] else "FAIL"
                print(f"[{status}] {res['label']}: {res['ran']}/{res['expected']} in {res['elapsed']:.1f}s"
                      + (f" (skipped {res['skipped']})" if res["skipped"] else ""), file=stream, flush=True)

    for label, tids in ser_units:
        res = _run_unit(label, tids, tests_dir, verbose)
        results.append(res)
        status = "OK" if res["ok"] else "FAIL"
        print(f"[{status}] {res['label']} (serial): {res['ran']}/{res['expected']} in {res['elapsed']:.1f}s"
              + (f" (skipped {res['skipped']})" if res["skipped"] else ""), file=stream, flush=True)

    failed = [r for r in results if not r["ok"]]
    total_ran = sum(r["ran"] for r in results)
    total_skipped = sum(r["skipped"] for r in results)
    wall = time.monotonic() - t0

    for r in failed:
        print(f"\n{'=' * 70}\nFAILED UNIT: {r['label']} (exit {r['returncode']}, ran {r['ran']}/{r['expected']})\n{'=' * 70}", file=err_stream)
        if r["stdout"]:
            print(r["stdout"].rstrip(), file=err_stream)
        if r["stderr"]:
            print(r["stderr"].rstrip(), file=err_stream)

    print(f"\nRan {total_ran}/{len(ids)} tests in {wall:.1f}s using {max_workers} workers"
          + (f" (skipped={total_skipped})" if total_skipped else "")
          + (" - OK" if not failed and total_ran == len(ids) else f" - FAILED ({len(failed)} unit(s))"), file=stream)
    return 0 if not failed and total_ran == len(ids) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-w", "--workers", type=int, default=None, help="parallel worker processes (default: min(cpu_count, 8))")
    ap.add_argument("-p", "--pattern", default="test*.py", help="test file pattern (default: test*.py)")
    ap.add_argument("-s", "--start-directory", type=Path, default=TESTS, help="directory to discover tests in")
    ap.add_argument("-v", "--verbose", action="store_true", help="pass -v to unittest inside each worker")
    args = ap.parse_args(argv)
    return run(tests_dir=args.start_directory, pattern=args.pattern, workers=args.workers, verbose=args.verbose)


if __name__ == "__main__":
    sys.exit(main())
