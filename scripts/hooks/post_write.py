#!/usr/bin/env python3
"""PostToolUse(Write|Edit|MultiEdit): validate hand-off documents written under .perf/. In every profile: say once when the program is changed before its parts were timed."""
import json
import sys
from pathlib import Path

from _common import at_least, block, disabled, mission_for, read_input, rel_to_perf

from aiperf import contract as C
from aiperf import light, snapshot, stoprules
from aiperf.preflight import inventory_path
from aiperf.state import goal_problems, read_json, workload_problems


def early(data: dict) -> None:
    try:
        m = mission_for(data)
        say = light.edited_early(m) if m.exists() else None
        if say:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": say}}))
    except Exception:  # noqa: BLE001  a reminder that fails must not disturb the work
        pass


def main():
    if disabled():
        return
    data = read_input()
    early(data)
    if not at_least("standard"):
        return
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("path") or ""
    m = mission_for(data)
    rel = rel_to_perf(path, m) if path else None
    if rel is None or not rel.endswith(".json"):
        return
    try:
        doc = json.loads(Path(path).read_text())
    except Exception as e:  # noqa: BLE001
        block(f"aiperf: {rel} is not valid JSON: {e}")
    if rel == "workload.json":
        errs = workload_problems(doc)
        if errs:
            block("aiperf: workload.json has fields the engine cannot read:\n- " + "\n- ".join(errs))
        return
    if not isinstance(doc, dict):
        if "/" in rel and rel.split("/")[0] not in ("contracts", "breakdowns", "recipes", "runs", "work-orders", "proposals"):
            return
        block(f"aiperf: {rel} must hold one JSON object")
    if rel.startswith("contracts/"):
        errs = C.check(doc, m)
        if Path(path).stem.isdigit() and doc.get("iteration") != int(Path(path).stem):
            errs.append(f"iteration field ({doc.get('iteration')}) must match the file number ({Path(path).stem})")
        if errs:
            block("aiperf: experiment contract rejected:\n- " + "\n- ".join(errs))
        if not errs:  # the share, the order and the profile's age, as the verdict will judge them
            from aiperf import evidence, stoprules as S
            bd = read_json(m.root / "breakdowns" / f"{doc['iteration']:03d}.json") or {}
            errs = evidence.problems(m.root, doc, bd, S.parked_bottlenecks(m.tried(), m.context_hash(), m.mission()["thresholds"]))
            if errs:
                block("aiperf: experiment contract rejected:\n- " + "\n- ".join(errs))
        shares = [i.get("name") for i in (read_json(m.root / "breakdowns" / f"{doc['iteration']:03d}.json") or {}).get("items") or []]
        if shares and doc["bottleneck"].get("name") not in shares and doc.get("change_type") != "correctness":
            sys.stderr.write(f"aiperf: bottleneck.name '{doc['bottleneck'].get('name')}' is not a share in breakdown {doc['iteration']:03d}, so the "
                             f"verdict will be refused. Use one of its names, letter for letter: {', '.join(map(repr, shares[:8]))}\n")
        why = snapshot.ensure_before(m, doc["iteration"], deadline_s=5) if doc["iteration"] in m.open_contracts() else None
        if why:
            sys.stderr.write(f"aiperf: {why}\n")
    elif rel.startswith("recipes/"):
        wants, has = (m.mission().get("slo") or {}).get("outcome_metric"), doc.get("outcome_metric") or (doc.get("parse") or {}).get("outcome")
        if wants and has and wants != has:
            sys.stderr.write(f"aiperf: this recipe measures '{has}' but the goal's metric is '{wants}': a baseline from it will be refused\n")
    elif rel.startswith("runs/"):
        errs = []
        if not doc.get("recipe_hash"):
            errs.append("recipe_hash missing")
        o = doc.get("outcome") or {}
        if not o.get("metric") or not isinstance(o.get("values"), list) or not o["values"]:
            errs.append("outcome.metric and outcome.values[] are required")
        if errs:
            block("aiperf: run capture invalid:\n- " + "\n- ".join(errs))
    elif rel.startswith("breakdowns/"):
        items = doc.get("items")
        if not isinstance(items, list) or not items:
            block("aiperf: time breakdown needs items[] with name, regime and share")
        errs = []
        tools = ((read_json(inventory_path(m)) or {}).get("tools")) or {}
        for i in items:
            name = i.get("name")
            if not i.get("source_tool"):
                errs.append(f"'{name}': source_tool missing (the profiler that measured this share: "
                            + ", ".join(stoprules.PROFILE_SOURCES) + "; a verdict needs at least the targeted share from one)")
            elif tools.get(stoprules.profiler_of(i) or i["source_tool"]) is False:
                errs.append(f"'{name}': source_tool {i['source_tool']} is not installed on this machine (perfctl inventory); "
                            "a share cannot come from a tool that did not run")
            if not stoprules.evidence_path(i, m.root):
                errs.append(f"'{name}': evidence_file must name an existing, non-empty file under .perf/profiles/ "
                            "(profiler report, counters log or timing output) that shows this share")
            if isinstance(i.get("ceiling_fraction"), (int, float)) and stoprules.ceiling_unproven(i, m.root):
                sys.stderr.write(f"aiperf: '{name}': ceiling_fraction will not count for the speed-of-light stop rule: "
                                 + stoprules.ceiling_unproven(i, m.root) + "\n")
        if errs:
            block("aiperf: time breakdown rejected: every share needs a measurement behind it, not an estimate:\n- " + "\n- ".join(errs))
        total = sum(float(i.get("share", 0)) for i in items)
        if total > 1.05:
            block(f"aiperf: breakdown shares sum to {total:.2f}; shares are fractions of step time and cannot exceed 1")
        th = m.mission()["thresholds"]
        att = doc.get("attributed_share", total)
        if att < th["min_attributed_share"]:
            sys.stderr.write(f"aiperf: breakdown attributes {att:.0%} of time; aim for {th['min_attributed_share']:.0%}.\n")
        top = stoprules.rank(doc)[:3]
        sys.stderr.write("aiperf: Amdahl ranking: " + "; ".join(
            f"{r['name']} {r['share']:.0%}" + (f" -> max {r['ceiling_x']}x" if r["ceiling_x"] is not None else " (ceiling unconfirmed)")
            for r in top) + "\n")
    elif rel.startswith("work-orders/"):
        need = ["iteration", "bottleneck", "regime", "share", "confirmed_cause", "evidence", "owning_division", "target_metric"]
        errs = [f"missing field: {k}" for k in need if k not in doc]
        if doc.get("regime") is not None and doc.get("regime") not in C.REGIMES:
            errs.append(f"regime must be one of {sorted(C.REGIMES)}")
        if doc.get("owning_division") is not None and doc.get("owning_division") not in ("3.1", "3.2", "3.3", "3.4", "3.5", "3.6", "3.7"):
            errs.append("owning_division must be one of 3.1 .. 3.7")
        if not doc.get("evidence"):
            errs.append("evidence must list what confirmed the cause; never hand on an unconfirmed guess")
        if errs:
            block("aiperf: work order rejected:\n- " + "\n- ".join(errs))
    elif rel.startswith("proposals/"):
        errs = [f"missing field: {k}" for k in ("iteration", "agent", "proposals") if k not in doc]
        props = doc.get("proposals") or []
        if len(props) > 3:
            errs.append("at most three ranked proposals")
        for i, pr in enumerate(props):
            for k in ("change_key", "summary", "hypothesis", "predicted_outcome_gain_pct", "mechanism_metric", "effort", "risk", "reversible"):
                if k not in pr:
                    errs.append(f"proposals[{i}] missing {k}")
        if errs:
            block("aiperf: fix proposal rejected:\n- " + "\n- ".join(errs))
    elif rel == "mission.json":
        errs = goal_problems(doc)
        if errs:
            block("aiperf: the goal in mission.json cannot be measured as written:\n- " + "\n- ".join(errs))
        raw_paused = doc.get("status") == "paused"
        eff = m.mission()
        if doc.get("confirmed_by_user") or doc.get("environment") or raw_paused:
            sys.stderr.write("aiperf: confirmed_by_user, environment.sandbox_* and status 'paused' in mission.json are ignored. "
                             "They are human-only switches: perfctl confirm-slo, perfctl sandbox, perfctl pause.\n")
        if eff.get("confirmation_stale"):
            block("aiperf: mission.json no longer matches what the user confirmed (SLO, guards, budget, constraints or thresholds "
                  "changed). The mission is a draft until the user runs `perfctl confirm-slo --by <name>` again. Show them the change.")
        if doc.get("status") == "active" and not eff.get("confirmed_by_user"):
            block("aiperf: a mission becomes active only when the user confirms the SLO with `perfctl confirm-slo --by <name>`")


if __name__ == "__main__":
    main()
    sys.exit(0)
