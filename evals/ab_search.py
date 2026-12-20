#!/usr/bin/env python3
"""A/B on simulated kernel and config families: hybrid search vs one change at a time vs parallel everywhere.

    python3 evals/ab_search.py [--families 300] [--seed 0] [--json]

This is a deterministic proxy, not a hardware result. Each family is a set of candidates with a true time, a
compiled-artifact id (some compile to the same binary) and a correctness bit (some fast candidates are wrong).
Measurement noise is 1% per run, and the machine drifts slowly. The hybrid arm runs the real perfctl search code
(aiperf.search.run_round) with simulated build, check and timing.

Arms
  sequential  today's loop: one candidate per contract, a 5-trial before and a 5-trial after run each, in the order
              the ideas come; a wrong candidate is caught by the correctness guard after it was timed.
  hybrid      perfctl search: dedup by artifact, check before timing, screen (2 trials), confirm the beam interleaved.
  predict     hybrid plus a cheap predictor before timing (a simulator such as Dynamo's AISim, or a roofline estimate)
              that is off by 10% per candidate; only the 5 best predicted candidates are timed.
  parallel    what hybrid would do if timing ran concurrently on shared hardware (heavy layers): every timed run
              is slowed by 0 to 15% contention at random. Shown to justify keeping heavy layers sequential.

Pre-registered rule (fixed before the first run of this script, Dec 20 2026): keep parallel_search on for the cheap
layers only if, against sequential,
  1. hybrid finds a candidate within 1% of the true best at least as often, minus 2 points (non-inferior), and
  2. hybrid needs at least 30% fewer timed runs to cover the same candidates, and
  3. hybrid never picks a wrong candidate.
Added Dec 20 2026, before the predict arm first ran: keep the predict step (change.search.predict_keep) only if, against
hybrid, it loses at most 2 points of within-1%-of-best and saves at least 20% of timed runs.
Otherwise the flag stays off. Passing this proxy does not switch the flag on by itself: the default stays off until
the same comparison holds on a real GPU. The parallel arm is reported, not judged.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import search  # noqa: E402

NOISE = 0.01
DRIFT = 0.0005  # per timed run
RULE = {"non_inferiority_pts": 2.0, "min_run_saving_pct": 30.0, "predict_max_loss_pts": 2.0, "predict_min_saving_pct": 20.0}


def family(rng: random.Random, k: int) -> list[dict]:
    n = rng.randint(8, 12)
    base = 1.0
    cands = []
    for i in range(n):
        t = base * (1 + rng.uniform(0.0, 0.25))
        cands.append({"id": f"f{k}c{i}", "t": t, "bin": f"b{k}-{i}", "ok": True})
    for c in rng.sample(cands, max(1, n // 5)):  # about one in five compiles to a binary another candidate already makes
        twin = rng.choice([x for x in cands if x is not c])
        c["bin"], c["t"] = twin["bin"], twin["t"]
    for c in rng.sample(cands, max(1, n // 10)):  # about one in ten is fast and wrong
        c["t"], c["ok"] = base * rng.uniform(0.6, 0.9), False
    return cands


def true_best(cands):
    return min(c["t"] for c in cands if c["ok"])


class Machine:
    def __init__(self, rng, contention=0.0):
        self.rng, self.runs, self.contention = rng, 0, contention

    def measure(self, t, trials):
        vals = []
        for _ in range(trials):
            self.runs += 1
            slow = 1 + (self.rng.uniform(0, self.contention) if self.contention else 0)
            vals.append(t * slow * (1 + DRIFT * self.runs) * (1 + self.rng.gauss(0, NOISE)))
        return {"median": st.median(vals), "noise_pct": max(0.3, 100 * (max(vals) - min(vals)) / (2 * st.median(vals)))}


def arm_sequential(cands, rng):
    mach = Machine(rng)
    order = cands[:]
    rng.shuffle(order)
    incumbent = None  # (id, measured time)
    timed_wrong = 0
    for c in order:
        before = mach.measure(incumbent[2] if incumbent else 1.3, 5)
        after = mach.measure(c["t"], 5)
        if not c["ok"]:
            timed_wrong += 1  # the guard rejects it, after both runs
            continue
        gain = 100 * (before["median"] - after["median"]) / before["median"]
        if gain > 2 * max(before["noise_pct"], after["noise_pct"]) / 2:
            incumbent = (c["id"], after["median"], c["t"])
    pick = next(x for x in cands if x["id"] == incumbent[0]) if incumbent else None
    return pick, mach.runs, timed_wrong


def arm_hybrid(cands, rng, contention=0.0, predictor_err=None, keep=5):
    mach = Machine(rng, contention)
    prng = random.Random(rng.random())
    by = {c["id"]: c for c in cands}
    state = {"beam": 3}
    s = search.run_round(state, [{"id": c["id"], "env": {"V": c["id"]}} for c in cands], direction="lower",
                         build=lambda c, d: by[c["id"]]["bin"], check=lambda c, d: by[c["id"]]["ok"],
                         time_one=lambda c, n, label: mach.measure(by[c["id"]]["t"], n), need_check=True,
                         screen_trials=2, confirm_trials=3, confirm_rounds=3,
                         predict=(lambda c, d: by[c["id"]]["t"] * (1 + prng.gauss(0, predictor_err))) if predictor_err else None,
                         predict_keep=keep if predictor_err else None)
    pick = by.get(s["best"]) if s["best"] else None
    return pick, mach.runs, 0


def run(families: int = 300, seed: int = 0) -> dict:
    rng = random.Random(seed)
    rows = {a: {"hit": 0, "runs": [], "wrong_picks": 0, "timed_wrong": 0} for a in ("sequential", "hybrid", "predict", "parallel")}
    for k in range(families):
        cands = family(rng, k)
        best = true_best(cands)
        for arm, fn in (("sequential", lambda: arm_sequential(cands, random.Random(rng.random()))),
                        ("hybrid", lambda: arm_hybrid(cands, random.Random(rng.random()))),
                        ("predict", lambda: arm_hybrid(cands, random.Random(rng.random()), predictor_err=0.10)),
                        ("parallel", lambda: arm_hybrid(cands, random.Random(rng.random()), contention=0.15))):
            pick, runs, tw = fn()
            r = rows[arm]
            r["runs"].append(runs)
            r["timed_wrong"] += tw
            if pick and not pick["ok"]:
                r["wrong_picks"] += 1
            if pick and pick["ok"] and pick["t"] <= best * 1.01:
                r["hit"] += 1
    out = {}
    for arm, r in rows.items():
        out[arm] = {"within_1pct_of_best_pct": round(100 * r["hit"] / families, 1), "timed_runs_mean": round(st.mean(r["runs"]), 1),
                    "wrong_picks": r["wrong_picks"], "wrong_candidates_timed": r["timed_wrong"]}
    seq, hyb = out["sequential"], out["hybrid"]
    saving = 100 * (seq["timed_runs_mean"] - hyb["timed_runs_mean"]) / seq["timed_runs_mean"]
    checks = {"non_inferior": hyb["within_1pct_of_best_pct"] >= seq["within_1pct_of_best_pct"] - RULE["non_inferiority_pts"],
              "run_saving_pct": round(saving, 1), "saves_enough": saving >= RULE["min_run_saving_pct"],
              "no_wrong_picks": hyb["wrong_picks"] == 0}
    pr = out["predict"]
    psave = 100 * (hyb["timed_runs_mean"] - pr["timed_runs_mean"]) / hyb["timed_runs_mean"]
    checks["predict"] = {"loss_pts": round(hyb["within_1pct_of_best_pct"] - pr["within_1pct_of_best_pct"], 1),
                         "run_saving_pct": round(psave, 1), "no_wrong_picks": pr["wrong_picks"] == 0,
                         "passes": hyb["within_1pct_of_best_pct"] - pr["within_1pct_of_best_pct"] <= RULE["predict_max_loss_pts"]
                         and psave >= RULE["predict_min_saving_pct"] and pr["wrong_picks"] == 0}
    return {"families": families, "seed": seed, "arms": out, "rule": RULE, "checks": checks,
            "decision": "passes the rule: parallel_search may be switched on for cheap layers after a real-hardware check"
            if all(v for k, v in checks.items() if k not in ("run_saving_pct", "predict")) else "fails the rule: parallel_search stays off", "note": "simulated proxy; not validated on real hardware"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--families", type=int, default=300)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.families, a.seed)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        for arm, r in res["arms"].items():
            print(f"{arm:11s} within 1% of best {r['within_1pct_of_best_pct']:5.1f}%  timed runs {r['timed_runs_mean']:6.1f}  "
                  f"wrong picks {r['wrong_picks']}  wrong candidates timed {r['wrong_candidates_timed']}")
        print(f"run saving {res['checks']['run_saving_pct']}%  ->  {res['decision']} ({res['note']})")
        p = res["checks"]["predict"]
        print(f"predict step: loses {p['loss_pts']} pts, saves {p['run_saving_pct']}% of timed runs  ->  passes rule: {p['passes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
