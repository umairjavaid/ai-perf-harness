"""Find recurring failures across missions and point at the part of the harness to examine.

This only reports. It never edits the harness: a person reviews each change, and it must pass
evals/run.py first (see commands/perf-improve.md).
"""
from __future__ import annotations

from .metrics import _final
from .state import Mission, read_json

# category -> (what it usually means, where to look first)
LOOK_AT = {
    "hypothesis_disproved": ("causes are confirmed too easily", "diagnosis agent; skills/regime-diagnosis"),
    "bottleneck_shifted": ("the fix worked but was aimed at the wrong cost", "profiling-triage agent; skills/top-down-profiling"),
    "diagnosis_wrong": ("gains arrive for reasons nobody predicted", "diagnosis agent; skills/regime-diagnosis"),
    "guard_broken": ("proposals ignore a limit the user set", "the proposing agent; its domain skill"),
    "overpromised": ("predicted gains are too high", "optimization-planner agent; skills/experiment-contract (calibration)"),
    "false_accept": ("the verdict let a bad change through", "scripts/aiperf/verdict.py or a missing mission guard; add an eval case first"),
    "void": ("runs are not comparable", "baseline-benchmark agent; skills/baseline-benchmarking"),
}


def _row(m: Mission, n: int, category: str, detail: str, agent: str | None, regime: str | None) -> dict:
    return {"mission": m.mission().get("title"), "perf_dir": str(m.root), "iteration": n, "category": category,
            "detail": detail, "agent": agent, "regime": regime}


def collect(m: Mission) -> list[dict]:
    rows = []
    regressed = {int(r["iteration"]): r.get("note") or "" for r in m.regressions()}
    for r in _final(m):
        n, v = int(r["iteration"]), r["detail"]

        def add(category: str, detail: str) -> None:
            rows.append(_row(m, n, category, detail, r.get("owner_agent"), r.get("regime")))

        broken = [g["name"] for g in v.get("guards") or [] if not g.get("held")]
        if broken:
            add("guard_broken", ", ".join(broken))
        for f in v.get("flags") or []:
            if f in LOOK_AT:
                add(f, v.get("reason") or "")
        p = v.get("prediction") or {}
        # A disproved or shifted iteration missed its prediction too; count it once, under its cause.
        if r["verdict"] == "accept" and p and p["measured"] < p["low"]:
            add("overpromised", f"predicted {p['low']:g} to {p['high']:g}%, measured {p['measured']:.1f}%")
        if n in regressed:
            add("false_accept", regressed[n])
    for path in sorted((m.root / "verdicts").glob("*.json")):
        v = read_json(path, {}) or {}
        if v.get("verdict") == "void" and path.stem.isdigit():
            c = read_json(m.contract_path(int(path.stem)), {}) or {}
            rows.append(_row(m, int(path.stem), "void", v.get("reason") or "", c.get("owner_agent"), (c.get("bottleneck") or {}).get("regime")))
    return rows


def mine(missions: list[Mission], min_count: int = 3) -> dict:
    """Group failures by category. One false accept is always worth reporting; the rest must recur."""
    rows = [r for m in missions for r in collect(m)]
    judged = sum(len(m.ledger()) for m in missions)
    findings, below = [], {}
    for cat, (meaning, where) in LOOK_AT.items():
        mine_ = [r for r in rows if r["category"] == cat]
        if not mine_:
            continue
        if len(mine_) < (1 if cat == "false_accept" else min_count):
            below[cat] = len(mine_)
            continue

        def count(key: str) -> dict:
            c: dict[str, int] = {}
            for r in mine_:
                c[r[key] or "unknown"] = c.get(r[key] or "unknown", 0) + 1
            return dict(sorted(c.items(), key=lambda kv: -kv[1]))

        findings.append({"category": cat, "count": len(mine_), "missions": len({r["perf_dir"] for r in mine_}),
                         "may_mean": meaning, "look_at": where, "by_agent": count("agent"), "by_regime": count("regime"),
                         "evidence": [{k: r[k] for k in ("mission", "perf_dir", "iteration", "detail")} for r in mine_]})
    findings.sort(key=lambda f: (f["category"] != "false_accept", -f["count"]))
    return {"missions": len(missions), "judged_iterations": judged, "min_count": min_count, "findings": findings,
            "seen_but_not_recurring": below,
            "next": "read the evidence before believing the pattern, then follow commands/perf-improve.md" if findings else "no recurring failure yet"}
