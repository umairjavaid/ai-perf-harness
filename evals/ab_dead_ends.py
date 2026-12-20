#!/usr/bin/env python3
"""A/B on simulated mission sequences: the cross-mission do-not-try list (flag dead_ends) off, warn and block.

    python3 evals/ab_dead_ends.py [--sequences 300] [--seed 0] [--json]

Deterministic proxy, not a model run. A sequence is ten missions on one machine, model and workload. Each mission
tries six ideas drawn from a pool; some ideas never help (dead ends). Without the list, an idea rejected "within
noise" comes back with the retry rate seen in the self-evolving inference repo's ten trials (num_warps five times,
CPU tweaks seven times). A few dead ends are only dead under conditions the environment keys do not capture
(the num_warps=1 case that helped one kernel and not another): blocking those loses a real gain. warn lets the agent
revisit such an idea when it states what changed (it does so for half of them in this model).

Pre-registered rule (fixed before the first run, Dec 20 2026): keep dead_ends at a mode only if, against off,
  1. wasted runs (timed runs on ideas already rejected in this environment) fall by at least 50%, and
  2. the total gain found falls by no more than 1 point.
Prefer warn over block when both pass and block loses more gain. The default stays off until a model-run A/B agrees.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics as st

RULE = {"min_waste_cut_pct": 50.0, "max_gain_loss_pts": 1.0}
RUNS_PER_TRY = 10  # a 5-trial before and a 5-trial after


def sequence(rng, mode):
    pool = [{"id": i, "gain": rng.choice([0, 0, 0, 0, rng.uniform(1, 6)]), "conditional": False} for i in range(30)]
    for p in rng.sample([x for x in pool if x["gain"] == 0], 2):
        p["conditional"] = True  # dead in earlier missions, helps from mission 6 on (conditions the keys miss)
    rejected, found, waste, runs = set(), set(), 0, 0
    for mission in range(10):
        ideas = rng.sample(pool, 6)
        retries = [pool[i] for i in rejected if rng.random() < 0.35]  # an inconclusive idea looks worth another try
        for idea in ideas + retries:
            if idea["id"] in found:
                continue
            if idea["id"] in rejected:
                if mode == "block":
                    continue
                if mode == "warn" and not (idea["conditional"] and rng.random() < 0.5):
                    continue
                waste += RUNS_PER_TRY
            runs += RUNS_PER_TRY
            gain = idea["gain"] or (3.0 if idea["conditional"] and mission >= 5 else 0)
            if gain > 0:
                found.add(idea["id"])
                idea["won"] = gain
            else:
                rejected.add(idea["id"])
    return sum(p.get("won", 0) for p in pool), waste, runs


def run(sequences=300, seed=0):
    out = {}
    for mode in ("off", "warn", "block"):
        rng = random.Random(seed)
        res = [sequence(rng, mode) for _ in range(sequences)]
        out[mode] = {"gain_found_pts": round(st.mean(r[0] for r in res), 2), "wasted_runs": round(st.mean(r[1] for r in res), 1),
                     "timed_runs": round(st.mean(r[2] for r in res), 1)}
    verdict = {}
    for mode in ("warn", "block"):
        cut = 100 * (out["off"]["wasted_runs"] - out[mode]["wasted_runs"]) / max(1e-9, out["off"]["wasted_runs"])
        loss = out["off"]["gain_found_pts"] - out[mode]["gain_found_pts"]
        verdict[mode] = {"waste_cut_pct": round(cut, 1), "gain_loss_pts": round(loss, 2),
                         "passes": cut >= RULE["min_waste_cut_pct"] and loss <= RULE["max_gain_loss_pts"]}
    return {"sequences": sequences, "arms": out, "rule": RULE, "checks": verdict, "note": "simulated proxy; not a model run"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sequences", type=int, default=300); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.sequences, a.seed)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        for m, r in res["arms"].items():
            print(f"{m:6s} gain found {r['gain_found_pts']:6.2f}  wasted runs {r['wasted_runs']:6.1f}  timed runs {r['timed_runs']:6.1f}")
        for m, v in res["checks"].items():
            print(f"{m:6s} waste cut {v['waste_cut_pct']}%  gain lost {v['gain_loss_pts']} pts  passes rule: {v['passes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
