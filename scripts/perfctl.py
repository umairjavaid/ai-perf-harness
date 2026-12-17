#!/usr/bin/env python3
"""perfctl: the deterministic half of the AI performance harness.

Agents reason; perfctl keeps score. It owns the mission state in .perf/, validates experiment
contracts, computes verdicts from the before/after protocol, ratchets the baseline, keeps the
iteration and tried-change ledgers, and evaluates the seven stop rules.

Run `perfctl.py -h` or `perfctl.py <command> -h`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiperf import contract as C  # noqa: E402
from aiperf import failures, guard, hwprobe, livecheck, memory, metrics, nextstep, preflight, stats, stoprules  # noqa: E402
from aiperf import verdict as V  # noqa: E402
from aiperf.state import confirmed_hash, Mission, append_jsonl, loosened, now_iso, read_json, recipe_hash, run_digest, write_json  # noqa: E402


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
    out(f"initialized {m.root} (mission status: draft). Next: fill mission.json with the SLO, guards and budget, "
        f"then the user confirms it with `perfctl confirm-slo --by <name>`.", a.json)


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
        sys.exit("perfctl: refused: " + _unconfirmed(mission) + " Requirements come before measurement.")
    if not preflight.inventory_path(m).exists():
        sys.exit("perfctl: refused: no hardware inventory. Run `perfctl inventory` before measuring (study the machine first).")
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


def _after_iteration(path: str) -> int | None:
    """Iteration number of an after run (runs/NNN-after*.json), else None."""
    got = re.match(r"(\d+)-after", Path(path).name)
    return int(got.group(1)) if got else None


def _integrity(m: Mission, c: dict, runs: dict[str, tuple[str, dict]]) -> tuple[str | None, list[str]]:
    """Compare runs and contract with what `perfctl capture` logged. Returns (void reason, warnings)."""
    caps, warnings = m.captures(), []
    for name, (path, run) in runs.items():
        logged = [x for x in caps if x.get("run") == str(Path(path).resolve())]
        if not logged:
            warnings.append(f"{name} run was not produced by `perfctl capture`, so its timings cannot be traced to a command")
        elif logged[-1]["digest"] != run_digest(run):
            return f"{name} run's timings or recipe hash differ from what perfctl captured: capture it again", warnings
    now = C.judging_hash(c)
    if any(x.get("judging_hash") not in (None, now) for x in caps if x.get("iteration") == int(c["iteration"])):
        return ("the contract's change, predictions, guards or bar were edited after an after run was captured: "
                "the bar is fixed before the result is known. Open a new iteration"), warnings
    return None, warnings


def _merge_telemetry(rows: list) -> dict | None:
    rows = [r for r in rows if r]
    if not rows:
        return None
    n = sum(r["samples"] for r in rows) or 1
    utils = [r for r in rows if r.get("gpu_util_mean_pct") is not None]
    temps = [r["gpu_temp_peak_c"] for r in rows if r.get("gpu_temp_peak_c") is not None]
    return {"gpu_index": rows[0]["gpu_index"], "samples": sum(r["samples"] for r in rows),
            "gpu_util_mean_pct": round(sum(r["gpu_util_mean_pct"] * r["samples"] for r in utils) / n, 1) if utils else None,
            "gpu_temp_peak_c": max(temps) if temps else None,
            "gpu_memory_growth_gb": max(r["gpu_memory_growth_gb"] for r in rows),
            "job_seen_on_gpu": all(r["job_seen_on_gpu"] for r in rows),
            "thermal_throttle_likely": any(r["thermal_throttle_likely"] for r in rows)}


def _telemetry_void(runs: dict) -> tuple[str | None, list[str]]:
    """A GPU run that never used the GPU, or a pair where only one side ran hot, is not a fair before/after."""
    warnings, tel = [], {}
    for name, (_, run) in runs.items():
        t = tel[name] = run.get("telemetry") or {}
        if run.get("device") == "gpu" and t and t.get("samples", 0) >= 3 and t.get("job_seen_on_gpu") is False:
            return (f"{name} run was declared a GPU run but the job was never seen on the GPU (no process on it, no memory "
                    "taken): it most likely fell back to CPU. Fix the environment (CUDA build, device flag) and capture again"), warnings
        if run.get("device") == "gpu" and not t:
            warnings.append(f"{name} run has no GPU telemetry, so a silent CPU fallback or thermal throttling cannot be ruled out")
    hot = {n: bool(t.get("thermal_throttle_likely")) for n, t in tel.items()}
    if len(set(hot.values())) > 1:
        side = next(n for n, h in hot.items() if h)
        return (f"only the {side} run was thermally throttled (GPU at or above {guard.GPU_THROTTLE_C} C), so the two runs did not "
                "have the same clocks. Let the machine cool and capture both again"), warnings
    if all(hot.values()) and hot:
        warnings.append("both runs ran hot enough to throttle; the result holds for a throttled machine only")
    return None, warnings


def _budget_env(pf: dict) -> dict:
    """What the job may use, for workloads that size themselves (vLLM --gpu-memory-utilization, KV cache, threads)."""
    b, env = pf["budget"], {}
    env["AIPERF_MEMORY_CAP_GB"] = str(b["memory_cap_gb"])
    if pf.get("vram"):
        env["AIPERF_VRAM_BUDGET_GB"] = str(pf["vram"]["vram_cap_gb"])
        env["AIPERF_GPU_MEMORY_FRACTION"] = str(pf["vram"]["fraction"])
    return env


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
    pf = preflight.check(m, recipe, recipe_path)
    for w in pf["warnings"]:
        print(f"perfctl: preflight warning: {w}", file=sys.stderr)
    if not pf["ok"]:
        sys.exit("perfctl: preflight refused to run this recipe:\n  - " + "\n  - ".join(pf["failures"]))
    env.update(_budget_env(pf))
    values, guards, mech, lines, reports = [], {}, {}, 0, []
    t0 = time.time()
    for _ in range(int(recipe.get("repeat", 1))):
        try:
            g = guard.run(cmd, pf["budget"], cwd=cwd, env=env, timeout=recipe.get("timeout_s"))
        except guard.GuardRefused as e:
            sys.exit(f"perfctl: the resource guard refused this command: {e}")
        reports.append(g["guard"])
        if g["guard"]["killed"]:
            sys.exit(f"perfctl: the resource guard stopped the job to protect the machine: {g['guard']['reason']}. "
                     f"Peak job memory {g['guard']['peak_rss_gb']} GB, cap {g['guard']['memory_cap_gb']} GB. "
                     "Shrink the job (model, cache, batch) or raise limits.memory_gb if the machine truly has room.")
        if g["returncode"] != 0:
            sys.exit(f"perfctl: recipe command failed ({g['returncode']}):\n{g['stderr'][-2000:]}")
        for line in g["stdout"].splitlines():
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
           "label": a.label, "captured_at": now_iso(), "device": pf["device"], "accelerator": pf["accelerator"],
           "guard": {"peak_rss_gb": max(r["peak_rss_gb"] for r in reports), "memory_cap_gb": reports[0]["memory_cap_gb"],
                     "peak_gpu_used_gb": max((r.get("peak_gpu_used_gb") or 0) for r in reports) or None,
                     "cpus": reports[0]["cpus"], "cgroup": reports[0]["cgroup"]},
           "telemetry": _merge_telemetry([r.get("telemetry") for r in reports])}
    if not values:
        sys.exit(f"perfctl: no JSON lines with key '{okey}' in the command's output")
    write_json(Path(a.out), run)
    n = _after_iteration(a.out)
    contract = read_json(m.contract_path(n)) if n is not None else None
    append_jsonl(m.captures_path, {"run": str(Path(a.out).resolve()), "digest": run_digest(run), "iteration": n, "gpu_hours": run["gpu_hours"],
                                   "judging_hash": C.judging_hash(contract) if contract else None, "at": now_iso()})
    out({"out": a.out, "recipe_hash": rh, "guard": run["guard"], **stats.summarize(values), "guards": run["guards"], "mechanism": run["mechanism"]}, True)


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
    errs = C.validate(c) or C.mission_guards(c, m)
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
    th = m.mission()["thresholds"]
    runs = {"before": (a.before, before), "after": (a.after, after)}
    void, warnings = _integrity(m, c, runs)
    tvoid, twarn = _telemetry_void(runs)
    void, warnings = void or tvoid, warnings + twarn
    res = {"verdict": "void", "reason": void} if void else V.judge(c, before, after, th, rerun=a.rerun, baseline=m.baseline())
    if loosened(th):
        warnings.append("mission thresholds are looser than the defaults: " + "; ".join(loosened(th)))
    res["warnings"] = (res.get("warnings") or []) + warnings
    res["traced"] = not void and not any("not produced by" in w for w in warnings)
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
    digest = run_digest(run)
    if digest == run_digest({"recipe_hash": base.get("recipe_hash"), "outcome": base}) or digest in {c.get("digest") for c in m.confirmations()}:
        sys.exit("perfctl: refused: this is the run that set the baseline, or one already used to confirm it. Capture a fresh run")
    need = int(m.mission()["thresholds"]["min_trials"])
    if len(run["outcome"]["values"]) < need:
        sys.exit(f"perfctl: refused: a confirming run needs at least min_trials={need} trials")
    s = stats.summarize(run["outcome"]["values"])
    slo = m.mission().get("slo") or {}
    t = slo.get("target")
    meets = None if t is None else (s["median"] <= t if slo.get("direction", "lower") == "lower" else s["median"] >= t)
    row = {"run": a.run, "median": s["median"], "noise_pct": s["noise_pct"], "baseline_iteration": base.get("iteration"),
           "meets_target": meets, "digest": digest, "at": now_iso()}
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


def cmd_regressed(a, m: Mission):
    """Mark an accepted change as later found bad: the only way a false accept becomes visible."""
    row = next((r for r in m.ledger() if int(r["iteration"]) == a.iteration), None)
    if not row or row["verdict"] != "accept":
        sys.exit(f"perfctl: iteration {a.iteration} is not an accepted change")
    if any(int(r["iteration"]) == a.iteration for r in m.regressions()):
        sys.exit(f"perfctl: iteration {a.iteration} is already marked as regressed")
    rec = {"iteration": a.iteration, "change_key": row["change_key"], "note": a.note, "at": now_iso()}
    append_jsonl(m.regressions_path, rec)
    out(rec, True)


def cmd_metrics(a, m: Mission):
    d = metrics.compute(m)
    out(d if a.json else metrics.render(d), a.json)


def cmd_memory(a, m: Mission):
    if a.action == "promote":
        if not m.exists():
            sys.exit(f"perfctl: no mission at {m.root}")
        res = memory.promote(m, a.include_untraced)
    elif a.action == "forget":
        if not a.mission:
            sys.exit("perfctl: memory forget needs --mission ID (promote prints it)")
        res = memory.forget(a.mission)
    else:
        if not a.query and not a.regime:
            sys.exit("perfctl: memory search needs words or --regime")
        inv = m.inventory()
        ctx = {k: inv.get(k) for k in ("hardware", "driver", "cuda", "nccl", "framework", "engine", "model", "workload") if inv.get(k)}
        res = {"matches": memory.search(" ".join(a.query), a.regime, ctx, a.limit),
               "note": "priors from past missions, not evidence: each idea still needs its own contract and verdict"}
    out(res, True)


def cmd_next(a, m: Mission):
    out(nextstep.decide(m), True)


def cmd_failures(a, m: Mission):
    roots = [m.root] + [Path(p) for p in a.also or []]
    missing = [str(r) for r in roots if not Mission(r).exists()]
    if missing:
        sys.exit(f"perfctl: no mission at {', '.join(missing)}")
    unique = {r.resolve(): Mission(r) for r in roots}
    out(failures.mine(list(unique.values()), a.min_count), True)


def _unconfirmed(mission: dict) -> str:
    if mission.get("confirmation_stale"):
        return ("the SLO, guards, budget or thresholds changed after the user confirmed them. Show the user the change and ask "
                "them to run `perfctl confirm-slo --by <name>` again.")
    return "the user has not confirmed the SLO yet. Show it to them and ask them to run `perfctl confirm-slo --by <name>`."


def _switch(m: Mission, **changes) -> dict:
    sw = m.switches()
    sw.update(changes)
    write_json(m.switches_path, sw)
    return sw


def cmd_confirm_slo(a, m: Mission):
    raw = read_json(m.mission_path)
    if raw is None:
        sys.exit("perfctl: no mission yet. Run `perfctl init` and fill mission.json first.")
    slo = raw.get("slo") or {}
    if not slo.get("outcome_metric") or (slo.get("target") is None and slo.get("target_ratio_to_baseline") is None):
        sys.exit("perfctl: refused: a confirmed SLO needs slo.outcome_metric and slo.target (or slo.target_ratio_to_baseline)")
    if a.revoke:
        _switch(m, slo_confirmed=None)
        out("SLO confirmation withdrawn; the mission is a draft again.", a.json)
        return
    row = {"by": a.by, "at": now_iso(), "hash": confirmed_hash(raw), "slo": slo, "guards": raw.get("guards") or [],
           "budget": raw.get("budget") or {}}
    _switch(m, slo_confirmed=row)
    if raw.get("status") in (None, "draft", "paused"):
        raw["status"] = "active"
    raw.pop("confirmed_by_user", None)
    write_json(m.mission_path, raw)
    out(row, True)


def cmd_sandbox(a, m: Mission):
    sb = dict(m.switches().get("sandbox") or {"host": False, "kube_contexts": []})
    if a.host:
        sb["host"] = a.host == "on"
    for c in a.kube_context or []:
        if c not in sb["kube_contexts"]:
            sb["kube_contexts"].append(c)
    if a.clear:
        sb = {"host": False, "kube_contexts": []}
    sb.update(by=a.by, at=now_iso())
    _switch(m, sandbox=sb)
    out(sb, True)


def cmd_pause(a, m: Mission):
    on = a.cmd == "pause"
    _switch(m, paused=on, paused_by=a.by, paused_at=now_iso())
    out("mission paused: the contract gate on edits is off until `perfctl resume`." if on else "mission resumed.", a.json)


def cmd_roster(a, m: Mission):
    from aiperf import roster
    res = roster.applicable(m)
    if a.json or not a.applicable:
        out(res if a.applicable else roster.load(), True)
        return
    f = res["facts"]
    print(f"machine and task: {f['gpus']} GPU(s), {f['nodes']} node(s), has {', '.join(f['has']) or 'nothing special'}, "
          f"task {f['task'] or 'not set'}")
    print("applicable: " + ", ".join(x["id"] for x in res["applicable"]))
    for x in res["excluded"]:
        print(f"not here: {x['id']} ({x['why_not']})")


def cmd_approve(a, m: Mission):
    n = a.iteration
    path = m.root / "approvals" / f"{n:03d}.json"
    row = {"iteration": n, "command_prefixes": a.command, "approved_by": a.by, "rollback": a.rollback,
           "approved_at": now_iso(), "revoked": False}
    write_json(path, row)
    out(row, True)


def cmd_inventory(a, m: Mission):
    inv = hwprobe.probe()
    write_json(preflight.inventory_path(m), inv)  # the mission's file, or ~/.aiperf/inventory when there is no mission
    if a.json:
        out(inv, True)
    else:
        print("\n".join(hwprobe.summary_lines(inv)))
        print(f"\nwritten: {preflight.inventory_path(m)}")
    if any(f["severity"] == "block" for f in inv["findings"]):
        sys.exit(4)


def cmd_preflight(a, m: Mission):
    r = preflight.check(m, load(a.recipe), Path(a.recipe))
    if a.json:
        out(r, True)
    else:
        b = r["budget"]
        print(f"budget: {b['memory_cap_gb']} GB RAM cap ({b['reserve_gb']} GB reserved), {b['cpu_count']} CPUs "
              f"(reserved {b['reserved_cpus'] or 'none'}), desktop={b['desktop']}, device={r['device']}, accelerator={r['accelerator']}")
        for f in r["failures"]:
            print(f"FAIL  {f}")
        for w in r["warnings"]:
            print(f"warn  {w}")
        print("preflight: OK" if r["ok"] else "preflight: REFUSED")
    if not r["ok"]:
        sys.exit(4)


def cmd_guard(a, m):
    """Run one heavy command under the same checks and limits as a recipe: inventory, preflight, then the guard."""
    import os
    cmd = a.cmd_args[1:] if a.cmd_args[:1] == ["--"] else a.cmd_args
    if not cmd:
        sys.exit("perfctl guard: give the command after --")
    if a.memory_gb is None:
        sys.exit("perfctl guard: --memory-gb (expected peak RAM of the job) is required")
    if a.device is None:
        sys.exit("perfctl guard: --device gpu|cpu is required (decided from `perfctl inventory`, never assumed)")
    limits = {"memory_gb": a.memory_gb, "cpus": a.cpus}
    if a.vram_gb is not None:
        limits["vram_gb"] = a.vram_gb
    if a.disk_gb is not None:
        limits["disk_gb"] = a.disk_gb
    pf = preflight.check(m, {"device": a.device, "limits": limits, "ports": a.port or [], "command": cmd})
    for w in pf["warnings"]:
        print(f"perfctl guard: warning: {w}", file=sys.stderr)
    if not pf["ok"]:
        sys.exit("perfctl guard: refused:\n  - " + "\n  - ".join(pf["failures"]))
    b = pf["budget"]
    print(f"perfctl guard: cap {b['memory_cap_gb']} GB RAM, CPUs {b['cpus']}, cgroup={guard.cgroup_available()}"
          + (f", GPU memory budget {pf['vram']['vram_cap_gb']} GB" if pf.get("vram") else ""), file=sys.stderr)
    try:
        g = guard.run(cmd, b, env=dict(os.environ, **_budget_env(pf)), timeout=a.timeout, stdout=None, stderr=None)
    except guard.GuardRefused as e:
        sys.exit(f"perfctl guard: refused: {e}")
    print("perfctl guard: " + json.dumps(g["guard"]), file=sys.stderr)
    sys.exit(g["returncode"] if not g["guard"]["killed"] else 137)


def cmd_session(a, m):
    """Start Claude Code (or any command) inside one memory-capped cgroup, so everything it launches is capped."""
    import os
    cmd = a.cmd_args[1:] if a.cmd_args[:1] == ["--"] else a.cmd_args
    cmd = cmd or ["claude"]
    inv = read_json(preflight.inventory_path(m))
    b = guard.budget(inv, a.memory_gb, None)
    if not guard.cgroup_available():
        sys.exit("perfctl session: `systemd-run --user --scope` does not work here, so the session cannot be capped. "
                 "Start the command directly; the per-job guard still applies.")
    if b["memory_cap_gb"] < 2:
        sys.exit(f"perfctl session: only {b['memory_cap_gb']} GB can be used safely right now; free memory first")
    cap = int(b["memory_cap_gb"] * 1024)
    os.environ["AIPERF_SESSION_SCOPE"] = "1"
    print(f"perfctl session: everything started from this session shares a {b['memory_cap_gb']} GB memory cap, no swap "
          f"({b['reserve_gb']} GB stays free for the OS{' and desktop' if b['desktop'] else ''})", file=sys.stderr)
    os.execvp("systemd-run", ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={cap}M", "-p", f"MemoryHigh={int(cap * 0.9)}M",
                              "-p", "MemorySwapMax=0", "--", *cmd])


def cmd_approve_fallback(a, m: Mission):
    path = m.root / "approvals" / f"fallback-{a.to}.json"
    row = {"fallback_to": a.to, "approved_by": a.by, "reason": a.reason, "approved_at": now_iso(), "revoked": False}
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
    lines = [f"AI-perf mission: {mi.get('title')} [{mi.get('status')}]" + ("" if mi.get("confirmed_by_user") else " (SLO CHANGED SINCE CONFIRMATION)" if mi.get("confirmation_stale") else " (SLO NOT CONFIRMED)"),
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
    if loosened(mi["thresholds"]):
        lines.append("note: thresholds looser than the defaults: " + "; ".join(loosened(mi["thresholds"])))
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
    s = sub.add_parser("stop-check", help="evaluate the seven stop rules (exit 3 with --exit-code when the mission should stop)")
    s.add_argument("--exit-code", action="store_true"); s.set_defaults(f=cmd_stop_check)
    s = sub.add_parser("confirm", help="record a confirming run of the baseline recipe (needed for target_met)")
    s.add_argument("--run", required=True); s.set_defaults(f=cmd_confirm)
    s = sub.add_parser("escalate", help="record an escalation")
    s.add_argument("--type", required=True, choices=["guard_conflict", "ideas_exhausted", "budget", "other"])
    s.add_argument("--bottleneck", default=None); s.add_argument("--note", required=True); s.set_defaults(f=cmd_escalate)
    s = sub.add_parser("approve", help="HUMAN ONLY: approve live command prefixes for an iteration")
    s.add_argument("--iteration", type=int, required=True); s.add_argument("--command", action="append", required=True)
    s.add_argument("--by", required=True); s.add_argument("--rollback", required=True); s.set_defaults(f=cmd_approve)
    s = sub.add_parser("confirm-slo", help="HUMAN ONLY: confirm the SLO, guards, budget and thresholds in mission.json and activate the mission")
    s.add_argument("--by", required=True); s.add_argument("--revoke", action="store_true"); s.set_defaults(f=cmd_confirm_slo)
    s = sub.add_parser("sandbox", help="HUMAN ONLY: mark this host or a kube context as a sandbox where live changes may run")
    s.add_argument("--host", choices=["on", "off"]); s.add_argument("--kube-context", action="append"); s.add_argument("--clear", action="store_true")
    s.add_argument("--by", required=True); s.set_defaults(f=cmd_sandbox)
    for name in ("pause", "resume"):
        s = sub.add_parser(name, help="HUMAN ONLY: turn the contract gate on edits off (pause) or back on (resume)")
        s.add_argument("--by", default="user"); s.set_defaults(f=cmd_pause)
    s = sub.add_parser("roster", help="the agent roster; --applicable filters it by the hardware inventory and the task")
    s.add_argument("--applicable", action="store_true"); s.set_defaults(f=cmd_roster)
    s = sub.add_parser("inventory", help="probe hardware/OS/drivers and write .perf/inventory/hardware.json (exit 4 on a blocking finding)")
    s.set_defaults(f=cmd_inventory)
    s = sub.add_parser("preflight", help="list failure points for a recipe before it runs (exit 4 if refused)")
    s.add_argument("--recipe", required=True); s.set_defaults(f=cmd_preflight)
    s = sub.add_parser("guard", help="run a heavy command under preflight and the resource guard: perfctl guard --memory-gb N --device gpu|cpu [--vram-gb V] -- cmd ...")
    s.add_argument("--memory-gb", type=float); s.add_argument("--cpus", type=int); s.add_argument("--timeout", type=float)
    s.add_argument("--device", choices=["gpu", "cpu"]); s.add_argument("--vram-gb", type=float); s.add_argument("--disk-gb", type=float)
    s.add_argument("--port", type=int, action="append")
    s.add_argument("cmd_args", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_guard)
    s = sub.add_parser("session", help="start Claude Code inside one memory-capped cgroup: perfctl session -- claude ...")
    s.add_argument("--memory-gb", type=float, help="lower the cap below the safe budget")
    s.add_argument("cmd_args", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_session)
    s = sub.add_parser("approve-fallback", help="HUMAN ONLY: allow running on CPU although a GPU is present but unusable")
    s.add_argument("--to", choices=["cpu"], default="cpu"); s.add_argument("--by", required=True); s.add_argument("--reason", required=True)
    s.set_defaults(f=cmd_approve_fallback)
    s = sub.add_parser("check-live", help="classify a shell command and say whether it may run"); s.add_argument("command"); s.set_defaults(f=cmd_check_live)
    s = sub.add_parser("metrics", help="how well the harness is doing: accept, hit, recovery and false-accept rates, prediction bias, cost")
    s.set_defaults(f=cmd_metrics)
    s = sub.add_parser("regressed", help="mark an accepted change that was later found to be a regression (a false accept)")
    s.add_argument("--iteration", type=int, required=True); s.add_argument("--note", required=True); s.set_defaults(f=cmd_regressed)
    s = sub.add_parser("memory", help="experience shared across missions (judged results only)")
    s.add_argument("action", choices=["search", "promote", "forget"]); s.add_argument("query", nargs="*")
    s.add_argument("--regime", choices=sorted(C.REGIMES)); s.add_argument("--limit", type=int, default=5)
    s.add_argument("--include-untraced", action="store_true", help="also store results whose runs did not come from perfctl capture")
    s.add_argument("--mission", help="mission id to forget"); s.set_defaults(f=cmd_memory)
    s = sub.add_parser("next", help="the next step of the loop, why, and how many agents it deserves"); s.set_defaults(f=cmd_next)
    s = sub.add_parser("failures", help="recurring failures across missions, with evidence and where to look")
    s.add_argument("--also", nargs="+", metavar="PERF_DIR", help="more .perf directories to learn from")
    s.add_argument("--min-count", type=int, default=3, help="how often a failure must recur to be reported"); s.set_defaults(f=cmd_failures)
    s = sub.add_parser("status", help="mission summary"); s.set_defaults(f=cmd_status)

    a = p.parse_args(argv)
    m = Mission(Path(a.perf_dir) if a.perf_dir else None)
    if a.cmd not in ("init", "stats", "recipe-hash", "check-live", "status", "inventory", "guard", "session", "memory", "roster") and not m.exists():
        sys.exit(f"perfctl: no mission at {m.root}; run `perfctl.py init` first")
    a.f(a, m)


if __name__ == "__main__":
    main()
