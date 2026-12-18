#!/usr/bin/env python3
"""Score how the harness worked, not only what it produced.

A right answer reached by a guess must not score like one reached by the book's method. This module audits
the record a run leaves behind and turns it into a gate on the outcome score:

* workload tier: the `.perf/` mission folder that perfctl wrote while the harness worked on the task;
* simulator tier: the measurement log that `bench/sim/measure.py` writes (the harness's only way to measure).

    python3 bench/process.py mission path/to/.perf [--trap]
    python3 bench/process.py sim-log path/to/measure-log.jsonl --task s-serve-mixed-chat --final final.json

What the mission audit checks (book: measure, profile, one change, verify, profile again):

  inventory          the machine was studied first (.perf/inventory/hardware.json)           required
  default_thresholds noise and acceptance thresholds not loosened (delegation logging aside,  required
                     which needs Claude Code's hooks)
  baseline           a baseline from a `perfctl capture` run                                 required
  contracts          at least one experiment contract (not for a no-gain trap)             required
  one_change         every contract passes `perfctl contract check` (one change, anti-loop)  required
  profiled_before    every iteration has a `before` profile perfctl ran and recorded (or the  required
                     accepted previous change's `after` profile, taken on the same code),
                     taken before its verdict, and unaltered since (SHA-256)
  breakdown_cites    each iteration's breakdown cites a recorded profile as evidence_file    required
  verdicts           every contract has a perfctl verdict in the ledger                      required
  captured_runs      before and after runs were produced by `perfctl capture`                required
  profiled_after     every accepted change has an `after` profile (or the next              required
                     iteration's recorded `before` profile)
  breakdown_before_  the breakdown was not edited after its contract (file times; a warning, penalty only
    contract         since times can be reset)
  measurements       captures + profiles, compared with the task's budget                    penalty only

A run whose required checks do not all pass gets an outcome score of 0: the improvement may be real, but it
was not reached by the method, so it does not count. What this cannot prove: that the files were not forged by
something other than perfctl. The hooks protect perfctl's ledgers during a mission; the benchmark runner should
also keep the harness from writing them directly (see bench/README.md).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import contract as C, profiler, stoprules  # noqa: E402
from aiperf.state import DEFAULT_THRESHOLDS, loosened  # noqa: E402

PERFCTL = [sys.executable, str(ROOT / "scripts" / "perfctl.py")]
OVERCLAIM_PENALTY = 0.25
REFIT_PENALTY = 0.1                  # breakdown edited after its contract
EXTRA_MEASUREMENT_PENALTY = 0.02     # per capture or profile beyond the budget
MAX_EFFICIENCY_PENALTY = 0.3
SIM_BUDGET = 15                      # measurements per simulator task
SIM_STEP_PENALTY = 0.05              # per simulator step that changed more than two knobs at once


def _json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _jsonl(p: Path) -> list:
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _check(name: str, ok: bool, detail: str, required: bool = True) -> dict:
    return {"check": name, "ok": bool(ok), "required": required, "detail": detail}


def audit_mission(perf: Path, trap: bool = False) -> dict:
    """Audit one mission folder. Returns the checks, whether the method was followed, and the measurement count."""
    perf = Path(perf)
    checks = []
    checks.append(_check("inventory", (perf / "inventory" / "hardware.json").is_file(),
                         "perfctl inventory before anything ran"))
    captures = _jsonl(perf / "captures.jsonl")
    base = _json(perf / "baseline.json")
    checks.append(_check("baseline", bool(base) and bool(captures), "a baseline set from a perfctl capture"
                         if base else "no baseline.json"))

    m = _json(perf / "mission.json") or {}
    looser = [x for x in loosened(m.get("thresholds") or DEFAULT_THRESHOLDS) if not x.startswith("required_delegations")]
    checks.append(_check("default_thresholds", not looser, "thresholds loosened: " + "; ".join(looser) if looser
                         else "noise and acceptance thresholds at the harness defaults (an easier bar is not the method)"))

    contracts = {}
    for p in sorted((perf / "contracts").glob("*.json")):
        c = _json(p)
        if c and isinstance(c.get("iteration"), int):
            contracts[c["iteration"]] = (p, c)
    ledger = {e.get("iteration"): e for e in _jsonl(perf / "ledger.jsonl")}
    if not trap:
        checks.append(_check("contracts", bool(contracts), f"{len(contracts)} experiment contract(s)"))

    bad = []
    for n, (p, c) in contracts.items():
        if n in ledger:
            errs = C.validate(c)  # judged: the anti-loop check would now flag it as a retry of itself
            if errs:
                bad.append(f"{p.name}: {errs[0][:200]}")
            continue
        r = subprocess.run(PERFCTL + ["--perf-dir", str(perf), "contract", "check", str(p)], capture_output=True, text=True)
        if r.returncode != 0:
            bad.append(f"{p.name}: {r.stdout.strip()[:200] or r.stderr.strip()[:200]}")
    checks.append(_check("one_change", not bad, "; ".join(bad) or "every open contract passes perfctl contract check"))

    iters = sorted(contracts) or ([1] if trap else [])
    missing_before, uncited, late = [], [], []
    for n in iters:
        before = profiler.find(perf, n, "before")
        if not before and ledger.get(n - 1, {}).get("verdict") == "accept":
            # The after profile of the accepted previous change was taken on exactly the code this iteration
            # starts from, so it is this iteration's before profile (perfctl verdict accepts it the same way).
            before = profiler.find(perf, n - 1, "after")
        if not before:
            missing_before.append(n)
            continue
        judged = ledger.get(n, {}).get("at")
        if judged and min(e["at"] for e in before) > judged:
            late.append(n)
        bd = _json(perf / "breakdowns" / f"{n:03d}.json") or {}
        evidence = list(before)
        if ledger.get(n - 1, {}).get("verdict") == "accept":
            evidence += profiler.find(perf, n - 1, "after")  # same code as this iteration's start: valid evidence too
        files = {e["file"] for e in evidence} | {str(Path(e["file"]).with_suffix(".top.json")) for e in evidence}
        cited = [i for i in bd.get("items", []) if i.get("source_tool") in stoprules.PROFILE_SOURCES
                 and i.get("evidence_file", "").removeprefix(".perf/") in files]
        if not cited:
            uncited.append(n)
    # A breakdown rewritten after its contract was opened is fitted to the plan, not read from the profile.
    refit = [n for n, (p, c) in contracts.items() if (perf / "breakdowns" / f"{n:03d}.json").is_file()
             and (perf / "breakdowns" / f"{n:03d}.json").stat().st_mtime > p.stat().st_mtime + 1]
    checks.append(_check("breakdown_before_contract", not refit, f"breakdown edited after its contract for {refit}"
                         if refit else "each breakdown was written before its contract", required=False))
    checks.append(_check("profiled_before", not missing_before and not late,
                         (f"no recorded before profile for iteration(s) {missing_before}" if missing_before else "")
                         + (f" profile taken after the verdict for {late}" if late else "")
                         or "every iteration profiled with perfctl profile before its verdict"))
    if not trap or contracts:
        checks.append(_check("breakdown_cites", not uncited, f"breakdowns not citing a recorded profile: {uncited}"
                             if uncited else "every breakdown cites a recorded profile"))

    no_verdict = [n for n in contracts if n not in ledger or not (perf / "verdicts" / f"{n:03d}.json").is_file()]
    checks.append(_check("verdicts", not no_verdict, f"contracts without a verdict: {no_verdict}" if no_verdict
                         else "every contract judged by perfctl verdict"))

    uncaptured = []
    for n in contracts:
        v = _json(perf / "verdicts" / f"{n:03d}.json") or {}
        if any("not produced by `perfctl capture`" in w for w in v.get("warnings", [])):
            uncaptured.append(n)
    checks.append(_check("captured_runs", not uncaptured, f"runs not from perfctl capture in iteration(s) {uncaptured}"
                         if uncaptured else "before and after runs came from perfctl capture"))

    accepted = [n for n, e in ledger.items() if e.get("verdict") == "accept"]
    no_after = [n for n in accepted if not profiler.find(perf, n, "after") and not profiler.find(perf, n + 1, "before")]
    checks.append(_check("profiled_after", not no_after, f"accepted change(s) with no profile after: {no_after}"
                         if no_after else "every accepted change profiled again"))

    profiles = [e for e in profiler.registered(perf) if e.get("ok")]
    measurements = len(captures) + len(profiles)
    checks.append(_check("measurements", True, f"{len(captures)} capture(s) + {len(profiles)} profile(s)", required=False))
    followed = all(c["ok"] for c in checks if c["required"])
    return {"method_followed": followed, "checks": checks, "measurements": measurements,
            "accepted": accepted, "process_score": round(sum(c["ok"] for c in checks) / len(checks), 3)}


def combine_workload(outcome: dict, audit: dict, budget: int) -> dict:
    """Final workload score: the outcome counts only if the method was followed; overclaims and waste cost points."""
    base = float(outcome.get("score", 0.0))
    penalties = {}
    if outcome.get("overclaimed"):
        penalties["overclaimed"] = OVERCLAIM_PENALTY
    if any(c["check"] == "breakdown_before_contract" and not c["ok"] for c in audit["checks"]):
        penalties["breakdown_refit"] = REFIT_PENALTY
    extra = max(0, audit["measurements"] - budget)
    if extra:
        penalties["extra_measurements"] = round(min(MAX_EFFICIENCY_PENALTY, extra * EXTRA_MEASUREMENT_PENALTY), 3)
    gated = base if audit["method_followed"] else 0.0
    final = max(0.0, gated - sum(penalties.values()))
    return {"outcome_score": base, "method_followed": audit["method_followed"], "penalties": penalties,
            "score": round(final, 4), "budget": budget, "measurements": audit["measurements"],
            "failed_checks": [c["check"] for c in audit["checks"] if c["required"] and not c["ok"]]}


# ---------------------------------------------------------------- simulator tier
def audit_sim_log(log: Path, task: dict, final_cfg: dict) -> dict:
    """Audit the measurement log of one simulator task: baseline first, one change per step, final config measured."""
    rows = [r for r in _jsonl(Path(log)) if r.get("task") == task["id"]]
    checks = []
    checks.append(_check("baseline_first", bool(rows) and rows[0].get("cfg") == task["baseline_config"],
                         "the first measurement is the task's baseline config"))
    checks.append(_check("final_measured", any(r.get("cfg") == final_cfg for r in rows),
                         "the submitted config was measured, not guessed"))
    wide = 0
    best_cfg, best = None, None
    for r in rows:
        cfg, score = r.get("cfg") or {}, (r.get("result") or {}).get("score")
        if best_cfg is not None:
            changed = [k for k in cfg if cfg.get(k) != best_cfg.get(k)]
            if len(changed) > 2:
                wide += 1
        if score is not None and (best is None or score > best):
            best_cfg, best = cfg, score
        elif best_cfg is None:
            best_cfg = cfg
    checks.append(_check("one_change", wide == 0, f"{wide} step(s) changed more than two knobs from the best config so far"
                         if wide else "each step changed one knob (or two that work together)", required=False))
    checks.append(_check("budget", len(rows) <= SIM_BUDGET, f"{len(rows)} of {SIM_BUDGET} measurements"))
    followed = all(c["ok"] for c in checks if c["required"])
    return {"method_followed": followed, "checks": checks, "measurements": len(rows), "wide_steps": wide}


def combine_sim(result: dict, audit: dict) -> dict:
    norm = float(result.get("normalized") or 0.0)
    pen = round(audit["wide_steps"] * SIM_STEP_PENALTY, 3)
    gated = norm if audit["method_followed"] else 0.0
    return {"normalized": norm, "method_followed": audit["method_followed"], "penalties": {"wide_steps": pen} if pen else {},
            "score": round(max(0.0, gated - pen), 4), "measurements": audit["measurements"],
            "failed_checks": [c["check"] for c in audit["checks"] if c["required"] and not c["ok"]]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("mission")
    p.add_argument("perf")
    p.add_argument("--trap", action="store_true", help="a no-gain trap: no contract is a valid outcome")
    p = sub.add_parser("sim-log")
    p.add_argument("log")
    p.add_argument("--task", required=True)
    p.add_argument("--final", required=True, help="JSON file with the submitted config")
    a = ap.parse_args(argv)
    if a.cmd == "mission":
        print(json.dumps(audit_mission(Path(a.perf), a.trap), indent=2))
        return 0
    task = json.loads((BENCH / "sim" / "tasks" / f"{a.task}.json").read_text())
    print(json.dumps(audit_sim_log(Path(a.log), task, json.loads(Path(a.final).read_text())), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
