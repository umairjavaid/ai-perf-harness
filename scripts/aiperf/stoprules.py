"""The seven stop rules. Any one firing ends the mission (or parks a bottleneck)."""
from __future__ import annotations

import datetime as _dt
import re

from . import stats
from .state import Mission


def evaluate(m: Mission) -> dict:
    mission = m.mission()
    th = mission["thresholds"]
    slo = mission.get("slo") or {}
    budget = mission.get("budget") or {}
    base = m.baseline()
    ledger = m.ledger()
    tried = m.tried()
    ctx = m.context_hash()
    bd = m.latest_breakdown()
    fired, notes = [], []

    # 1. Target met
    if base and slo.get("target") is not None:
        d = slo.get("direction", "lower")
        met = base["median"] <= slo["target"] if d == "lower" else base["median"] >= slo["target"]
        if met:
            need = int(th.get("target_confirmations", 1))
            conf = [c for c in m.confirmations() if c.get("baseline_iteration") == base.get("iteration") and c.get("meets_target")]
            if len(conf) >= need:
                fired.append({"rule": "target_met", "outcome": "done",
                              "detail": f"baseline median {base['median']:.4g} meets target {slo['target']} ({d} is better), "
                                        f"confirmed by {len(conf)} repeated run(s)"})
            else:
                notes.append(f"target reached by the baseline median ({base['median']:.4g} vs {slo['target']}) but not yet confirmed: "
                             f"capture the baseline recipe {need - len(conf)} more time(s) and run `perfctl confirm --run <file>`")

    # 2. Speed of light
    if bd and bd.get("items"):
        top = max(bd["items"], key=lambda i: i.get("share", 0))
        cf = top.get("ceiling_fraction")
        why_not = ceiling_unproven(top, m.root) if isinstance(cf, (int, float)) else None
        if why_not:
            notes.append(f"ceiling_fraction on '{top.get('name')}' is ignored: {why_not}")
        elif isinstance(cf, (int, float)) and cf >= 1 - th["speed_of_light_pct"] / 100.0:
            fired.append({"rule": "speed_of_light", "outcome": "done",
                          "detail": f"dominant cost '{top.get('name')}' runs at {cf:.0%} of its hardware ceiling; "
                                    "further gains need different hardware or a different algorithm"})

    # 3. Diminishing returns
    if bd and bd.get("items"):
        parked = parked_bottlenecks(tried, ctx, th)
        live = [i for i in bd["items"] if i.get("name") not in parked]
        if live and all(i.get("share_basis") == "elapsed_exposed" for i in live):
            best = max((stats.amdahl_ceiling(i.get("share", 0)) - 1) * 100 for i in live)
            if best < th["diminishing_pct"]:
                fired.append({"rule": "diminishing_returns", "outcome": "done",
                              "detail": f"largest remaining Amdahl ceiling is {best:.1f}% (< {th['diminishing_pct']}%)"})
        elif live:
            notes.append("Amdahl stopping needs elapsed_exposed shares for every remaining item. Device activity sums and unknown shares cannot establish a ceiling.")
    accepted = [r for r in ledger if r.get("verdict") == "accept"]
    largest = largest_open(m)
    if largest:  # small gains on small parts say nothing about a large one
        accepted = [r for r in accepted if r.get("bottleneck") == largest["name"]]
    if len(accepted) >= 3 and all(r.get("gain_pct", 0) < th["diminishing_pct"] for r in accepted[-3:]):
        fired.append({"rule": "diminishing_returns", "outcome": "done",
                      "detail": f"last three accepted fixes" + (f" on the largest open part, '{largest['name']}'," if largest else "")
                                + f" each gained less than {th['diminishing_pct']}%"})

    # 4. Budget spent
    iters = len({r.get("iteration") for r in ledger})
    if budget.get("max_iterations") and iters >= int(budget["max_iterations"]):
        fired.append({"rule": "budget_spent", "outcome": "stop_and_report_gap",
                      "detail": f"{iters} iterations used of {budget['max_iterations']}"})
    # Every guarded capture counts, also runs that were voided, repeated or never judged.
    used = max(sum(float(r.get("gpu_hours") or 0) for r in ledger),
               sum(float(r.get("gpu_hours") or 0) for r in m.captures()))
    if budget.get("max_gpu_hours") and used >= float(budget["max_gpu_hours"]):
        fired.append({"rule": "budget_spent", "outcome": "stop_and_report_gap",
                      "detail": f"{used:.1f} GPU-hours used of {budget['max_gpu_hours']}"})
    if budget.get("deadline"):
        try:
            dl = _dt.datetime.fromisoformat(str(budget["deadline"]).replace("Z", "+00:00"))
            if dl.tzinfo is None:
                dl = dl.replace(tzinfo=_dt.timezone.utc)
            if _dt.datetime.now(_dt.timezone.utc) >= dl:
                fired.append({"rule": "budget_spent", "outcome": "stop_and_report_gap", "detail": f"deadline {budget['deadline']} passed"})
        except ValueError:
            notes.append(f"unreadable budget.deadline: {budget['deadline']!r}")

    # 5. Ideas exhausted (parks a bottleneck; ends the mission only if every listed bottleneck is parked)
    parked = parked_bottlenecks(tried, ctx, th)
    if parked:
        names = {i.get("name") for i in (bd or {}).get("items", [])}
        all_parked = bool(names) and names <= set(parked)
        fired.append({"rule": "ideas_exhausted", "outcome": "escalate" if not all_parked else "escalate_and_stop",
                      "detail": f"parked after {th['attempt_limit']} rejected fixes: {', '.join(sorted(parked))}"})

    # 6. Guard conflict
    open_conf = [e for e in m.escalations() if e.get("type") == "guard_conflict" and not e.get("resolved")]
    if open_conf:
        fired.append({"rule": "guard_conflict", "outcome": "escalate",
                      "detail": "; ".join(e.get("note", "") for e in open_conf)})

    # 7. Void loop: the same iteration keeps producing runs that cannot be judged
    counts: dict = {}
    for v in m.voids():
        counts[v.get("iteration")] = counts.get(v.get("iteration"), 0) + 1
    judged = {r.get("iteration") for r in ledger}
    stuck = {n: c for n, c in counts.items() if n not in judged and c >= int(th["max_voids_per_iteration"])}
    if stuck:
        n, c = max(stuck.items(), key=lambda kv: kv[1])
        last = [v for v in m.voids() if v.get("iteration") == n][-1]
        fired.append({"rule": "void_loop", "outcome": "escalate_and_stop",
                      "detail": f"iteration {n} was voided {c} times (last reason: {last.get('reason')}). The measurement setup is "
                                "broken, not the idea: stop, show the user the reasons, and fix the recipe or the machine state "
                                "before measuring again"})

    ending = {"done", "stop_and_report_gap", "escalate_and_stop"}
    stop = any(f["outcome"] in ending for f in fired) or any(f["rule"] == "guard_conflict" for f in fired)
    if bd and bd.get("attributed_share") is not None and bd["attributed_share"] < th["min_attributed_share"]:
        notes.append(f"latest breakdown explains only {bd['attributed_share']:.0%} of step time "
                     f"(aim for {th['min_attributed_share']:.0%}); profile deeper before trusting the ranking")
    return {"stop": stop, "fired": fired, "notes": notes, "iterations": iters, "gpu_hours_used": used,
            "baseline": base.get("median") if base else None, "target": slo.get("target")}


CEILING_SOURCES = ("ncu", "ceiling-benchmark")
# Tools whose output is a profile (where the time went), as the book uses them. Timings plus arithmetic are a model,
# not a profile: on the laptop vLLM run a diagnosis built its "breakdown" from benchmark numbers and bytes per step.
PROFILE_SOURCES = ("nsys", "ncu", "torch-profiler", "py-spy", "perf", "callgrind", "rocprof", "rocprofv3")


def profiler_of(item: dict) -> str | None:
    """The profiler a share came from, read from how people write it: "nsys", "nsys stats (kernel table)", "PyTorch profiler"."""
    text = " ".join(str(item.get("source_tool") or "").lower().replace("_", "-").split())
    text = re.sub(r"^(py)?torch[ .-]?profiler\b", "torch-profiler", text)
    return next((t for t in sorted(PROFILE_SOURCES, key=len, reverse=True) if re.match(re.escape(t) + r"(?![\w-])", text)), None)


def evidence_path(item: dict, root) -> "Path | None":
    """The item's evidence file if it exists (relative to .perf/ or the project, or absolute)."""
    from pathlib import Path
    f = item.get("evidence_file")
    if not f:
        return None
    for base in (Path(root), Path(root).parent):
        p = Path(f) if Path(f).is_absolute() else base / f
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


def ceiling_unproven(item: dict, root) -> "str | None":
    """Why a claimed hardware ceiling does not count. Ending a mission on 'speed of light' needs a measured ceiling."""
    if item.get("source_tool") not in CEILING_SOURCES:
        return (f"a hardware ceiling must be measured: source_tool must be one of {', '.join(CEILING_SOURCES)} "
                "(Nsight Compute, or a ceiling benchmark such as a GEMM, STREAM, nccl-tests or fio run)")
    if not evidence_path(item, root):
        return "evidence_file must name an existing profiler report or benchmark output"
    return None


def parked_bottlenecks(tried: list[dict], ctx: str, th: dict) -> list[str]:
    counts: dict[str, int] = {}
    for t in tried:
        if t.get("verdict") == "reject" and t.get("context_hash") == ctx:
            counts[t.get("bottleneck")] = counts.get(t.get("bottleneck"), 0) + 1
    return [b for b, c in counts.items() if b and c >= int(th["attempt_limit"])]


def largest_open(m: Mission) -> dict | None:
    """The largest part of the latest breakdown that is not parked and still worth an attempt."""
    th = m.mission()["thresholds"]
    ranked = rank(m.latest_breakdown() or {}, parked_bottlenecks(m.tried(), m.context_hash(), th))
    return next((r for r in ranked if not r["parked"] and (r["ceiling_gain_pct"] if r["ceiling_gain_pct"] is not None else r["share"] * 100) >= th["diminishing_pct"]), None)


def rank(breakdown: dict, parked: list[str] | None = None) -> list[dict]:
    """Amdahl ranking of a time breakdown, the largest share first. Effort (1 low .. 5 high) is a guess, so it only decides between equal shares."""
    parked = set(parked or [])
    out = []
    for i in breakdown.get("items", []):
        share = float(i.get("share", 0))
        basis = i.get("share_basis", "unknown")
        ceil = stats.amdahl_ceiling(share) if basis == "elapsed_exposed" else None
        effort = float(i.get("effort", 1) or 1)
        out.append({"name": i.get("name"), "regime": i.get("regime"), "share": share,
                    "share_basis": basis, "ceiling_x": round(ceil, 3) if ceil is not None else None,
                    "ceiling_gain_pct": round((ceil - 1) * 100, 2) if ceil is not None else None,
                    "effort": effort,
                    "ceiling_fraction": i.get("ceiling_fraction"), "parked": i.get("name") in parked})
    return sorted(out, key=lambda r: (r["parked"], -r["share"], r["effort"]))
