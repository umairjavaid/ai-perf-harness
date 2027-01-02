"""perfctl report: the mission's result as a Markdown file, built from the ledger, verdicts and baseline only."""
from __future__ import annotations

from pathlib import Path

from . import attended, delegation, ending, light, nudge, snapshot, stoprules
from .state import Mission, read_json, read_jsonl


def _fmt(x, unit=""):
    if x is None:
        return "n/a"
    return f"{x:.4g}{' ' + unit if unit else ''}"


def _answer(v: dict) -> str:
    """How an accepted change was shown to keep the answer right."""
    how = v.get("answer") or {}
    if how.get("by") == "nobody":
        return f"**not checked**; {how.get('waived_by')} decided to go without: {how.get('reason')}"
    if how.get("by") == "guards":
        return f"checked by {', '.join(how['guards'])}"
    if how.get("by") == "outputs" or any(g.get("name") == "output_match" for g in v.get("guards") or []):
        return "the outputs before and after were compared and match"
    if v.get("light") and v.get("guards"):
        return f"checked by {', '.join(g['name'] for g in v['guards'])}"
    return "**not checked**"


def _undone(v: dict) -> str:
    """What became of the files of a rejected change."""
    if v.get("not_undone"):
        return f"**Not rolled back**: {v['not_undone']}"
    undo = v.get("undo") or {}
    if undo.get("left_alone"):
        return "**Not fully rolled back**: " + "; ".join(f"`{x['file']}` was left alone ({x['why']})" for x in undo["left_alone"])
    return "Rolled back"


def _profile(bd: dict) -> str:
    items = sorted(bd.get("items") or [], key=lambda i: -float(i.get("share", 0)))[:4]
    tools = sorted({i.get("source_tool") for i in items if i.get("source_tool")})
    return ", ".join(f"{i['name']} {float(i.get('share', 0)) * 100:.0f}%" for i in items) + (f" ({', '.join(tools)})" if tools else "")


def _footer(m: Mission, more: str) -> list:
    return ["## Where the numbers come from", "", "Every number above is read from `.perf/ledger.jsonl`, `.perf/verdicts/` and `.perf/baseline.json`, "
            f"which only `perfctl` writes. {more} `perfctl reproduce N` shows what experiment N ran on and how to run it again.", ""]


def _order(v: dict, traced: bool = False) -> list:
    """Whether the version was one change to the largest part still open, and the reason when it was not."""
    o = v.get("order") or {}
    if not o:
        return []
    why = o.get("why") or "no reason was given"
    says = [f"{o['parts_at_once']} parts changed at once ({why})"] if o["parts_at_once"] > 1 else []
    if o.get("larger"):
        says.append(f"{o['larger']['part']} ({o['larger']['share']:.0%}) was larger and still open ({why})")
    if o.get("whole"):
        says.append("compared as a whole after the work; which part each change went after stands with its reason, in \"What was slow, and why each change was made\"" if traced else "a change to the whole program, such as its build, not to one part")
    elif o.get("largest_first") is None:
        says.append("the parts were not listed, so nobody knows whether this was the largest")
    return [f"- Order: {'; '.join(says) or 'one change, to the largest part still open'}"]


def _versions(m: Mission, unit: str) -> list:
    """Every version a light mission judged: what was slow, what changed and why, before and after, the answer, the decision."""
    L = ["## Every version", ""]
    rows = [light.in_order(read_json(p) or {}) for p in sorted((m.root / "verdicts").glob("[0-9]*.json"))]
    if rows and any(x is not None for x in rows):
        L += [f"{sum(x is True for x in rows)} of {len(rows)} were one change to the largest part that was still open.", ""]
    said = {"accept": "kept", "reject": "dropped, the best version was put back", "void": "not judged"}
    left = {x["version"] for x in light.still_there(m)}
    undone = {r["iteration"]: r for r in read_jsonl(m.root / light.UNDONE) if r["back"]}
    for p in sorted((m.root / "verdicts").glob("[0-9]*.json")):
        v = read_json(p) or {}
        n, how = v.get("iteration"), said.get(v.get("verdict"), v.get("verdict"))
        if n in left:
            how = "dropped, but NOT shown to be undone where it was made: it may still be active"
        elif n in undone:
            r = undone[n]
            how = f"dropped, and undone with `{r['by']}`; measured again after it: {_fmt(r['measured'], unit)}" + ("" if r["shown"] else ", which was about the same with the change, so that it is gone is the agent's word")
        o = v.get("outcome") or {}
        L += [f"### {v.get('iteration')}. {v.get('change')}", "", f"- Decision: {how}: {v.get('reason')}"]
        rows = {k: [f"{x['part']} (time not known)" if x["share"] is None else f"{x['part']} {_fmt(x['time'], unit) if x.get('time') is not None else ''} ({x['share']:.0%})".replace("  ", " ") for x in v.get(k) or []] for k in ("measured", "worked_out", "claimed")}
        if rows["measured"]:
            L.append(f"- Measured before the change: {', '.join(rows['measured'])}")
        if rows["worked_out"]:
            L.append(f"- Worked out from the timing of the version before: {', '.join(rows['worked_out'])}")
        rows["claimed"] = [] if (v.get("order") or {}).get("whole") else rows["claimed"]
        if rows["claimed"]:
            L.append(f"- Claimed by the agent, not measured: {', '.join(rows['claimed'])}")
        L += _order(v, bool(m.raw().get("trace")))
        if o:
            runs = lambda s: f"{_fmt(s['median'], unit)} ({s['n']} runs, {_fmt(s['min'])} to {_fmt(s['max'])})"  # noqa: E731
            L.append(f"- Before: {runs(o['before'])}. After: {runs(o['after'])}. {o['gain_pct']:+.1f}%")
        L += [f"- Check {g['name']}: {g.get('check')} ({'held' if g.get('held') else 'BROKEN'})" for g in v.get("guards") or []]
        if v.get("doubts"):
            L.append(f"- Doubt: {'; '.join(v['doubts'])}. The agent's reason, not checked: {v.get('because')}")
        L += [f"- Not measured alone: {x}" for x in v.get("disturbed") or []]
        if v.get("work_kept"):
            kept = "; ".join(v["work_kept"])
            L.append(f"- Work that has to stay{'' if 'nobody stated' in kept else ', still done as the agent stated'}: {kept}")
        if v.get("applied"):
            L.append(f"- Commands that made it: {'; '.join(f'`{x}`' for x in v['applied'])}")
        if v.get("beside"):
            L.append(f"- Not a clean pair: version {', '.join(map(str, v['beside']))} was not kept and not shown to be undone, so this may measure both changes")
        L += ["- Made in the system, so perfctl has no copy of it" if v.get("outside") and not v.get("files") or light.in_system(m) else
              f"- Files: {', '.join(v.get('files') or {}) or 'none'}. `perfctl use {v.get('iteration')}` puts this version in place" + ("; `perfctl reproduce` writes all versions and steps to a new folder" if m.raw().get("trace") else ""), ""]
    L = L if len(L) > 2 else L + ["None yet.", ""]
    seen = light.part_history(m)
    cols = sorted({v for x in seen.values() for v in x})
    if len(cols) > 1:
        L += ["## Each part, version by version", "", "Seconds of the best version at that time, as perfctl timed them. Empty: not timed then.", "",
              "| Part | " + " | ".join("original" if v == 0 else f"version {v}" for v in cols) + " |", "| --- |" + " --- |" * len(cols)]
        L += [f"| {k} | " + " | ".join(_fmt(x[v]) if v in x else "" for v in cols) + " |" for k, x in seen.items()] + [""]
    asked = [r for r in m.delegations() if delegation.valid(r)]
    if asked:
        L += ["## Specialists asked", "", "Advice, not measured. What came of it is in the versions above.", ""]
        L += [f"- `{str(r.get('agent_type')).split(':')[-1]}`, {r.get('at')}: {' '.join(str(r.get('excerpt') or '').split())}" for r in asked] + [""]
    tried = light.attempts(m, also_unanswered=True)
    if tried:
        L += ["## Attempts in a scratch copy", "", "Their answers were not compared with the original's, so none of them is a result. What was kept is listed above.", ""]
        L += [f"- {r['attempt']}{' (it did not give the answer, so it does not count as tried)' if r.get('answer') is False else ''}: " + ", ".join(f"{p['part']}: " + ("the copy's own timer showed less time; not verified" if p["faster"] else
                                                                   f"not faster ({p['before']:.0%} of the time before, {p['after']:.0%} in the copy)")
                                               for p in r["parts"]) for r in tried] + [""]
    failed = light.unjudged(m)
    if failed:
        L += ["## Versions that failed before they could be judged", ""] + [f"- {r['unjudged']}: {r['why']}" for r in failed] + [""]
    loose = nudge.rows(m)
    if loose:
        L += ["## Commands outside perfctl", "", f"{len(loose)} commands, listed in `.perf/{nudge.LOG}`. perfctl did not judge what they changed or said.", ""]
    return L


def build(m: Mission) -> str:
    from . import trace
    mi = m.mission()
    if mi.get("mode") == trace.MODE:
        return trace.report(m)
    slo = mi.get("slo") or {}
    unit = slo.get("unit") or (m.baseline() or {}).get("unit") or ""
    hist = read_jsonl(m.baselines_history_path)
    first = hist[0] if hist else None
    base = m.baseline()
    ledger = m.ledger()
    stop = stoprules.evaluate(m)
    L = [f"# {mi.get('title') or 'Performance mission'}", ""]

    L += ["## Result", ""]
    if ending.changed(m):
        L.append(f"- **Changed record**: {ending.changed(m)}")
    if first and base:
        d = slo.get("direction", "lower")
        change = (first["median"] - base["median"]) / first["median"] * 100 if d == "lower" else (base["median"] - first["median"]) / first["median"] * 100
        both = mi.get("final_check") if mi.get("trace") else None
        L.append(f"- **{slo.get('outcome_metric') or base.get('metric')}**: {_fmt(both['original'], unit)} before, {_fmt(both['best'], unit)} after, {both['times_better']} times better, when the original and the final version ran in turn at the end."
                 if both else f"- **{slo.get('outcome_metric') or base.get('metric')}**: {_fmt(first['median'], unit)} before, "
                 f"{_fmt(base['median'], unit)} after ({change:+.1f}% {'better' if change >= 0 else 'worse'}; "
                 f"run-to-run noise {first.get('noise_pct', 0):.1f}% before, {base.get('noise_pct', 0):.1f}% after).")
        if slo.get("nobody_named_a_number"):
            L.append(f"- **Target**: the goal says \"{mi['number_in_goal']}\", but no target was set, so perfctl did not check it." if mi.get("number_in_goal") else "- **Target**: no number was asked for.")
        elif slo.get("target") is not None:
            met = base["median"] <= slo["target"] if d == "lower" else base["median"] >= slo["target"]
            L.append(f"- **Target**: {_fmt(slo['target'], unit)} ({d} is better): {'met' if met else 'not met'}.")
    else:
        L.append("- No baseline was set, so there is no before and after to report.")
    if mi.get("mode") == "light" and not mi.get("confirmed_by_user") and not mi.get("confirmation_stale"):
        L.append("- **Goal never confirmed**: the user did not confirm this goal, so it is the agent's reading of the request. To confirm it: `perfctl confirm-slo --by <name>`.")
    if mi.get("mode") == "light" and mi.get("confirmed_by_user"):
        L.append(f"- **Goal**: {light.confirmed(m).split(';')[0]}.")
    if first and (gpu := (read_json(Path(first.get("source_run") or m.root / "none"), {}) or {}).get("without_the_gpu")):
        L.append(f"- **Not measured on a GPU**: {gpu}.")
    alone = read_jsonl(m.root / attended.LOG)
    if alone:
        L.append(f"- **Run without a person approving commands** ({', '.join(sorted({r['mode'] for r in alone}))} mode, switched on with {attended.SWITCH}).")
    check = mi.get("final_check")
    if check:
        c = check.get("cores")
        seen = (f" There the program saw {c[0]} of the {c[1]} CPU cores that it sees by hand (the rest stay free for the system), so one that starts as many threads as it sees cores can run "
                "at another speed by hand, faster or slower.") if c else ""
        L.append(("- **What that number is**: " if mi.get("trace") else f"- **Closing comparison**: the original and the final version ran once more in turn: {_fmt(check['original'], unit)} and "
                 f"{_fmt(check['best'], unit)}, {check['times_better']} times better. ") + f"This is the total of the record: both ran under perfctl's limits and at low priority, so a run by hand can take less time.{seen}")
    recipe = read_json(m.root / "recipes" / "main.json", {}) or {}
    if mi.get("mode") == "light" and light.answer_changed(m, recipe):
        L.append(f"- **Answer check**: {light.answer_changed(m, recipe).split('. Say ')[0]}.")
    if mi.get("mode") == "light" and first and recipe.get("outputs"):
        wrote = (read_json(Path(first["source_run"]), {}) or {}).get("wrote") or {}
        L.append("- **What the answer check covers**: " + (f"the given input, and `{base['second']['command']}`" if base.get("second") else "one input only")
                 + (f"; also the files {', '.join(sorted(wrote['same'])[:10])}" if wrote.get("same") else "")
                 + (f". Not compared, because the original writes them differently each time: {', '.join(wrote['differs'][:10])}" if wrote.get("differs") else "") + ".")
    elif mi.get("mode") == "light" and first:
        fields = [g["name"] for g in mi.get("guards") or [] if g.get("checks_answer")]
        L.append(f"- **What the answer check covers**: perfctl compared no answers itself. It read {', '.join(f'`{x}`' for x in fields) or 'no field'} from what the measuring command prints, so the check is as good as that command. A count of finished items shows that it ran, not that what it gives is right.")
    said = (read_json(m.root / "trace" / str(mi["trace"]) / "lines.json") or {}).get("next") if mi.get("trace") else None
    if said and mi.get("mode") == "light":
        L.append(f"- **What is left**, in the agent's words: {' '.join(said['text'].split())[:600]}")
    elif mi.get("mode") == "light" and mi.get("stopped_because"):
        L.append(f"- **What is left**: {mi['stopped_because']}" + (". The reasons in brackets, and the limits named in them, are the agent's own words: perfctl did not check them" if " (" in mi["stopped_because"].replace(" (worked out", "").replace(" (claimed", "") else ""))
    loose = snapshot.not_covered(m).get("not_covered") if mi.get("mode") == "light" else None
    if mi.get("in_place") and mi["in_place"] != "best":
        L.append(f"- **In the project now**: {'the original program' if mi['in_place'] == 'original' else 'version ' + mi['in_place']}{', except what the next line names' if loose else ''}, chosen after the mission ended. "
                 "The result above is the best version's: `perfctl use best`.")
    if loose:
        L.append(f"- **Not put back, no copy**: {', '.join(loose)}. A script or the program itself changed these, or they could not be "
                 "watched, so the version in the project may differ there from what was measured.")
    if mi.get("unfinished"):
        L.append(f"- **Closed before the work on everything big was finished**: {mi['unfinished']}")
    fired = stop.get("fired") or []
    if mi.get("mode") == "light":
        L.append(f"- **Status**: {mi.get('status')}.")
    elif fired:
        L.append("- **Why it stopped**: " + "; ".join(f"{f['rule'].replace('_', ' ')} ({f['detail']})" for f in fired) + ".")
    else:
        L.append(f"- **Status**: {mi.get('status')}; no stop rule has fired.")
    left = stoprules.largest_open(m) if mi.get("mode") != "light" else None
    if left:
        L.append(f"- **Largest part still open**: {left['name']}, {left['share']:.0%} of the time in the latest breakdown"
                 + (". No fix for it was judged." if left["name"] not in {r.get("bottleneck") for r in ledger} else "."))
    L.append(f"- **Cost of the work**: {stop.get('iterations', 0)} iteration(s)" + (f", {stop.get('gpu_hours_used', 0):.2f} GPU-hours." if stop.get("gpu_hours_used") else "."))
    L.append("")

    if mi.get("mode") == "light":
        return "\n".join(L + _versions(m, unit) + _footer(m, "Each version ran with the identical recipe under the resource guard.") + (trace.trail(m) if mi.get("trace") else []))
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
        L.append(f"- Answer: {_answer(v)}")
        L += [f"- Not measured alone: {x}" for x in v.get("disturbed") or []]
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
        L.append(f"- {r['iteration']}. {r['change']} (`{r['change_key']}`): {r['gain_pct']:+.1f}%. {v.get('reason', '')}. {_undone(v)}."
                 + "".join(f" Not measured alone: {x}." for x in v.get("disturbed") or []))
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
    return "\n".join(L + _footer(m, "Each before and after pair used the identical recipe under the resource guard."))
