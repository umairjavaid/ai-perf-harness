"""Hybrid candidate search: several candidates per round where trials are cheap, one change at a time elsewhere.

A round (KernelAgent-style beam search, done by perfctl, not by another agent):
  1. fingerprint every candidate (a hash of the compiled artifact when the recipe can print one, else of its
     config) and drop duplicates, including duplicates of candidates from earlier rounds;
  2. check every survivor against the reference (the recipe's search.check command); a fast wrong answer never
     reaches timing;
  3. screen the correct ones with short timed runs, one at a time on the reference device (timing never shares
     a device, so candidates cannot slow each other down);
  4. confirm the best few, plus the beam kept from earlier rounds, in interleaved order (A B C A B C ...) so drift
     hits every candidate alike, and keep the top `beam` for the next round.

Steps 1 and 2 run in parallel (`jobs` workers; on a GPU, one worker per device given). The search picks a
candidate; it does not prove a gain. The winner becomes one contract's change and goes through the normal
before and after runs and `perfctl verdict` on the whole workload.
"""
from __future__ import annotations

import queue
import statistics as st
from concurrent.futures import ThreadPoolExecutor

from . import stats
from .state import stable_hash


def config_fingerprint(cand: dict) -> str:
    return "cfg:" + stable_hash(sorted((str(k), str(v)) for k, v in (cand.get("env") or {}).items()))[:16]


def _parallel(fn, items: list, jobs: int, devices: list) -> list:
    """Run fn(item, device) over items with `jobs` workers; each running call holds one device slot."""
    slots: queue.Queue = queue.Queue()
    for i in range(max(1, jobs)):
        slots.put(devices[i % len(devices)] if devices else None)

    def one(item):
        dev = slots.get()
        try:
            return fn(item, dev)
        finally:
            slots.put(dev)
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
        return list(ex.map(one, items))


def _safe(fn, *args):
    try:
        return fn(*args), None
    except SystemExit as e:  # perfctl helpers exit on refusal; one bad candidate must not end the search
        return None, str(e.code if e.code is not None else "exited")
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def run_round(state: dict, cands: list, *, direction: str, build, check, time_one, jobs: int = 1, devices: list | None = None,
              screen_trials: int = 2, confirm_trials: int = 3, confirm_rounds: int = 3, need_check: bool = False,
              predict=None, predict_keep: int | None = None) -> dict:
    """One round. `state` carries candidates and fingerprints across rounds and is updated in place.

    build(cand, device) -> fingerprint string or None (None: use the config fingerprint); raise to mark a build failure
    check(cand, device) -> True when the candidate matches the reference; None when the recipe has no check
    predict(cand, device) -> predicted outcome from a cheap model; with predict_keep, only the best predicted candidates are
        timed. Not exposed by perfctl: in evals/ab_search.py it saved too few timed runs on cheap layers to pass its rule.
    time_one(cand, trials, label) -> {"median": float, "noise_pct": float}
    """
    devices = devices or []
    seen = state.setdefault("fingerprints", {})
    table = state.setdefault("candidates", {})
    rnd = len(state.setdefault("rounds", [])) + 1
    counts = {"proposed": len(cands), "duplicates": 0, "build_failed": 0, "incorrect": 0, "pruned_by_prediction": 0,
              "screened": 0, "confirm_runs": 0}

    fresh = []
    for c in cands:
        if c["id"] in table:
            table[c["id"] + f"@r{rnd}"] = {"id": c["id"], "round": rnd, "status": "id already used in an earlier round"}
            counts["duplicates"] += 1
            continue
        fresh.append(c)

    built = _parallel(lambda c, d: _safe(build, c, d), fresh, jobs, devices)
    unique = []
    for c, (fp, err) in zip(fresh, built):
        row = {"id": c["id"], "env": c["env"], "round": rnd}
        table[c["id"]] = row
        if err is not None:
            row["status"], row["detail"] = "build_failed", err[-500:]
            counts["build_failed"] += 1
            continue
        fp = fp or config_fingerprint(c)
        row["fingerprint"] = fp
        if fp in seen:
            row["status"], row["duplicate_of"] = "duplicate", seen[fp]
            counts["duplicates"] += 1
            continue
        seen[fp] = c["id"]
        unique.append(c)

    checked = _parallel(lambda c, d: _safe(check, c, d), unique, jobs, devices)
    correct = []
    for c, (ok, err) in zip(unique, checked):
        row = table[c["id"]]
        if err is not None or ok is False or (ok is None and need_check):
            row["status"] = "incorrect" if ok is False else ("check_failed" if err is not None else "unchecked")
            if err is not None:
                row["detail"] = err[-500:]
            counts["incorrect"] += 1
            continue
        row["checked"] = ok is True
        correct.append(c)

    sign = 1 if direction == "lower" else -1
    if predict is not None and predict_keep and len(correct) > predict_keep:
        preds = _parallel(lambda c, d: _safe(predict, c, d), correct, jobs, devices)
        known, unknown = [], []
        for c, (val, err) in zip(correct, preds):
            if err is None and isinstance(val, (int, float)):
                table[c["id"]]["predicted"] = val
                known.append(c)
            else:
                unknown.append(c)
        known.sort(key=lambda c: sign * table[c["id"]]["predicted"])
        keep = max(0, int(predict_keep) - len(unknown))
        for c in known[keep:]:
            table[c["id"]]["status"] = "pruned by prediction"
            counts["pruned_by_prediction"] += 1
        correct = unknown + known[:keep] if keep or unknown else known[:1]

    # Screening: serial, on the reference device only. Timing is never shared.
    screened = []
    for c in correct:
        res, err = _safe(time_one, c, screen_trials, f"search r{rnd} screen {c['id']}")
        row = table[c["id"]]
        if err is not None:
            row["status"], row["detail"] = "run_failed", err[-500:]
            continue
        row["screen"] = {"median": res["median"], "noise_pct": res["noise_pct"]}
        row["status"] = "screened"
        counts["screened"] += 1
        screened.append(c)
    screened.sort(key=lambda c: sign * table[c["id"]]["screen"]["median"])

    beam_n = int(state.get("beam", 3))
    old_beam = [table[i] for i in state.get("beam_ids", []) if i in table]
    finalists = [{"id": r["id"], "env": r["env"]} for r in old_beam]
    finalists += [c for c in screened[:beam_n] if c["id"] not in {f["id"] for f in finalists}]

    # Confirmation: interleaved, rotating the order each pass so no candidate always runs first or last.
    meds: dict = {f["id"]: [] for f in finalists}
    noise: dict = {f["id"]: [] for f in finalists}
    for p in range(confirm_rounds if len(finalists) > 1 else 1):
        k = p % max(1, len(finalists))
        for f in finalists[k:] + finalists[:k]:
            res, err = _safe(time_one, f, confirm_trials, f"search r{rnd} confirm {f['id']} pass {p + 1}")
            counts["confirm_runs"] += 1
            if err is None:
                meds[f["id"]].append(res["median"])
                noise[f["id"]].append(res["noise_pct"])
    ranked = []
    for f in finalists:
        if not meds[f["id"]]:
            table[f["id"]]["status"] = "run_failed"
            continue
        conf = {"median": round(st.median(meds[f["id"]]), 6), "passes": len(meds[f["id"]]),
                "noise_pct": round(max(max(noise[f["id"]]), stats.noise_pct(meds[f["id"]]) if len(meds[f["id"]]) > 1 else 0.0), 3)}
        table[f["id"]]["confirm"] = conf
        table[f["id"]]["status"] = "confirmed"
        ranked.append(f["id"])
    ranked.sort(key=lambda i: sign * table[i]["confirm"]["median"])
    state["beam_ids"] = ranked[:beam_n]
    for i in ranked[beam_n:]:
        table[i]["status"] = "dropped from beam"

    best = ranked[0] if ranked else None
    tied = []
    if best:
        b = table[best]["confirm"]
        for i in ranked[1:]:
            o = table[i]["confirm"]
            if abs(stats.gain_pct(o["median"], b["median"], direction)) <= max(b["noise_pct"], o["noise_pct"]):
                tied.append(i)
    counts["timed_runs"] = counts["screened"] + counts["confirm_runs"]
    summary = {"round": rnd, "counts": counts, "best": best, "beam": state["beam_ids"], "tied_with_best": tied,
               "clear_winner": bool(best) and not tied}
    state["rounds"].append(summary)
    state["best"] = best
    return summary
