#!/usr/bin/env python3
"""perfctl: the deterministic half of the AI performance harness.

Agents reason; perfctl keeps score. It owns the mission state in .perf/, validates experiment
contracts, computes verdicts from the before/after protocol, ratchets the baseline, keeps the
iteration and tried-change ledgers, and evaluates the six stop rules.

Run `perfctl.py -h` or `perfctl.py <command> -h`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiperf import contract as C  # noqa: E402
from aiperf import livecheck, stats, stoprules  # noqa: E402
from aiperf import verdict as V  # noqa: E402
from aiperf.state import Mission, append_jsonl, now_iso, read_json, recipe_hash, stable_hash, write_json  # noqa: E402


def out(obj, as_json: bool) -> None:
    if as_json or not isinstance(obj, str):
        print(json.dumps(obj, indent=2, default=str))
    else:
        print(obj)


def load(path: str) -> dict:
    d = read_json(Path(path))
    if d is None:
        sys.exit(f"perfctl: file not found: {path}")
    return d


def cmd_init(a, m: Mission):
    m.init(a.title)
    out(f"initialized {m.root} (mission status: draft). Next: fill mission.json with the confirmed SLO and set "
        f"confirmed_by_user=true, then record the inventory.", a.json)


def cmd_stats(a, m):
    out(stats.summarize([float(x) for x in a.values]), True)


def cmd_recipe_hash(a, m):
    d = load(a.file)
    out({"recipe_hash": recipe_hash(d, Path(a.file))}, True)


def _validate_run(run: dict) -> list[str]:
    errs = []
    if not run.get("recipe_hash"):
        errs.append("run.recipe_hash missing")
    o = run.get("outcome") or {}
    if not o.get("metric") or not isinstance(o.get("values"), list) or len(o["values"]) < 1:
        errs.append("run.outcome needs metric and values[]")
    return errs


def cmd_baseline(a, m: Mission):
    if a.action == "show":
        out(m.baseline() or "no baseline yet", a.json)
        return
    run = load(a.run)
    errs = _validate_run(run)
    if errs:
        sys.exit("perfctl: " + "; ".join(errs))
    mission = m.mission()
    th = mission["thresholds"]
    slo = mission.get("slo") or {}
    if not mission.get("confirmed_by_user"):
        sys.exit("perfctl: refused: the user has not confirmed the SLO yet (mission.confirmed_by_user is false). "
                 "Requirements come before measurement.")
    if slo.get("outcome_metric") and run["outcome"]["metric"] != slo["outcome_metric"]:
        sys.exit(f"perfctl: refused: run measures '{run['outcome']['metric']}' but the SLO metric is '{slo['outcome_metric']}'")
    if len(run["outcome"]["values"]) < int(th["min_trials"]):
        sys.exit(f"perfctl: a baseline needs at least min_trials={th['min_trials']} trials")
    s = stats.summarize(run["outcome"]["values"])
    if s["noise_pct"] > th["max_noise_pct"] and not a.allow_noisy:
        sys.exit(f"perfctl: refused: noise {s['noise_pct']:.2f}% exceeds max_noise_pct {th['max_noise_pct']}%. "
                 "Pin clocks or threads and nodes, add warm-up or trials, then measure again.")
    if m.baseline() and not a.rebaseline:
        sys.exit("perfctl: a baseline already exists and only moves by an accepted verdict (ratchet). "
                 "Use --rebaseline --reason '...' only when the environment changed (new driver, hardware, model).")
    if a.rebaseline and not a.reason:
        sys.exit("perfctl: --rebaseline needs --reason")
    missing = [g["name"] for g in mission.get("guards") or [] if g.get("name") not in (run.get("guards") or {})]
    if missing:
        sys.exit(f"perfctl: refused: baseline run does not measure mission guard(s): {', '.join(missing)}")
    base = {"metric": run["outcome"]["metric"], "direction": slo.get("direction", "lower"), "unit": run["outcome"].get("unit"),
            "values": run["outcome"]["values"], "median": s["median"], "noise_pct": s["noise_pct"],
            "recipe_hash": run["recipe_hash"], "guards": run.get("guards") or {}, "source_run": a.run, "iteration": 0,
            "set_at": now_iso(), "reason": a.reason or "initial baseline"}
    write_json(m.baseline_path, base)
    append_jsonl(m.baselines_history_path, base)
    ratio = slo.get("target_ratio_to_baseline")
    if slo.get("target") is None and isinstance(ratio, (int, float)) and not a.rebaseline:
        raw = read_json(m.mission_path)
        raw["slo"]["target"] = round(s["median"] * ratio, 6)
        write_json(m.mission_path, raw)
        base["slo_target_set"] = raw["slo"]["target"]
    out(base, a.json)


def _dig(obj, path: str):
    for part in path.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj


def cmd_capture(a, m: Mission):
    """Run a recipe and write a run capture, so before and after runs are produced identically."""
    import os
    import shlex
    import statistics as st
    import subprocess
    import time
    recipe_path = Path(a.recipe)
    recipe = load(a.recipe)
    rh = recipe_hash(recipe, recipe_path)
    parse = recipe.get("parse") or {}
    okey = parse.get("outcome") or recipe.get("outcome_metric")
    if not recipe.get("command") or not okey:
        sys.exit("perfctl: recipe needs 'command' and parse.outcome (the JSON key holding the outcome value)")
    cmd = recipe["command"]
    cmd = cmd if isinstance(cmd, list) else shlex.split(cmd)
    cwd = (recipe_path.parent / recipe.get("cwd", ".")).resolve() if not os.path.isabs(recipe.get("cwd", ".")) else Path(recipe["cwd"])
    env = dict(os.environ, **{k: str(v) for k, v in (recipe.get("env") or {}).items()})
    values, guards, mech, lines = [], {}, {}, 0
    t0 = time.time()
    for _ in range(int(recipe.get("repeat", 1))):
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"perfctl: recipe command failed ({r.returncode}):\n{r.stderr[-2000:]}")
        for line in r.stdout.splitlines():
            line = line.strip().split("\r")[-1]
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            v = _dig(d, okey)
            if v is None:
                continue
            lines += 1
            values.append(float(v))
            for name, key in (parse.get("guards") or {}).items():
                gv = _dig(d, key)
                if gv is not None:
                    guards.setdefault(name, []).append(float(gv))
            for name, key in (parse.get("mechanism") or {}).items():
                mv = _dig(d, key)
                if mv is not None:
                    mech.setdefault(name, []).append(float(mv))
    wall = time.time() - t0
    agg = parse.get("aggregate", "median")

    def picker(name):
        how = agg.get(name, agg.get("default", "median")) if isinstance(agg, dict) else agg
        return (lambda xs: xs[-1]) if how == "last" else st.median
    run = {"recipe_hash": rh, "recipe_file": str(recipe_path),
           "outcome": {"metric": recipe.get("outcome_metric", okey), "unit": recipe.get("unit"), "values": values},
           "mechanism": {k: picker(k)(v) for k, v in mech.items()}, "guards": {k: picker(k)(v) for k, v in guards.items()},
           "gpu_hours": round(wall * float(recipe.get("gpus", 0)) / 3600, 4), "wall_seconds": round(wall, 1),
           "label": a.label, "captured_at": now_iso()}
    if not values:
        sys.exit(f"perfctl: no JSON lines with key '{okey}' in the command's output")
    write_json(Path(a.out), run)
    out({"out": a.out, "recipe_hash": rh, **stats.summarize(values), "guards": run["guards"], "mechanism": run["mechanism"]}, True)


def cmd_rank(a, m):
    bd = load(a.breakdown)
    th = m.mission()["thresholds"]
    ranked = stoprules.rank(bd, stoprules.parked_bottlenecks(m.tried(), m.context_hash(), th))
    res = {"ranked": ranked}
    att = bd.get("attributed_share")
    if att is not None and att < th["min_attributed_share"]:
        res["warning"] = f"only {att:.0%} of time attributed; aim for {th['min_attributed_share']:.0%} before trusting the ranking"
    out(res, True)


def cmd_contract(a, m: Mission):
    if a.action == "next":
        out({"iteration": m.next_iteration(), "path": str(m.contract_path(m.next_iteration()))}, True)
        return
    c = load(a.file)
    errs = C.check(c, m)
    if errs:
        print(json.dumps({"ok": False, "errors": errs}, indent=2))
        sys.exit(2)
    out({"ok": True, "iteration": c["iteration"], "change_key": c["change"]["key"]}, True)


def cmd_verdict(a, m: Mission):
    c = load(a.contract)
    errs = C.validate(c)
    if errs:
        sys.exit("perfctl: contract invalid: " + "; ".join(errs))
    prior = read_json(m.verdict_path(int(c["iteration"])))
    if prior and prior.get("verdict") in ("accept", "reject"):
        sys.exit(f"perfctl: iteration {c['iteration']} already has a final verdict ({prior['verdict']}); open a new contract")
    if a.rerun and not (prior and prior.get("verdict") == "suspicious"):
        sys.exit("perfctl: --rerun is only valid after a 'suspicious' verdict on this iteration")
    req = list(m.mission()["thresholds"].get("required_delegations") or [])
    if req:
        prev = [read_json(p) or {} for p in sorted((m.root / "verdicts").glob("*.json"))]
        since = max([v.get("judged_at", "") for v in prev if v.get("verdict") in ("accept", "reject")] or [""])
        done = {d.get("subagent_type", "").split(":")[-1] for d in m.delegations() if d.get("at", "") >= since}
        missing = [r for r in req if r not in done]
        if missing:
            sys.exit("perfctl: refused: these method-engine roles have not run as separate agents since the last verdict: "
                     + ", ".join(missing) + ". Delegate them with the Agent tool (subagent_type aiperf:<role>); the "
                     "orchestrator may not do diagnosis, planning or verification itself. (thresholds.required_delegations)")
    before, after = load(a.before), load(a.after)
    for name, run in (("before", before), ("after", after)):
        e = _validate_run(run)
        if e:
            sys.exit(f"perfctl: {name} run invalid: " + "; ".join(e))
    res = V.judge(c, before, after, m.mission()["thresholds"], rerun=a.rerun)
    res = V.record(m, c, before, after, res, a.before, a.after)
    out(res, True)


def cmd_confirm(a, m: Mission):
    """Record a confirming run of the current baseline's recipe (stop rule: the SLO must hold across repeated runs)."""
    run = load(a.run)
    base = m.baseline()
    if not base:
        sys.exit("perfctl: no baseline to confirm")
    if run.get("recipe_hash") != base.get("recipe_hash"):
        sys.exit("perfctl: confirming run must use the baseline's recipe (recipe hash differs)")
    s = stats.summarize(run["outcome"]["values"])
    slo = m.mission().get("slo") or {}
    t = slo.get("target")
    meets = None if t is None else (s["median"] <= t if slo.get("direction", "lower") == "lower" else s["median"] >= t)
    row = {"run": a.run, "median": s["median"], "noise_pct": s["noise_pct"], "baseline_iteration": base.get("iteration"),
           "meets_target": meets, "at": now_iso()}
    append_jsonl(m.confirmations_path, row)
    out(row, True)


def cmd_stop_check(a, m):
    res = stoprules.evaluate(m)
    out(res, True)
    if a.exit_code and res["stop"]:
        sys.exit(3)


def cmd_escalate(a, m: Mission):
    row = {"type": a.type, "bottleneck": a.bottleneck, "note": a.note, "at": now_iso(), "resolved": False}
    append_jsonl(m.escalations_path, row)
    out(row, True)


def cmd_approve(a, m: Mission):
    n = a.iteration
    path = m.root / "approvals" / f"{n:03d}.json"
    row = {"iteration": n, "command_prefixes": a.command, "approved_by": a.by, "rollback": a.rollback,
           "approved_at": now_iso(), "revoked": False}
    write_json(path, row)
    out(row, True)


def cmd_check_live(a, m):
    out(livecheck.decide(a.command, m), True)


def cmd_status(a, m: Mission):
    if not m.exists():
        out("No AI-perf mission in this project (.perf/ not found). Start one with /perf-mission.", a.json)
        return
    mi = m.mission()
    base = m.baseline()
    led = m.ledger()
    sc = stoprules.evaluate(m)
    if a.json:
        out({"mission": mi, "baseline": base, "ledger_tail": led[-5:], "open_contracts": m.open_contracts(), "stop_check": sc}, True)
        return
    slo = mi.get("slo") or {}
    lines = [f"AI-perf mission: {mi.get('title')} [{mi.get('status')}]" + ("" if mi.get("confirmed_by_user") else " (SLO NOT CONFIRMED)"),
             f"SLO: {slo.get('outcome_metric')} {('<=' if slo.get('direction') == 'lower' else '>=')} {slo.get('target')} {slo.get('unit') or ''}".rstrip()]
    if base:
        lines.append(f"Baseline: {base['median']:.4g} {base.get('unit') or ''} (noise {base['noise_pct']:.2f}%, iteration {base.get('iteration')})")
    else:
        lines.append("Baseline: none yet")
    lines.append(f"Iterations: {sc['iterations']}  GPU-hours spent optimizing: {sc['gpu_hours_used']:.1f}")
    for r in led[-5:]:
        lines.append(f"  #{r['iteration']:>3} {r['verdict']:<10} {r['gain_pct']:+.1f}%  {r['bottleneck']}: {r['change']}")
    oc = m.open_contracts()
    if oc:
        lines.append(f"Open contracts awaiting verdict: {', '.join(str(x) for x in oc)}")
    for f in sc["fired"]:
        lines.append(f"STOP RULE {f['rule']} -> {f['outcome']}: {f['detail']}")
    for n in sc["notes"]:
        lines.append(f"note: {n}")
    out("\n".join(lines), False)


def main(argv=None):
    p = argparse.ArgumentParser(prog="perfctl", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--perf-dir", help="path to the .perf directory (default: nearest .perf upward, or $PERF_DIR)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create .perf/ with a draft mission"); s.add_argument("--title", default=""); s.set_defaults(f=cmd_init)
    s = sub.add_parser("stats", help="median and robust noise of values"); s.add_argument("values", nargs="+"); s.set_defaults(f=cmd_stats)
    s = sub.add_parser("recipe-hash", help="stable hash of a recipe JSON"); s.add_argument("file"); s.set_defaults(f=cmd_recipe_hash)
    s = sub.add_parser("baseline", help="set or show the baseline")
    s.add_argument("action", choices=["set", "show"]); s.add_argument("--run"); s.add_argument("--allow-noisy", action="store_true")
    s.add_argument("--rebaseline", action="store_true"); s.add_argument("--reason"); s.set_defaults(f=cmd_baseline)
    s = sub.add_parser("capture", help="run a recipe and write a run capture (identical before/after)")
    s.add_argument("--recipe", required=True); s.add_argument("--out", required=True); s.add_argument("--label", default=None)
    s.set_defaults(f=cmd_capture)
    s = sub.add_parser("rank", help="Amdahl ranking of a time breakdown"); s.add_argument("breakdown"); s.set_defaults(f=cmd_rank)
    s = sub.add_parser("contract", help="validate a contract or get the next iteration number")
    s.add_argument("action", choices=["check", "next"]); s.add_argument("file", nargs="?"); s.set_defaults(f=cmd_contract)
    s = sub.add_parser("verdict", help="judge before/after runs against a contract and record it")
    s.add_argument("--contract", required=True); s.add_argument("--before", required=True); s.add_argument("--after", required=True)
    s.add_argument("--rerun", action="store_true", help="second judgment after a 'suspicious' verdict"); s.set_defaults(f=cmd_verdict)
    s = sub.add_parser("stop-check", help="evaluate the six stop rules (exit 3 with --exit-code when the mission should stop)")
    s.add_argument("--exit-code", action="store_true"); s.set_defaults(f=cmd_stop_check)
    s = sub.add_parser("confirm", help="record a confirming run of the baseline recipe (needed for target_met)")
    s.add_argument("--run", required=True); s.set_defaults(f=cmd_confirm)
    s = sub.add_parser("escalate", help="record an escalation")
    s.add_argument("--type", required=True, choices=["guard_conflict", "ideas_exhausted", "budget", "other"])
    s.add_argument("--bottleneck", default=None); s.add_argument("--note", required=True); s.set_defaults(f=cmd_escalate)
    s = sub.add_parser("approve", help="HUMAN ONLY: approve live command prefixes for an iteration")
    s.add_argument("--iteration", type=int, required=True); s.add_argument("--command", action="append", required=True)
    s.add_argument("--by", required=True); s.add_argument("--rollback", required=True); s.set_defaults(f=cmd_approve)
    s = sub.add_parser("check-live", help="classify a shell command and say whether it may run"); s.add_argument("command"); s.set_defaults(f=cmd_check_live)
    s = sub.add_parser("status", help="mission summary"); s.set_defaults(f=cmd_status)

    a = p.parse_args(argv)
    m = Mission(Path(a.perf_dir) if a.perf_dir else None)
    if a.cmd not in ("init", "stats", "recipe-hash", "check-live", "status") and not m.exists():
        sys.exit(f"perfctl: no mission at {m.root}; run `perfctl.py init` first")
    a.f(a, m)


if __name__ == "__main__":
    main()
