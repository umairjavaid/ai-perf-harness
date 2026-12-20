#!/usr/bin/env python3
"""A/B on simulated inference changes: accuracy benchmark alone vs benchmark plus the token-distribution guard.

    python3 evals/ab_distmatch.py [--changes 200] [--seed 0] [--json]

Deterministic proxy, not a model run. Each simulated change is one of:
  exact     numerics unchanged except float noise (same-precision kernel or scheduler change): must pass
  damaged   moves the distribution (a wrong fused reduction, a too-aggressive approximation) by a small, systematic
            amount that a 500-question benchmark often cannot see: must be caught
The benchmark arm accepts a change when its simulated accuracy stays within the benchmark's noise. The guard arm also
runs aiperf.distmatch (the real code) on 40 prompts x 32 positions with the default limits. Damage size is drawn
from 0.02 to 0.4 logits on one token in eight, and costs 3 accuracy points per logit, so small damage is hard to see.

Pre-registered rule (fixed before the first run, Dec 20 2026): keep distribution_guard if, against the benchmark alone,
  1. it catches at least 80% of the damaged changes the benchmark let through, and
  2. it rejects at most 5% of exact changes.
The default stays off until a model-run A/B agrees.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import distmatch  # noqa: E402

RULE = {"min_catch_pct": 80.0, "max_false_reject_pct": 5.0}
VOCAB, TOPK, PROMPTS, POS = 64, 8, 40, 32


def logits(rng):
    return [rng.gauss(0, 2.5) for _ in range(VOCAB)]


def topk(lg, k=TOPK):
    z = math.log(sum(math.exp(x) for x in lg))
    lp = [x - z for x in lg]
    idx = sorted(range(len(lp)), key=lambda i: -lp[i])[:k]
    return {f"t{i}": lp[i] for i in idx}, idx[0], lp


def build(rng, kind, dmg=0.0):
    ref, cand = {}, {}
    for p in range(PROMPTS):
        rt, ct = [], []
        for _ in range(POS):
            lg = logits(rng)
            if kind == "exact":
                lg2 = [x + rng.gauss(0, 1e-3) for x in lg]
            else:  # systematic damage: a few logits shift together, like a mis-scaled reduction
                lg2 = [x + (dmg if i % 8 == 0 else 0.0) + rng.gauss(0, 1e-3) for i, x in enumerate(lg)]
            a, ai, alp = topk(lg)
            b, _, blp = topk(lg2)
            tok = f"t{ai}"
            rt.append({"token": tok, "logprob": alp[ai], "top": a})
            ct.append({"token": tok, "logprob": blp[ai], "top": b})
        ref[f"p{p}"], cand[f"p{p}"] = rt, ct
    return ref, cand


def benchmark_ok(rng, kind, dmg=0.0):
    # 500 questions at 70%: two-sided noise about +-4 points. Damage costs 3 points per logit of shift.
    base = sum(rng.random() < 0.70 for _ in range(500)) / 5
    after = sum(rng.random() < 0.70 - (0.03 * dmg if kind == "damaged" else 0.0) for _ in range(500)) / 5
    return after >= base - 4.0


def run(changes=200, seed=0):
    rng = random.Random(seed)
    stats = {"exact": {"n": 0, "bench_reject": 0, "guard_reject": 0}, "damaged": {"n": 0, "bench_pass": 0, "guard_catch_of_bench_pass": 0}}
    for i in range(changes):
        kind = "exact" if i % 2 == 0 else "damaged"
        dmg = rng.uniform(0.02, 0.4) if kind == "damaged" else 0.0
        b_ok = benchmark_ok(rng, kind, dmg)
        ref, cand = build(rng, kind, dmg)
        g = distmatch.judge(distmatch.compare(ref, cand, resamples=300))
        s = stats[kind]
        s["n"] += 1
        if kind == "exact":
            s["bench_reject"] += not b_ok
            s["guard_reject"] += g["verdict"] != "pass"
        elif b_ok:
            s["bench_pass"] += 1
            s["guard_catch_of_bench_pass"] += g["verdict"] != "pass"
    d = stats["damaged"]
    catch = 100 * d["guard_catch_of_bench_pass"] / max(1, d["bench_pass"])
    false_rej = 100 * stats["exact"]["guard_reject"] / max(1, stats["exact"]["n"])
    checks = {"damaged_missed_by_benchmark_pct": round(100 * d["bench_pass"] / max(1, d["n"]), 1), "guard_catch_pct": round(catch, 1),
              "guard_false_reject_pct": round(false_rej, 1),
              "passes": catch >= RULE["min_catch_pct"] and false_rej <= RULE["max_false_reject_pct"]}
    return {"changes": changes, "seed": seed, "stats": stats, "rule": RULE, "checks": checks, "note": "simulated proxy; not a model run"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--changes", type=int, default=200); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.changes, a.seed)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        c = res["checks"]
        print(f"benchmark alone let through {c['damaged_missed_by_benchmark_pct']}% of damaged changes; the guard caught "
              f"{c['guard_catch_pct']}% of those and wrongly rejected {c['guard_false_reject_pct']}% of exact changes; "
              f"passes rule: {c['passes']} ({res['note']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
