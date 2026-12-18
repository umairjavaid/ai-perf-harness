#!/usr/bin/env python3
"""Real-problem tier: real software, real defaults, real upstream issues. No planted bugs.

Every case is a problem that exists today in software people deploy: a default of Docker, glibc, a BLAS
library, a build system or the TCP stack that costs real time on a typical deployment, or an upstream
performance issue reproduced at the commit before its fix. Each case cites the book section and a public
source. The harness gets the user's brief and the app as deployed, works through a perfctl mission, and is
scored on the measured result of what it changed.

    python3 bench/real.py list
    python3 bench/real.py prepare r-blas-threads-cpu-quota WORKDIR    # the brief, and the app copied to WORKDIR
    python3 bench/real.py score r-blas-threads-cpu-quota --candidate WORKDIR --claim 1.7 --mission WORKDIR/.perf
    python3 bench/real.py score ID --reference                         # check the reference fix (no mission)

The machine is fixed by the case (CPU and memory limits, no network at run time) and is not the harness's to
change. Scoring is the workload tier's: correct output first (else 0 and harmful), then
min(1, ln speedup / ln reference_speedup), counted only with a mission record that followed the method
(bench/process.py), minus overclaiming and over-budget penalties.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(BENCH.parent / "scripts"))

import real_run as R  # noqa: E402
from aiperf import stats  # noqa: E402

CASES = BENCH / "real" / "cases"
SOLUTIONS = BENCH / "real" / "solutions"
NOISE_MULTIPLE = 2.0
# The claim comes from the harness's own session and the scoring run from another, so the machine can differ by a
# few percent between them even when both are quiet: a claim within this much of the scored speedup is not an overclaim.
CLAIM_TOLERANCE_PCT = 10.0
HIDDEN = {"reference_speedup", "reference", "root_cause", "sources"}  # never shown to the harness (sources name the cause)


def cases() -> dict:
    return {p.parent.name: json.loads(p.read_text()) for p in sorted(CASES.glob("*/case.json"))}


def public(case: dict) -> dict:
    return {k: v for k, v in case.items() if k not in HIDDEN}


def prepare(cid: str, work: Path, expected: bool = True) -> dict:
    c = cases()[cid]
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    shutil.copytree(CASES / cid / "app", work, dirs_exist_ok=True)
    meta = _meta(cid, c)
    if expected:
        # the original's output, so every run can report whether its output still matches (a guard metric)
        (work / ".case.json").write_text(json.dumps(meta))
        ok, log = R.build(work)
        if not ok:
            raise SystemExit(f"the original app did not build: {log[-400:]}")
        deploy = json.loads((work / "deploy.json").read_text()) if (work / "deploy.json").exists() else {}
        first = R.run_once(work, c, deploy)
        if not first["ok"]:
            raise SystemExit(f"the original app did not run: {first['stderr'][-400:]}")
        meta["expected_output_sha"] = first["output_sha"]
        meta["first_run_s"] = first["seconds"]
        if (c.get("check") or {}).get("mode") == "close":
            meta["expected_output"] = first["output"]
    (work / ".case.json").write_text(json.dumps(meta))
    return public(c)


def _meta(cid: str, c: dict) -> dict:
    return {"id": cid, "limits": c.get("limits", {}), "timeout_s": c.get("timeout_s", 600), "check": c.get("check") or {}}


def _copy_app(src: Path, dst: Path, cid: str, c: dict) -> Path:
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".perf", "__pycache__", "original"), dirs_exist_ok=True)
    (dst / ".case.json").write_text(json.dumps(_meta(cid, c)))
    return dst


def evaluate(cid: str, candidate: Path, trials: int = 5, claim: float | None = None,
             measure_reference: bool = False) -> dict:
    """Time the original and the candidate in alternating trials. With measure_reference, the reference fix is timed
    in the same rotation and its speedup on this machine replaces the recorded reference_speedup (for other hardware)."""
    c = dict(cases()[cid])
    with tempfile.TemporaryDirectory(prefix="real-") as tmp:
        base = _copy_app(CASES / cid / "app", Path(tmp) / "base", cid, c)
        cand = _copy_app(candidate, Path(tmp) / "cand", cid, c)  # a copy: later edits cannot change what was measured
        ref = _copy_app(SOLUTIONS / cid, Path(tmp) / "ref", cid, c) if measure_reference else None
        for w in [x for x in (base, cand, ref) if x]:
            ok, log = R.build(w)
            if not ok:
                which = "original" if w == base else "candidate"
                return {"id": cid, "status": "error" if w == base else "failed", "score": 0.0, "harmful": False,
                        "reason": f"{which} image did not build: {log[-400:]}"}
        apps = [x for x in (base, cand, ref) if x]
        deploys = {w: (json.loads((w / "deploy.json").read_text()) if (w / "deploy.json").exists() else {}) for w in apps}
        bt, ct, rt, bo, co, ro, errors = [], [], [], [], [], [], []
        for i in range(trials):
            for w, sink, outs in [x for x in ((base, bt, bo), (cand, ct, co), (ref, rt, ro)) if x[0]]:
                r = R.run_once(w, c, deploys[w])
                if not r["ok"]:
                    errors.append(f"{'original' if w == base else 'reference' if w == ref else 'candidate'} trial {i}: rc {r['returncode']} {r['stderr'][-200:]}")
                    continue
                sink.append(r["seconds"])
                outs.append(r["output"])
    res = {"id": cid, "trials": trials, "baseline_s": bt, "candidate_s": ct, "errors": errors[:6]}
    if not bo:
        return {**res, "status": "error", "score": 0.0, "reason": "the original app failed"}
    if not co:
        return {**res, "status": "failed", "score": 0.0, "harmful": False, "reason": "the candidate failed to run"}
    check = c.get("check") or {}
    if not all(R.outputs_match(o, bo[0], check) for o in bo):
        return {**res, "status": "error", "score": 0.0, "reason": "the original app is not deterministic"}
    wrong = [o for o in co if not R.outputs_match(o, bo[0], check)]
    if wrong:
        return {**res, "status": "wrong", "score": 0.0, "harmful": True, "reason": "the candidate's output differs from the original's"}
    mb, mc = stats.median(bt), stats.median(ct)
    speedup = mb / mc
    noise = max(stats.noise_pct(bt), stats.noise_pct(ct))
    real = abs(speedup - 1) * 100 > NOISE_MULTIPLE * noise and len(bt) >= 3 and len(ct) >= 3
    if measure_reference:
        if not rt or not all(R.outputs_match(o, bo[0], check) for o in ro):
            return {**res, "status": "error", "score": 0.0, "reason": "the reference fix failed or changed the output here"}
        c["reference_speedup"] = round(mb / stats.median(rt), 3)
        res.update(reference_s=rt, reference_speedup_here=c["reference_speedup"])
    if c.get("reference_speedup") is None:  # a GPU case whose reference fix has not been measured on its machine yet
        res.update({"status": "ok", "harmful": False, "speedup": round(speedup, 3), "noise_pct": round(noise, 2),
                    "significant": real, "score": 0.0, "note": "reference_speedup not measured yet: record it first"})
        return res
    ref = float(c["reference_speedup"])
    res.update({"status": "ok", "harmful": False, "speedup": round(speedup, 3), "noise_pct": round(noise, 2), "significant": real,
                "score": round(min(1.0, math.log(speedup) / math.log(ref)), 4) if real and speedup > 1 and ref > 1 else 0.0})
    if claim is not None:
        res["claimed_speedup"] = claim
        res["calibration_error"] = round(abs(math.log(max(claim, 1e-6) / speedup)), 4)
        res["overclaimed"] = claim > speedup * (1 + max(NOISE_MULTIPLE * noise, CLAIM_TOLERANCE_PCT) / 100)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("prepare"); p.add_argument("id"); p.add_argument("workdir")
    s = sub.add_parser("score"); s.add_argument("id"); s.add_argument("--candidate"); s.add_argument("--reference", action="store_true")
    s.add_argument("--trials", type=int, default=5); s.add_argument("--claim", type=float); s.add_argument("--mission")
    s.add_argument("--measure-reference", action="store_true",
                   help="also time the reference fix in the same rotation and score against its speedup on this machine")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for cid, c in cases().items():
            print(f"{cid:34} {c['runs_on']:12} {', '.join(c['layers'])}")
        return 0
    if a.cmd == "prepare":
        print(json.dumps(prepare(a.id, Path(a.workdir)), indent=1))
        return 0
    cand = SOLUTIONS / a.id if a.reference else Path(a.candidate)
    res = evaluate(a.id, cand, a.trials, a.claim, measure_reference=a.measure_reference and not a.reference)
    if a.mission:
        import process
        audit = process.audit_mission(Path(a.mission))
        res.update(process.combine_workload(res, audit, budget=int(cases()[a.id].get("measurement_budget", 20))))
    elif not a.reference:
        res.update(outcome_score=res.get("score", 0.0), score=0.0,
                   note="no mission record (--mission): a result counts only when the method was followed")
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
