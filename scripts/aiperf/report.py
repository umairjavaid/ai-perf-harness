"""perfctl report: the mission's result as a Markdown file, built from the ledger, verdicts and baseline only."""
from __future__ import annotations

from . import stoprules
from .state import Mission, read_json, read_jsonl


def _fmt(x, unit=""):
    if x is None:
        return "n/a"
    return f"{x:.4g}{' ' + unit if unit else ''}"


def _profile(bd: dict) -> str:
    items = sorted(bd.get("items") or [], key=lambda i: -float(i.get("share", 0)))[:4]
    tools = sorted({i.get("source_tool") for i in items if i.get("source_tool")})
    return ", ".join(f"{i['name']} {float(i.get('share', 0)) * 100:.0f}%" for i in items) + (f" ({', '.join(tools)})" if tools else "")


def build(m: Mission) -> str:
    mi = m.mission()
    slo = mi.get("slo") or {}
    unit = slo.get("unit") or ""
    hist = read_jsonl(m.baselines_history_path)
    first = hist[0] if hist else None
    base = m.baseline()
    ledger = m.ledger()
    stop = stoprules.evaluate(m)
    L = [f"# {mi.get('title') or 'Performance mission'}", ""]

    L += ["## Result", ""]
    if first and base:
        d = slo.get("direction", "lower")
        change = (first["median"] - base["median"]) / first["median"] * 100 if d == "lower" else (base["median"] - first["median"]) / first["median"] * 100
        L.append(f"- **{slo.get('outcome_metric') or base.get('metric')}**: {_fmt(first['median'], unit)} before, "
                 f"{_fmt(base['median'], unit)} after ({change:+.1f}% {'better' if change >= 0 else 'worse'}; "
                 f"run-to-run noise {first.get('noise_pct', 0):.1f}% before, {base.get('noise_pct', 0):.1f}% after).")
        if slo.get("target") is not None:
            met = base["median"] <= slo["target"] if d == "lower" else base["median"] >= slo["target"]
            L.append(f"- **Target**: {_fmt(slo['target'], unit)} ({d} is better): {'met' if met else 'not met'}.")
    else:
        L.append("- No baseline was set, so there is no before and after to report.")
    check = mi.get("final_check")
    if check:
        L.append(f"- **Closing comparison**: the original and the final version ran once more in turn: {_fmt(check['original'], unit)} and "
                 f"{_fmt(check['best'], unit)}, {check['times_better']} times better.")
    if mi.get("mode") == "light" and mi.get("stopped_because"):
        L.append(f"- **What is left**: {mi['stopped_because']}")
    fired = stop.get("fired") or []
    if fired:
        L.append("- **Why it stopped**: " + "; ".join(f"{f['rule'].replace('_', ' ')} ({f['detail']})" for f in fired) + ".")
    else:
        L.append(f"- **Status**: {mi.get('status')}; no stop rule has fired.")
    L.append(f"- **Cost of the work**: {stop.get('iterations', 0)} iteration(s), {stop.get('gpu_hours_used', 0):.2f} GPU-hours.")
    L.append("")

    acc = [r for r in ledger if r.get("verdict") == "accept"]
    L += ["## Changes kept", ""]
    if not acc:
        L.append("None.")
    for r in acc:
        c = read_json(m.contract_path(int(r["iteration"])), {}) or {}
        v = read_json(m.verdict_path(int(r["iteration"])), {}) or {}
        L.append(f"### {r['iteration']}. {r['change']}")
        L.append("")
        L.append(f"- Setting: `{r['change_key']}`")
        about = [str(r["regime"])] if r.get("regime") else []
        about += [f"{float(r['share']) * 100:.0f}% of the time"] if r.get("share") is not None else []
        L.append(f"- Bottleneck: {r['bottleneck']}" + (f" ({', '.join(about)})" if about else ""))
        guess = r.get("predicted_mid_pct", 0)
        L.append(f"- Measured: {_fmt(r['before'], unit)} to {_fmt(r['after'], unit)}, {r['gain_pct']:+.1f}%"
                 + (f" (predicted {guess:+.1f}%)" if guess is not None else ""))
        before_bd = read_json(m.root / "breakdowns" / f"{int(r['iteration']):03d}.json")
        after_bd = read_json(m.root / "breakdowns" / f"{int(r['iteration']) + 1:03d}.json")
        if before_bd:
            L.append("- Profile before: " + _profile(before_bd))
            L.append("- Profile after: " + (_profile(after_bd) if after_bd else "not taken" if v.get("light") else "**not taken** (the harness asks for it before closing)"))
        elif c.get("change_type") == "correctness":
            L.append(f"- Correctness fix, evidence: `{c.get('evidence_file')}` (no profile needed to judge a defect)")
        mech = v.get("mechanism") or {}
        if mech.get("name"):
            L.append(f"- Why it worked: {mech['name']} moved from {_fmt(mech.get('before'))} to {_fmt(mech.get('after'))}")
        for g in v.get("guards") or []:
            L.append(f"- Guard {g['name']}: {g.get('check')} ({'held' if g.get('held') else 'BROKEN'})")
        rb = c.get("rollback")
        if rb:
            L.append(f"- To undo: {rb}")
        if "diagnosis_wrong" in (r.get("flags") or []):
            L.append("- Note: the gain is real but the predicted mechanism did not move, so the stated cause is unproven.")
        L.append("")

    rej = [r for r in ledger if r.get("verdict") == "reject"]
    L += ["## Changes tried and dropped", ""]
    if not rej:
        L.append("None.")
    for r in rej:
        v = read_json(m.verdict_path(int(r["iteration"])), {}) or {}
        L.append(f"- {r['iteration']}. {r['change']} (`{r['change_key']}`): {r['gain_pct']:+.1f}%. {v.get('reason', '')}. Rolled back.")
    L.append("")

    voids = m.voids()
    if voids:
        L += ["## Measurements that could not be judged", ""]
        L += [f"- Iteration {v.get('iteration')}: {v.get('reason')}" for v in voids]
        L.append("")
    reg = m.regressions()
    if reg:
        L += ["## Accepted changes later found to be regressions", ""]
        L += [f"- Iteration {r.get('iteration')}: {r.get('note')}" for r in reg]
        L.append("")
    if stop.get("notes"):
        L += ["## Open notes", ""] + [f"- {n}" for n in stop["notes"]] + [""]
    L += ["## Where the numbers come from", "",
          "Every number above is read from `.perf/ledger.jsonl`, `.perf/verdicts/` and `.perf/baseline.json`, which only "
          "`perfctl` writes. Each before and after pair used the identical recipe under the resource guard.", ""]
    return "\n".join(L)
