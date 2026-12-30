"""Deterministic verdict logic from the before/after protocol.

The judge never sets its own bar after seeing the result: every threshold comes from the
contract and the mission thresholds, which were fixed before the change ran.
"""
from __future__ import annotations

import time

from . import hwprobe, journal, stats
from .state import Mission, now_iso


SAME_CODE_PCT = 5.0  # two copies of the same code differed by up to 3.6% on average, in every one of five rounds (one real session)


def span(o: dict) -> str:
    """The gain per round in words, for a reason."""
    k = len(o["round_gains_pct"])
    if k < 2:
        return "one round in turn says nothing yet"
    return f"the gain per round lies between {o['round_gain_low_pct']:.1f}% and {o['round_gain_high_pct']:.1f}% over {k} rounds in turn"


def _outcome(contract: dict, before: dict, after: dict, th: dict, table: dict | None = None) -> dict:
    direction = contract["outcome_metric"]["direction"]
    bv, av = before["outcome"]["values"], after["outcome"]["values"]
    bs, as_ = stats.summarize(bv), stats.summarize(av)
    gain = stats.gain_pct(bs["median"], as_["median"], direction)
    noise = max(bs["noise_pct"], as_["noise_pct"])
    # A contract may ask for more evidence than the mission does, never for less.
    asked = contract.get("acceptance_bar") or {}
    mult = max(float(asked.get("noise_multiple", 0)), float(th["noise_multiple"]))
    least = max(float(asked.get("min_effect_pct", 0)), float(th["min_effect_pct"]))
    bar = max(mult * noise, least)
    res = {"before": bs, "after": as_, "gain_pct": gain, "noise_pct": noise, "bar_pct": bar, "moved": gain > bar}
    rounds = after.get("rounds")
    if rounds and rounds == before.get("rounds"):
        # Alternating rounds are pairs, so the gain per round decides: its interval must lie above zero and its mean above a smallest
        # effect. The bar from the spread of single runs counts up to SAME_CODE_PCT only: more rounds never lower it, and real gains were dropped.
        need = max(least, min(mult * noise, SAME_CODE_PCT))
        table = table or (stats.T_LOOKS if after.get("looks") else stats.T_ONCE)
        gains = [stats.gain_pct(r["before"], r["after"], direction) for r in rounds]
        low, mean, high = stats.round_interval(gains, table, max(1.0, mult / 2.0))  # a multiple of 2 is the usual 95% interval
        res.update(round_gains_pct=[round(g, 3) for g in gains], round_bar_pct=round(max(mean - low, need), 3), round_gain_low_pct=round(low, 3),
                   round_gain_high_pct=round(high, 3), min_effect_pct=round(need, 3), moved=low > 0 and mean > need and gain > 0)
        if after.get("looks") == "open":  # stopped between two looks: nothing is decided, so nothing is kept
            res.update(moved=False, undecided=True)
    return res


def _mechanism(contract: dict, before: dict, after: dict, th: dict) -> dict:
    mm = contract["mechanism_metric"]
    name = mm["name"]
    b = (before.get("mechanism") or {}).get(name)
    a = (after.get("mechanism") or {}).get(name)
    if b is None or a is None:
        return {"name": name, "before": b, "after": a, "moved": False, "reason": "mechanism metric not captured in both runs"}
    sign = 1 if mm["direction"] == "increase" else -1
    actual = (a - b) * sign
    # Measure the predicted move from where the metric really started, not from the planner's
    # predicted_before: overstating that start would shrink the move the mechanism has to make.
    predicted = (mm["predicted_after"] - b) * sign
    frac = float(th["mechanism_min_fraction"])
    res = {"name": name, "before": b, "after": a, "actual_move": actual, "predicted_move": predicted, "min_fraction": frac}
    if predicted <= 0:
        return dict(res, moved=False, reason=f"the before run ({b}) was already at or past predicted_after ({mm['predicted_after']}), "
                                             "so this metric cannot explain a gain")
    return dict(res, moved=bool(actual >= frac * predicted))


def _guard_observations(run: dict, name: str) -> list[tuple[float, float]] | None:
    """Return observed extrema per round, or None if any measured round lacks the guard."""
    rounds = run.get("guard_rounds") or [run]
    result = []
    for row in rounds:
        value = (row.get("guards") or {}).get(name)
        bounds = (row.get("ranges") or row.get("guard_ranges") or {}).get(name)
        if value is None:
            return None
        if bounds:
            if bounds.get("n") != bounds.get("expected"):
                return None
            result.append((bounds["min"], bounds["max"]))
        else:
            result.append((value, value))
    return result


def _guards(contract: dict, before: dict, after: dict) -> list[dict]:
    out = []
    for g in contract["guards"]:
        k, lim, name = g["kind"], g["limit"], g["name"]
        v = (after.get("guards") or {}).get(name)
        b = (before.get("guards") or {}).get(name)
        observed = _guard_observations(after, name)
        prior = _guard_observations(before, name)
        if not observed:
            ok, why = False, "not measured in every after trial (an unmeasured guard counts as broken)"
        elif k == "max":
            worst = max(hi for lo, hi in observed)
            ok, why = worst <= lim, f"worst observed {worst} <= {lim}"
        elif k == "min":
            worst = min(lo for lo, hi in observed)
            ok, why = worst >= lim, f"worst observed {worst} >= {lim}"
        elif not prior or len(prior) != len(observed):
            ok, why = False, "relative guard needs matching before and after rounds"
        else:
            deltas = []
            for (blo, bhi), (alo, ahi) in zip(prior, observed):
                delta = (ahi - blo) if "increase" in k else (bhi - alo)
                if k.endswith("_pct"):
                    denom = (min(abs(blo), abs(bhi)) if delta >= 0 else max(abs(blo), abs(bhi))) if blo * bhi > 0 else 0
                    delta = delta / denom * 100 if denom else float("inf")
                deltas.append(delta)
            worst = max(deltas)
            ok, why = worst <= lim, f"worst observed change {worst:.6g} <= {lim}"
        out.append({"name": name, "value": v, "before": b, "limit": lim, "kind": k, "held": bool(ok), "check": why})
    return out


def _drift(contract: dict, before: dict, baseline: dict | None, th: dict) -> str | None:
    """A before run worse than the baseline on the same recipe means the environment moved, not the change."""
    if not baseline or baseline.get("recipe_hash") != contract["recipe"]["hash"]:
        return None
    s = stats.summarize(before["outcome"]["values"])
    worse = -stats.gain_pct(baseline["median"], s["median"], contract["outcome_metric"]["direction"])
    allowed = max(float(th["noise_multiple"]) * max(s["noise_pct"], baseline.get("noise_pct") or 0), float(th["max_noise_pct"]))
    if worse <= allowed:
        return None
    return (f"the before run is {worse:.1f}% worse than the baseline on the same recipe (allowed {allowed:.1f}%): the environment "
            "drifted, so a gain against it is not real. Find the drift and capture again, or re-baseline with a reason")


def judge(contract: dict, before: dict, after: dict, th: dict, rerun: bool = False, baseline: dict | None = None,
          output: dict | None = None) -> dict:
    rh = contract["recipe"]["hash"]
    if before.get("recipe_hash") != rh or after.get("recipe_hash") != rh:
        return {"verdict": "void", "reason": "recipe hash mismatch: before, after and contract must share the identical recipe",
                "recipe": {"contract": rh, "before": before.get("recipe_hash"), "after": after.get("recipe_hash")}}
    short = [n for n, r in (("before", before), ("after", after)) if len(r["outcome"]["values"]) < int(th["min_trials"])]
    if short and after.get("looks") != "open":  # given up on purpose: a reject, not a broken measurement
        return {"verdict": "void", "reason": f"{' and '.join(short)} run has fewer than min_trials={th['min_trials']} trials"}
    drift = _drift(contract, before, baseline, th)
    if drift:
        return {"verdict": "void", "reason": drift}
    o = _outcome(contract, before, after, th)
    mech = _mechanism(contract, before, after, th)
    guards = _guards(contract, before, after) + ([output] if output else [])
    broken = [g["name"] for g in guards if not g["held"]]
    flags: list[str] = []

    if broken:
        v, reason = "reject", f"guard broken: {', '.join(broken)} (rejected whatever the gain)"
    elif o.get("undecided"):
        v, reason = "reject", "given up before it was decided: " + span(o)
        flags.append("undecided")
    elif o["moved"] and mech["moved"]:
        v, reason = "accept", "outcome beat noise, mechanism moved as predicted, all guards held"
    elif o["moved"] and not mech["moved"]:
        if rerun:
            v, reason = "accept", "outcome held on rerun but mechanism did not move: accepted, diagnosis flagged as wrong"
            flags.append("diagnosis_wrong")
        else:
            v, reason = "suspicious", "outcome moved but mechanism did not: rerun once with --rerun"
    elif mech["moved"] and not o["moved"]:
        v, reason = "reject", "mechanism moved but outcome did not: the bottleneck has shifted, go back to profiling"
        flags.append("bottleneck_shifted")
    else:
        v, reason = "reject", "neither outcome nor mechanism moved beyond noise: hypothesis disproved"
        flags.append("hypothesis_disproved")

    warnings = []
    for name, sm in (("before", o["before"]), ("after", o["after"])):
        if sm["noise_pct"] > th["max_noise_pct"]:
            warnings.append(f"{name} run noise {sm['noise_pct']:.2f}% exceeds max_noise_pct {th['max_noise_pct']}%; "
                            "the accept bar widened to compensate, but tighten the recipe before small changes")
    pe = contract["predicted_effect"]
    pred_mid = (pe["outcome_gain_pct_low"] + pe["outcome_gain_pct_high"]) / 2
    return {"verdict": v, "reason": reason, "flags": flags, "warnings": warnings, "outcome": o, "mechanism": mech, "guards": guards,
            "prediction": {"low": pe["outcome_gain_pct_low"], "high": pe["outcome_gain_pct_high"],
                           "measured": o["gain_pct"], "error_pct_points": o["gain_pct"] - pred_mid,
                           "within_range": pe["outcome_gain_pct_low"] <= o["gain_pct"] <= pe["outcome_gain_pct_high"]}}


def record(m: Mission, contract: dict, before: dict, after: dict, result: dict, before_path: str, after_path: str, then: dict | None = None) -> dict:
    """Persist the verdict, ratchet the baseline on accept, and append both ledgers, as one step (journal.py; `then` as there)."""
    n = int(contract["iteration"])
    mission = m.mission()
    result = dict(result, iteration=n, judged_at=now_iso(), judged_ns=time.time_ns(), before_run=before_path, after_run=after_path,
                  **({"provenance": {"before": before["provenance"], "after": after.get("provenance")}} if before.get("provenance") else {}))
    writes = [(m.verdict_path(n), result, False)]
    what = f"the verdict on iteration {n}"
    if result["verdict"] == "void":
        # A void run still cost time and GPU-hours. Count it, so a broken measurement setup cannot loop for free.
        writes.append((m.voids_path, {"iteration": n, "reason": result.get("reason"), "at": now_iso(),
                                      "gpu_hours": float(before.get("gpu_hours") or 0) + float(after.get("gpu_hours") or 0)}, True))
    if result["verdict"] in ("suspicious", "void"):
        journal.commit(m.root, what, writes, then)
        return result

    ctx = m.context_hash()
    writes.append((m.tried_path, {"iteration": n, "change_key": contract["change"]["key"], "bottleneck": contract["bottleneck"]["name"],
                                "verdict": result["verdict"], "flags": result.get("flags", []), "context_hash": ctx, "context": m.context(), "at": now_iso()}, True))

    base = m.baseline() or {}
    if result["verdict"] == "accept":
        o = contract["outcome_metric"]
        new_base = {"metric": o["name"], "direction": o["direction"], "unit": o.get("unit"),
                    "values": after["outcome"]["values"], "median": result["outcome"]["after"]["median"],
                    "noise_pct": result["outcome"]["after"]["noise_pct"], "recipe_hash": contract["recipe"]["hash"],
                    "source_run": after_path, "iteration": n, "set_at": now_iso(), "reason": "accepted change (ratchet)",
                    "boot_id": hwprobe.boot_id()}
        old = base
        if old:
            better = stats.gain_pct(old["median"], new_base["median"], o["direction"]) > 0
            if not better:
                # ratchet: never move the baseline backwards, even on an accept
                new_base = None
        if new_base:
            writes += [(m.baseline_path, new_base, False), (m.baselines_history_path, new_base, True)]
            base = new_base

    slo = mission.get("slo") or {}
    gap = None
    if slo.get("target") is not None and base.get("median") is not None:
        gap = stats.gain_pct(base["median"], slo["target"], slo.get("direction", "lower"))
    gpu_hours = float(before.get("gpu_hours") or 0) + float(after.get("gpu_hours") or 0)
    writes.append((m.ledger_path, {
        "iteration": n, "bottleneck": contract["bottleneck"]["name"], "regime": contract["bottleneck"]["regime"],
        "share": contract["bottleneck"]["share"], "change": contract["change"]["summary"], "change_key": contract["change"]["key"],
        "owner_agent": contract["owner_agent"], "before": result["outcome"]["before"]["median"], "after": result["outcome"]["after"]["median"],
        "gain_pct": round(result["outcome"]["gain_pct"], 3), "verdict": result["verdict"], "flags": result.get("flags", []),
        "predicted_mid_pct": round((contract["predicted_effect"]["outcome_gain_pct_low"] + contract["predicted_effect"]["outcome_gain_pct_high"]) / 2, 3),
        "baseline_after": base.get("median"), "remaining_gap_pct": None if gap is None else round(gap, 3),
        "gpu_hours": gpu_hours, "at": now_iso()}, True))
    journal.commit(m.root, what, writes, then)
    return result
