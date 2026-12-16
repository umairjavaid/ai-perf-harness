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
from aiperf.state import Mission, append_jsonl, now_iso, read_json, stable_hash, write_json  # noqa: E402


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
    out({"recipe_hash": stable_hash(d)}, True)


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
    s = stats.summarize(run["outcome"]["values"])
    if len(run["outcome"]["values"]) < 3:
        sys.exit("perfctl: a baseline needs at least 3 trials")
    if s["noise_pct"] > th["max_noise_pct"] and not a.allow_noisy:
        sys.exit(f"perfctl: refused: noise {s['noise_pct']:.2f}% exceeds max_noise_pct {th['max_noise_pct']}%. "
                 "Pin clocks and nodes, add warm-up or trials, then measure again.")
    if m.baseline() and not a.rebaseline:
        sys.exit("perfctl: a baseline already exists and only moves by an accepted verdict (ratchet). "
                 "Use --rebaseline --reason '...' only when the environment changed (new driver, hardware, model).")
    if a.rebaseline and not a.reason:
        sys.exit("perfctl: --rebaseline needs --reason")
    slo = mission.get("slo") or {}
    base = {"metric": run["outcome"]["metric"], "direction": slo.get("direction", "lower"), "unit": run["outcome"].get("unit"),
            "values": run["outcome"]["values"], "median": s["median"], "noise_pct": s["noise_pct"],
            "recipe_hash": run["recipe_hash"], "source_run": a.run, "iteration": 0, "set_at": now_iso(),
            "reason": a.reason or "initial baseline"}
    write_json(m.baseline_path, base)
    append_jsonl(m.baselines_history_path, base)
    out(base, a.json)


def cmd_rank(a, m):
    bd = load(a.breakdown)
    ranked = stoprules.rank(bd)
    th = m.mission()["thresholds"]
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
    before, after = load(a.before), load(a.after)
    for name, run in (("before", before), ("after", after)):
        e = _validate_run(run)
        if e:
            sys.exit(f"perfctl: {name} run invalid: " + "; ".join(e))
    res = V.judge(c, before, after, m.mission()["thresholds"], rerun=a.rerun)
    res = V.record(m, c, before, after, res, a.before, a.after)
    out(res, True)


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
    s = sub.add_parser("rank", help="Amdahl ranking of a time breakdown"); s.add_argument("breakdown"); s.set_defaults(f=cmd_rank)
    s = sub.add_parser("contract", help="validate a contract or get the next iteration number")
    s.add_argument("action", choices=["check", "next"]); s.add_argument("file", nargs="?"); s.set_defaults(f=cmd_contract)
    s = sub.add_parser("verdict", help="judge before/after runs against a contract and record it")
    s.add_argument("--contract", required=True); s.add_argument("--before", required=True); s.add_argument("--after", required=True)
    s.add_argument("--rerun", action="store_true", help="second judgment after a 'suspicious' verdict"); s.set_defaults(f=cmd_verdict)
    s = sub.add_parser("stop-check", help="evaluate the six stop rules"); s.add_argument("--exit-code", action="store_true"); s.set_defaults(f=cmd_stop_check)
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
