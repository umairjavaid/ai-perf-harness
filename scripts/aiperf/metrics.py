"""How well the harness itself is doing on this mission, from the records perfctl already keeps."""
from __future__ import annotations

from . import stats
from .state import Mission, read_json, read_jsonl


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def _final(m: Mission) -> list[dict]:
    """Ledger rows joined with their verdict files, oldest first."""
    return [dict(r, detail=read_json(m.verdict_path(int(r["iteration"])), {}) or {}) for r in m.ledger()]


def _scores(rows: list[dict]) -> dict:
    preds = [r["detail"]["prediction"] for r in rows if r["detail"].get("prediction")]
    mech = [r["detail"]["mechanism"] for r in rows if r["detail"].get("mechanism")]
    errs = [float(p["error_pct_points"]) for p in preds]
    return {
        "judged": len(rows),
        "accepted": sum(r["verdict"] == "accept" for r in rows),
        "accept_rate": _ratio(sum(r["verdict"] == "accept" for r in rows), len(rows)),
        "diagnosis_hit_rate": _ratio(sum(bool(x.get("moved")) for x in mech), len(mech)),
        "prediction_in_range_rate": _ratio(sum(bool(p.get("within_range")) for p in preds), len(preds)),
        "prediction_bias_points": _mean(errs),  # negative: gains come in below what was promised
        "prediction_abs_error_points": _mean([abs(e) for e in errs]),
    }


def _recovery(rows: list[dict]) -> float | None:
    """Of the bottlenecks that had a rejected fix, the share that a later fix solved."""
    failed, recovered = set(), set()
    for r in rows:
        if r["verdict"] == "reject":
            failed.add(r["bottleneck"])
        elif r["verdict"] == "accept" and r["bottleneck"] in failed:
            recovered.add(r["bottleneck"])
    return _ratio(len(recovered), len(failed))


def compute(m: Mission) -> dict:
    rows = _final(m)
    res = _scores(rows)
    accepted = {int(r["iteration"]) for r in rows if r["verdict"] == "accept"}
    bad = {int(r["iteration"]) for r in m.regressions()} & accepted
    hours = sum(float(r.get("gpu_hours") or 0) for r in rows)
    verdicts = [read_json(p, {}) or {} for p in (m.root / "verdicts").glob("*.json")]
    history = read_jsonl(m.baselines_history_path)
    # Compare only within the current environment: a re-baseline starts a new reference.
    start = max((i for i, b in enumerate(history) if b.get("iteration") == 0), default=None)
    base = m.baseline()
    res.update({
        "recovery_rate": _recovery(rows),
        "false_accepts": sorted(bad),
        "false_accept_rate": _ratio(len(bad), len(accepted)),
        "void_iterations": sum(v.get("verdict") == "void" for v in verdicts),
        "gpu_hours": round(hours, 2),
        "gpu_hours_per_accept": round(hours / len(accepted), 2) if accepted else None,
        "gain_since_baseline_pct": round(stats.gain_pct(history[start]["median"], base["median"], base["direction"]), 2)
        if base and start is not None else None,
        "human_approvals": len(list((m.root / "approvals").glob("*.json"))),
        "escalations": len(m.escalations()),
    })
    owners = sorted({r.get("owner_agent") or "unknown" for r in rows})
    res["by_agent"] = {o: _scores([r for r in rows if (r.get("owner_agent") or "unknown") == o]) for o in owners}
    return res


def render(d: dict) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    def num(x, unit=""):
        return "n/a" if x is None else f"{x:g}{unit}"

    def signed(x):
        return "n/a" if x is None else f"{x:+g} points"

    lines = [
        f"Judged iterations:    {d['judged']} ({d['accepted']} accepted, {pct(d['accept_rate'])}); void: {d['void_iterations']}",
        f"Gain since baseline:  {num(d['gain_since_baseline_pct'], '%')}",
        f"False accepts:        {pct(d['false_accept_rate'])}" + (f" (iterations {', '.join(map(str, d['false_accepts']))})" if d["false_accepts"] else " reported so far"),
        f"Diagnosis hit rate:   {pct(d['diagnosis_hit_rate'])} (mechanism moved as predicted)",
        f"Predictions in range: {pct(d['prediction_in_range_rate'])}, bias {signed(d['prediction_bias_points'])}",
        f"Recovery rate:        {pct(d['recovery_rate'])} (bottlenecks fixed after a rejected attempt)",
        f"GPU-hours:            {num(d['gpu_hours'])} total, {num(d['gpu_hours_per_accept'])} per accepted change",
        f"Human input:          {d['human_approvals']} approvals, {d['escalations']} escalations",
    ]
    if d["by_agent"]:
        lines += ["", f"{'agent':<28}{'judged':>7}{'accept':>8}{'hit':>6}{'bias':>8}"]
        for name, s in d["by_agent"].items():
            bias = "n/a" if s["prediction_bias_points"] is None else f"{s['prediction_bias_points']:+.1f}"
            lines.append(f"{name:<28}{s['judged']:>7}{pct(s['accept_rate']):>8}{pct(s['diagnosis_hit_rate']):>6}{bias:>8}")
    if 0 < d["judged"] < 10:
        lines += ["", f"Only {d['judged']} judged iterations: treat these rates as anecdotes, not trends."]
    return "\n".join(lines)
