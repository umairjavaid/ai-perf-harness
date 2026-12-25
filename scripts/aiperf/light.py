"""The light route: one agent works freely on one machine, and the engine only measures, compares and keeps the best version.

There are no contracts, hand-offs or separate roles. What stays: a goal the user confirms once, the resource guard and the
live-change gates, the same recipe before and after, the same-answer check, and a verdict on record for every version tried.
A version is kept when it is faster beyond noise and its answer still matches the ORIGINAL program's, so small
tolerated differences cannot add up over several changes. A version that fails is copied, and the best one is put back.

Iteration N compares `snapshots/NNN-before` (the best version so far) with `NNN-after` (the version tried).
"""
from __future__ import annotations

import datetime as _dt
import re

from . import hwprobe, snapshot, stats
from . import verdict as V
from .state import Mission, append_jsonl, now_iso, read_json, read_jsonl, write_json

MIN_TRIALS, MAX_TRIALS = 3, 5
QUIET_PCT = 2.0      # with MIN_TRIALS runs this close together, more of them say nothing new
CLEAR_GAIN_PCT = 20  # from here a gain may be judged against the earlier runs; below it the two versions run in turn
FRESH_MINUTES = 60   # how long earlier runs stand for the machine as it is now
NOISY_ROUNDS = 5     # rounds in turn when the spread between runs is larger than the gain
STALLED = 3          # versions in a row that were not kept

WHERE = ("If your own timings do not show where the time goes, a change gained less than you expected, or what is left is unclear, "
         "run `perfctl where` (a profiler). Otherwise you do not need one")


def on(m: Mission) -> bool:
    return (read_json(m.mission_path, {}) or {}).get("mode") == "light"


def enough(values: list) -> bool:
    return len(values) >= MAX_TRIALS or len(values) >= MIN_TRIALS and stats.noise_pct(values) <= QUIET_PCT


def edits(m: Mission) -> dict:
    """What differs from the best version: {path: added|removed|modified}."""
    n = m.next_iteration()
    if not m.baseline() or not snapshot.manifest(m, n, "before"):
        return {}
    return snapshot.changed(m, n, snapshot.scan(m, n, keep=False))


def closed(m: Mission) -> str | None:
    """Why the project may not change yet, or None. After the first measurement edits are free."""
    if m.baseline():
        return None
    return ("the program has not been measured yet, so there would be nothing to compare with. Run `perfctl measure` first; after that you may "
            "edit freely. Benchmark scripts go in `.perf/bench/`")


def fresh(run: dict, base: dict) -> bool:
    """Do the best version's runs still speak for this machine: the same boot, and not long ago?"""
    try:
        age = _dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(run["captured_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return bool(base.get("boot_id")) and base["boot_id"] == hwprobe.boot_id() and age < _dt.timedelta(minutes=FRESH_MINUTES)


def beyond_noise(o: dict, before: list, after: list, lower: bool) -> bool:
    """A gain above the noise bar, or a program that times unevenly while every new run beats every old one.

    With 8 runs in all, equal versions fall apart like that by chance less than once in 50 times."""
    apart = max(after) < min(before) if lower else min(after) > max(before)
    return o["moved"] or (apart and o["gain_pct"] >= CLEAR_GAIN_PCT and min(len(before), len(after)) >= MIN_TRIALS
                          and len(before) + len(after) >= MIN_TRIALS + MAX_TRIALS)


def rounds_needed(o: dict) -> int:
    return MIN_TRIALS if o["gain_pct"] > o["bar_pct"] else NOISY_ROUNDS


def judge(before: dict, after: dict, th: dict, direction: str, guards: list, output: dict | None, is_fresh: bool = True,
          turns: bool = True) -> dict:
    """accept, reject, or `turns`: too close, or too long ago, to tell without running both versions in turn.

    `turns` is False when the versions cannot be swapped; then only a clear gain counts.
    """
    o = V._outcome({"outcome_metric": {"direction": direction}}, before, after, th)
    held = V._guards({"guards": guards}, before, after) + ([output] if output else [])
    res = {"outcome": o, "guards": held, "flags": []}
    broken = [g for g in held if not g["held"]]
    if broken:
        return dict(res, verdict="reject", reason="the result is not the same any more: " + "; ".join(f"{g['name']}: {g['check']}" for g in broken))
    b, a = before["outcome"]["values"], after["outcome"]["values"]
    if min(len(b), len(a)) < MIN_TRIALS:
        return dict(res, verdict="void", reason=f"each version needs at least {MIN_TRIALS} timed runs")
    if after.get("rounds"):
        if beyond_noise(o, b, a, direction == "lower"):
            return dict(res, verdict="accept", reason="faster in every round, beyond noise")
        return dict(res, verdict="reject", reason="not faster beyond noise when both versions ran in turn")
    lower = direction == "lower"
    apart = max(a) < min(b) if lower else min(a) > max(b)
    if is_fresh and beyond_noise(o, b, a, lower) and o["gain_pct"] >= CLEAR_GAIN_PCT and apart:
        return dict(res, verdict="accept", reason="clearly faster than the best version so far")
    if is_fresh and o["gain_pct"] < -o["bar_pct"]:
        return dict(res, verdict="reject", reason="slower than the best version so far")
    if turns:
        return dict(res, verdict="turns", reason="too close to call from separate runs")
    return dict(res, verdict="reject", reason=f"not clearly faster, and the two versions could not be run in turn: a gain under {CLEAR_GAIN_PCT}% "
                                              "cannot be told from drift that way")


def record(m: Mission, n: int, change: str, part: str | None, files: dict, res: dict, before: dict, after: dict, before_path: str,
           after_path: str) -> dict:
    """The verdict file and ledger row, in the form the other modes use; an accept moves the baseline."""
    slo, base = m.mission().get("slo") or {}, m.baseline()
    d, o = slo.get("direction", "lower"), res["outcome"]
    hours = round(sum(float(r.get("gpu_hours") or 0) for r in ((before, after) if after.get("rounds") else (after,))), 4)
    res = dict(res, light=True, iteration=n, change=change, files=files, judged_at=now_iso(), before_run=before_path, after_run=after_path, traced=True)
    write_json(m.verdict_path(n), res)
    if res["verdict"] == "void":
        append_jsonl(m.voids_path, {"iteration": n, "reason": res["reason"], "at": now_iso(), "gpu_hours": hours})
        return res
    known = {i["name"]: i["share"] for i in (read_json(m.root / "breakdowns" / f"{n:03d}.json") or {}).get("items") or []}
    part = part or next(iter(known), "not named")
    key = re.sub(r"[^a-z0-9]+", "-", change.lower()).strip("-")[:60] or f"version-{n}"
    append_jsonl(m.tried_path, {"iteration": n, "change_key": key, "bottleneck": part, "verdict": res["verdict"], "flags": [],
                                "context_hash": m.context_hash(), "context": m.context(), "at": now_iso()})
    if res["verdict"] == "accept":
        base = {**base, "values": after["outcome"]["values"], "median": o["after"]["median"], "noise_pct": o["after"]["noise_pct"], "source_run": after_path,
                "iteration": n, "boot_id": hwprobe.boot_id(), "set_at": now_iso(), "reason": "faster version kept", "guards": after.get("guards") or {}}
        write_json(m.baseline_path, base)
        append_jsonl(m.baselines_history_path, base)
    gap = None if slo.get("target") is None else round(stats.gain_pct(base["median"], slo["target"], d), 3)
    append_jsonl(m.ledger_path, {
        "iteration": n, "bottleneck": part, "regime": None, "share": known.get(part), "change": change, "change_key": key, "owner_agent": "main",
        "before": o["before"]["median"], "after": o["after"]["median"], "gain_pct": round(o["gain_pct"], 3), "verdict": res["verdict"], "flags": [],
        "predicted_mid_pct": None, "baseline_after": base["median"], "remaining_gap_pct": gap, "gpu_hours": hours, "at": now_iso()})
    return res


def times(first: float, now: float, direction: str) -> float | None:
    a, b = (first, now) if direction == "lower" else (now, first)
    return round(a / b, 2) if b else None


def progress(m: Mission) -> dict:
    """Where the mission stands: the original, the best version and how many times faster it is."""
    base, slo = m.baseline(), m.mission().get("slo") or {}
    if not base:
        return {}
    first = read_jsonl(m.baselines_history_path)[0]["median"]
    d = slo.get("direction", "lower")
    met = slo.get("target") is not None and (base["median"] <= slo["target"] if d == "lower" else base["median"] >= slo["target"])
    return {"original": first, "best": base["median"], "unit": base.get("unit"), "times_better": times(first, base["median"], d), "target": slo.get("target"),
            "target_met": met}


def misses(m: Mission) -> int:
    """Versions in a row, up to now, that were not kept."""
    k = 0
    for r in reversed(m.ledger()):
        if r["verdict"] == "accept":
            break
        k += 1
    return k


def needs_reason(m: Mission) -> bool:
    """Closing right after a gain needs a word on what is left: the first fix is often not the last one worth making."""
    return not misses(m) and not spent(m)


def spent(m: Mission) -> bool:
    most = (m.mission().get("budget") or {}).get("max_iterations")
    return bool(most) and len(m.ledger()) >= int(most)


def advise(m: Mission) -> dict:
    """The next step, from the files on disk."""
    if not m.baseline():
        return {"action": "baseline", "why": "nothing has been measured yet: run `perfctl measure`"}
    changed = edits(m)
    if changed:
        return {"action": "check", "why": f"{', '.join(list(changed)[:5])} changed since the best version: run `perfctl check \"<what you changed>\"`, "
                                          "or `perfctl use best` to drop the change"}
    if spent(m):
        return {"action": "close", "why": "the budget of versions to try is spent. Run `perfctl close`"}
    k, led = misses(m), m.ledger()
    if k >= STALLED:
        return {"action": "close", "why": f"{k} versions in a row were not kept. If you have measured where the time goes and see nothing else worth "
                "trying, run `perfctl close`. If much time is still unexplained, `perfctl mode quick` hands the problem to the team of agents"}
    if not led:
        return {"action": "change", "why": "measured. Find the part that takes the most time, change what is worth changing (several changes at once are "
                "fine), then `perfctl check \"<what you changed>\"`. " + WHERE}
    if k == STALLED - 1:
        return {"action": "change", "why": f"{k} versions in a row were not kept. Run `perfctl where` if you have not since the last gain. If the cause lies in "
                "a field you are stuck in, `perfctl stuck` names the one specialist to ask"}
    if k:
        return {"action": "change", "why": f"the last version was not kept, and the best one is back in place. `perfctl use {led[-1]['iteration']}` brings it "
                "back if it only needs a repair. " + WHERE}
    return {"action": "change", "why": "kept. Now time what is left and name its largest part: go on while a change could still cut the total by a tenth or "
            "more, also when the target is met. If nothing is left worth doing, `perfctl close --left \"<the largest part left, its time, why it "
            "stays>\"`. " + WHERE}


# No agent is part of the route. When the main agent is stuck, one specialist may help, chosen by where the time is.
SPECIALISTS = {
    "kernel-analyst": "one GPU kernel holds most of the time and you cannot tell why it is slow",
    "pytorch-hygiene": "PyTorch code waits on hidden syncs, Python overhead or small ops, and your fix did not help",
    "compiler": "torch.compile or XLA recompiles, breaks the graph or gains nothing",
    "memory-manager": "the model or batch does not fit in GPU memory at a good speed",
    "data-pipeline": "the accelerator waits for data loading or storage",
    "engine-tuning": "the time is inside an LLM serving engine and its settings did not help",
    "classic-model-serving": "the time is inside Triton, TorchServe or ONNX Runtime and its settings did not help",
    "recommender-systems": "embedding table lookups hold most of the time",
    "generative-media": "denoising steps or the decoder of an image, video or audio model hold most of the time",
    "quantization": "the arithmetic itself is the limit and the user accepts a measured accuracy change",
    "os-host-tuning": "timings jump between runs, or threads and memory placement hold the program back",
    "correctness-numerics": "the change is faster but its numbers differ and you cannot tell whether that is acceptable",
    "research-scout": "you measured where the time goes and have no idea left to try",
}


def specialists(m: Mission) -> list[dict]:
    from . import roster
    ok = {a["id"] for a in roster.applicable(m)["applicable"]}
    return [{"agent": f"aiperf:{k}", "call_when": v} for k, v in SPECIALISTS.items() if k in ok]
