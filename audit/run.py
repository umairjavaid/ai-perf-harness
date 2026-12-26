#!/usr/bin/env python3
"""The automated audit of the optimisation workflow. Runs in CI on every pull request and every push (.github/workflows/audit.yml).

  python3 audit/run.py contracts   # every test named in audit/invariants.json exists, runs and passes; none is skipped
  python3 audit/run.py mutants     # every mutant in audit/mutants.json (a gate weakened on purpose) makes its tests fail
  python3 audit/run.py all         # both

A failure names the invariant, what is wrong and the test or mutant to look at. Standard library only, deterministic, no model
and no hardware: what needs a real client or a GPU is listed in audit/README.md as not covered here.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INVARIANTS = ROOT / "audit" / "invariants.json"
MUTANTS = ROOT / "audit" / "mutants.json"


class Outcome(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.ran: list[str] = []

    def startTest(self, test):
        super().startTest(test)
        self.ran.append(test.id())


def tests_of(name: str, loader: unittest.TestLoader) -> unittest.TestSuite:
    return loader.loadTestsFromName(name)


def flatten(suite) -> list:
    out = []
    for t in suite:
        out += flatten(t) if isinstance(t, unittest.TestSuite) else [t]
    return out


def contracts(inv_file: Path = INVARIANTS, tests_dir: Path = ROOT / "tests", stream=sys.stderr) -> list[str]:
    """Run every critical test. Returns the problems; empty means every invariant's tests ran and passed."""
    sys.path.insert(0, str(tests_dir))
    inv = json.loads(inv_file.read_text())["invariants"]
    loader, problems = unittest.TestLoader(), []
    for key, spec in inv.items():
        if not spec.get("tests"):
            problems.append(f"{key}: names no test, so nothing protects it ({spec.get('what')})")
            continue
        for name in spec["tests"]:
            try:
                suite = tests_of(name, loader)
            except (ImportError, AttributeError) as e:
                problems.append(f"{key}: test {name} no longer exists ({e}). Restore it, or name its replacement in audit/invariants.json")
                continue
            cases = [t for t in flatten(suite) if not isinstance(t, unittest.loader._FailedTest)]  # noqa: SLF001
            broken = [t for t in flatten(suite) if isinstance(t, unittest.loader._FailedTest)]  # noqa: SLF001
            for t in broken:
                problems.append(f"{key}: test {name} no longer exists or cannot be loaded ({str(getattr(t, '_exception', t)).splitlines()[0]}). "
                                "Restore it, or name its replacement in audit/invariants.json")
            if not cases:
                problems.append(f"{key}: test {name} holds no test")
                continue
            with open(os.devnull, "w") as quiet:
                res = unittest.TextTestRunner(stream=quiet, resultclass=Outcome, verbosity=0).run(unittest.TestSuite(cases))
            for t, why in res.skipped:
                problems.append(f"{key}: {t.id()} was skipped ({why}); a skipped critical test protects nothing")
            for t, tb in res.failures + res.errors:
                last = [ln for ln in tb.strip().splitlines() if ln.strip()][-1]
                problems.append(f"{key}: {t.id()} failed: {last}")
            if res.testsRun != len(cases) or len(res.ran) != len(cases):
                problems.append(f"{key}: {name}: {len(cases)} tests found, {res.testsRun} ran")
            print(f"{key}: {name}: {res.testsRun} ran", file=stream)
    return problems


def _copy(dst: Path) -> None:
    shutil.copytree(ROOT, dst, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__", ".perf", "*.pyc"))


def apply(root: Path, m: dict) -> str | None:
    """Apply one mutant in a copy. None, or why it could not be applied (the code it weakens moved: update the mutant)."""
    f = root / m["file"]
    if not f.is_file():
        return f"{m['file']} does not exist"
    text = f.read_text()
    n = text.count(m["find"])
    if n != 1:
        return f"the text it replaces occurs {n} times in {m['file']}, not once"
    f.write_text(text.replace(m["find"], m["replace"]))
    return None


def _broken(f: Path) -> str | None:
    """A mutant must weaken behaviour, not break the file: a syntax error would fail every test for the wrong reason."""
    try:
        if f.suffix == ".py":
            compile(f.read_text(), str(f), "exec")
        elif f.suffix == ".json":
            json.loads(f.read_text())
    except (SyntaxError, ValueError) as e:
        return f"the mutated file no longer parses ({e}), so its tests would fail for that reason alone"
    return None


def run_mutant(m: dict, timeout: int) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"aiperf-mutant-{m['id']}-") as t:
        root = Path(t) / "repo"
        _copy(root)
        why = apply(root, m) or _broken(root / m["file"])
        if why:
            return dict(m, result="stale", why=why)
        start = time.time()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        try:
            r = subprocess.run([sys.executable, "-m", "unittest", *m["tests"]], cwd=root / "tests", capture_output=True, text=True,
                               timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return dict(m, result="killed", why=f"its tests timed out after {timeout} s", seconds=timeout)
        ran = "Ran 0 tests" not in r.stderr and "NO TESTS RAN" not in r.stderr
        if not ran:
            return dict(m, result="stale", why="its tests ran nothing")
        return dict(m, result="killed" if r.returncode else "survived", seconds=round(time.time() - start, 1),
                    why="" if r.returncode else "every test passed with the gate weakened")


def mutants(file: Path = MUTANTS, workers: int | None = None, timeout: int = 900, only: list | None = None, stream=sys.stderr) -> list[str]:
    ms = json.loads(file.read_text())["mutants"]
    if only:
        ms = [m for m in ms if m["id"] in only]
    inv = set(json.loads(INVARIANTS.read_text())["invariants"])
    problems = [f"mutant {m['id']}: names invariant {m['invariant']}, which audit/invariants.json does not have" for m in ms if m["invariant"] not in inv]
    with ThreadPoolExecutor(max_workers=workers or min(8, os.cpu_count() or 2)) as ex:
        results = list(ex.map(lambda m: run_mutant(m, timeout), ms))
    for r in results:
        print(f"{r['result']:9} {r['id']} ({r['invariant']}) {r.get('seconds', '')}", file=stream)
        if r["result"] == "survived":
            problems.append(f"{r['invariant']}: mutant {r['id']} survived: {r['what']}. {r['why']}. Tests run: {' '.join(r['tests'])}. "
                            "Add a test that fails when this happens")
        elif r["result"] == "stale":
            problems.append(f"{r['invariant']}: mutant {r['id']} could not be applied: {r['why']}. The gate it weakens has moved: point the "
                            "mutant at its new place in audit/mutants.json, in the same pull request")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["contracts", "mutants", "all"])
    ap.add_argument("--only", nargs="*", help="mutant ids")
    ap.add_argument("--workers", type=int)
    a = ap.parse_args(argv)
    problems = []
    if a.what in ("contracts", "all"):
        problems += contracts()
    if a.what in ("mutants", "all"):
        problems += mutants(workers=a.workers, only=a.only)
    if problems:
        print("\nAUDIT FAILED\n- " + "\n- ".join(problems), file=sys.stderr)
        return 1
    print("\naudit passed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
