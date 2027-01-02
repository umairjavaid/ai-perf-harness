#!/usr/bin/env python3
"""perfctl: the deterministic half of the AI performance harness.

Agents reason; perfctl keeps score. It owns the mission state in .perf/, validates experiment
contracts, computes verdicts from the before/after protocol, ratchets the baseline, keeps the
iteration and tried-change ledgers, and evaluates the seven stop rules.

Run `perfctl.py -h` or `perfctl.py <command> -h`.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import json
import os
import re
import shlex
import shutil
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiperf import __version__  # noqa: E402
from aiperf import contract as C  # noqa: E402
from aiperf import attended, doubts, failures, fields, flags, gpuwatch, guard, hwprobe, integrity, jobenv, journal, light, livecheck, memory, metrics, nextstep, nudge, outputs, preflight, proof, provenance, redact, snapshot, stats, stoprules, tools, trace, window  # noqa: E402
from aiperf import verdict as V  # noqa: E402
from aiperf.state import confirmed_hash, Damaged, Mission, append_jsonl, goal_problems, keep_out_of_git, loosened, now_iso, read_json, read_jsonl, recipe_hash, run_digest, stable_hash, write_json  # noqa: E402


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


QUICK_DELEGATIONS = ["diagnosis", "optimization-planner", "verification"]


def _profile_missing(m: Mission, c: dict) -> str | None:
    """Why this iteration has no measured profile behind it, or None. Every mode profiles; quick mode only merges roles."""
    from aiperf import stoprules
    n = int(c["iteration"])
    if c.get("change_type") == "correctness":
        f = c.get("evidence_file")
        if f and stoprules.evidence_path({"evidence_file": f}, m.root):
            return None
        return ("a correctness fix must cite evidence_file: an existing file that shows the defect (a log, a transcript, "
                "a failing output)")
    bd = read_json(m.root / "breakdowns" / f"{n:03d}.json") or read_json(m.root / "breakdowns" / f"{n}.json")
    if not bd or not bd.get("items"):
        return (f"no profile for iteration {n}: write .perf/breakdowns/{n:03d}.json from a profile of the current deployment "
                "under the recipe's load before judging a change (the change must target a measured share). "
                "Every mode profiles; a missing profiler is set up with `perfctl tools --install`.")
    bad = [i.get("name", "?") for i in bd["items"] if not i.get("source_tool") or not stoprules.evidence_path(i, m.root)]
    if bad:
        return f"breakdown {n:03d} has shares with no measuring tool or evidence file: {', '.join(bad)}"
    if not any(stoprules.profiler_of(i) for i in bd["items"]):
        return (f"breakdown {n:03d} was not measured by a profiler (source_tool one of {', '.join(stoprules.PROFILE_SOURCES)}): "
                "benchmark timings and arithmetic say how fast, not where the time goes. Profile the deployment under the "
                "recipe's load (for vLLM: its torch profiler, VLLM_TORCH_PROFILER_DIR); `perfctl tools --install` sets up "
                "missing profilers without sudo")
    target = (c.get("bottleneck") or {}).get("name") if isinstance(c.get("bottleneck"), dict) else c.get("bottleneck")
    hit = next((i for i in bd["items"] if i.get("name") == target), None)
    if hit and not stoprules.profiler_of(hit):
        return f"the targeted share '{target}' in breakdown {n:03d} comes from {hit.get('source_tool')}, not a profiler"
    target = (c.get("bottleneck") or {}).get("name") if isinstance(c.get("bottleneck"), dict) else c.get("bottleneck")
    if target and target not in {i.get("name") for i in bd["items"]}:
        return (f"the contract targets '{target}', which is not a measured share in breakdown {n:03d}. Its shares are named: "
                + ", ".join(f"'{i.get('name')}'" for i in bd["items"][:8]))
    from aiperf import evidence
    errs = evidence.problems(m.root, c, bd, _parked(m))
    return "; ".join(errs) if errs else None


def _parked(m: Mission) -> list:
    return stoprules.parked_bottlenecks(m.tried(), m.context_hash(), m.mission()["thresholds"])


def cmd_init(a, m: Mission):
    from aiperf import doctor
    trace.replaced(m)
    past = m.archive()
    fresh = not m.exists()
    m.init(a.title)
    mode = a.mode
    if mode == "auto":
        inv = read_json(preflight.inventory_path(m))
        if inv is None:  # study the machine first: fast and observe-only
            inv = hwprobe.probe()
            write_json(preflight.inventory_path(m), inv)
        mode = "light" if doctor.small(inv) else "full"
    if fresh:
        raw = read_json(m.mission_path)
        raw["mode"] = mode
        if mode == "quick":
            raw["thresholds"]["required_delegations"] = list(QUICK_DELEGATIONS)
        write_json(m.mission_path, raw)
    kept = f"The finished mission is kept in {past}. " if past else ""
    if not fresh:
        mi = m.mission()
        out(f"{m.root} already holds a mission, {mi.get('title')!r} (status: {mi.get('status')}): nothing was changed. Run `perfctl next` to continue it.", a.json)
        return
    out(f"{kept}initialized {m.root} (mission status: draft, mode: {mode}). "
        + ("Quick mode: one GPU or none on one machine, so `diagnosis` profiles, confirms and proposes in one call; the planner and "
           "verification stay separate. Quick mode still profiles: no verdict without a measured profile. " if mode == "quick" else
           "Light mode: work freely; perfctl times each version, compares its answer and keeps the best. `perfctl start` sets the goal and recipe in one command. "
           if mode == "light" else "Full mode: the whole team. ")
        + "Next: fill mission.json with the SLO, guards and budget, then the user confirms it with `perfctl confirm-slo --by <name>`.",
        a.json)


def cmd_stats(a, m):
    values = a.values
    try:
        if len(values) == 1 and Path(values[0]).is_file():
            values = read_json(Path(values[0]))["outcome"]["values"]
        out(stats.summarize([float(x) for x in values]), True)
    except (ValueError, KeyError, TypeError):
        sys.exit("perfctl stats: give the numbers (`perfctl stats 1.2 1.3 1.1`), or one run file from .perf/runs/")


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
                 "Ways forward, in order: (1) more trials in the recipe (the median is robust to outliers) and warm-up, "
                 "then capture again; (2) pin the work to fixed cores (taskset) and clocks, and keep other jobs off the "
                 "machine; (3) if the noise cannot be removed (a shared machine, or the noise is the problem itself, such "
                 "as threads fighting over CPUs), set the baseline with --allow-noisy: verdicts then require effects "
                 "larger than twice this noise. Do not change the code before a baseline is set.")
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
            "boot_id": hwprobe.boot_id(),
            "set_at": now_iso(), "reason": a.reason or "initial baseline"}
    writes = [(m.baseline_path, base, False), (m.baselines_history_path, base, True)]
    ratio = slo.get("target_ratio_to_baseline")
    if slo.get("target") is None and isinstance(ratio, (int, float)) and not a.rebaseline:
        raw = read_json(m.mission_path)
        raw["slo"]["target"] = round(s["median"] * ratio, 6)
        writes.append((m.mission_path, raw, False))
    journal.commit(m.root, "setting the baseline", writes)
    if len(writes) > 2:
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
            copy_of = [x for x in caps if x.get("digest") == run_digest(run)]
            how = (f" It is a copy of the captured run {copy_of[-1].get('run')}: pass that file itself, or for the baseline use "
                   "`--before baseline --check-run <short fresh capture>`, which also rules out drift since then. Never copy run files."
                   if copy_of else " Capture it with `perfctl capture --recipe ... --out <file>` and pass that file.")
            warnings.append(f"{name} run was not produced by `perfctl capture`, so its timings cannot be traced to a command "
                            "and a reviewer cannot trust this verdict." + how)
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
    max_trial = max(r.get("samples", 0) for r in rows)
    long_rows = [r for r in rows if r.get("samples", 0) >= 3]
    utils = [r for r in rows if r.get("gpu_util_mean_pct") is not None]
    temps = [r["gpu_temp_peak_c"] for r in rows if r.get("gpu_temp_peak_c") is not None]
    powers = [r for r in rows if r.get("gpu_power_mean_w") is not None]
    return {"gpu_index": rows[0]["gpu_index"], "samples": sum(r["samples"] for r in rows),
            "max_trial_samples": max_trial,
            "gpu_util_mean_pct": round(sum(r["gpu_util_mean_pct"] * r["samples"] for r in utils) / n, 1) if utils else None,
            "gpu_temp_peak_c": max(temps) if temps else None,
            "gpu_power_mean_w": (round(sum(r["gpu_power_mean_w"] * r["samples"] for r in powers) / (sum(r["samples"] for r in powers) or 1), 2)
                                 if powers else None),
            "gpu_memory_growth_gb": max(r["gpu_memory_growth_gb"] for r in rows),
            "job_seen_on_gpu": all(r["job_seen_on_gpu"] for r in long_rows) if long_rows else any(r["job_seen_on_gpu"] for r in rows),
            "thermal_throttle_likely": any(r["thermal_throttle_likely"] for r in rows)}


def _telemetry_void(runs: dict, m: Mission | None = None) -> tuple[str | None, list[str]]:
    """A GPU run that never used the GPU, or a pair where only one side ran hot, is not a fair before/after."""
    warnings, tel = [], {}
    for name, (_, run) in runs.items():
        t = tel[name] = run.get("telemetry") or {}
        dev = run.get("device")
        label = "TPU" if dev == "tpu" else "GPU"
        # A program that only runs on a machine with a GPU is no fallback, unless the version before did use the GPU.
        plain = run.get("device_from") == "inventory" and not (name == "after" and ((runs.get("before") or ("", {}))[1].get("telemetry") or {}).get("job_seen_on_gpu"))
        per_trial = t.get("max_trial_samples", t.get("samples", 0))
        if dev in ("gpu", "tpu") and not plain and t and per_trial >= 3 and t.get("job_seen_on_gpu") is False:
            fix = "JAX or PyTorch/XLA build, libtpu, a device flag" if dev == "tpu" else "CUDA build, device flag"
            return (f"{name} run was declared a {label} run but the job was never seen on the {label} (no process on it, no memory "
                    f"taken): it most likely fell back to CPU. Fix the environment ({fix}) and capture again"), warnings
        if dev in ("gpu", "tpu") and not plain and per_trial < 3 and not t.get("job_seen_on_gpu"):
            warnings.append(f"{name} run has {'too little' if t else 'no'} {label} telemetry, so a silent CPU fallback or thermal throttling cannot be ruled out")
    fps = {n: run.get("cluster_fingerprint") for n, (_, run) in runs.items()}
    if len(set(fps.values())) > 1 and all(fps.values()):
        return ("the runs used different node sets or nodes that changed (driver, NIC, GPUs) between them, so they are not a fair "
                "before/after. Capture both on the same allocation"), warnings
    for name, (_, run) in runs.items():
        rk = run.get("ranks") or {}
        if rk.get("rank_spread_pct", 0) > 10:
            warnings.append(f"{name} run: the slowest rank ({rk.get('slowest_rank')}{', ' + str(rk['slowest_node']) if rk.get('slowest_node') else ''}) "
                            f"is {rk['rank_spread_pct']}% off the fastest: a straggler bounds the job")
    hot = {n: bool(t.get("thermal_throttle_likely")) for n, t in tel.items()}
    if len(set(hot.values())) > 1:
        side = next(n for n, h in hot.items() if h)
        return (f"only the {side} run was thermally throttled (GPU at or above {guard.GPU_THROTTLE_C} C), so the two runs did not "
                "have the same clocks. Let the machine cool and capture both again"), warnings
    if all(hot.values()) and hot:
        warnings.append("both runs ran hot enough to throttle; the result holds for a throttled machine only")
    apart = provenance.differences(*(provenance.read(m, run.get("provenance")) for _, run in runs.values())) if m else []
    if apart:
        warnings.append("the two runs did not have the same environment, so the gain may not come from the change alone: " + "; ".join(apart[:5]))
    return None, warnings + window.disturbed({name: run for name, (_, run) in runs.items()})


def _budget_env(pf: dict) -> dict:
    """What the job may use, for workloads that size themselves (vLLM --gpu-memory-utilization, KV cache, threads)."""
    b, env = pf["budget"], {}
    env["AIPERF_MEMORY_CAP_GB"] = str(b["memory_cap_gb"])
    if pf.get("vram"):
        env["AIPERF_VRAM_BUDGET_GB"] = str(pf["vram"]["vram_cap_gb"])
        env["AIPERF_GPU_MEMORY_FRACTION"] = str(pf["vram"]["fraction"])
    return env


def _said(g: dict) -> str:
    """The end of what a failed command wrote. Many programs give the reason on standard output."""
    tails = [f"{name}:\n{g[key].strip()[-2000:]}" for name, key in (("standard error", "stderr"), ("standard output", "stdout")) if (g.get(key) or "").strip()]
    return "\n".join(["", *tails]) if tails else "it printed nothing. Run it by hand to see why"


def _window(m: Mission, device: str | None, env: dict):
    """The machine, or the devices, for one measurement alone. Waits a while for another one to end, also one of another project."""
    inv = m.inventory() if m.exists() else {}
    platform = inv.get("platform")
    left = _call_seconds() - (time.monotonic() - STARTED)
    return window.alone(window.needs(device, platform, env, json.dumps(inv.get("edge" if platform == "edge-remote" else "cluster"), sort_keys=True)),
                        f"`perfctl {COMMAND}` in {m.root.resolve().parent.name}", min(window.LONGEST_WAIT_S, max(30, left)))


def do_capture(m: Mission, recipe_file: str, out_file: str, label: str | None = None, extra_env: dict | None = None, each=None,
               repeat: int | None = None, snap: bool = True, retry: bool = False) -> dict:
    """Run a recipe while nothing else is measured on the same hardware, and write a run capture. Returns the summary perfctl prints."""
    recipe = load(recipe_file)
    env = dict(jobenv.build(recipe), **{k: str(v) for k, v in (extra_env or {}).items()})
    with _window(m, recipe.get("device"), env) as alone:
        return _capture(m, recipe_file, out_file, label, extra_env, each, repeat, snap, retry, alone)


def _capture(m: Mission, recipe_file: str, out_file: str, label: str | None, extra_env: dict | None, each, repeat: int | None, snap: bool,
             retry: bool, alone: dict) -> dict:
    """Run a recipe under preflight and the guard and write a run capture. Returns the summary perfctl prints."""
    import os
    import shlex
    import statistics as st
    import subprocess
    recipe_path = Path(recipe_file)
    recipe = load(recipe_file)
    rh = recipe_hash(recipe, recipe_path)
    parse = recipe.get("parse") or {}
    okey = parse.get("outcome") or recipe.get("outcome_metric")
    if not recipe.get("command") or not okey:
        sys.exit("perfctl: recipe needs 'command' and parse.outcome (the JSON key holding the outcome value). "
                 "`perfctl capture --help` shows a whole recipe; `perfctl recipe init --kind script` writes one")
    cmd = recipe["command"]
    cmd = cmd if isinstance(cmd, list) else shlex.split(cmd)
    cwd = (recipe_path.parent / recipe.get("cwd", ".")).resolve() if not os.path.isabs(recipe.get("cwd", ".")) else Path(recipe["cwd"])
    keeps = recipe.get("outputs")
    if keeps is not None and outputs.problems(keeps):
        sys.exit("perfctl: recipe: " + "; ".join(outputs.problems(keeps)))
    if snap and snapshot.swapped(m):
        n = snapshot.swapped(m)
        sys.exit(f"perfctl: an earlier `capture-pair` was cut off, so the files of iteration {n} are in their before state. "
                 f"Run `perfctl snapshot restore --iteration {n} --to after` first")
    if snap:  # said before the time is spent, not at the verdict
        _refuse_if_tampered(m, "capture")
        got = re.match(r"(\d+)-(before|after)", Path(out_file).name)
        c = read_json(m.contract_path(int(got.group(1)))) if got and int(got.group(1)) in m.open_contracts() else None
        errs = C.check(c, m) if c else []
        if errs:
            sys.exit(f"perfctl: refused before running: contract {int(got.group(1)):03d} is not valid: " + "; ".join(errs))
    if snap and snapshot.lost(m):
        print(f"perfctl: warning: this run does not measure the accepted version: {snapshot.lost_text(m)}", file=sys.stderr)
    wants, has = ((m.mission() or {}).get("slo") or {}).get("outcome_metric"), recipe.get("outcome_metric", okey)
    if snap and wants and wants != has:  # known before anything runs, so say it before the time is spent
        why = f"the recipe measures '{has}' but the goal's metric is '{wants}': set outcome_metric (and parse.outcome) in {recipe_path}"
        if Path(out_file).stem.startswith("base"):
            sys.exit(f"perfctl: refused before running: {why}")
        print(f"perfctl: warning: {why}", file=sys.stderr)
    env = jobenv.build(recipe)
    pf = preflight.check(m, recipe, recipe_path)
    _warn_preflight(pf["warnings"])
    if not pf["ok"]:
        sys.exit("perfctl: preflight refused to run this recipe:\n  - " + "\n  - ".join(pf["failures"]))
    env.update(_budget_env(pf))
    env.update({k: str(v) for k, v in (extra_env or {}).items()})
    from aiperf import platforms
    plat = platforms.get(pf["budget"].get("platform"))  # where the command runs: this machine, inside the guard
    values, guards, mech, lines, reports, allrows, failed_once = [], {}, {}, 0, [], [], None
    started = _snapshot_at_capture(m, out_file) if snap else None
    printed = m.root / "outputs" / "printed.txt" if keeps and keeps["file"] == outputs.PRINTED else None  # the program prints its answer
    out_was = outputs.stamp(outputs.path_of(keeps, cwd)) if keeps and not printed else None
    try:
        made_in = provenance.record(m, recipe, recipe_path.parent, cmd, cwd, env, extra_env)
    except OSError as e:  # the measurement is still good, but it cannot be repeated from its record
        made_in = None
        print(f"perfctl: warning: the environment of this run was not stored: {e}", file=sys.stderr)
    t0, before = time.time(), window.load()
    for _ in range(int(repeat or recipe.get("repeat", 1))):
        try:
            g = plat.run(cmd, pf["budget"], cwd=cwd, env=env, timeout=recipe.get("timeout_s"))
            if retry and g["returncode"] != 0 and not g["guard"]["killed"]:  # this version ran before, so one failure may be a passing one
                failed_once = _said(g)
                print(f"perfctl: the command failed once ({g['returncode']}) and is run again: {failed_once}", file=sys.stderr)
                g = plat.run(cmd, pf["budget"], cwd=cwd, env=env, timeout=recipe.get("timeout_s"))
        except guard.GuardRefused as e:
            sys.exit(f"perfctl: the resource guard refused this command: {e}")
        reports.append(g["guard"])
        if g["guard"]["killed"]:
            sys.exit(f"perfctl: the resource guard stopped the job to protect the machine: {g['guard']['reason']}. "
                     f"Peak job memory {g['guard']['peak_rss_gb']} GB, cap {g['guard']['memory_cap_gb']} GB. "
                     "Shrink the job (model, cache, batch) or raise limits.memory_gb if the machine truly has room.")
        if g["returncode"] != 0:
            sys.exit(f"perfctl: recipe command failed ({g['returncode']}): {_said(g)}{jobenv.note(recipe, _said(g), snapshot.project(m))}")
        if printed:
            printed.parent.mkdir(mode=0o700, exist_ok=True)
            printed.write_text(outputs.without(g["stdout"], keeps))
        rows_now = [{okey: g["guard"].get("seconds", g["guard"]["wall_seconds"])}] if parse.get("format") == "wall" else _result_rows(g["stdout"], parse, cwd)
        allrows += rows_now
        for d in rows_now:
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
        if each and each(values):
            break
    wall, busy = time.time() - t0, window.others(before)
    if light.elsewhere({"command": cmd}, snapshot.project(m)):  # the work of its container is no child of this process, so it would count as another program's
        busy = None
    machine = dict(alone, **({} if busy is None else {"other_cpus": busy}))
    if window.crowded(machine):
        print(f"perfctl: warning: {window.crowded(machine)}", file=sys.stderr)
    agg = parse.get("aggregate", "median")

    def picker(name):
        how = agg.get(name, agg.get("default", "median")) if isinstance(agg, dict) else agg
        return (lambda xs: xs[-1]) if how == "last" else st.median
    run = {"recipe_hash": rh, "recipe_file": str(recipe_path),
           "outcome": {"metric": recipe.get("outcome_metric", okey), "unit": recipe.get("unit") or light.unit_of(str(okey), [r for r in allrows if isinstance(r, dict) and _dig(r, okey) is not None]), "values": values},
           "mechanism": {k: picker(k)(v) for k, v in mech.items()}, "guards": {k: picker(k)(v) for k, v in guards.items()},
           "guard_ranges": {k: {"min": min(v), "max": max(v), "n": len(v), "expected": len(values)} for k, v in guards.items()},
           "gpu_hours": round(wall * float(recipe.get("gpus", 0)) / 3600, 4), "wall_seconds": round(wall, 3), "starts": len(reports),
           "label": label, "captured_at": now_iso(), "device": pf["device"], **({"device_from": recipe["device_from"]} if recipe.get("device_from") else {}), "accelerator": pf["accelerator"], **({"without_the_gpu": pf["without_the_gpu"] + (f". {gpuwatch.in_words(reports)}" if pf["budget"].get("no_gpu") else "")} if pf.get("without_the_gpu") else {}), "machine": machine,
           "provenance": made_in,
           "guard": {"peak_rss_gb": max(r["peak_rss_gb"] for r in reports), "memory_cap_gb": reports[0]["memory_cap_gb"],
                     "peak_gpu_used_gb": max((r.get("peak_gpu_used_gb") or 0) for r in reports) or None,
                     "cpus": reports[0]["cpus"], "cores": reports[0].get("cores"), "cgroup": reports[0]["cgroup"]},
           "telemetry": _merge_telemetry([r.get("telemetry") for r in reports])}
    from aiperf.platforms import cluster as cl
    lower = ((m.mission() or {}).get("slo") or {}).get("direction", "lower") != "higher"
    ranks = cl.aggregate_ranks(allrows, okey, lower) if values else None
    if ranks:
        # A distributed job is as slow as its slowest rank: the outcome per trial is that rank's value.
        values = ranks.pop("values")
        run["outcome"]["values"] = values
        run["ranks"] = ranks
        run["mechanism"].setdefault("rank_spread_pct", ranks["rank_spread_pct"])
    tel = run.get("telemetry") or {}
    if tel.get("gpu_power_mean_w"):
        # Energy from the guard's power samples: mean power x wall time, and per item when the recipe says how many.
        run["energy_j"] = round(tel["gpu_power_mean_w"] * wall, 2)
        items = float(recipe.get("items_per_trial") or 0) * len(values)
        if items:
            run["mechanism"].setdefault("energy_mj_per_item", round(run["energy_j"] * 1000 / items, 3))
    if pf["budget"].get("platform") == "cluster":
        cinv = read_json(m.root / "inventory" / "cluster.json") or {}
        run["cluster_fingerprint"] = cinv.get("fingerprint")
        run["nodes"] = len(cinv.get("nodes") or [])
    if not values:
        where = f"the result file {parse['file']}" if parse.get("file") else "the command's output"
        sys.exit(f"perfctl: no rows with key '{okey}' in {where}")
    if failed_once:
        run["failed_once"] = failed_once
    if extra_env:
        run["sweep_env"] = {k: str(v) for k, v in extra_env.items()}
    if keeps:
        try:
            run["outputs"] = outputs.keep(m.root, keeps, cwd, out_was, Path(out_file).stem, printed)
        except ValueError as e:
            sys.exit(f"perfctl: {e}")
    if started:
        snapshot.note_generated(m, *started)
    _log_run(m, out_file, run)
    return {"out": out_file, "recipe_hash": rh, "guard": run["guard"], **stats.summarize(values), "guards": run["guards"],
            "mechanism": run["mechanism"], "telemetry": run["telemetry"]}


def _snapshot_at_capture(m: Mission, out_file: str) -> tuple[int, dict] | None:
    """Copy the project's files when a contract's before or after run starts."""
    got = re.match(r"(\d+)-(before|after)", Path(out_file).name)
    n = int(got.group(1)) if got else None
    if n is None or n not in m.open_contracts():
        return None
    why = snapshot.ensure_before(m, n)
    if why:
        print(f"perfctl: warning: {why}", file=sys.stderr)
        return None
    try:
        if got.group(2) == "after":
            return n, snapshot.take(m, n, "after")["files"]
        return n, snapshot.scan(m, n)
    except (snapshot.Incomplete, OSError) as e:
        print(f"perfctl: warning: no after snapshot for iteration {n}: {e}", file=sys.stderr)
        return None


def _log_run(m: Mission, out_file: str, run: dict, pooled: bool = False) -> None:
    write_json(Path(out_file), run)
    n = _after_iteration(out_file)
    contract = read_json(m.contract_path(n)) if n is not None else None
    append_jsonl(m.captures_path, {"run": str(Path(out_file).resolve()), "digest": run_digest(run), "iteration": n, "gpu_hours": 0 if pooled else run["gpu_hours"],  # its rounds count already
                                   "judging_hash": C.judging_hash(contract) if contract else None, "at": now_iso()})


def cmd_capture(a, m: Mission):
    """Run a recipe and write a run capture, so before and after runs are produced identically."""
    out(do_capture(m, a.recipe, a.out, a.label), True)


STARTED = time.monotonic()  # when this command began
COMMAND = ""  # its name; main() sets it


def _call_seconds() -> float:
    return float(os.environ.get("AIPERF_CALL_SECONDS") or light.CALL_SECONDS)


def _round_file(m: Mission, n: int, side: str, r: int) -> Path:
    return m.root / "runs" / f"{n:03d}-{side}-round{r + 1}.json"


def _pair_key(m: Mission, n: int, recipe_file: str, build: str | None, per: int) -> dict:
    """What has to be the same for rounds of two calls to belong together, next to the files themselves."""
    return {"iteration": n, "light": light.on(m), "recipe": recipe_hash(load(recipe_file), Path(recipe_file)), "build": build, "per": per}


def _tree(m: Mission, n: int) -> str:
    return stable_hash({f: [x["sha"], snapshot.runnable(x["mode"])] for f, x in snapshot.scan(m, n, keep=False).items()})


def _earlier_rounds(m: Mission, n: int, done: int) -> dict | None:
    """The runs of the rounds that earlier calls finished, or None when one is missing or is not what perfctl captured."""
    logged = {x.get("run"): x.get("digest") for x in m.captures()}
    rows: dict = {"before": [], "after": []}
    for r in range(done):
        for side, xs in rows.items():
            f = _round_file(m, n, side, r)
            run = read_json(f)
            if not run or logged.get(str(f.resolve())) != run_digest(run):
                return None
            xs.append(run)
    return rows


def _per_round(rows: dict) -> list:
    return [{k: stats.median(x["outcome"]["values"]) for k, x in zip(("before", "after"), pair)} for pair in zip(rows["before"], rows["after"])]


def _pool(m: Mission, n: int, rows: dict, looks: str | None) -> tuple[dict, list]:
    """Write all rounds of each version as one run. `looks`: "done" when the looks at the rounds decided, "open" when a call ended before that."""
    import statistics as st
    rounds, res = _per_round(rows), {}
    for k, rs in rows.items():
        run = dict(rs[-1], outcome=dict(rs[-1]["outcome"], values=[v for x in rs for v in x["outcome"]["values"]]), rounds=rounds,
                   interleaved=True, label=f"{len(rounds)} alternating rounds", telemetry=_merge_telemetry([x.get("telemetry") for x in rs]),
                   gpu_hours=round(sum(x["gpu_hours"] for x in rs), 4), wall_seconds=round(sum(x["wall_seconds"] for x in rs), 3),
                   **({"looks": looks} if looks else {}))
        seen = [x.get("machine") or {} for x in rs]
        run["machine"] = dict(seen[-1], exclusive=all(s.get("exclusive") for s in seen))
        if any(s.get("other_cpus") is not None for s in seen):
            run["machine"]["other_cpus"] = st.median([s["other_cpus"] for s in seen if s.get("other_cpus") is not None])
        run["guard_rounds"] = [{"guards": x.get("guards") or {}, "ranges": x.get("guard_ranges") or {}} for x in rs]
        for part in ("mechanism", "guards"):
            names = {name for x in rs for name in x[part]}
            run[part] = {name: st.median([x[part][name] for x in rs if name in x[part]]) for name in names}
        path = m.root / "runs" / f"{n:03d}-{k}.json"
        _log_run(m, str(path), run, pooled=True)
        res[k] = {"out": str(path), **stats.summarize(run["outcome"]["values"])}
    return res, rounds


def _in_turn(m: Mission, n: int, recipe_file: str, count: int, per: int, build: str | None, named: set, enough=None, about: dict | None = None,
             resume: bool = False, one_run: float = 0.0) -> tuple[dict, list, dict]:
    """Run the before and after versions of iteration n in alternating rounds; always ends with the after files in place.

    `count` is the most. `enough`, given both versions' runs so far, may end it earlier; with it a call that takes too long stops between two
    rounds, and the next call goes on (`resume`), so a slow program gets as many rounds as a quick one. `about` is kept for that next call.
    `one_run`: the seconds one run is known to take, so that not even the first round starts too late in a call.
    Returns the two pooled runs' summaries (with "open" when it is not decided yet), the medians per round, and copies of files edited meanwhile."""
    import signal
    state, key = m.root / "rounds.json", _pair_key(m, n, recipe_file, build, per)
    rows = _earlier_rounds(m, n, (read_json(state) or {}).get("done", 0)) if resume else None
    rows = rows or {"before": [], "after": []}
    first = len(rows["after"])
    old = signal.signal(signal.SIGTERM, lambda *_: sys.exit("perfctl: stopped"))
    side, kept, going = "after", {}, None

    def go(to: str) -> None:
        nonlocal side
        if to == side:
            return
        side = to  # set first: a half-done swap must be swapped back
        res = snapshot.swap(m, n, to)
        kept.update(res.get("edits_kept") or {})
        left = res["left_alone"]
        if left:
            sys.exit(f"perfctl: could not put {left[0]['file']} into its {to} state: {left[0]['why']}")
        if build:
            _build(m, build, recipe_file)

    def decided() -> bool:
        rounds = _per_round(rows)
        return enough(*({"outcome": {"values": [v for x in rows[k] for v in x["outcome"]["values"]]}, "rounds": rounds, "looks": "done"} for k in ("before", "after")))

    if enough and one_run and not resume and time.monotonic() - STARTED + 2 * one_run > _call_seconds():
        write_json(state, dict(key, done=0, round_seconds=round(2 * one_run, 1), about=about, tree=_tree(m, n)))
        signal.signal(signal.SIGTERM, old)
        return {"open": {"rounds_done": 0, "rounds_at_most": count, "minutes_left_at_most": round(count * 2 * one_run / 60, 1)}}, [], {}
    try:
        if not (first and enough and decided()):  # a call may have been cut off right after the round that decided
            for r in range(first, count):
                t0 = time.monotonic()
                for to in (("before", "after") if r % 2 == 0 else ("after", "before")):
                    go(to)
                    f = _round_file(m, n, to, r)
                    try:
                        do_capture(m, recipe_file, str(f), f"round {r + 1}", repeat=per, snap=False, retry=True)
                    except window.Busy as e:
                        if not (enough and r):
                            raise
                        going = {"rounds_done": r, "rounds_at_most": count, "waits_for": str(e)}  # the rounds so far count when the command is run again
                        break
                    rows[to].append(load(str(f)))
                    touched = named & set(snapshot.edited(m, n, to))
                    if touched:
                        sys.exit(f"perfctl: {', '.join(sorted(touched))} was edited while capture-pair ran, so the rounds measured different "
                                 "versions and are not used. Leave the change's files alone during a capture, then run it again")
                if going:
                    rows = {k: v[:r] for k, v in rows.items()}
                    break
                if enough:
                    if decided():
                        break
                    one = time.monotonic() - t0
                    write_json(state, dict(key, done=r + 1, round_seconds=round(one, 1), about=about))
                    if r + 1 < count and time.monotonic() - STARTED + one > _call_seconds():
                        going = {"rounds_done": r + 1, "rounds_at_most": count, "minutes_left_at_most": round((count - r - 1) * one / 60, 1)}
                        break
    finally:
        try:
            go("after")
        finally:
            for f, copy in kept.items():
                print(f"perfctl: {f} was edited while capture-pair ran. The files are back in the after state; the edited version is "
                      f"kept in {copy}", file=sys.stderr)
            signal.signal(signal.SIGTERM, old)
    res, rounds = _pool(m, n, rows, ("open" if going else "done") if enough else None)
    if going:  # what the program wrote during the rounds is part of this state, an edit after it is not
        write_json(state, dict(read_json(state), tree=_tree(m, n)))
        res["open"] = going
    elif enough:
        state.unlink(missing_ok=True)
    return res, rounds, kept


def _goes_on(m: Mission, n: int, recipe_file: str, build: str | None, per: int) -> bool:
    """Did an earlier call leave rounds of exactly this version undecided?"""
    doc = read_json(m.root / "rounds.json") or {}
    key = _pair_key(m, n, recipe_file, build, per)
    if {k: doc.get(k) for k in key} != key or not snapshot.manifest(m, n, "after"):
        return False
    if "tree" in doc:
        return doc["tree"] == _tree(m, n)
    # The call was killed between two rounds: go by the after copy.
    return snapshot.changed(m, n, snapshot.scan(m, n, keep=False)) == snapshot.changed(m, n) and not snapshot.edited(m, n, "after")


def cmd_capture_pair(a, m: Mission):
    """Alternate before and after runs, so slow drift (heat, clocks, other tenants) hits both sides alike.

    Rounds run before, after, after, before, ... with perfctl swapping the change's files. The working tree always ends
    in the after state. The pooled runs are written as NNN-before.json and NNN-after.json with one row per round.
    """
    import math
    _refuse_if_tampered(m, "capture-pair")
    c, recipe = load(a.contract), load(a.recipe)
    errs = C.check(c, m)
    n = c.get("iteration")
    if errs:
        sys.exit("perfctl: contract invalid: " + "; ".join(errs))
    if not outputs.checked_by(m, bool(recipe.get("outputs"))):  # before the time is spent
        sys.exit("perfctl: refused: " + outputs.NO_CHECK)
    if n not in m.open_contracts() and (read_json(m.verdict_path(n)) or {}).get("verdict") != "void":  # a void one is measured again
        sys.exit(f"perfctl: capture-pair needs an open contract; iteration {n} is not open")
    rh = recipe_hash(recipe, Path(a.recipe))
    if rh != c["recipe"]["hash"]:
        sys.exit(f"perfctl: the recipe's hash {rh} is not the contract's {c['recipe']['hash']}")
    if a.rounds is not None and a.rounds < 3:
        sys.exit("perfctl: --rounds must be at least 3: fewer cannot tell a gain from drift")
    if not snapshot.manifest(m, n, "before"):
        sys.exit(f"perfctl: iteration {n} has no before snapshot (it is taken when the contract is written), so the files cannot be "
                 "swapped. Capture before and after separately")
    if snapshot.swapped(m):
        sys.exit(f"perfctl: an earlier capture-pair was cut off. Run `perfctl snapshot restore --iteration {snapshot.swapped(m)} --to after` first")
    per = min(int(recipe.get("repeat", 1)), math.ceil(int(m.mission()["thresholds"]["min_trials"]) / (a.rounds or light.LOOKS[0])))
    try:
        resume = a.rounds is None and _goes_on(m, n, a.recipe, a.build, per)
        if not resume:
            (m.root / "rounds.json").unlink(missing_ok=True)
            snapshot.take(m, n, "after")
    except (snapshot.Incomplete, OSError) as e:
        sys.exit(f"perfctl: cannot copy the project: {e}. Capture before and after separately")
    diff = snapshot.changed(m, n)
    if not diff:
        sys.exit("perfctl: no project file differs from the before snapshot. capture-pair swaps files, so make the change first; "
                 "a change outside the project's files (kernel setting, container, driver) needs separate before and after captures")
    mine, others = snapshot.ours(m, n)
    if not mine:
        sys.exit(f"perfctl: only files that change.files does not name have changed ({', '.join(others[:5])}), so there is nothing to swap")
    if any(Path(f).suffix in snapshot.BUILT_FROM for f in mine) and not a.build:
        sys.exit("perfctl: the change touches source of a compiled program, so each swap needs a rebuild: pass --build \"<build command>\"")
    d, th = c["outcome_metric"]["direction"], m.mission()["thresholds"]
    res, rounds, kept = _in_turn(m, n, a.recipe, a.rounds or light.LOOKS[-1], per, a.build, set(mine) if snapshot.declared(m, n) else set(),
                                 None if a.rounds else lambda b, x: light.settled(b, x, th, d, c.get("acceptance_bar")), resume=resume)
    if "open" in res:
        res["next"] = ("not decided yet. Leave the change's files as they are and run the same command again: it goes on with the next rounds. To give the "
                       "change up instead, run `perfctl verdict` on these two runs: it records a reject")
    out(dict(res, rounds=[dict(x, gain_pct=round(stats.gain_pct(x["before"], x["after"], d), 2)) for x in rounds], swapped=mine,
             **({"edits_kept": kept} if kept else {}), **({"not_swapped": {"files": others, "why": "change.files does not name them, so both sides "
             "ran with them as they are"}} if others else {})), True)


def _refuse_live(m: Mission, command, what: str) -> None:
    """The live-change gate for a command that the Bash hook did not see, or saw only as an option of perfctl."""
    d = livecheck.decide_argv(command, m)
    if not d["allow"]:
        sys.exit(f"perfctl: refused to run {what}: live-change gate: {', '.join(h['what'] for h in d['hits'])}. {d['reason']}")


def _build(m: Mission, command: str, recipe_file: str) -> None:
    import os
    import shlex
    from aiperf import platforms
    recipe = load(recipe_file)
    _refuse_live(m, command, "--build")
    pf = preflight.check(m, recipe, Path(recipe_file))
    pf["failures"] = [f for f in pf["failures"] if not re.match(r"(?:command|script) '.*' not found", f)]  # the build makes it
    pf["budget"].pop("no_gpu", None)  # a build is not timed, and a compiler may load what it links
    if pf["failures"]:
        sys.exit("perfctl: preflight refused to build:\n  - " + "\n  - ".join(pf["failures"]))
    built_before = snapshot.uncopied_now(m)
    g = platforms.get(pf["budget"].get("platform")).run(shlex.split(command), pf["budget"], cwd=snapshot.project(m), env=jobenv.build(recipe), timeout=3600)
    if g["guard"]["killed"] or g["returncode"] != 0:
        sys.exit(f"perfctl: --build failed: {g['guard'].get('reason') or g['stderr'][-1500:]}")
    snapshot.watch_built(m, built_before)


def cmd_snapshot(a, m: Mission):
    n = a.iteration
    if a.action == "reapply":
        res = snapshot.reapply(m)
        out(res if any(res.values()) else dict(res, note="every accepted change is in place" if not m.open_contracts()
                                               else "a contract is open: finish it first"), True)
        if res["left_alone"]:
            sys.exit(3)
        return
    if a.action == "list":
        out(snapshot.render(m, n), True)
        return
    if n is None:
        sys.exit("perfctl: snapshot needs --iteration N")
    if a.action == "diff":
        if not snapshot.manifest(m, n, "before"):
            sys.exit(f"perfctl: iteration {n} has no before snapshot")
        out(snapshot.changed(m, n, snapshot.scan(m, n, keep=False)), True)
    elif a.action == "take":
        if n not in m.open_contracts():
            sys.exit(f"perfctl: iteration {n} has no open contract")
        why = snapshot.ensure_before(m, n)
        if why:
            sys.exit(f"perfctl: {why}")
        out(snapshot.render(m, n), True)
    else:
        is_open = n in m.open_contracts()
        kept = (read_json(m.verdict_path(n)) or {}).get("verdict") == "accept"
        if m.mission().get("status") == "active" and not is_open and (a.to == "after" or kept):
            sys.exit(f"perfctl: refused: {'iteration ' + str(n) + ' was accepted' if kept else 'the contract is closed'}, so moving its files now "
                     "would be a change without a contract. Open a new contract (change.reverts names the change it undoes). "
                     "To put accepted changes back in place, run `perfctl snapshot reapply`")
        if not snapshot.manifest(m, n, "after"):  # never captured: what is there now is the after state
            snapshot.take(m, n, "after")
        res = snapshot.swap(m, n, "after") if snapshot.swapped(m) == n and a.to == "after" else snapshot.restore(m, n, a.to, everything=a.all)
        out(res, True)
        if res["left_alone"] or res.get("note"):
            sys.exit(3)


def _result_rows(stdout: str, parse: dict, cwd: Path) -> list:
    """Result rows as dicts: JSON lines on stdout (default), or a result file the tool wrote (parse.file).

    parse.format for a file: json (an object, or a list of objects), jsonl, csv (header row), or regex
    (parse.pattern with named groups, one row per match). A tool's own result file needs no wrapper script.
    """
    import csv
    import io
    f = parse.get("file")
    if not f:
        text, fmt = stdout, parse.get("format") or "jsonl"  # regex works on stdout too (trtexec, benchmark_model)
    else:
        path = Path(f) if Path(f).is_absolute() else cwd / f
        if not path.is_file():
            sys.exit(f"perfctl: parse.file {path} was not written by the command")
        text, fmt = path.read_text(errors="replace"), parse.get("format") or ("csv" if f.endswith(".csv") else "json")
    rows = []
    if fmt == "json":
        try:
            d = json.loads(text)
        except ValueError as e:
            sys.exit(f"perfctl: parse.file is not valid JSON: {e}")
        rows = d if isinstance(d, list) else [d]
    elif fmt == "jsonl":
        for line in text.splitlines():
            line = line.strip().split("\r")[-1]
            if line.startswith("{"):
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    elif fmt == "csv":
        rows = list(csv.DictReader(io.StringIO(text)))
    elif fmt == "regex":
        if not parse.get("pattern"):
            sys.exit("perfctl: parse.format regex needs parse.pattern with named groups")
        rows = [mm.groupdict() for mm in re.finditer(parse["pattern"], text, re.M)]
    else:
        sys.exit(f"perfctl: unknown parse.format '{fmt}' (json, jsonl, csv or regex)")
    rows = [r for r in rows if isinstance(r, dict)]
    want = parse.get("outcome")
    if not f and fmt == "jsonl" and want and not any(_dig(r, want) is not None for r in rows):  # no JSON with that field: the number may stand in plain words
        whole = fields.whole_json(stdout)
        if whole and _dig(whole, want) is not None:  # one object, written over several lines
            return [whole]
        said = light.said_numbers(stdout)
        names = [want, *(parse.get("guards") or {}).values()]
        twice = [k for k in names if len(said.get(k) or []) > 1]
        if twice:
            sys.exit(f"perfctl: the command prints {twice[0]} {len(said[twice[0]])} times in one run, so nobody knows which one is meant. Let a script in .perf/bench/ print one JSON line with the number")
        if said.get(want):
            return [{k: said[k][0] for k in names if said.get(k)}]
    return rows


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
    res = {"ok": True, "iteration": c["iteration"], "change_key": c["change"]["key"]}
    warns = C.warnings(c, m)
    if not c["change"].get("files"):
        warns.append("change.files is missing: name the project files the change edits. Without it a reject also "
                     "puts back files someone else edits meanwhile")
    if warns:
        res["warnings"] = warns
    if Path(a.file).resolve() == m.contract_path(int(c["iteration"])).resolve() and not m.verdict_path(int(c["iteration"])).exists():
        why = snapshot.ensure_before(m, int(c["iteration"]))
        if why:
            res.setdefault("warnings", []).append(why)
    out(res, True)


def _baseline_as_before(m: Mission, c: dict, check_run: str | None) -> str:
    """Reuse the run that set the baseline as the before run, when it is still a fair picture of the machine.

    Fair means: same recipe as the contract, captured in this boot, and a short fresh check capture (two trials
    or more) lands within the drift allowance. Otherwise a full before run is needed, as always.
    """
    base = m.baseline()
    no = "perfctl: cannot reuse the baseline as the before run: "
    if not base:
        sys.exit(no + "there is no baseline")
    if base.get("recipe_hash") != c["recipe"]["hash"]:
        sys.exit(no + "the baseline used a different recipe than this contract. Capture a full before run")
    if not base.get("boot_id") or base["boot_id"] != hwprobe.boot_id():
        sys.exit(no + "the baseline was captured before the last reboot (or its boot is unknown). Capture a full before run")
    src = base.get("source_run")
    run = read_json(Path(src)) if src else None
    if not run or run_digest(run) != run_digest(dict(run, outcome=dict(run["outcome"], values=base["values"]))):
        sys.exit(no + "the run that set the baseline is missing or no longer matches it. Capture a full before run")
    if not check_run:
        sys.exit(no + "pass --check-run with a short fresh capture of the same recipe (two trials are enough), so drift since the "
                 "baseline is ruled out")
    chk = load(check_run)
    logged = [x for x in m.captures() if x.get("run") == str(Path(check_run).resolve())]
    if not logged or logged[-1]["digest"] != run_digest(chk):
        sys.exit(no + "the check run was not produced by `perfctl capture`")
    if chk.get("recipe_hash") != base["recipe_hash"] or len(chk["outcome"]["values"]) < 2:
        sys.exit(no + "the check run must use the baseline's recipe and hold at least two trials")
    th = m.mission()["thresholds"]
    s = stats.summarize(chk["outcome"]["values"])
    off = abs(stats.gain_pct(base["median"], s["median"], c["outcome_metric"]["direction"]))
    allowed = max(float(th["noise_multiple"]) * max(s["noise_pct"], base.get("noise_pct") or 0), float(th["max_noise_pct"]))
    if off > allowed:
        sys.exit(no + f"the check run is {off:.1f}% away from the baseline (allowed {allowed:.1f}%): the machine drifted. "
                 "Capture a full before run")
    return src


def _refuse_if_tampered(m: Mission, what: str) -> None:
    found = integrity.verify(m.root)["problems"]
    if found:
        sys.exit(f"perfctl: {what} refused: protected mission files were changed outside perfctl: " + "; ".join(found)
                 + ". Ledgers, verdicts, the baseline and approvals are the audit trail, so nothing is judged on top of them until a "
                 "human looks: `perfctl verify` lists the problems, and a human who accepts the files as they stand runs "
                 f"`! python3 {Path(__file__).resolve()} verify --accept --by NAME --reason \"...\"`")


def cmd_verify(a, m: Mission):
    if a.accept:
        if not a.by or not a.reason:
            sys.exit("perfctl: verify --accept needs --by NAME and --reason")
        broken = integrity.damage(m.root)
        if broken:
            sys.exit("perfctl: not accepted, because no command could read the record afterwards: " + "; ".join(broken)
                     + ". Restore the file, or take out the damaged line, and accept then")
        out(integrity.accept(m.root, a.by, a.reason), True)
        return
    res = integrity.verify(m.root)
    if a.json:
        out(res, True)
    elif not res["tracked"]:
        print("integrity: " + res.get("note", "not tracked"))
    elif res["problems"]:
        print("integrity: PROBLEMS\n" + "\n".join(f"  - {p}" for p in res["problems"])
              + "\nWhat to do: docs/RECOVERY.md in the aiperf repository. Once the files are right, a human accepts them as they stand with\n"
              f"  python3 {Path(__file__).resolve()} verify --accept --by NAME --reason \"...\"")
    else:
        print("integrity: ok (every protected file matches what perfctl last wrote)")
    if res["problems"]:
        sys.exit(5)


SMALL_GAIN_PCT = 5.0


def _refuse_without_roles(m: Mission) -> None:
    req = list(m.mission()["thresholds"].get("required_delegations") or [])
    if m.mission().get("mode") == "quick" and set(QUICK_DELEGATIONS) < set(req):  # a light mission handed over keeps its confirmed thresholds
        req = QUICK_DELEGATIONS
    if not req:
        return
    from aiperf import delegation, roster
    gone, warn = delegation.missing(req, m.delegations(), delegation.since_last_verdict(m), roster.agent_ids())
    for w in warn:
        print(f"perfctl: warning: {w}", file=sys.stderr)
    if gone:
        sys.exit("perfctl: refused: these method-engine roles have not finished with an answer since the last verdict: "
                 + "; ".join(f"{r} {why}" for r, why in gone) + ". Delegate them with the Agent tool (subagent_type aiperf:specialist, the prompt starts with the role's name) "
                 "and let each finish; a request alone, an agent that failed or one that answered nothing does not count. The "
                 "orchestrator may not do diagnosis, planning or verification itself. (thresholds.required_delegations; "
                 "`perfctl delegations` shows the record)")


def cmd_delegations(a, m: Mission):
    """What each agent was asked and answered since the last verdict (or in the whole mission with --all)."""
    from aiperf import delegation, roster
    since = ("", None) if a.all else delegation.since_last_verdict(m)
    out({"since": since[0] or "the start of the mission", "roles": delegation.summary(m.delegations(), since, roster.agent_ids()),
         "note": "characters stand in for tokens: Claude Code gives hooks no token counts. A role counts for a verdict only when it "
                 f"finished with an answer of {delegation.MIN_ANSWER_CHARS} characters or more"}, True)


def _follow_up(m: Mission, then: dict) -> dict:
    """What belongs to a verdict beside the records: the files of the version that counts now. Safe to do twice."""
    if "undo" in then:
        return snapshot.restore(m, then["undo"])
    n, res = then["settle"], {}
    if then["verdict"] == "reject" and not then.get("files_stay"):
        res = {**_spare_data(m, n, snapshot.changed(m, n)), "undone": snapshot.restore(m, n, skip=snapshot.others(m, n))}
        journal.reached("files put back")
    _carry(m, n, snapshot.manifest(m, n, "after" if then["verdict"] == "accept" or then.get("files_stay") else "before")["files"])  # after a reject the best version is the same
    if then["verdict"] == "void":  # its files stay in place, so they are part of the next version
        snapshot.note_written(m, n + 1, snapshot.written(m, n) | set(snapshot.changed(m, n)) - snapshot.others(m, n))
    journal.reached("best version carried over")
    return res


def _finish_interrupted(m: Mission) -> None:
    """A command that was killed in the middle of its records: write the rest, so that the step is there as a whole."""
    doc = journal.finish(m.root)
    if not doc:
        return
    did = _follow_up(m, doc["then"]) if doc["then"] else {}
    journal.done(m.root)
    undone = did.get("undone") or did
    if doc["then"] and "undo" in doc["then"]:
        file = m.verdict_path(doc["then"]["undo"])
        journal.commit(m.root, f"noting the undo of iteration {doc['then']['undo']}", [(file, dict(load(str(file)), undo=undone), False)])
    more = [f"files put back: {', '.join(undone['restored'] + undone['moved_aside'])}"] if undone.get("restored") or undone.get("moved_aside") else []
    more += [f"left alone, look at them: {', '.join(x['file'] for x in undone['left_alone'])}"] if undone.get("left_alone") else []
    more += [f"rebuild the program: {undone['rebuild']}"] if undone.get("rebuild") else []
    print("perfctl: " + "; ".join([f"{doc['what']} had been interrupted and is complete now", *more]), file=sys.stderr)


def cmd_verdict(a, m: Mission):
    _refuse_if_tampered(m, "verdict")
    c = load(a.contract)
    errs = C.validate(c) or C.mission_guards(c, m)
    if errs:
        sys.exit("perfctl: contract invalid: " + "; ".join(errs))
    prior = read_json(m.verdict_path(int(c["iteration"])))
    if prior and prior.get("verdict") in ("accept", "reject"):
        sys.exit(f"perfctl: iteration {c['iteration']} already has a final verdict ({prior['verdict']}); open a new contract")
    if a.rerun and not (prior and prior.get("verdict") == "suspicious"):
        sys.exit("perfctl: --rerun is only valid after a 'suspicious' verdict on this iteration")
    _refuse_without_roles(m)
    # Every mode profiles (book: measure before you change). No threshold turns this off.
    why = _profile_missing(m, c)
    if why:
        sys.exit("perfctl: refused: " + why)
    if a.before == "baseline":
        a.before = _baseline_as_before(m, c, a.check_run)
    before, after = load(a.before), load(a.after)
    if a.rerun:
        # A rerun repeats the experiment: the after run is new, captured after the 'suspicious' verdict
        # (the before run may be reused).
        if Path(a.after).resolve() == Path(prior.get("after_run") or "").resolve():
            sys.exit("perfctl: --rerun refused: the after run is the one the 'suspicious' verdict already judged. "
                     "Capture the after run once more, then rerun")
        if after.get("captured_at") and after["captured_at"] < prior.get("judged_at", ""):
            sys.exit(f"perfctl: --rerun refused: the after run was captured before the 'suspicious' verdict "
                     f"({after['captured_at']} < {prior['judged_at']}). Capture the after run once more, then rerun")
    for name, run in (("before", before), ("after", after)):
        e = _validate_run(run)
        if e:
            sys.exit(f"perfctl: {name} run invalid: " + "; ".join(e))
    th = m.mission()["thresholds"]
    runs = {"before": (a.before, before), "after": (a.after, after)}
    void, warnings = _integrity(m, c, runs)
    tvoid, twarn = _telemetry_void(runs, m)
    match, ovoid = outputs.guard(m.root, before, after)
    void, warnings = void or tvoid or ovoid, warnings + twarn
    res = {"verdict": "void", "reason": void} if void else V.judge(c, before, after, th, rerun=a.rerun, baseline=m.baseline(), output=match)
    answer = outputs.checked_by(m, bool(match))
    if res["verdict"] in ("accept", "suspicious") and not answer:  # void, not reject: the same runs can be judged once a check or a waiver is there
        res = {"verdict": "void", "reason": f"faster, but {outputs.NO_CHECK}", "measured_gain_pct": res["outcome"]["gain_pct"]}
    from aiperf import checks
    diff = snapshot.changed(m, int(c["iteration"]))
    weaker = checks.changed(m, int(c["iteration"]), diff)
    if weaker and res["verdict"] in ("accept", "suspicious") and flags.on("protect_checks"):
        res = {"verdict": "void", "reason": checks.refusal(weaker), "measured_gain_pct": res["outcome"]["gain_pct"]}
    warnings += checks.says(weaker, checks.answer_names(m), *doubts.lines_changed(m, int(c["iteration"]), diff))
    if answer and not void:
        res["answer"] = answer
        if answer["by"] == "nobody":
            warnings.append(f"the answer was not checked: {answer['waived_by']} decided to go without ({answer['reason']})")
    if res["verdict"] == "accept" and not after.get("rounds") and res["outcome"]["gain_pct"] < SMALL_GAIN_PCT:
        warnings.append(f"a gain under {SMALL_GAIN_PCT:g}% from runs taken one after the other can be drift: `perfctl capture-pair` alternates them")
    if loosened(th):
        warnings.append("mission thresholds are looser than the defaults: " + "; ".join(loosened(th)))
    res["warnings"] = (res.get("warnings") or []) + warnings
    res["disturbed"] = window.disturbed({"before": before, "after": after})
    res["traced"] = not void and not any("not produced by" in w for w in warnings)
    undo = res["verdict"] == "reject" and not a.keep_changes and bool(snapshot.manifest(m, int(c["iteration"]), "before"))
    then = {"undo": int(c["iteration"])} if undo else None
    if res["verdict"] == "reject" and not undo:
        res["not_undone"] = "--keep-changes was given" if a.keep_changes else "perfctl has no copy of the files from before the change"
    res = V.record(m, c, before, after, res, a.before, a.after, then)
    if undo:
        undone = _follow_up(m, then)
        journal.done(m.root)
        res["undo"] = dict(undone, also=c["rollback"], note=undone.get("note") or "project files only: anything else the change touched "
                           "(services, kernel settings, containers) needs the contract's rollback step in `also`")
        if undone.get("copies") and not c["change"].get("files"):
            res["undo"]["note"] += (f". The contract has no change.files, so every project file changed since it opened was put back, also "
                                    f"any that someone else edited: the replaced versions are in {undone['copies']}")
        journal.commit(m.root, f"noting the undo of iteration {c['iteration']}", [(m.verdict_path(int(c["iteration"])), res, False)])
    out(res, True)


def cmd_confirm(a, m: Mission):
    """Record a confirming run of the current baseline's recipe (stop rule: the SLO must hold across repeated runs)."""
    if not a.run:
        if snapshot.lost(m):
            sys.exit(f"perfctl: refused: {snapshot.lost_text(m)}")
        a.run = str(m.root / "runs" / f"confirm-{len(m.confirmations()) + 1}.json")
        do_capture(m, a.recipe or str(m.root / "recipes" / "main.json"), a.run, "confirming run")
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


def cmd_reproduce(a, m: Mission):
    """What experiment N ran on, with what result, and the commands that run it again. After /perf also the whole work, without N."""
    d = trace.top(m) / str(m.raw().get("trace")) if m.exists() and m.raw().get("trace") else None
    v = read_json(m.verdict_path(a.iteration)) if a.iteration else None
    if a.iteration and not v:
        sys.exit(f"perfctl: refused: there is no verdict on iteration {a.iteration}")
    if d and d.is_dir() and (v is None or v.get("trace")):
        n = None
        if v:
            have = proof.changes(d, trace.rows(d))
            n = max((i for i, x in enumerate(have, 1) if (x["version"] <= v["to"][0] if x["kind"] == "file" else sum(y["kind"] == "system" for y in have[:i]) <= v["to"][1])), default=None) if v.get("to") else None
        steps, stop = proof.again(m, d, trace.rows(d), n)
        if not steps and not a.to:
            sys.exit("perfctl: refused: this record holds no command that measured or changed something, so there is nothing to repeat")
        try:
            folder = Path(a.to).resolve() if a.to else None
            left = proof.copy(m, d, steps, folder) if folder else []
        except (ValueError, OSError) as e:
            sys.exit(f"perfctl: refused: {e}")
        text = proof.readme(m, d, steps, stop, f"python3 {shlex.quote(str(Path(__file__).resolve()))}", folder, left, n)
        if folder:
            (folder / "README.md").write_text(text)
        return out({"steps": steps, "needs": stop, "folder": str(folder) if folder else None, "not_copied": left}, True) if a.json else print(text)
    if not a.iteration:
        sys.exit("perfctl: name the experiment: `perfctl reproduce N`. The whole work can be listed only from a record that /perf kept")
    try:
        x = provenance.experiment(m, a.iteration)
        env, now = x["environment"]["after"], None
        left = provenance.write_copy(m, x, Path(a.to)) if a.to and env and x["environment"]["before"] else None
        if a.to and left is None:
            raise ValueError("the environment of this experiment was not stored, or its record was changed")
    except (ValueError, OSError) as e:
        sys.exit(f"perfctl: refused: {e}")
    if env:
        recipe, folder = env["recipe"], Path(env["recipe_folder"])
        cmd = recipe["command"] if isinstance(recipe["command"], list) else shlex.split(recipe["command"])
        now = provenance.describe(m, recipe, folder, cmd, (folder / recipe.get("cwd", ".")).resolve(), jobenv.build(recipe), hwprobe.probe())
    folder = Path(a.to).resolve() if a.to else None
    text = provenance.steps(m, x, f"python3 {shlex.quote(str(Path(__file__).resolve()))}", folder, left, now)
    if folder:
        (folder / "README.md").write_text(text)
        write_json(folder / "experiment.json", {k: x[k] for k in ("iteration", "verdict", "contract", "runs", "environment")})
    if a.json:
        out(dict(x, files=None, missing=provenance.missing(env) if env else None, now_differs=provenance.differences(env, now), folder=str(folder) if folder else None), True)
    else:
        print(text)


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
    elif a.action == "dead-ends":
        from aiperf import flags
        env = memory.environment(m) if m.exists() else {}
        res = {"environment": env, "dead_ends": memory.dead_ends(env) if env else [], "flag": flags.get("dead_ends"),
               "note": "changes rejected in earlier missions in this same environment. With the dead_ends flag on, "
                       "`perfctl contract check` warns about (warn) or refuses (block) them unless change.revisit_reason says what changed"}
    else:
        if not a.query and not a.regime:
            sys.exit("perfctl: memory search needs words or --regime")
        ctx = memory.environment(m) if m.exists() else {}
        res = {"matches": memory.search(" ".join(a.query), a.regime, ctx, a.limit),
               "note": "priors from past missions, not evidence: each idea still needs its own contract and verdict"}
    out(res, True)


def cmd_steps(a, m: Mission):
    """The state of each step of the job (docs/COMPONENTS.md)."""
    from aiperf import practices, steps
    doc = steps.evaluate(m) if m.exists() else {"schema": steps.SCHEMA, "steps": [], "note": "there is no mission here"}
    out(doc if a.json else "\n".join(steps.table(doc) + practices.table(doc)) if doc["steps"] else doc["note"], a.json)


def cmd_step(a, m: Mission):
    """Say why a step was left out, or what was found, in words."""
    from aiperf import steps
    d = trace.folder(m) if m.exists() and m.tracing() else None
    if d is None:
        sys.exit("perfctl: refused: no record that /perf opened is open here")
    how, text = next((k, v) for k, v in (("not_measured", a.not_measured), ("not_applicable", a.not_applicable), ("stated", a.says)) if v is not None)
    if not steps.lines([f"{a.name}: {text}"]):
        sys.exit("perfctl: refused: give the reason in at least four words")
    steps.tell(d, a.name, " ".join(redact.likely(text).split())[:600], how, "command")
    doc = steps.write(m)
    row = next((x for x in [*doc["steps"], *(doc.get("practices") or [])] if a.name in (x.get("step"), x.get("practice"))), None) or sys.exit("perfctl: noted, but the flag `practices` is off, so nothing shows it")
    out(row if a.json else f"{a.name}: {row['state']}" + (", because a command printed it or code did it, which goes before words" if row["by"] == "code" and row["state"] == "done" else ""), a.json)


def cmd_goodput(a, m: Mission):
    """The share of a run in which the GPU works, from a profiler's file, and what the rest waits for."""
    from aiperf import goodput
    try:
        doc = goodput.read(Path(a.file))
    except ValueError as e:
        sys.exit(f"perfctl: could not be measured: {e}")
    out(doc if a.json else goodput.text(doc), a.json)


def cmd_limit(a, m: Mission):
    """Limits for one job that /perf opened: `perfctl next` says stop when one is reached. They stop no command that is running."""
    if not m.exists() or not m.tracing() or trace.folder(m) is None:
        sys.exit("perfctl: refused: no record that /perf opened is open here")
    raw = m.raw()
    new = {"deadline": (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=a.minutes)).isoformat(timespec="seconds") if a.minutes else None, "max_iterations": a.changes, "max_gpu_hours": a.gpu_hours}
    if any(x is not None and x <= 0 for x in (a.minutes, a.changes, a.gpu_hours)) or not any(new.values()):
        sys.exit("perfctl: refused: give at least one limit above zero: --minutes, --changes or --gpu-hours")
    raw["budget"] = dict(raw.get("budget") or {}, **{k: v for k, v in new.items() if v is not None})
    write_json(m.mission_path, raw)
    out({"limits": raw["budget"]}, True)


def cmd_next(a, m: Mission):
    from aiperf import route, steps
    if m.exists() and m.raw().get("mode") == trace.MODE:
        return out(steps.following(m), True)
    res = nextstep.decide(m)
    r = route.advise(m) if m.exists() and m.mission().get("status") == "active" else None
    if r and r["route"] == "team" and r["mode"] == "light":  # the guide and its specialist are in `why` already
        res = dict(res, route={"want": r["route"], "next": r["next"], "because": [x["evidence"] for x in r["signals"]]})
    out(res, True)


def cmd_route(a, m: Mission):
    """Whether the record calls for going on alone, one specialist, or the team (aiperf/route.py)."""
    from aiperf import route
    out(route.advise(m), True)


def cmd_brief(a, m: Mission):
    """What a specialist needs to answer for a light mission, printed for the agent itself."""
    from aiperf import roster, specialist
    _light_only(m)
    name = a.agent.split(":")[-1]
    if name not in roster.agent_ids():
        sys.exit(f"perfctl: there is no agent {name!r}. `perfctl stuck` lists those that fit")
    print(specialist.brief(m, name))
    append_jsonl(m.root / "briefs.jsonl", {"agent": name, "at": now_iso()})


def cmd_takeaways(a, m: Mission):
    from aiperf import takeaways
    if a.markdown:
        print(takeaways.markdown())
    elif a.json:
        out([{**x, "level": takeaways.level(x)} for x in takeaways.load()], True)
    else:
        print("\n".join(f"{x['id']:>5}  {takeaways.level(x):8}  {x['title']} ({takeaways.by(x)})" for x in takeaways.load() if not a.chapter or x["id"].split(".")[0] == a.chapter.upper()))


def cmd_routes(a, m: Mission):
    """Which problem leads to each agent and skill."""
    from aiperf import specialist
    print(specialist.markdown()) if a.markdown else out(specialist.routes(), True)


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
    return ("the user has not confirmed the SLO yet. Show it to them and ask them to run `perfctl confirm-slo --by <name>` "
            f"(`! python3 {Path(__file__).resolve()} confirm-slo --by <name>`).")


def _switch(m: Mission, **changes) -> dict:
    sw = m.switches()
    sw.update(changes)
    write_json(m.switches_path, sw)
    return sw


def cmd_confirm_slo(a, m: Mission):
    raw = read_json(m.mission_path)
    if raw is None:
        sys.exit("perfctl: no mission yet. Run `perfctl init` and fill mission.json first.")
    bad = [] if a.revoke else goal_problems(raw)
    if bad:
        sys.exit("perfctl: refused: the goal cannot be measured as written: " + "; ".join(bad) + ". The agent can correct .perf/mission.json; then confirm again")
    slo = raw.get("slo") or {}
    if not slo.get("outcome_metric") or (slo.get("target") is None and slo.get("target_ratio_to_baseline") is None):
        sys.exit("perfctl: refused: a confirmed SLO needs slo.outcome_metric and slo.target (or slo.target_ratio_to_baseline)")
    if a.revoke:
        _switch(m, slo_confirmed=None, provisional={"refused": True})  # the user said no: nothing goes on without their yes
        out("SLO confirmation withdrawn; the mission is a draft again.", a.json)
        return
    main_recipe = read_json(m.root / "recipes" / "main.json") or {}
    has = main_recipe.get("outcome_metric") or (main_recipe.get("parse") or {}).get("outcome")
    if has and has != slo["outcome_metric"]:
        print(f"perfctl: note: the recipe .perf/recipes/main.json measures '{has}', not the goal's metric '{slo['outcome_metric']}'; "
              "it must be changed before the baseline", file=sys.stderr)
    row = {"by": a.by, "at": now_iso(), "hash": confirmed_hash(raw), "slo": slo, "guards": raw.get("guards") or [],
           "budget": raw.get("budget") or {}}
    if a.no_answer_check is not None:
        if not a.no_answer_check.strip():
            sys.exit("perfctl: --no-answer-check needs a reason: the report shows it next to every accepted change")
        row["no_answer_check"] = redact.clean(a.no_answer_check.strip())
    _switch(m, slo_confirmed=row)
    raw.pop("confirmed_by_user", None)
    m.set_status(raw, m.status() if m.status() in ("done", "stopped") else "active")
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
    from aiperf import checks
    on = a.cmd == "pause"
    if on and not m.switches().get("paused"):
        checks.at_pause(m)
    yours = [] if on else checks.at_resume(m)
    _switch(m, paused=on, paused_by=a.by, paused_at=now_iso())
    out("mission paused: the contract gate on edits is off until `perfctl resume`." if on else "mission resumed." + (
        f" Changed during the pause, and from now on your change and not the agent's: {', '.join(yours)}. Have a look at them (git diff): they check the answer." if yours else ""), a.json)


def cmd_allow_live_load(a, m: Mission):
    """The user knows that the system serves live users, or that it does not, and allows load on it. Human only: the hook refuses it from Claude."""
    from aiperf import liveload
    (m.root / "approvals").mkdir(parents=True, exist_ok=True)
    write_json(m.root / "approvals" / liveload.YES, {"allowed": True, "by": a.by, "at": now_iso()})
    out("load on this system is allowed for this mission.", a.json)


def cmd_decline(a, m: Mission):
    """No record for this work: nothing is asked or reminded any more until /perf is called again."""
    if m.exists() and m.status() in ("active", "draft") and m.ledger():
        sys.exit("perfctl: this mission has checked versions: end it with `perfctl close --stopped \"<why>\"`, so that they stay on record")
    if m.exists() and m.status() in ("active", "draft"):
        raw = read_json(m.mission_path)
        m.set_status(dict(raw, stopped_because="the user wants no record"), "stopped")
    m.root.mkdir(parents=True, exist_ok=True)
    (m.root / nudge.DECLINED).write_text(now_iso() + "\n")
    out("no record is kept for this work. `perfctl start` opens one at any time.", a.json)


def _unread(inv: dict) -> bool:
    return (inv.get("accelerator") or {}).get("status") == "present_unusable"


def _the_job(m: Mission, inv: dict) -> dict | None:
    """With a GPU that cannot be used: what holds for this mission's own job, or for whatever comes next when a person approved the CPU. None: no job is known yet."""
    recipe = read_json(m.root / "recipes" / "main.json") if m.exists() else None
    if not _unread(inv) or not (recipe or preflight.fallback_approval(m)):
        return None
    return preflight.without_the_gpu(m, recipe or {}, inv["accelerator"], m.root / "recipes" / str((recipe or {}).get("cwd") or "."))


def cmd_doctor(a, m: Mission):
    from aiperf import doctor
    inv = hwprobe.probe()
    write_json(preflight.inventory_path(m), inv)
    res = doctor.run(inv, python=a.python, job=_the_job(m, inv))
    out(res if a.json else doctor.render(res), a.json)
    if not res["ok"]:
        sys.exit(4)


def cmd_tools(a, m: Mission):
    """The profilers the method needs here; --install sets up the missing user-space ones (no sudo)."""
    from aiperf import tools as T
    inv = read_json(preflight.inventory_path(m)) or hwprobe.probe()
    res = T.check(inv, python=a.python)
    if a.install:
        try:
            res["install"] = T.install(a.only or res["missing_user_space"])
        except (RuntimeError, OSError) as e:
            sys.exit(f"perfctl tools: install failed: {e}")
        if m.root.exists():  # the inventory records what the breakdown may cite
            inv["tools"] = hwprobe.tools_info()
            write_json(preflight.inventory_path(m), inv)
        res.update({k: v for k, v in T.check(inv, python=a.python).items() if k != "system_steps"})
    out(res, True)
    if res["system_steps"]:
        print("perfctl tools: these need root, so the harness will not run them. Run them yourself if you want them:", file=sys.stderr)
        for st in res["system_steps"]:
            print(f"  [{st['for']}] {st['why']}:\n    " + "\n    ".join(st["commands"]) + f"\n    undo: {st['undo']}", file=sys.stderr)


def cmd_recipe(a, m: Mission):
    from aiperf import recipes
    inv = read_json(preflight.inventory_path(m))
    if inv is None:
        sys.exit("perfctl: no hardware inventory. Run `perfctl doctor` or `perfctl inventory` first: the limits come from it.")
    recipe = recipes.build(a.kind, inv, model=a.model, port=a.port)
    slo = m.mission().get("slo") or {} if m.exists() else {}
    if a.kind == "script" and slo.get("outcome_metric"):  # the script prints whatever it is told to, so it prints the goal's metric
        recipe["outcome_metric"] = recipe["parse"]["outcome"] = slo["outcome_metric"]
        recipe["unit"] = slo.get("unit") or recipe["unit"]
    path = Path(a.out) if a.out else m.root / "recipes" / "main.json"
    if path.exists() and not a.force:
        sys.exit(f"perfctl: {path} exists; pass --force to replace it, or --out for another file")
    write_json(path, recipe)
    pf = preflight.check(m, recipe, path)
    if a.kind == "script" and not (m.root / "bench" / "measure.py").exists():
        out({"written": str(path), "device": recipe["device"], "limits": recipe["limits"], "next": "write .perf/bench/measure.py: it prints one JSON "
             f"line per trial (at least 5) with the key '{recipe['parse']['outcome']}', plus the keys you name in parse.guards. "
             "Give each trial about a second of work, so a much faster version can still be measured and profiled. Then `perfctl measure`"}, True)
        return
    out({"written": str(path), "device": recipe["device"], "limits": recipe["limits"], "preflight_ok": pf["ok"],
         "preflight_failures": pf["failures"], "next": "edit `command` and `parse` for your workload, then `perfctl preflight --recipe "
         + str(path) + "`"}, True)


def cmd_checklist(a, m: Mission):
    from aiperf import checklist
    if a.set:
        try:
            checklist.set_state(m, a.set)
        except ValueError as e:
            sys.exit(f"perfctl: {e}")
    res = checklist.listing(m)
    if a.json:
        out(res, True)
        return
    print(f"quick wins to check ({len(res['todo'])} open, {len(res['done'])} done, {len(res['not_applicable_here'])} not for this machine or task):")
    signs = {x["id"] for x in checklist.items() if x.get("sign")}
    later = [it for it in res["todo"] if it["id"] in signs]
    for it in res["todo"] if a.full else [it for it in res["todo"] if it["id"] not in signs]:
        tag = " [outside the book]" if it.get("outside_book") else f" [{it.get('book_ref')}]"
        print(f"- {it['id']} ({it['state']}): {it['title']}{tag}")
        if a.full:
            print(f"    check: {it['how_to_check']}\n    change_key: {it['change_key']}")
    if later and not a.full:
        print(f"and {len(later)} that only matter when a measurement points there (perfctl checklist --full)")
    if not res["todo"]:
        print("nothing open: go on to profiling-led iterations")
    else:
        print(("" if a.full else "how to check them: perfctl checklist --full. ") + "Ignore what does not fit this program. "
              "Record each with: perfctl checklist --set <id>=met|unmet|na. Every unmet item gets its own contract, before and after.")


def cmd_scenario(a, m: Mission):
    from aiperf import scenarios
    if a.json:
        out(scenarios.load(), True)
    else:
        print(scenarios.markdown() if a.markdown else _guide(m, a.id) if a.id else scenarios.answer(a.id))


def _guide_for(m: Mission, words: str, beside: str = "", else_: str | None = None, areas: tuple | None = None) -> dict:
    """The guide nearest to these words, printed without being asked for, once each."""
    from aiperf import scenarios
    key = scenarios.sure(words, beside)
    key = key if key and (not areas or scenarios.area(key) in areas) else else_
    if not key or key in light.guided(m, ever=True):
        return {}
    light.note_guide(m, key, shown=True)
    return {"guide": scenarios.answer(key).splitlines(),
            "about_the_guide": "no guide's words are near enough to the goal, so this is the general one. The list: `perfctl scenario`" if key == else_ else f"nearest to \"{words}\". Another one fits better? `perfctl scenario <id>`"}


def _part_guide(m: Mission) -> dict:
    """The guide for the largest part still open, when a guide's words clearly name it."""
    p = light.next_open(m)
    from aiperf import specialist
    if not p or not specialist.words_count(m):
        return {}
    clear = _guide_for(m, p["name"], m.mission()["title"])
    if clear or not light.in_system(m) or "choose" in (specialist.due(m) or {}):
        return clear
    from aiperf import scenarios
    near = scenarios.closest(p["name"], beside=m.mission()["title"], failures=False)
    return {"guide_for_this_part": f"nearest by its words, not clearly: `perfctl scenario {near}`. Another one of the list may fit better"} if near and near not in light.guided(m, ever=True) else {}


def _guide(m: Mission, key: str) -> str:
    """The card, or the list when the id is unknown. An open light mission notes which one was read."""
    from aiperf import scenarios
    key = key.strip().lower()
    if scenarios.exists(key) and m.exists() and light.on(m) and m.mission().get("status") in ("active", "draft"):
        light.note_guide(m, key)
    before = nudge.before_the_guide(m) if scenarios.exists(key) else ""
    if before:
        nudge.guide_opened(m, key)
    return before + scenarios.answer(key)


def cmd_report(a, m: Mission):
    from aiperf import report
    text = report.build(m)
    path = Path(a.out) if a.out else m.root / "reports" / "report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = redact.clean(text)
    path.write_text(text)
    with contextlib.suppress(Exception):  # the story is told from the same record; a fault in telling it must not stop a mission from closing
        from aiperf import story
        story.save(m)
    print(text if a.print else f"written: {path}")


def cmd_story(a, m: Mission):
    from aiperf import story
    doc = story.save(m) if m.exists() else story.without(m)
    out(doc if a.json else story.markdown(doc) if m.exists() else story.no_mission(doc), a.json)


def cmd_missions(a, m: Mission):
    """All missions below some folders, read from their own records."""
    from aiperf import story
    doc = story.across([Path(f) for f in a.folders] or [m.root.parent])
    out(doc if a.json else story.table(doc), a.json)


def cmd_sweep(a, m: Mission):
    """Try up to six values of one parameter, two short captures each, and name the best. The winner still needs before/after."""
    c = load(a.contract)
    errs = C.sweep_errors(c)
    sw = (c.get("change") or {}).get("sweep")
    if not sw:
        sys.exit("perfctl: this contract declares no change.sweep")
    if errs:
        sys.exit("perfctl: " + "; ".join(errs))
    recipe = a.recipe or c["recipe"].get("file")
    if not recipe:
        sys.exit("perfctl: pass --recipe (the contract's recipe file)")
    if recipe_hash(load(recipe), Path(recipe)) != c["recipe"]["hash"]:
        sys.exit("perfctl: refused: the recipe's hash differs from the contract's recipe hash")
    n, direction = int(c["iteration"]), c["outcome_metric"]["direction"]
    rows = []
    for i, value in enumerate(sw["values"]):
        outp = m.root / "runs" / f"{n:03d}-sweep-{i}.json"
        res = do_capture(m, recipe, str(outp), label=f"sweep {sw['param']}={value}",
                         extra_env={sw["env"]: value, "AIPERF_SWEEP_TRIALS": a.trials}, repeat=1)
        rows.append({"value": value, "median": res["median"], "noise_pct": res["noise_pct"], "n": res["n"], "run": str(outp)})
    best = (min if direction == "lower" else max)(rows, key=lambda r: r["median"])
    spread = max(r["noise_pct"] for r in rows)
    others = [r for r in rows if r is not best]
    margin = min(abs(stats.gain_pct(r["median"], best["median"], direction)) for r in others) if others else 0.0
    res = {"iteration": n, "param": sw["param"], "env": sw["env"], "rows": rows, "best": best["value"],
           "clear_winner": margin > spread, "margin_pct": round(margin, 2), "noise_pct": round(spread, 2),
           "next": f"set {sw['param']}={best['value']} as the contract's one change, then run the normal before and after and `perfctl verdict`. "
                   "A sweep picks a value; it does not prove a gain."}
    write_json(m.root / "sweeps" / f"{n:03d}.json", res)
    out(res, True)


def cmd_search(a, m: Mission):
    """Hybrid search (flag parallel_search): one round of candidates for a contract's change.search."""
    import os
    import shlex
    import hashlib
    from aiperf import flags, search
    if not flags.on("parallel_search"):
        sys.exit("perfctl: search is off. It is an experimental mode behind a flag (AIPERF_FLAG_PARALLEL_SEARCH=on); "
                 "use `perfctl sweep` or one change per contract")
    c = load(a.contract)
    errs = C.validate(c) or C.search_errors(c)
    sr = (c.get("change") or {}).get("search")
    if not sr:
        sys.exit("perfctl: this contract declares no change.search")
    if errs:
        sys.exit("perfctl: " + "; ".join(errs))
    recipe_file = a.recipe or c["recipe"].get("file")
    if not recipe_file:
        sys.exit("perfctl: pass --recipe (the contract's recipe file)")
    recipe = load(recipe_file)
    if recipe_hash(recipe, Path(recipe_file)) != c["recipe"]["hash"]:
        sys.exit("perfctl: refused: the recipe's hash differs from the contract's recipe hash")
    if recipe.get("device") in ("edge",) or recipe.get("cluster") or recipe.get("launcher"):
        sys.exit("perfctl: refused: search runs on one local machine; multi-node and edge recipes stay one change at a time")
    rs = recipe.get("search") or {}
    layer = sr["layer"]
    if layer == "policy_code" and rs.get("offline_replay") is not True:
        sys.exit("perfctl: a policy_code search runs only on a recorded trace: set recipe.search.offline_replay to true for a "
                 "command that replays a trace through the policy (a simulator or replay harness), never live traffic")

    need_check = layer in ("kernel", "compiler_flags")
    if need_check and not rs.get("check"):
        sys.exit(f"perfctl: a {layer} search needs recipe.search.check: a command that exits 0 only when the candidate matches "
                 "the reference (torch.testing.assert_close or exact tokens). A fast wrong candidate must never be timed")
    for key in ("fingerprint", "check"):
        if rs.get(key):
            _refuse_live(m, rs[key], f"recipe.search.{key}")
    n = int(c["iteration"])
    spath = m.root / "searches" / f"{n:03d}.json"
    state = read_json(spath) or {"iteration": n, "layer": layer, "beam": sr.get("beam", 3), "change_key": c["change"]["key"]}
    if a.add:
        extra = load(a.add)
        cands = extra.get("candidates") if isinstance(extra, dict) else extra
        probe = dict(c, change=dict(c["change"], search=dict(sr, candidates=cands)))
        e2 = C.search_errors(probe)
        if e2:
            sys.exit("perfctl: " + "; ".join(e2))
    else:
        if state.get("rounds"):
            sys.exit("perfctl: round 1 already ran for this contract; pass --add FILE with the next round's candidates")
        cands = sr["candidates"]
    total = len(state.get("candidates") or {}) + len(cands)
    if total > C.SEARCH_MAX_TOTAL:
        sys.exit(f"perfctl: this search would hold {total} candidates; at most {C.SEARCH_MAX_TOTAL} per contract")
    pf = preflight.check(m, recipe, Path(recipe_file))
    if not pf["ok"]:
        sys.exit("perfctl: preflight refused to run this recipe:\n  - " + "\n  - ".join(pf["failures"]))
    from aiperf import platforms
    plat = platforms.get(pf["budget"].get("platform"))
    gpu = recipe.get("device") in ("gpu", "tpu")
    devices = [d.strip() for d in (a.devices or "").split(",") if d.strip()]
    jobs = a.jobs or (len(devices) if gpu and devices else 1 if gpu else min(4, os.cpu_count() or 1))
    if gpu and jobs > max(1, len(devices)):
        sys.exit("perfctl: on a GPU, parallel builds and checks need one device each (--devices 0,1,...); "
                 "candidates never share a device")
    budget = dict(pf["budget"])
    budget["memory_cap_gb"] = round(float(budget["memory_cap_gb"]) / max(1, jobs), 3)  # parallel jobs share the safe budget
    cwd = (Path(recipe_file).parent / recipe.get("cwd", ".")).resolve() if not os.path.isabs(recipe.get("cwd", ".")) else Path(recipe["cwd"])
    base_env = jobenv.build(recipe, _budget_env(pf))

    def shell(cmd, cand, device):
        cmd = cmd if isinstance(cmd, list) else shlex.split(cmd)
        env = dict(base_env, **{k: str(v) for k, v in cand["env"].items()})
        if device is not None:
            env["CUDA_VISIBLE_DEVICES"] = env["HIP_VISIBLE_DEVICES"] = str(device)
        g = plat.run(cmd, budget, cwd=cwd, env=env, timeout=rs.get("timeout_s", 600))
        if g["guard"]["killed"]:
            raise RuntimeError(f"guard stopped it: {g['guard']['reason']}")
        return g

    def build(cand, device):
        if not rs.get("fingerprint"):
            return None
        g = shell(rs["fingerprint"], cand, device)
        if g["returncode"] != 0:
            raise RuntimeError(f"fingerprint command failed ({g['returncode']}): {g['stderr'][-300:]}")
        return "bin:" + hashlib.sha256(g["stdout"].strip().encode()).hexdigest()[:16]

    def check(cand, device):
        if not rs.get("check"):
            return None
        return shell(rs["check"], cand, device)["returncode"] == 0

    ref = devices[0] if devices else None

    def time_one(cand, trials, label):
        i = len(list((m.root / "runs").glob(f"{n:03d}-search-*.json")))
        env = dict(cand["env"], AIPERF_SEARCH_TRIALS=trials, AIPERF_SWEEP_TRIALS=trials)
        if ref is not None:
            env["CUDA_VISIBLE_DEVICES"] = env["HIP_VISIBLE_DEVICES"] = ref
        return do_capture(m, recipe_file, str(m.root / "runs" / f"{n:03d}-search-{i:03d}.json"), label=label, extra_env=env, repeat=1)

    summary = search.run_round(state, cands, direction=c["outcome_metric"]["direction"], build=build, check=check, time_one=time_one,
                               jobs=jobs, devices=devices, screen_trials=a.trials, confirm_trials=a.confirm_trials,
                               confirm_rounds=a.confirm_rounds, need_check=need_check)
    write_json(spath, state)
    best = state["candidates"].get(summary["best"]) if summary["best"] else None
    out(dict(summary, layer=layer, jobs=jobs, file=str(spath), best_env=best["env"] if best else None,
             next=("set the best candidate as the contract's one change, then run the normal before and after and `perfctl verdict` "
                   "on the whole workload. A search picks; it does not prove a gain. Another round: perfctl search --contract C "
                   "--add next.json")), True)


def cmd_ncu_label(a, m: Mission):
    from aiperf import ncu
    res = ncu.label_file(Path(a.file), a.kernel)
    if not res["kernels"]:
        sys.exit(f"perfctl: no kernel metrics found in {a.file} (export with ncu --import R.ncu-rep --csv --page details)")
    out(res, True)


def cmd_distmatch(a, m: Mission):
    from aiperf import distmatch
    res = distmatch.judge(distmatch.compare_files(Path(a.ref), Path(a.cand)), a.max_kl, a.min_top1)
    if a.row:  # one JSON line, so a recipe command can end with it and parse.guards can read the dist_* keys
        print(json.dumps({k: res[k] for k in ("dist_kl_mean", "dist_kl_ub", "dist_top1_agree", "dist_lp_diff_p99") if k in res}))
    else:
        out(res, True)
    if res["verdict"] != "pass" and a.strict:
        sys.exit(3)


def cmd_flags(a, m: Mission):
    from aiperf import flags
    out({"flags": flags.listing(), "how": "set AIPERF_FLAG_<NAME>=value, or write config/flags.json at the plugin root. "
                                          "Every flag starts off until an evaluation shows it helps."}, True)


def cmd_regress(a, m: Mission):
    """Capture the baseline recipe and compare with the stored baseline. Exit 3 when it is worse beyond noise."""
    base = m.baseline()
    if not base:
        sys.exit("perfctl: no baseline to compare with")
    if recipe_hash(load(a.recipe), Path(a.recipe)) != base.get("recipe_hash"):
        sys.exit("perfctl: refused: this is not the baseline's recipe (hash differs), so the comparison would mean nothing")
    outp = a.out or str(m.root / "runs" / f"regress-{now_iso().replace(':', '').replace('+0000', 'Z')}.json")
    res = do_capture(m, a.recipe, outp, label="regression check")
    th = m.mission()["thresholds"]
    worse = -stats.gain_pct(base["median"], res["median"], base.get("direction", "lower"))
    bar = max(float(th["noise_multiple"]) * max(res["noise_pct"], base.get("noise_pct") or 0), float(th["min_effect_pct"]))
    guards = []
    for g in m.mission().get("guards") or []:
        v, lim, k = (res.get("guards") or {}).get(g["name"]), g["limit"], g["kind"]
        if v is not None and k in ("max", "min") and not (v <= lim if k == "max" else v >= lim):
            guards.append(f"{g['name']} = {v} breaks {k} {lim}")
    regressed = worse > bar or bool(guards)
    row = {"regressed": regressed, "baseline": base["median"], "now": res["median"], "worse_pct": round(worse, 2),
           "bar_pct": round(bar, 2), "broken_guards": guards, "run": outp,
           "summary": (f"REGRESSION: {worse:.1f}% worse than the baseline (noise bar {bar:.1f}%)" if worse > bar else
                       "REGRESSION: " + "; ".join(guards) if guards else
                       f"no regression: {worse:+.1f}% against the baseline, inside the noise bar of {bar:.1f}%")}
    out(row, True)
    if regressed:
        sys.exit(3)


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


def cmd_handoff(a, m: Mission):
    """Check (and with `write`, record) a request to another team: every claim must point to perfctl's own evidence."""
    from aiperf import handoff
    doc = load(a.file)
    res = handoff.write(doc, m) if a.action == "write" else handoff.check(doc, m)
    out(res, True)
    if not res["ok"]:
        sys.exit(1)


def cmd_platform(a, m: Mission):
    """Which platform adapter this mission uses, and every adapter the harness has or plans."""
    from aiperf import platforms
    inv = read_json(preflight.inventory_path(m)) if m.exists() else None
    declared = (m.inventory() if m.exists() else {}).get("platform")
    cat = platforms.catalog(inv)
    if inv is not None:
        cat["active"] = platforms.detect(inv, declared)
    if declared and declared not in platforms.REGISTRY:
        cat["declared_unavailable"] = declared
    if a.json:
        out(cat, True)
        return
    lines = [f"active: {cat['active']}" if cat["active"] else "active: unknown (run `perfctl inventory` first)"]
    if cat.get("declared_unavailable"):
        lines.append(f"workload.json declares platform '{declared}', which is not built; using {cat['active'] or 'none'}")
    for d in cat["registered"]:
        lines.append(f"  {d['name']:<14} {d['status']}: {d['summary']}; profilers {', '.join(d['profilers']) or 'none'}")
        lines.append(f"  {'':<14} evidence: {d['evidence']}")
    for d in cat["planned"]:
        lines.append(f"  {d['name']:<14} planned: {d['summary']}")
    out("\n".join(lines), False)


def _shared(cmds: list, m: Mission) -> bool:
    """True when a command changes a cluster or another system that more than this machine depends on."""
    return any(h["scope"] == "cluster" for c in cmds for h in livecheck.classify(c, m.root.parent).get("hits", []))


def cmd_approve(a, m: Mission):
    if a.last:
        # The newest request an agent wrote. The human reads it here and answers on the keyboard; a pipe cannot answer.
        reqs = sorted((m.root / "approval-requests").glob("*.json"))
        if not reqs:
            sys.exit("perfctl: no approval request in .perf/approval-requests/")
        req = read_json(reqs[-1]) or {}
        cmds = req.get("commands") or ([req["command"]] if req.get("command") else [])
        if not cmds or not req.get("rollback"):
            sys.exit(f"perfctl: {reqs[-1].name} must name the exact `command` (or `commands`) and the `rollback`")
        print(f"Approval request {reqs[-1].name}")
        for c in cmds:
            print(f"  command:  {c}")
        print(f"  reason:   {req.get('reason', '(none given)')}")
        print(f"  affects:  {req.get('blast_radius', '(not stated)')}")
        print(f"  rollback: {req['rollback']}")
        if not sys.stdin.isatty():
            sys.exit("perfctl: refused: `approve --last` asks a person on a terminal. Run it yourself in your own terminal, "
                     "or use the explicit form: perfctl approve --iteration N --command \"...\" --by NAME --rollback \"...\"")
        if input("Approve exactly this? [y/N] ").strip().lower() not in ("y", "yes"):
            sys.exit("not approved")
        if _shared(cmds, m) and not a.not_production:
            a.not_production = input("Is the target free of production traffic and data? [y/N] ").strip().lower() in ("y", "yes")
        a.iteration = int(req.get("iteration") or (reqs[-1].stem if reqs[-1].stem.isdigit() else 0))
        a.command, a.rollback = cmds, req["rollback"]
    if a.iteration is None or not a.command or not a.rollback:
        sys.exit("perfctl: approve needs --iteration, --command and --rollback (or --last to approve the newest request)")
    if _shared(a.command, m) and not a.not_production:
        sys.exit("perfctl: refused: this changes a cluster or another shared system. AIPERF does not change production systems in this release (D-027). If the target "
                 "serves no production traffic and holds no production data, say so with --not-production")
    n = a.iteration
    path = m.root / "approvals" / f"{n:03d}.json"
    row = {"iteration": n, "command_prefixes": a.command, "approved_by": a.by, "rollback": a.rollback,
           "approved_at": now_iso(), "revoked": False, **({"not_production": True} if a.not_production else {})}
    write_json(path, row)
    out(row, True)


def cmd_inventory(a, m: Mission):
    if a.cluster:
        return _cluster_inventory(a, m)
    if a.edge:
        return _edge_inventory(a, m)
    inv = hwprobe.probe()
    write_json(preflight.inventory_path(m), inv)  # the mission's file, or ~/.aiperf/inventory when there is no mission
    from aiperf import modeltypes
    det = modeltypes.record(m)  # static read of the project; never blocks
    if a.json:
        out(dict(inv, model=det), True)
    else:
        print("\n".join(hwprobe.summary_lines(inv)))
        print(f"model: {det['type'] or 'unknown'} ({det['confidence']} confidence from static evidence; "
              f"used only when declared in workload.json or the model_types flag is on)")
        print(f"\nwritten: {preflight.inventory_path(m)}" + (f" and {modeltypes.model_path(m).name}" if m.exists() else ""))
    job = _the_job(m, inv)
    if job and job["ok"]:
        print(f"perfctl: {job['why']}", file=sys.stderr)
    if any(f["severity"] == "block" and not (f["code"] == "GPU_PRESENT_UNUSABLE" and job and job["ok"]) for f in inv["findings"]):
        sys.exit(4)


def _cluster_inventory(a, m: Mission):
    """Probe every node through the mission's launcher (read-only) and merge: the odd node out is a finding."""
    from aiperf import platforms
    if not m.exists():
        sys.exit("perfctl inventory --cluster: needs a mission whose workload.json declares \"platform\": \"cluster\"")
    wl = m.inventory()
    cfg = platforms.cluster.config(wl)
    probs = platforms.cluster.config_problems(cfg)
    if wl.get("platform") != "cluster":
        probs.insert(0, "workload.json does not declare \"platform\": \"cluster\"")
    if probs:
        sys.exit("perfctl inventory --cluster: " + "; ".join(probs))
    inv = platforms.get("cluster", cfg=cfg).inventory()
    write_json(m.root / "inventory" / "cluster.json", inv)
    if a.json:
        out(inv, True)
    else:
        acc = inv.get("accelerator") or {}
        print(f"cluster: {acc.get('nodes', 0)} node(s), accelerator {acc.get('kind')} ({acc.get('status')}), {acc.get('count')} device(s) in all")
        for f in inv.get("findings") or []:
            print(f"  [{f['severity']}] {f['message']}")
        print(f"\nwritten: {m.root / 'inventory' / 'cluster.json'}")
    if not inv.get("usable") or any(f["severity"] == "block" for f in inv.get("findings") or []):
        sys.exit(4)


def _edge_inventory(a, m: Mission):
    """Read the edge device (ssh or adb, read-only): what it is, its power mode, one telemetry sample."""
    from aiperf import platforms
    wl = m.inventory() if m.exists() else {}
    if wl.get("platform") != "edge-remote":
        sys.exit("perfctl inventory --edge: workload.json must declare \"platform\": \"edge-remote\" and an \"edge\" block")
    inv = platforms.get("edge-remote", cfg=wl.get("edge") or {}).inventory()
    write_json(m.root / "inventory" / "edge.json", inv)
    out(inv, True) if a.json else print(f"edge: {inv.get('device')} at {inv.get('target')}: usable={inv.get('usable')} "
                                         f"{inv.get('l4t') or inv.get('model') or inv.get('note') or ''}")
    if not inv.get("usable"):
        sys.exit(4)


def cmd_model(a, m: Mission):
    """What kind of model the workload is: detect (static read, writes inventory/model.json), show, or types."""
    from aiperf import modeltypes
    if a.action == "types":
        out({t: modeltypes.describe(t) for t in modeltypes.TYPES}, a.json)
        return
    if a.action == "detect":
        if a.path:
            det = modeltypes.detect(Path(a.path))
        else:
            det = modeltypes.record(m)
        if a.json:
            out(det, True)
        else:
            print(det["why"] if det["type"] else "model type: unknown (no model code or config found)")
            for t, ev in (det.get("evidence") or {}).items():
                print(f"  {t} ({det['scores'][t]}): " + "; ".join(ev[:3]))
            if det.get("also_training"):
                print("  training code is here too: training is a second task, not the model's type")
            if not a.path and m.exists():
                print(f"written: {modeltypes.model_path(m)}")
        return
    eff = modeltypes.effective(m)
    res = dict(eff, **({"profile": modeltypes.describe(eff["type"])} if eff["type"] else {}))
    if a.json:
        out(res, True)
    elif eff["type"]:
        d = res["profile"]
        print(f"model type: {eff['type']} ({eff['source']}): {d['summary']}")
        print("  outcome metrics: " + ", ".join(f"{x['name']} ({x['direction']})" for x in d["outcome_metrics"]))
        print("  SLO questions: " + "; ".join(d["slo_questions"]))
        print("  accuracy guards: " + "; ".join(d["accuracy_guards"]))
        print(f"  memory: {d['memory']}")
        print("  agents: " + ", ".join(d["agents"]))
    else:
        print(f"model type: unknown ({eff['source']}). Set \"model_type\" in .perf/workload.json to one of "
              f"{', '.join(modeltypes.TYPES)}, or run `perfctl model detect` and turn on the model_types flag")


def cmd_cluster(a, m: Mission):
    """Cluster helpers that run nothing on the cluster: a Job manifest for a human to apply, and NCCL log reading."""
    from aiperf import platforms
    if a.action == "nccl-log":
        out(platforms.cluster.parse_nccl_debug(Path(a.file).read_text(errors="replace")), True)
        return
    cmd = a.cmd_args[1:] if a.cmd_args[:1] == ["--"] else a.cmd_args
    if not cmd or not a.image:
        sys.exit("perfctl cluster manifest: give --image and the command after --")
    cfg = platforms.cluster.config(m.inventory() if m.exists() else {})
    doc = platforms.get("cluster", cfg=dict(cfg, launcher="k8s-job")).manifest(cmd, a.image, a.name)
    path = m.root / "cluster" / f"{a.name}.json" if m.exists() else Path(f"{a.name}.json")
    write_json(path, doc)
    out({"manifest": str(path), "apply": f"kubectl apply -f {path}",
         "note": "applying it is a live change: ask the human to approve that exact command (perfctl approve), then read logs with "
                 f"kubectl logs -l job-name={a.name} --prefix"}, True)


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


def _before_times(m: Mission, cmd: list) -> dict:
    """What must be known before a command runs, so that part times in its output can be recorded afterwards."""
    if not m.baseline():
        return {"early": True}
    n = m.next_iteration()
    original = load(read_jsonl(m.baselines_history_path)[0]["source_run"])
    return {"n": n, "was": snapshot.scan(m, n, keep=False) if snapshot.manifest(m, n, "before") else None, "original": original,
            "places": outputs.places((original.get("outputs") or {}).get("rule") or {}, cmd, Path.cwd())}


def _times_seen(m: Mission, cmd: list, g: dict, kept: dict) -> None:
    """Record the part times that a command under `perfctl guard` printed, as `perfctl time` would."""
    wall, base = g["guard"].get("seconds", g["guard"]["wall_seconds"]), m.baseline()
    if kept.get("was") is not None:
        snapshot.note_generated(m, kept["n"], kept["was"])
    printed = (g["stdout"] or "") + "\n" + (g["stderr"] or "")
    found, alone, longer = light.longer_than_the_run(printed, wall, light.read_times(printed, wall), outputs.answer_text(m.root, kept["original"]) if kept.get("original") else "")
    if longer and base:
        print(f"perfctl guard: left out, because they are longer than the whole run: {', '.join(longer)}", file=sys.stderr)
    if len(found) < 2:  # one number can be anything: `perfctl time` is there to say that it is a part
        return
    if not base:
        print("perfctl guard: these part times are not on record, because the original was not measured yet. Run `perfctl measure`, then the same command as "
              "`perfctl time -- <command>`, before you change the program", file=sys.stderr)
        return
    recipe = load(str(m.root / "recipes" / "main.json"))
    away = light.other_place(recipe, cmd, snapshot.project(m))
    away = away or light.dropped_lines(m, cmd)
    answered = False if away else outputs.gave_answer(m.root, kept["original"], cmd, g["stdout"] or "", kept["places"], light.is_time, light.scripted(recipe))
    beside = None if answered is False else light.beside_copy(m, cmd)
    away, answered = beside or away, False if beside else answered
    whole = light.whole_seconds(base, wall, found)
    full = whole
    whole, runs = light.one_run(m, whole, wall, found, recipe, kept["original"])
    quick = light.too_quick(m, whole, wall, runs)
    away, answered = quick or away, False if quick else answered
    if alone or base["metric"] == "wall_seconds":
        found = light.side_by_side(found, whole, alone)
    if not found or sum(found.values()) > light.OVERLAP * whole:
        print("perfctl guard: these part times are not on record: they add up to more than the run. Use `perfctl time -- <command>` with parts that do not contain "
              "each other", file=sys.stderr)
        return
    shares = {k: v / whole for k, v in found.items()}
    if not light.note_times(m, shares, " ".join(cmd)[:300], whole, answered, runs if whole < full else None, beside, away):
        print("perfctl guard: these part times are not on record for the best version, because the project has changes that were not checked yet. " + light.copy_hint(m), file=sys.stderr)
        return
    if answered is not False:
        light.list_times(m, shares)
    print("perfctl guard: recorded as part times of the best version: " + ", ".join(f"{k} {v:.0%}" for k, v in sorted(shares.items(), key=lambda kv: -kv[1]))
          + (f". Claimed only: {away or 'the command did not give the program' + chr(39) + 's answer'}" if answered is False else "") + (f". Shares of one run of {whole:.3g} s: the measured command runs the program {runs} times" if whole < full else
             "" if runs or quick else f". Attention: {light.ask_runs(full, wall)}") + f". {light.advise(m)['why']}", file=sys.stderr)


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
    if preflight.needs_inventory(m):  # a copy of the project, or a folder without a mission: look at the machine first, as every heavy command requires
        write_json(preflight.inventory_path(m), hwprobe.probe())
        print("perfctl guard: the machine was inventoried first", file=sys.stderr)
    pf = preflight.check(m, {"device": a.device, "limits": limits, "ports": a.port or [], "command": cmd})
    for w in pf["warnings"]:
        print(f"perfctl guard: warning: {w}", file=sys.stderr)
    if not pf["ok"]:
        sys.exit("perfctl guard: refused:\n  - " + "\n  - ".join(pf["failures"]))
    b = pf["budget"]
    v = pf.get("vram")
    print(f"perfctl guard: RAM {a.memory_gb} GB declared, hard cap {b['memory_cap_gb']} GB (declared x1.5 at most), "
          f"CPUs {b['cpus']}, cgroup={guard.cgroup_available()}{'' if guard.cgroup_available() else ' (weaker: the cap is checked five times a second, not enforced by the kernel)'}"
          + (f"; GPU {v['vram_cap_gb']} GB declared (memory fraction {v['fraction']}), stopped if the card passes "
             f"{v['kill_used_gb']} GB in use" if v else ""), file=sys.stderr)
    kept = _before_times(m, cmd) if m.exists() and light.on(m) and m.status() == "active" else None
    try:
        g = guard.run(cmd, b, env=jobenv.build(None, _budget_env(pf), a.pass_env), timeout=a.timeout, **({} if kept else {"stdout": None, "stderr": None}))
    except guard.GuardRefused as e:
        sys.exit(f"perfctl guard: refused: {e}")
    except gpuwatch.ReachedForTheGpu as e:
        print(e.stdout, end="")
        print(e.stderr, end="", file=sys.stderr)
        raise
    if kept:  # held back to look for part times in it
        print(g["stdout"] or "", end="")
        print(g["stderr"] or "", end="", file=sys.stderr)
        if g["returncode"] == 0 and not g["guard"]["killed"]:
            _times_seen(m, cmd, g, kept)
    print("perfctl guard: " + json.dumps(g["guard"]), file=sys.stderr)
    sys.exit(g["returncode"] if not g["guard"]["killed"] else 137)


def _memory_gb(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a number of GB") from None
    if not preflight.valid_memory_gb(value):
        raise argparse.ArgumentTypeError("expected a positive finite number of GB")
    return value


def _record_limits(inv: dict, opt: dict) -> dict:
    limits = {}
    for key in ("memory-gb", "vram-gb"):
        if key in opt:
            try:
                limits[key.replace("-", "_")] = _memory_gb(opt[key])
            except argparse.ArgumentTypeError as e:
                sys.exit(f"perfctl: --{key}: {e}")
    if "memory_gb" not in limits:
        # As in a light recipe, leave room for changes in free RAM before preflight.
        budget = guard.budget(inv)
        limits["memory_gb"] = max(0.5, round(min(budget["available_gb"] * 0.5, budget["memory_cap_gb"] * 0.75), 1))
    return limits


def _in_record(argv: list, m: Mission) -> None:
    """`profile`, `where`, `time` and `measure` on a plain command while the record of /perf is open: under the guard, with nothing to set up. The hook writes down what they print."""
    import os
    from aiperf import inrecord
    name = next(x for x in argv if not x.startswith("-"))
    cmd, opt = inrecord.the_command(argv)
    if not cmd:
        best = trace.command(trace.folder(m))[0]
        cmd = shlex.split(best) if best else []
    if not cmd:
        sys.exit(f"perfctl {name}: give the command: perfctl {name} -- <command>")
    if name == "profile" and opt.get("device") == "gpu":
        return _profile_the_gpu(m, cmd, opt)
    run = inrecord.profiled(cmd) if name in ("profile", "where") else cmd
    if run is None:
        sys.exit(f"perfctl {name}: this times the functions of a Python program. For another one use its own profiler, `perf record` and `perf report` (in a container where perf may not read the counters: `valgrind --tool=callgrind`, then `callgrind_annotate`), or timers around its phases that print `<part>: <seconds> s`; "
                 "on a GPU the PyTorch profiler or Nsight Systems, whose trace `perfctl goodput <file>` reads. What they print is written down")
    if preflight.needs_inventory(m):
        write_json(preflight.inventory_path(m), hwprobe.probe())
    inv = read_json(preflight.inventory_path(m)) or {}
    acc = inv.get("accelerator") or {}
    if not opt.get("device") and (acc.get("status") == "usable" or inv.get("gpus")):
        device = "tpu" if acc.get("kind") == "tpu" else "gpu"
        sys.exit(f"perfctl {name}: this machine has a {device.upper()}: say --device {device} or --device cpu before --")
    limits = _record_limits(inv, opt)
    pf = preflight.check(m, {"device": opt.get("device") or "cpu", "limits": limits, "ports": [], "command": run, **({} if opt.get("device") else {"device_from": "inventory"})})
    if not pf["ok"]:
        sys.exit(f"perfctl {name}: refused:\n  - " + "\n  - ".join(pf["failures"]))

    def once() -> tuple:
        at = time.time()
        g = guard.run(run, pf["budget"], env=jobenv.build(None, _budget_env(pf)), timeout=float(opt.get("timeout") or 540))
        if g["returncode"] or g["guard"]["killed"]:
            print((g["stdout"] or "")[-3000:] + (g["stderr"] or "")[-3000:], file=sys.stderr)
            sys.exit(f"perfctl {name}: the command failed ({'stopped by the guard: ' + str(g['guard']['killed']) if g['guard']['killed'] else 'exit %s' % g['returncode']})")
        return time.time() - at, g
    try:
        took, g = once()
        if name == "time":
            print((g["stdout"] or "") + (g["stderr"] or ""), end="")
        elif name == "measure":
            runs = [took]
            while len(runs) < int(opt.get("runs") or (5 if took < 10 else 3)) and sum(runs) + took < 400:
                runs.append(once()[0])
            print((g["stdout"] or "")[-3000:].rstrip())
            print(f"wall_seconds: {', '.join('%.4g' % x for x in runs)}\nmedian_wall_s: {statistics.median(runs):.4g} s")
        else:
            shown = inrecord.table(g["stdout"] or "") or sys.exit("perfctl: the profiler printed no table; time the phases of the program instead")
            if inrecord.elsewhere(shown):
                sys.exit(f"perfctl {name}: this command waits for another process or thread most of the time. Give the command that it starts, or time the phases inside that program")
            print(shown)
            print("Own time of each function (tottime) in the main process; the profiler slows small functions down. Other processes and threads are not in it.")
    except guard.GuardRefused as e:
        sys.exit(f"perfctl {name}: refused: {e}")


def _profile_the_gpu(m: Mission, cmd: list, opt: dict) -> None:
    """A short sample of a GPU program under the guard: how long the GPU works, copies and waits, and its largest kernels. A try that fails is on record too, so the work can go on."""
    import subprocess
    from aiperf import gpuprofile, platforms, steps
    if preflight.needs_inventory(m):
        write_json(preflight.inventory_path(m), hwprobe.probe())
    inv, d = read_json(preflight.inventory_path(m)) or {}, trace.folder(m)
    limits = _record_limits(inv, opt)
    if "vram_gb" not in limits:
        vram = platforms.for_inventory(inv).guard_limits(inv, 0)
        if vram:
            limits["vram_gb"] = round(0.95 * vram["vram_cap_gb"], 2)

    def run(argv: list, seconds: float) -> tuple:
        pf = preflight.check(m, {"device": "gpu", "limits": limits, "ports": [], "command": argv})
        if not pf["ok"]:
            raise guard.GuardRefused("; ".join(pf["failures"]))
        g = guard.run(argv, pf["budget"], env=jobenv.build(None, _budget_env(pf)), timeout=float(opt.get("timeout") or 150 + 2 * seconds))
        killed = g["guard"]["killed"]
        return (f"stopped by the guard: {killed}" if killed else g["returncode"]), (g["stdout"] or "")[-3000:] + "\n" + (g["stderr"] or "")[-3000:]
    doc, why = None, ""
    try:
        doc, why = gpuprofile.take(cmd, m.root / "profiles" / "gpu", run)
    except (guard.GuardRefused, OSError, subprocess.SubprocessError) as e:
        why = str(e)
    why = redact.clean(why)
    gpuprofile.note(d, doc, why)
    if doc is None:
        steps.tell(d, "goodput", f"not measured: no profile of the GPU could be taken: {why[:400]}", "not_measured", "command")
        sys.exit(f"perfctl profile: no profile of the GPU could be taken: {why}. That is on record, and the first change is free now. If the reason is easy to repair, repair it and run this again; otherwise time the parts of the program")
    from aiperf import goodput
    print(goodput.text(doc))
    print(f"A sample of at most {doc['sampled_s']} s by {doc['from']}, kept in {doc['file']}. Profilers slow a program down, so take no total from it. One kernel that is large and not understood: Nsight Compute on that kernel only.")


def cmd_interaction(a, m):
    """Analyze a matched four-arm experiment in the original metric units."""
    from aiperf import interaction
    try:
        result = interaction.analyze(load(a.blocks), a.direction)
    except ValueError as e:
        sys.exit(f"perfctl interaction: {e}")
    out(result, True)


def cmd_timeline(a, m):
    """Inspect overlapping GPU intervals in a trace within a caller-specified step window."""
    from aiperf import timeline
    try:
        result = timeline.analyze(Path(a.trace), a.start_us, a.end_us, a.device, a.frame)
    except (OSError, ValueError) as e:
        sys.exit(f"perfctl timeline: {e}")
    out(result, True)


def cmd_mechanism(a, m):
    """Add a mechanism metric to a captured run from a registered profile: the sample share of matching frames.

    For recipes that print no mechanism counter. The share comes from a py-spy profile perfctl ran and registered
    (unaltered, SHA-256), so the number can be traced; the run's timings and digest are untouched."""
    from aiperf import profiler
    run = load(a.run)
    found = profiler.find(m.root, a.iteration, a.phase)
    tops = [m.root / profiler.top_path(Path(e["file"])) for e in found
            if e.get("tool") in ("py-spy", "callgrind", "nsys", "torch-profiler", "jax-profiler", "torch-xla-metrics", "rocprof", "rocprofv3",
                                 "trtexec", "tflite-benchmark")]
    tops = [t for t in tops if t.is_file()]
    if not tops:
        sys.exit(f"perfctl: no registered, unaltered profile with a readable table (py-spy, callgrind, or an nsys / torch "
                 f"profiler kernel table) for iteration {a.iteration} phase {a.phase}: take one with `perfctl profile` first")
    top = read_json(tops[-1])
    if a.frame == ["PROGRAM TOTALS"]:
        if top.get("unit") != "Ir":
            sys.exit("perfctl mechanism: 'PROGRAM TOTALS' is for callgrind profiles (total instructions)")
        hit = [{"frame": "PROGRAM TOTALS", "share": 1.0, "ir": top["samples"]}]
    elif a.frame == ["ALL KERNELS"]:
        if top.get("unit") != "ns":
            sys.exit("perfctl mechanism: 'ALL KERNELS' is for GPU kernel tables (nsys or torch profiler)")
        hit = [{"frame": "ALL KERNELS", "share": 1.0, "ns": top["samples"]}]
    elif a.frame == ["ALL"]:
        kind = "self" if a.kind == "inclusive" and top.get("unit") in ("ns", "count") else a.kind
        totals = {"self": "samples", "memcpy": "memcpy_ns", "cuda_api": "cuda_api_ns"}
        if top.get("unit") == "ns" and kind in totals:
            if not top.get(kind):
                sys.exit(f"perfctl mechanism: the requested {kind} table is unavailable in this profile")
            total = top.get(totals[kind], 0)
            hit = [{"frame": "ALL", "share": float(total > 0), "ns": total}]
        elif top.get("unit") == "count" and kind == "self":
            hit = [{"frame": "ALL", "share": 1.0, "count": top["samples"]}]
        else:
            sys.exit("perfctl mechanism: ALL requires a complete GPU time or count table; name CPU frames explicitly")
    else:
        rows = top.get(a.kind) or []
        if not rows and a.kind == "inclusive" and top.get("unit") in ("ns", "count"):
            rows = top.get("self") or []  # default inclusive means device self time for these tables
        if not rows and a.kind in ("memcpy", "cuda_api"):
            sys.exit(f"perfctl mechanism: the requested {a.kind} table is unavailable in this profile")
        hit = [r for r in rows if any(f in r["frame"] for f in a.frame)]
    if a.count:
        if top.get("unit") != "count":
            sys.exit("perfctl mechanism: --count needs a counts table (a PyTorch/XLA metrics report)")
        share = float(sum(r["count"] for r in hit))
    elif a.giga_instructions:
        if top.get("unit") != "Ir":
            sys.exit("perfctl mechanism: --giga-instructions needs a callgrind profile")
        share = round(sum(r["ir"] for r in hit) / 1e9, 4)
    elif a.kernel_ms:
        if top.get("unit") != "ns":
            sys.exit("perfctl mechanism: --kernel-ms needs a GPU kernel table (nsys or torch profiler)")
        share = round(sum(r["ns"] for r in hit) / 1e6, 4)  # milliseconds: write predicted_after in ms too
    else:
        share = round(sum(r["share"] for r in hit), 4)
    run.setdefault("mechanism", {})[a.name] = share
    run.setdefault("mechanism_source", {})[a.name] = {
        "profile": str(tops[-1].relative_to(m.root)), "iteration": a.iteration, "phase": a.phase, "kind": a.kind,
        "frames": a.frame, "matched": [r["frame"] for r in hit], "samples": top.get("samples")}
    write_json(Path(a.run), run)
    unit = "ms" if a.kernel_ms else "G instructions" if a.giga_instructions else "count" if a.count else "share of samples (0-1)"
    out({"run": a.run, "mechanism": {a.name: share}, "unit": unit, "matched": [r["frame"] for r in hit],
         "note": "" if hit else "no frame matched: the share is 0 (check the frame names in the .top.json)"}, True)


NOT_FOUND = "No python processes found"  # what py-spy says when it was not ready before the program ended, or when the program is not Python
FAST_RATE = 1000  # py-spy samples per second when the usual rate caught nothing


def cmd_profile(a, m):
    """Run a profiler under preflight and the guard, and register what it wrote (iteration, phase, SHA-256)."""
    import os
    from aiperf import profiler
    cmd = a.cmd_args[1:] if a.cmd_args[:1] == ["--"] else a.cmd_args
    recipe = load(a.recipe) if a.recipe else {}
    rlimits = recipe.get("limits") or {}
    if recipe and not cmd and not a.out:
        cmd = recipe["command"] if isinstance(recipe.get("command"), list) else shlex.split(recipe.get("command") or "")
    if not cmd:
        sys.exit("perfctl profile: name the recipe (--recipe .perf/recipes/main.json), or give the workload command (with --out, the full "
                 "profiler command) after --")
    a.memory_gb = a.memory_gb if a.memory_gb is not None else rlimits.get("memory_gb")
    a.vram_gb = a.vram_gb if a.vram_gb is not None else rlimits.get("vram_gb")
    a.cpus = a.cpus if a.cpus is not None else rlimits.get("cpus")
    where = {"device_from": recipe["device_from"]} if recipe.get("device_from") and not a.device else {}
    a.device = a.device or recipe.get("device")
    a.timeout = a.timeout if a.timeout is not None else recipe.get("timeout_s")
    if a.memory_gb is None or a.device is None:
        sys.exit("perfctl profile: --recipe, or --memory-gb and --device gpu|tpu|edge|cpu, are required, as for `perfctl guard`")
    if a.tool in profiler.WRAPPED and not a.out:
        out = profiler.output_path(m.root, a.iteration, a.phase, a.tool)
        full = profiler.WRAPPED[a.tool][1](out, a.rate) + cmd
    elif a.out:
        out, full = Path(a.out).resolve(), cmd
    else:
        sys.exit(f"perfctl profile: for {a.tool} give the full profiler command after -- and the file it writes with --out "
                 f"(perfctl builds the command itself only for {', '.join(profiler.WRAPPED)})")
    try:
        rel = out.relative_to(m.root.resolve())
    except ValueError:
        sys.exit(f"perfctl profile: the profile must be written under {m.root}/profiles, not {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    limits = {"memory_gb": a.memory_gb, "cpus": a.cpus}
    if a.vram_gb is not None:
        limits["vram_gb"] = a.vram_gb
    where = {**where, "cwd": recipe.get("cwd", ".")} if recipe else {}
    if recipe:
        limits = dict(rlimits, **{k: v for k, v in limits.items() if v is not None})
    pf = preflight.check(m, dict({"device": a.device, "limits": limits, "ports": recipe.get("ports") or [], "command": full}, **where),
                         Path(a.recipe) if recipe else None)
    if not pf["ok"]:
        sys.exit("perfctl profile: refused:\n  - " + "\n  - ".join(pf["failures"]))
    started = time.time()
    try:
        env = jobenv.build(recipe, _budget_env(pf))
        quiet = a.tool in profiler.WRAPPED and not a.out  # what the program and the profiler print is no part of the profile
        log = out.with_suffix(".log")
        with open(log if quiet else os.devnull, "w") as f:
            go = lambda c: guard.run(c, pf["budget"], cwd=(Path(a.recipe).parent / where["cwd"]).resolve() if recipe else None, env=env, timeout=a.timeout,  # noqa: E731
                                     stdout=f if quiet else None, stderr=f if quiet else None)
            with _window(m, a.device, env):
                g = go(full)
                if quiet and a.tool == "py-spy" and g["returncode"] != 0 and not g["guard"]["killed"] and NOT_FOUND in log.read_text(errors="replace"):
                    g = go(full)  # the program was over before py-spy had read a large Python for the first time; now it is in memory
                if quiet and a.tool == "py-spy" and a.rate < FAST_RATE and g["returncode"] == 0 and out.is_file() and not out.stat().st_size:
                    g = go(profiler.WRAPPED[a.tool][1](out, FAST_RATE) + cmd)  # over before the first sample, as a fixed program can be
    except guard.GuardRefused as e:
        sys.exit(f"perfctl profile: refused: {e}")
    if quiet and log.is_file():
        log.write_text(redact.clean(log.read_text(errors="replace")))
    if a.tool == "jax-profiler" and out.is_dir():
        # jax.profiler.trace(dir) writes plugins/profile/<run>/<host>.trace.json.gz: register the newest one
        traces = sorted((t for t in out.rglob("*.trace.json.gz") if t.stat().st_mtime >= started - 1), key=lambda t: t.stat().st_mtime)
        if traces:
            out, rel = traces[-1], traces[-1].relative_to(m.root.resolve())
    fresh = out.is_file() and out.stat().st_mtime >= started - 1 and out.stat().st_size > 0
    entry = {"iteration": a.iteration, "phase": a.phase, "tool": a.tool, "command": cmd, "file": str(rel),
             "ok": bool(fresh and g["returncode"] == 0 and not g["guard"]["killed"]), "returncode": g["returncode"],
             "seconds": round(time.time() - started, 2), "at": now_iso()}
    if fresh:
        entry.update(sha256=profiler.sha256(out), bytes=out.stat().st_size)
    append_jsonl(m.root / "profiles.jsonl", entry)
    summary = {k: entry[k] for k in ("iteration", "phase", "tool", "file", "ok")}
    top = None
    if fresh and a.tool in ("py-spy", "callgrind"):
        top = profiler.pyspy_top(out) if a.tool == "py-spy" else profiler.callgrind_top(out)
    elif fresh and a.tool in ("nsys", "torch-profiler", "jax-profiler"):
        top = profiler.gpu_kernel_top(out)  # device time per kernel or XLA op, when the file holds such a table
    elif fresh and a.tool == "torch-xla-metrics":
        top = profiler.torch_xla_metrics_top(out)
    elif fresh and a.tool in ("rocprof", "rocprofv3") and out.suffix == ".csv":
        top = profiler.rocprof_stats_csv(out.read_text(errors="replace")) or None
    elif fresh and a.tool == "trtexec":
        top = profiler.trtexec_profile_top(out)
    elif fresh and a.tool == "tflite-benchmark":
        top = profiler.tflite_op_profile_top(out)
    if top is not None and not (top.get("samples") or top.get("memcpy_ns") or top.get("cuda_api_ns")):
        top = None
    if top:
        top_path = profiler.top_path(out)
        write_json(top_path, top)
        summary["top_self"] = top["self"][:8]
        summary["top_json"] = str(top_path.relative_to(m.root.resolve()))
    out_obj = summary
    print(json.dumps(out_obj, indent=2))
    if not entry["ok"]:
        why = (f"exit {g['returncode']}" if g["returncode"] or g["guard"]["killed"]
               else "it wrote no samples: the run was too short to profile. Profile a longer run of the same code: a script in .perf/bench/ that repeats "
                    f"it, with `perfctl profile --iteration {a.iteration} --phase {a.phase} --tool {a.tool} --memory-gb ... --device ... -- <command>`; "
                    "`perfctl measure` and `perfctl try` then use that profile")
        said = f". Last lines of {log}:\n" + "\n".join(log.read_text(errors="replace").splitlines()[-12:]) if quiet else ""
        sys.exit(f"perfctl profile: no usable profile ({why}); recorded as not ok{said}")


def cmd_breakdown(a, m: Mission):
    """Write the time breakdown of an iteration from its registered profile, so tool, file, names and shares are right by construction."""
    from aiperf import profiler
    path = m.root / "breakdowns" / f"{a.iteration:03d}.json"
    if path.exists() and not a.force:
        sys.exit(f"perfctl: {path} exists; pass --force to replace it")
    entry = next((e for e in reversed(profiler.find(m.root, a.iteration, a.phase)) if (m.root / profiler.top_path(Path(e["file"]))).is_file()), None)
    if not entry:
        sys.exit(f"perfctl: no registered profile with a readable table for iteration {a.iteration} phase {a.phase}: run `perfctl profile` first")
    top = read_json(m.root / profiler.top_path(Path(entry["file"])))
    if top.get("unit") == "ns" and a.busy is None:
        sys.exit("perfctl: this table holds shares of accelerator time, and a breakdown needs shares of the whole step: pass --busy, "
                 "the measured fraction of the step in which the accelerator runs kernels (0 to 1)")
    if a.busy is not None and not 0 < a.busy <= 1:
        sys.exit("perfctl: --busy is a fraction from 0 to 1")
    items = profiler.shares(top, a.busy or 1.0)
    if not items:
        sys.exit("perfctl: the profile's table has no row of 1% or more")
    doc = {"iteration": a.iteration, "attributed_share": round(sum(i["share"] for i in items), 4), "method": f"perfctl breakdown from {entry['file']}",
           "items": [dict(i, regime=a.regime, share_basis="device_time" if top.get("unit") == "ns" else "unknown",
                          source_tool=entry["tool"], evidence_file=entry["file"]) for i in items]}
    write_json(path, doc)
    out({"written": str(path), "items": [{"name": i["name"], "share": i["share"]} for i in items], "note": f"every regime is set to {a.regime}: change the "
         "ones that wait rather than compute (io_bound, communication_bound, ...). A contract's bottleneck.name must be one of these names"}, True)


def _step(m: Mission, *argv: str) -> dict:
    """Run another perfctl command in this process and return what it printed. Its refusals end the whole command."""
    import contextlib
    import io
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            main(["--perf-dir", str(m.root), "--json", *argv])
    except SystemExit as e:
        if e.code:
            if not isinstance(e.code, str):  # its reason went to stdout
                print(buf.getvalue())
            print(f"perfctl: stopped at `perfctl {' '.join(argv[:2])}`", file=sys.stderr)
            raise
    try:
        return json.loads(buf.getvalue())
    except ValueError:
        return {}


def _profile_and_table(m: Mission, n: int, phase: str, tool: str, recipe: str) -> None:
    """Profile the recipe, unless this phase has a usable profile: any for before; for after only one of a command given by hand,
    since the code may have changed between two tries."""
    from aiperf import profiler
    cmd = load(recipe).get("command")
    cmd = cmd if isinstance(cmd, list) else shlex.split(cmd or "")
    if not any(e.get("tool") == tool and (phase == "before" or e.get("command") != cmd) for e in profiler.find(m.root, n, phase)):
        _step(m, "profile", "--iteration", str(n), "--phase", phase, "--tool", tool, "--recipe", recipe)


def _main_recipe(a, m: Mission) -> str:
    return a.recipe or str(m.root / "recipes" / "main.json")


def _tool(a, m: Mission, recipe: str) -> str:
    return a.tool or ("nsys" if load(recipe).get("device") == "gpu" else "py-spy")


def cmd_measure(a, m: Mission):
    """The baseline (if there is none), the before profile of the next iteration and its breakdown, in one command."""
    if light.on(m):
        if a.time:
            _refuse_live(m, a.time, "--time")
        began = time.time()
        _light_measure(a, m)
        if a.time:
            _time_too(a, m, began, "The part times of the best version:" if m.ledger() else "The part times of the original:", "the program is measured")
        return
    recipe = _main_recipe(a, m)
    _refuse_if_tampered(m, "measure")
    if snapshot.lost(m):
        sys.exit(f"perfctl: refused: {snapshot.lost_text(m)}")
    if m.open_contracts():
        sys.exit(f"perfctl: refused: contract {m.open_contracts()[0]:03d} is open. Finish it with `perfctl try`; the next profile comes after its verdict")
    if not m.mission().get("confirmed_by_user"):
        sys.exit("perfctl: refused: " + _unconfirmed(m.mission()) + " Requirements come before measurement.")
    if not outputs.checked_by(m, bool(load(recipe).get("outputs"))):
        sys.exit("perfctl: refused: " + outputs.NO_CHECK)
    tool = _tool(a, m, recipe)
    if tools.which(tool) is None:  # before the baseline's time is spent
        sys.exit(f"perfctl: {tool} is not installed: run `perfctl tools --install`, or name another profiler with --tool")
    res: dict = {}
    if not m.baseline():
        base = str(m.root / "runs" / "base.json")
        _step(m, "capture", "--recipe", recipe, "--out", base)
        b = _step(m, "baseline", "set", "--run", base, *(["--allow-noisy"] if a.allow_noisy else []))
        res["baseline"] = {k: b.get(k) for k in ("metric", "median", "unit", "noise_pct", "guards")}
        res["target"] = (m.mission().get("slo") or {}).get("target")
    n = m.next_iteration()
    _profile_and_table(m, n, "before", tool, recipe)
    if not (m.root / "breakdowns" / f"{n:03d}.json").exists():
        gpu = ["--busy", str(a.busy)] if a.busy is not None else []
        if tool != "py-spy" and not gpu:
            out(dict(res, iteration=n, next=f"the profile is registered. `perfctl breakdown --iteration {n} --busy <fraction of the step the accelerator is busy>` writes the breakdown"), True)
            return
        _step(m, "breakdown", "--iteration", str(n), *gpu)
    res["iteration"] = n
    res["breakdown"] = [{"name": i["name"], "share": i["share"]} for i in read_json(m.root / "breakdowns" / f"{n:03d}.json")["items"][:8]]
    step = nextstep.decide(m)
    res["next"] = {k: step[k] for k in ("action", "why", "hint") if k in step}
    out(res, True)


def cmd_try(a, m: Mission):
    """Measure the open contract's change: alternating runs, the after profile, the mechanism metric, and with --judge the verdict."""
    void = [int(p.stem) for p in sorted((m.root / "verdicts").glob("*.json")) if (read_json(p) or {}).get("verdict") == "void"]
    n = a.iteration or next(iter(m.open_contracts()), None) or (void[-1] if void else None)
    if n is None:
        sys.exit("perfctl: no contract is open: write .perf/contracts/NNN.json and make its change first")
    recipe, contract = _main_recipe(a, m), str(m.contract_path(n))
    c = load(contract)
    if a.judge:  # what the verdict will refuse is known before the runs
        _refuse_without_roles(m)
        why = _profile_missing(m, c)
        if why:
            sys.exit("perfctl: refused: " + why)
    runs = {p: str(m.root / "runs" / f"{n:03d}-{p}.json") for p in ("before", "after")}
    again = (read_json(m.verdict_path(n)) or {}).get("verdict") == "suspicious"
    res: dict = {"iteration": n}
    if again:  # the rule for an unexplained gain: one fresh after run, judged with --rerun
        runs["after"] = str(m.root / "runs" / f"{n:03d}-after-rerun.json")
        res["after"] = _step(m, "capture", "--recipe", recipe, "--out", runs["after"], "--label", "rerun")["median"]
    else:
        pair = _step(m, "capture-pair", "--contract", contract, "--recipe", recipe, *(["--rounds", str(a.rounds)] if a.rounds else []),
                     *(["--build", a.build] if a.build else []))
        res.update(before=pair["before"]["median"], after=pair["after"]["median"], round_gains_pct=[r["gain_pct"] for r in pair["rounds"]])
        if "open" in pair:
            out(dict(res, verdict="not decided yet", **pair["open"], next=pair["next"]), True)
            return
    tool, mech = _tool(a, m, recipe), c["mechanism_metric"]
    _profile_and_table(m, n, "after", tool, recipe)
    lacking = {p: f for p, f in runs.items() if (load(f).get("mechanism") or {}).get(mech["name"]) is None}
    if lacking and tool == "py-spy" and 0 <= float(mech["predicted_after"]) <= 1:
        args = [x for f in a.frame or [c["bottleneck"]["name"].rstrip(")")] for x in ("--frame", f)]
        res["mechanism"] = {p: _step(m, "mechanism", "--run", f, "--name", mech["name"], "--iteration", str(n), "--phase", p, "--kind", "self", *args)
                            ["mechanism"][mech["name"]] for p, f in lacking.items()}
    elif lacking:
        why = "a kernel table" if tool != "py-spy" else "a predicted_after that is not a share from 0 to 1"
        res["mechanism"] = (f"not measured, and not judged: the runs do not print '{mech['name']}', and it cannot be filled in from {why}. Add it with "
                            "`perfctl mechanism` for each run, then run `perfctl verdict`")
    if a.judge and not isinstance(res.get("mechanism"), str):
        v = _step(m, "verdict", "--contract", contract, "--before", runs["before"], "--after", runs["after"], *(["--rerun"] if again else []))
        res.update({k: v[k] for k in ("verdict", "reason", "flags", "warnings", "undo") if v.get(k)}, gain_pct=v.get("outcome", {}).get("gain_pct"),
                   guards={g["name"]: g["held"] for g in v.get("guards") or []}, verdict_file=str(m.verdict_path(n)))
    step = nextstep.decide(m)
    res["next"] = {k: step[k] for k in ("action", "why", "hint") if k in step}
    out(res, True)


def cmd_close(a, m: Mission):
    """End the mission when a stop rule (or the user) says so: status, cross-mission memory and the report."""
    if light.on(m):
        return _light_close(a, m)
    step = nextstep.decide(m)
    if step["action"] == "none":
        sys.exit(f"perfctl: {step['why']}")
    if step["action"] == "reapply" or m.open_contracts() or (step["action"] != "close" and not a.stopped):
        sys.exit(f"perfctl: refused: the mission is not finished. Next step: {step['action']}: {step['why']}"
                 + ("" if step["action"] == "reapply" or m.open_contracts() else ". If the user wants to end it here, pass --stopped \"<reason>\""))
    done = step["action"] == "close" and any(f["outcome"] == "done" for f in stoprules.evaluate(m)["fired"])
    raw = read_json(m.mission_path)
    raw.update(**({"stopped_because": a.stopped} if a.stopped else {}))
    m.set_status(raw, "done" if done else "stopped")
    kept = _step(m, "memory", "promote")
    _step(m, "report")
    out({"status": m.status(), "why": step["why"] if step["action"] == "close" else a.stopped, "report": str(m.root / "reports" / "report.md"),
         "remembered": kept.get("added")}, True)


def _closing_done(m: Mission) -> None:
    """The closing comparison lends the before copy to the original's files; give it back to the best version, also after a cut-off."""
    n = m.next_iteration()
    lent = snapshot.manifest(m, n, "before") or {}
    if "best_files" in lent:
        lent["files"] = lent.pop("best_files")
        write_json(snapshot.store(m) / f"{n:03d}-before.json", lent)
        (snapshot.store(m) / f"{n:03d}-after.json").unlink(missing_ok=True)


RATE = 100  # samples per second of `perfctl where`
UNEVEN_PCT = 10  # from here one number for a version's time says too much


_SEEN_PREFLIGHT_WARNINGS: set[str] = set()


def _warn_preflight(warnings: list[str], prefix: str = "perfctl: preflight warning") -> None:
    for w in warnings:
        if w not in _SEEN_PREFLIGHT_WARNINGS:
            _SEEN_PREFLIGHT_WARNINGS.add(w)
            print(f"{prefix}: {w}", file=sys.stderr)


def _shown(m: Mission, suppress_next: bool = False, **more) -> None:
    """What a light command prints: its result, where the mission stands and the next step."""
    stand = light.progress(m)
    if stand.pop("target_met", False) or (m.mission().get("slo") or {}).get("target_ratio_to_baseline") is not None:
        stand.pop("target", None)  # a target that is met, or that the user did not name, is no reason to stop
    out({**more, **stand, **({} if suppress_next else {"next": light.advise(m)["why"]})}, True)


def cmd_left(a, m: Mission):
    """The parts of the best version with their time, and which are still worth an attempt. `perfctl time` makes the list by itself."""
    _light_only(m)
    base = m.baseline()
    if not base:
        sys.exit("perfctl: run `perfctl measure` first")
    if light.edits(m):
        sys.exit("perfctl: " + _some(light.edits(m)) + " changed and was not measured, so this list would not be about the best version. Run `perfctl check` first")
    doc = light.leftovers(m)
    known = {p["name"]: p["share"] for p in doc["parts"]} if doc else {}
    if a.report:
        kept = m.root / "outputs" / f"{Path(a.report).name}.txt"
        if not re.fullmatch(r"report-\d+", a.report) or not kept.is_file():
            sys.exit("perfctl: --from takes the name of a report that `perfctl time -- <command>` kept, such as report-1")
        if read_json(kept.with_suffix(".json"), {}).get("version") != base["iteration"]:
            sys.exit(f"perfctl: {a.report} is about an earlier version. Run `perfctl time -- <the system's command>` again")
        gone = light.not_in(kept.read_text(), a.parts)
        if gone or not a.parts:
            sys.exit(f"perfctl: {a.report} does not show the number in: {', '.join(gone) or '(no part given)'}. Write \"<part>=<number as it stands in the report>\", with % for a share")
        try:
            shares = light.parse_parts(a.parts, base, {})[0]
            if sum(shares.values()) < 0.02 and any(re.search(r"\d\s*$", p) for p in a.parts):
                raise ValueError(f"these numbers add up to {sum(shares.values()):.1%} of the {base['median']:.4g} {base.get('unit') or ''} of the goal, so they seem to be in another unit. " + ("Write the unit too, such as \"<part>=103.7 s\"" if (base.get("unit") or "").lower() in light.SECONDS else "Give shares of the time: \"<part>=<percent>%\""))
            light.note_times(m, shares, a.report)
        except ValueError as e:
            sys.exit(f"perfctl: {e}")
        a.parts = [p.rpartition("=")[0].strip() for p in a.parts]
    seen = light.timings(m)
    try:
        parts, timed = light.parse_parts(a.parts or list(known), base, seen, known)
    except ValueError as e:
        sys.exit(f"perfctl: {e}")
    whole = [p for p, share in parts.items() if share >= light.WHOLE and p.split(" (")[0].strip().lower() in light.WHOLE_NAMES]
    if whole:
        sys.exit(f"perfctl: {whole[0]!r} is the whole program, not a part of it: time the steps inside it and list those. {light.TIME}")
    if not parts:
        sys.exit("perfctl: name the parts of the best version with their times: perfctl left \"load\" \"score\". " + light.TIME)
    doc = light.note_leftovers(m, parts, timed, _reasons(a.why, parts))
    todo = {p["name"] for p in light.open_parts(m, doc)}
    huge = [p["name"] for p in doc["parts"] if p["share"] >= light.HUGE_PART and p["name"] in todo]
    out({"of": base["median"], "parts": [{"part": p["name"], "share": p["share"], **({} if p["measured"] else {"claimed": "not measured"}), "state": "open" if p["name"] in todo else "small" if
                                          p["share"] < light.BIG_PART and not p["why"] else p["why"] or "tried"} for p in doc["parts"]],
         "no_name_yet": doc["unexplained"],
         **({"split": f"{', '.join(huge)} is half of the time or more: time the steps inside it (reading, copying, converting, computing, writing) and list those"}
            if huge else {}),
         "next": light.advise(m)["why"], **_part_guide(m)}, True)


def _reasons(items: list | None, parts, unnamed: bool = False) -> dict:
    """{part: what was measured} from --why "<part>=<what you measured>"."""
    whys = {}
    for w in items or []:
        name, _, why = w.partition("=")
        if not name.strip():
            sys.exit(f"perfctl: --why {w!r} names no part: write \"<part>=<what you measured>\" for one of: {', '.join([*parts, light.REST])}")
        if light.REST in whys and name.strip() not in parts and light.same_part(name.strip(), parts) not in parts:
            sys.exit(f"perfctl: --why {w!r}: there is a reason for {light.REST} already. Put both into one: --why \"{light.REST}=<all of it>\"")
        if name.strip().lower() in (light.REST, "rest", "the rest", "no name", "unnamed") and name.strip() not in parts and why.strip():
            whys[light.REST] = why.strip()
            continue
        name = light.same_part(name.strip(), parts)
        if name not in parts and why.strip() and unnamed and light.REST not in whys and not any(w.split("=")[0].strip().lower() == light.REST for w in items):
            whys[light.REST] = f"{name}: {why.strip()}"  # a name for the time that had none
            continue
        if name not in parts or not why.strip():
            sys.exit(f"perfctl: --why {w!r}: write \"<part>=<what you measured>\" for one of: {', '.join([*parts, light.REST])}")
        whys[name] = why.strip()
    return whys


def _light_goal(a) -> tuple[dict, list]:
    slo = {"outcome_metric": a.metric or "wall_seconds", "direction": a.better, "unit": a.unit or (None if a.metric else "s")}
    if a.target is not None:
        slo["target"] = a.target
    else:
        slo["target_ratio_to_baseline"] = a.ratio if a.ratio is not None else 0.5 if a.better == "lower" else 2.0
        if a.ratio is None:
            slo["nobody_named_a_number"] = True  # the ratio only fills the field: it is not a wish of the user
    guards = []
    for g in a.guard or []:
        name, _, limit = g.partition("=")
        kind, _, number = limit.partition(":")
        try:
            guards.append({"name": name, "kind": kind, "limit": float(number), **({} if a.output else {"checks_answer": True})})
        except ValueError:
            kind = ""
        if not name or kind not in C.GUARD_KINDS:
            sys.exit(f"perfctl: --guard {g!r}: write NAME=KIND:LIMIT, such as errors=max:0; KIND is one of {', '.join(sorted(C.GUARD_KINDS))}")
    return slo, guards


def cmd_start(a, m: Mission):
    """Open a light mission. One that is refused leaves the record that code keeps as it was."""
    d = trace.folder(m) if m.tracing() else None
    try:
        _start(a, m)
    except SystemExit:
        if d and (d / "closed.json").exists() and not (m.exists() and m.status() in ("draft", "active")):
            trace.reopen(m, d)
        raise


def _start(a, m: Mission):
    """Open a light mission in one command: machine check, goal, recipe and its preflight. The user then confirms the goal once."""
    from aiperf import doctor, recipes, scenarios
    if a.system and a.output:
        sys.exit("perfctl: with --system the program's files are not here, so --output cannot be compared. Give --guard NAME=KIND:LIMIT for a number that shows that the "
                 "work is still done and right, such as errors=max:0")
    if not a.output and not a.guard and not a.system:
        sys.exit("perfctl: name how to tell that the answer is still the same: --output FILE (the result file the program writes), --output - (what it "
                 "prints), or --guard NAME=KIND:LIMIT for a field the benchmark prints")
    if a.guide and not scenarios.exists(a.guide.strip().lower()):
        sys.exit(f"perfctl: there is no guide {a.guide!r}.\n{scenarios.answer(a.guide)}")
    if not a.keep:
        sys.exit("perfctl: add --keep \"<work the program must go on doing>\", from the user's words and the program's own description, such as --keep "
                 "\"reads and checks every row\". Repeat it for more. The answer check cannot see work that was left out")
    trace.replaced(m)
    m.archive()
    old = m.mission() if m.exists() else {}
    unguarded = old.get("in_system") and not old.get("guards") and not m.ledger()  # measured, and nothing yet shows that the work is still done
    unused = old.get("mode") == "light" and (not m.baseline() or unguarded) and not m.ledger() and not m.switches().get("paused")  # nothing is measured, so a better goal may replace it; another goal has to be confirmed again
    if m.exists() and unused and m.baseline():
        m.set_status(read_json(m.mission_path), "stopped")
        m.archive(same_work=True)
        old = {}
    if m.exists() and not unused and (old.get("confirmed_by_user") or old.get("status") != "draft" or m.baseline()):
        sys.exit(f"perfctl: a mission is open here already: {old.get('title')!r}. Run `perfctl next`")
    inv = hwprobe.probe()
    job = preflight.without_the_gpu(m, {"device": a.device, "command": a.run}, inv["accelerator"], snapshot.project(m) / (a.cwd or ".")) if _unread(inv) else None
    checks = doctor.run(inv, job=job)
    if not checks["ok"]:
        print(doctor.render(checks))
        sys.exit("perfctl: this machine failed the check, so nothing may run. Show the user the FAIL lines and their fixes"
                 + (f". {job['why']}. {job['fix']}" if COMMAND != "start" and job and not job["ok"] else ""))  # `finish` shows only this line
    itself = None if a.metric or a.system or a.guard or a.target is not None or a.output != outputs.PRINTED else light.measures_itself(shlex.split(a.run), snapshot.project(m))
    if itself:
        itself = None if itself == "wall_seconds" else itself
    if itself:
        a.metric, a.unit = itself, a.unit or ("ms" if itself.endswith("ms") else "s")
    whole = a.metric == "wall_seconds"
    a.metric = None if whole else a.metric
    by_name = not a.better and bool(a.metric) and bool(light.RATE.search(a.metric))
    a.better = a.better or ("higher" if by_name else "lower")
    slo, guards = _light_goal(a)
    recipe = recipes.light(a, slo, guards, inv, snapshot.project(m))
    bad = [*goal_problems({"slo": slo, "guards": guards}), *(f"{x} (here: --pass-env NAME)" for x in jobenv.problems(recipe))]
    if bad:  # before anything is written: the open mission and the user's yes to it stay
        sys.exit("perfctl: " + "; ".join(bad))
    named = nudge.wanted(a.title) if slo.get("nobody_named_a_number") else None
    m.init(a.title)
    (m.root / nudge.DECLINED).unlink(missing_ok=True)
    write_json(preflight.inventory_path(m), inv)
    raw = read_json(m.mission_path)
    begun = {"command": a.run, "outputs": a.output, "compare": a.compare, "rtol": a.rtol, "system": bool(a.system)}
    if raw.get("started_with") and raw["started_with"] != begun:  # the user said yes to another program or another check of its answer
        _switch(m, slo_confirmed=None)
    raw = {k: v for k, v in raw.items() if k not in ("in_system", "changes_with", "sent_back", "number_in_goal")}
    raw.update(title=a.title, mode="light", **({"in_system": True} if a.system else {}), **({"number_in_goal": named} if named else {}), **({"changes_with": a.changes_with} if a.changes_with else {}), started_with=begun, program=memory.print_of(a.run, snapshot.project(m)), slo=slo, guards=guards, constraints=dict(raw.get("constraints") or {}, work_to_keep=a.keep), budget=dict(raw.get("budget") or {}, max_iterations=30))
    write_json(m.mission_path, raw)
    if not m.inventory():
        write_json(m.inventory_path, {"workload": a.title, "nodes": 1})
    path = m.root / "recipes" / "main.json"
    write_json(path, recipe)
    pf = preflight.check(m, recipe, path)
    unseen = jobenv.used(jobenv.left_out(recipe), snapshot.project(m))
    unit = f" {slo['unit']}" if slo.get("unit") else ""
    if slo.get("target") is not None:
        goal = f"{slo['outcome_metric']} at {'most' if a.better == 'lower' else 'least'} {slo['target']:g}{unit}"
    elif slo.get("nobody_named_a_number"):
        goal = f"the best {slo['outcome_metric']} with the same answer, one checked step at a time from the largest part down. No number was asked for"
    else:
        r = slo["target_ratio_to_baseline"]
        goal = f"the best {slo['outcome_metric']} with the same answer, at least {(1 / r if a.better == 'lower' else r):.3g} times better than now"
    same = [f"{'what it prints' if a.output == outputs.PRINTED else a.output} stays the same" + (f", apart from `{a.metric}`, which is measured" if (recipe.get("outputs") or {}).get("leave_out") else "")] if a.output else []
    past, cpus = light.earlier(m) or [memory.line(e) for e in memory.same_program(m)[:3]], light.cpu_limit(recipe, snapshot.project(m), inv)
    own = None if a.metric or whole else light.own_time(recipe, snapshot.project(m))
    own = None if own == "wall_seconds" else own  # the whole command's time, which is measured already
    before = nudge.guide_before(m)
    if a.guide:
        light.note_guide(m, a.guide.strip().lower())
        opened = {"guide": scenarios.answer(a.guide).splitlines()}
    elif before:
        light.note_guide(m, before)
        opened = {"guide_you_opened": f"{before}. Go on by it; `perfctl scenario {before}` prints it again"}
    else:
        from aiperf import modeltypes
        plain = not a.system and (recipe["device"] == "cpu" or not a.device) and not modeltypes.detect(snapshot.project(m))["type"]  # no model here: a guide about models fits only by chance
        opened = _guide_for(m, a.title, else_=scenarios.GENERAL if a.system else "ordinary-program", areas=("platform",) if plain else None)
    sure = m.mission().get("confirmed_by_user")  # they may answer while the machine is checked
    out({**({"no_target_yet": f"your goal says \"{named}\", and no target was given. If that is about the measured number, run the same `start` again with --target <that number in {slo.get('unit') or 'the unit of the metric'}> (a factor: "
             "--ratio, 0.5 for half the time)"} if named else {}), **({"measured_by": f"the command measures the program itself and prints the time as `{itself}`, so that field is the number to improve, and it is left out of the answer. To time the whole "
             "command instead: `start` again with --metric wall_seconds"} if itself else {}),
         **({"its_own_time": f"the command's script seems to print a field `{own}`. If that is the time of the program's own work, run `start` again with --metric {own} (and --unit) before anything else: now the whole "
             "command is timed, with the start of a container or an interpreter in it"} if own else {}),
         "mission": str(m.root), "goal": goal, **({"without_the_gpu": f"{job['why']}. Tell the user"} if job else {}), **({"more_is_better": f"taken from the name {a.metric}. If less is better: `start` again with --better lower"} if by_name else {}), **({"tried_here_before": past} if past else {}), **({"what_changed_then": f"read this before the first change: {', '.join(told)}"} if (told := light.earlier_records(m)) else {}), **({"cpu_limit": cpus} if cpus else {}), "must_hold": same + [f"it still does this work: {k}" for k in a.keep] + [f"{g['name']} {g['kind']} {g['limit']:g}" for g in guards], "recipe": str(path),
         "limits": dict(recipe["limits"], device=recipe["device"]), **({"not_given_to_the_program": f"{', '.join(unseen)}: set in this shell and named in the project's code. If the program needs one, "
             "add its name to pass_env in the recipe before `perfctl measure`; the value is not stored"} if unseen else {}), **({"fix_before_measuring": pf["failures"]} if pf["failures"] else {}),
         **({"confirmed": "the user has confirmed this goal", "next": "`perfctl measure`"} if sure else {
             "next": "whoever started this session unattended confirms the goal from outside; you cannot, so do not try. Read the code, then run `perfctl measure` in a "
                     "call of its own: " + ("it goes on with the goal as provisional, so do not wait for anybody and do not end your turn here" if flags.on("provisional_goal") else "it starts once the goal is confirmed")} if attended.switched_on(snapshot.project(m)) else {
             "for_the_user_only": f"! python3 {Path(__file__).resolve()} confirm-slo --by <name>",
             "next": "tell the user the goal and what must hold in one sentence and give them the command above; only they can run it. Read the code, then run "
                     "`perfctl measure` in a call of its own. " + ("Do not wait for them: until they confirm, the goal is provisional, and the report says so" if flags.on("provisional_goal") else
                     "It knows whether they have confirmed, and starts if so")}),
         **({"before_the_first_change": light.unguarded(m)} if light.unguarded(m) else {}), **({"first_look": light.WIDE_LOOK} if a.system else {}), **opened}, True)


def _light_capture(m: Mission, name: str, label: str) -> str:
    """Time the program as it is now: 3 runs, up to 5 when they differ, or one run of a benchmark that prints its own trials."""
    path = str(m.root / "runs" / f"{name}.json")
    n = m.next_iteration()
    was = snapshot.scan(m, n, keep=False) if snapshot.manifest(m, n, "before") else None
    recipe = str(m.root / "recipes" / "main.json")
    keeps = load(recipe).get("outputs")
    first, once, began, earlier = {}, {}, doubts.start_of(), doubts.earlier_files(m.root)
    top = snapshot.project(m)
    just_before = doubts.stamps(top, doubts.written_since(top, began, set()))  # a file put in place a moment ago is not the run's
    own = {outputs.path_of(keeps, (Path(recipe).parent / load(recipe).get("cwd", ".")).resolve())} if keeps else set()

    def each(values):
        if name == "base" and not once:
            once.update(files=doubts.written_since(top, began, own), then=doubts.start_of())
        if keeps and not first and name == "base":  # does the program agree with itself?
            cwd = (Path(recipe).parent / load(recipe).get("cwd", ".")).resolve()
            p = m.root / "outputs" / "printed.txt" if keeps["file"] == outputs.PRINTED else outputs.path_of(keeps, cwd)
            if p.is_file():
                first["copy"] = m.root / "outputs" / f"first{p.suffix}"
                first["copy"].parent.mkdir(mode=0o700, exist_ok=True)
                first["copy"].write_bytes(p.read_bytes())
        return light.enough(values)

    if name == "base":
        snapshot.watch(m)
    do_capture(m, recipe, path, label, repeat=light.MAX_TRIALS, snap=False, each=each)
    if name == "base":
        snapshot.watch_ran(m)
    if was is not None:
        snapshot.note_generated(m, n, was)
    run = load(path)
    run["wrote"] = doubts.same_twice(once["files"], doubts.written_since(top, once["then"], own)) if once else {"same": doubts.written_since(top, began, own)}
    for f, stamp in doubts.stamps(top, just_before).items():
        if stamp == just_before[f]:
            run["wrote"]["same"].pop(f, None)
    run["left_by_earlier_runs"] = [f for f in earlier if (top / f).is_file()]
    if m.raw().get("trace"):  # a script that builds the program leaves it there: no stored result
        made = snapshot.compiled(m, [*run["wrote"]["same"], *run["left_by_earlier_runs"]])
        run["wrote"]["same"] = {f: x for f, x in run["wrote"]["same"].items() if f not in made}
        run["left_by_earlier_runs"] = [f for f in run["left_by_earlier_runs"] if f not in made]
    _log_run(m, path, run, pooled=True)
    kept = run.get("outputs")
    if first and kept:
        ok, _, why = outputs.compare(keeps, first["copy"], m.root / kept["copy"])
        first["copy"].unlink()
        if not ok:
            sys.exit(f"perfctl: the program does not give the same answer twice ({why}), so no change could be judged by it. "
                     + (f"The command seems to print its own time as `{own}`: leave out that field. " if (own := light.own_time(load(recipe), top)) else "") + "If the difference is only "
                     "rounding, set outputs.compare to json with an rtol in .perf/recipes/main.json. If it is random, fix the seed in the benchmark. "
                     "If a time, a date or a path changes each run, leave out only that: "
                     + light.ANSWER_SCRIPT + ". You may write both files now; the program itself stays as it is. Then run `perfctl measure` again")
        if light.empty(m.root / kept["copy"]):
            sys.exit("perfctl: the answer that would be compared is empty, so any change would pass. Let `outputs` in .perf/recipes/main.json name the real "
                     "result (\"-\" is what the command prints), then run `perfctl measure` again")
    return path


def _second_answer(m: Mission, command: str, name: str, original: dict) -> dict:
    """Run the program as it is now on the second input, untimed, and keep its answer. The files that the real run wrote are put back."""
    main = m.root / "recipes" / "main.json"
    _refuse_live(m, command, "--second")
    recipe = dict(load(str(main)), name="light-second", command=shlex.split(command), outcome_metric="wall_seconds", repeat=1,
                  parse={"outcome": "wall_seconds", "format": "wall"})
    recipe.pop("hash_files", None)
    second, top, n = main.with_name("second.json"), snapshot.project(m), m.next_iteration()
    write_json(second, recipe)
    was = snapshot.scan(m, n, keep=False) if snapshot.manifest(m, n, "before") else None
    names = [top / f for f in (original.get("wrote") or {}).get("same") or {}]
    if recipe["outputs"]["file"] != outputs.PRINTED:
        names.append(outputs.path_of(recipe["outputs"], (main.parent / recipe.get("cwd", ".")).resolve()))
    held = {p: p.read_bytes() for p in names if p.is_file() and p.stat().st_size <= doubts.MOST_BYTES}
    try:
        do_capture(m, str(second), str(m.root / "runs" / f"{name}-second.json"), "second input, not timed", repeat=1, snap=False)
    finally:
        for p, data in held.items():
            if not p.is_file() or p.read_bytes() != data:
                p.write_bytes(data)
    if was is not None:
        snapshot.note_generated(m, n, was)
    return load(str(m.root / "runs" / f"{name}-second.json"))


def _set_second(m: Mission, command: str) -> None:
    base = m.baseline()
    if m.ledger() or light.edits(m):
        sys.exit("perfctl: refused: the second input needs the original program's answer, so it can only be named before the first change")
    if not load(str(m.root / "recipes" / "main.json")).get("outputs"):
        sys.exit("perfctl: --second needs an answer to compare: this mission has no --output")
    run = _second_answer(m, command, "base", load(base["source_run"]))
    if light.empty(m.root / run["outputs"]["copy"]):
        sys.exit("perfctl: the program gives an empty answer for this second input: choose another")
    base["second"] = {"command": command, "outputs": run["outputs"]}
    journal.commit(m.root, "noting the second input", [(m.baseline_path, base, False)])


def _go_on_provisionally(m: Mission) -> bool:
    """The user has not answered yet. The light route works on files that it can put back, so it goes on with the goal as it stands now, marked as never confirmed (D-037).
    Not after a yes to another goal, not after the user took a yes back, and not for a goal that was changed after the original was measured."""
    raw, sw = read_json(m.mission_path) or {}, m.switches()
    if not flags.on("provisional_goal") or sw.get("slo_confirmed") or (sw.get("provisional") or {}).get("refused") or m.baseline() or m.mission().get("status") != "draft" or goal_problems(raw):
        return False
    _switch(m, provisional={"hash": confirmed_hash(raw), "slo": raw.get("slo") or {}, "at": now_iso()})
    m.set_status(raw, "active")
    return bool(m.mission().get("provisional"))


def _light_measure(a, m: Mission):
    """The original program's timing: what every later version is compared with."""
    if not m.mission().get("may_work") and not _go_on_provisionally(m):
        sys.exit("perfctl: refused: " + _unconfirmed(m.mission()) + " Requirements come before measurement.")
    if m.baseline() and a.second and not a.again:
        _set_second(m, a.second)
        _shown(m, second_input="each version is run once on it too, not timed, and its answer has to match the original's")
        return
    if m.baseline() and not a.again:
        _shown(m, note="the program was measured already; `perfctl check` measures a change")
        return
    recipe = load(str(m.root / "recipes" / "main.json"))
    if light.watch_scripts(recipe, snapshot.project(m)):  # a benchmark script that changes later counts as another recipe
        write_json(m.root / "recipes" / "main.json", recipe)
    if not recipe.get("outputs") and not m.mission().get("guards") and not light.in_system(m):
        sys.exit("perfctl: refused: nothing would show that the answer is still the same. Give the recipe `outputs` (the result file), or the mission a guard")
    if m.baseline() and (m.ledger() or light.edits(m)):
        sys.exit("perfctl: refused: --again measures the original program anew, and that is only possible before the first change")
    n = m.next_iteration()
    warn = None
    try:
        snapshot.take(m, n, "before")
    except (snapshot.Incomplete, OSError) as e:
        warn = f"the project's files could not be copied ({e}), so perfctl cannot put them back: keep your own copy, such as a git commit"
    path = _light_capture(m, "base", "original")
    run = load(path)
    missing = [g["name"] for g in m.mission().get("guards") or [] if g["name"] not in run["guards"]]
    if len(run["outcome"]["values"]) < light.MIN_TRIALS or missing:
        sys.exit(f"perfctl: refused: the benchmark " + (f"does not print {', '.join(missing)}" if missing else f"gave fewer than {light.MIN_TRIALS} timings"))
    slo, s = m.mission()["slo"], stats.summarize(run["outcome"]["values"])
    base = {"metric": run["outcome"]["metric"], "direction": slo.get("direction", "lower"), "unit": slo.get("unit") or run["outcome"].get("unit"), "values": run["outcome"]["values"],
            "median": s["median"], "noise_pct": s["noise_pct"], "recipe_hash": run["recipe_hash"], "guards": run["guards"], "source_run": path,
            "iteration": 0, "boot_id": hwprobe.boot_id(), "set_at": now_iso(), "reason": "original program",
            "peak": {"rss_gb": run["guard"]["peak_rss_gb"], "cap_gb": run["guard"]["memory_cap_gb"], "gpu_gb": run["guard"]["peak_gpu_used_gb"]}}
    writes = [(m.baseline_path, base, False), (m.baselines_history_path, base, True)]
    if slo.get("target_ratio_to_baseline") is not None:
        raw = read_json(m.mission_path)
        raw["slo"]["target"] = round(s["median"] * slo["target_ratio_to_baseline"], 6)
        if slo.get("nobody_named_a_number"):
            raw["target_is"] = "perfctl's own mark, half of the way to nothing or twice the rate: nobody asked for this number"
        writes.append((m.mission_path, raw, False))
    journal.commit(m.root, "setting the baseline", writes)
    other, tel = light.answer_changed(m, recipe), run.get("telemetry") or {}
    off = recipe.get("device_from") and tel.get("samples", 0) >= 3 and tel.get("job_seen_on_gpu") is False
    if a.second:
        _set_second(m, a.second)
    wrote, one = run.get("wrote") or {}, bool(recipe.get("outputs")) and not a.second
    _shown(m, runs=run["outcome"]["values"], goal=light.confirmed(m),
           **({"also_compared": sorted(wrote["same"])[:20]} if wrote.get("same") else {}),
           **({"not_compared": wrote["differs"][:20], "about_not_compared": "the program writes these differently each time: tell the user, or let the answer include what matters in them"}
              if wrote.get("differs") else {}),
           **({"one_input": "the answer is compared for this one input only. If the program takes others, name a small one now, before the first change: `perfctl measure --second "
                            "\"<command with another input>\"`. Each version then runs on it once, untimed"} if one else {}),
           **({"gpu_not_used": "this machine has a GPU and the program never used it, so it is judged as a CPU program. If it was meant to use the GPU, that is the first thing to repair: tell the user"} if off else {}),
           **({"warning": warn} if warn else {}), **({"tell_the_user": other} if other else {}))


def _light_only(m: Mission) -> None:
    if not light.on(m):
        sys.exit(f"perfctl: this mission is in {m.mission().get('mode')} mode, where a change needs a contract: run `perfctl next`")
    _refuse_if_tampered(m, "this")
    if not m.mission().get("may_work"):
        sys.exit("perfctl: refused: " + _unconfirmed(m.mission()))
    if m.mission().get("status") != "active":
        sys.exit(f"perfctl: the mission is {m.mission().get('status')}: run `perfctl next`")
    n = snapshot.swapped(m)
    if n:  # an earlier run was cut off while the older files were in place
        res = snapshot.swap(m, n, "after")
        if res["left_alone"]:
            sys.exit(f"perfctl: an earlier check was cut off and {res['left_alone'][0]['file']} could not be put back: {res['left_alone'][0]['why']}")
        if res.get("edits_kept"):  # what is in place now is not what the caller wrote last, so nothing may be measured under its name
            sys.exit(f"perfctl: nothing was measured or recorded. An earlier check was cut off while other files were in place, and version {n}'s are back now. "
                     f"What was edited since is kept as a copy: {', '.join(f'{f} in {c}' for f, c in res['edits_kept'].items())}. Bring that edit in again, then check it")
        print(f"perfctl: an earlier check was cut off; the files of version {n} are back in place", file=sys.stderr)
    _closing_done(m)


def _carry(m: Mission, n: int, files: dict) -> None:
    """The best version's files become the before copy of the next iteration; result files stay marked as such."""
    old = snapshot.manifest(m, n, "before") or {}
    beside = snapshot.scratch(m, old.get("files") or {}, files) if old else set()
    files = {f: x for f, x in files.items() if f not in beside}
    write_json(snapshot.store(m) / f"{n + 1:03d}-before.json", {"iteration": n + 1, "phase": "before", "at": now_iso(), "project": str(snapshot.project(m)),
                                                                "files": files, "generated": old.get("generated") or []})


def _own_build(a, recipe: dict, m: Mission) -> bool:
    """Does the measured command compile the program itself, as it shows or as --build none says?"""
    said = (a.build or "").strip().lower() == "none"
    if said:
        a.build = None
    return said or (not a.build and light.builds_itself(recipe, snapshot.project(m)))


def _spare_data(m: Mission, n: int, files: dict) -> dict:
    """New data files stay when a version is dropped: perfctl cannot know that they are not the user's."""
    stay = snapshot.spare(m, n, snapshot.data_files(files))
    return {"new_files_left_in_place": stay, "about_them": "they may be the user's. If you made one for this change only, and the best version would read "
            "it, remove it yourself"} if stay else {}


def _one_run(run: dict) -> float:
    return doubts.per_start(run) or 0.0


def _second_guard(m: Mission, n: int, second: dict, original: dict) -> dict:
    run = _second_answer(m, second["command"], f"{n:03d}", original)
    guard, why = outputs.guard(m.root, {"outputs": second["outputs"]}, run)
    return dict(guard, name="second_input") if guard else {"name": "second_input", "held": False, "check": why}


def cmd_check(a, m: Mission):
    """`_check`, and with --time the part times of the version when it was kept: one call instead of two."""
    if a.time:
        if not shlex.split(a.time):
            sys.exit("perfctl: --time takes the command that prints the part times, in quotes")
        _refuse_live(m, a.time, "--time")
    had, began = len(m.ledger()), time.time()
    if getattr(a, "copy", None):
        _from_copy(a, m)
    _check(a, m)
    led = m.ledger()
    if getattr(a, "copy", None) and len(led) > had and led[-1]["verdict"] in ("accept", "reject"):
        from aiperf import copies
        if led[-1]["verdict"] == "reject":
            copies.tidy(m, led[-1]["iteration"], [a.copy])
        copies.drop(m, [a.copy])
    if not a.time or len(led) == had or led[-1]["verdict"] != "accept":
        return
    if _time_too(a, m, began, "The part times of the kept version:", "the version is kept") and a.close and light.advise(m)["action"] == "close":
        print("Nothing big is left, so the mission ends:")
        cmd_close(argparse.Namespace(stopped=None, left=None, from_record=False, build=a.build, why=None, json=a.json), m)


def _from_copy(a, m: Mission) -> None:
    """Bring the change of a copy into the project; what follows is a check like any other."""
    from aiperf import copies
    _light_only(m)
    doc = copies.load(m)
    if a.copy not in doc:
        sys.exit(f"perfctl: --from: there is no copy {a.copy!r}. {'There are: ' + ', '.join(doc) if doc else 'None stands'}")
    try:
        files = copies.bring(m, a.copy)
    except ValueError as e:
        sys.exit(f"perfctl: refused, and nothing was changed: {e}")
    a.part = a.part or [doc[a.copy]["part"]]
    seen = doc[a.copy].get("result") or {}
    if seen.get("verdict") == "faster" and not a.untimed and not light.timings(m):  # another copy was kept since the parts were timed
        a.untimed = f"timed as a whole in its own copy, beside the unchanged version {seen['version'] - 1}: {seen['times_better']} times better"
    print(f"perfctl: brought into the project from copy {a.copy}: {_some(files)}", file=sys.stderr)


def _several(m: Mission) -> None:
    """What `perfctl copies` needs: a light mission on this machine with a measured original."""
    if not light.on(m):
        sys.exit("perfctl: copies are for the light route; in quick and full mode a contract's search has its own (recipe.search.separate_copies)")
    if light.in_system(m):
        sys.exit("perfctl: this mission changes a system that is reached through commands, and there is only one of it: one change at a time")
    if not m.baseline():
        sys.exit("perfctl: nothing to copy yet: run `perfctl measure` on the original program first")
    if m.mission().get("status") != "active":
        sys.exit(f"perfctl: the mission is {m.mission().get('status')}: run `perfctl next`")


def _no_timing(m: Mission):
    """Hold the machine for a build: it would slow down a timing of another project, and that timing would not show why."""
    return window.alone([("machine", True)], f"a build of `perfctl {COMMAND}` in {m.root.resolve().parent.name}",
                        min(window.LONGEST_WAIT_S, max(30, _call_seconds() - (time.monotonic() - STARTED))))


def cmd_copies(a, m: Mission):
    """Several ideas at once, each in its own copy of the best version: new, compare, link, list, drop."""
    from aiperf import copies
    if a.action == "drop":
        gone = copies.drop(m, a.what or None)
        out({"dropped": gone, "left": sorted(copies.load(m))}, True)
        return
    if a.action == "list":
        out({k: {"part": r["part"], "idea": r["idea"], "folder": str(copies.folder(m, k)), "changed": list(copies.changed(m, k)), "result": r.get("result")}
             for k, r in copies.load(m).items()}, True)
        return
    _several(m)
    if a.action == "link":
        try:
            for k in copies.load(m):
                copies.link(m, k, a.what)
        except ValueError as e:
            sys.exit(f"perfctl: {e}")
        out({"linked": a.what, "in": sorted(copies.load(m))}, True)
        return
    if a.action == "compare":
        with integrity.alone(m.root, "copies compare"):
            _compare_copies(a, m)
        return
    try:
        copies.recipe_for(m, copies.CONTROL)
        ideas = []
        doc, base = light.leftovers(m), m.baseline()
        for x in a.what:
            part, sep, idea = x.partition(": ")
            if not sep or not idea.strip():
                raise ValueError(f"{x!r}: write each idea as \"<part>: <what you change and why it helps>\"")
            if part.strip().lower() != light.EVERYTHING:
                light.parse_parts([part.strip()], base, light.timings(m), {p["name"]: p["share"] for p in doc["parts"]} if doc else {})
            ideas.append((part.strip(), idea.strip()))
        if not ideas:
            raise ValueError("name the ideas: `perfctl copies new \"<part>: <idea>\" \"<part>: <idea>\"`")
        made = copies.new(m, ideas, a.link or [])
        lost = copies.missing(m, copies.load(m)[next(iter(made))]["files"], a.link or [])
    except (ValueError, OSError) as e:
        sys.exit(f"perfctl: no copy was made: {e}")
    out({"copies": {k: str(copies.folder(m, k)) for k in made}, **({"not_in_the_copies": lost, "about_them": "git ignores them. What the program only reads: --link <path>. It is the project's own then, so what a run writes there is written in the project"} if lost else {}),
         "next": "write each idea in its own folder, small ones yourself in one go. Then `perfctl copies compare`" + (" --build \"<command>\" for a compiled program" if not light.builds_itself(load(str(m.root / "recipes" / "main.json")), snapshot.project(m)) else ""),
         "briefs": {k: copies.brief(m, k) for k in made}}, True)


def _build_copies(m: Mission, names: list[str], command: str) -> dict:
    """Build all copies side by side; together they stay under the job's memory limit. Returns {name: why it failed}."""
    from concurrent.futures import ThreadPoolExecutor
    from aiperf import copies, platforms
    if str(snapshot.project(m)) in command:
        sys.exit("perfctl: --build names the project by its full path, so every copy would build the project: use a path from the project's top")
    _refuse_live(m, command, "--build")
    path = copies.recipe_for(m, copies.CONTROL)
    recipe = load(str(path))
    pf = preflight.check(m, recipe, path)
    if not pf["ok"]:
        sys.exit("perfctl: preflight refused to build:\n  - " + "\n  - ".join(pf["failures"]))
    jobs = min(len(names), 4, os.cpu_count() or 1)
    budget = dict(pf["budget"], memory_cap_gb=round(float(pf["budget"]["memory_cap_gb"]) / jobs, 3))
    env, plat = jobenv.build(recipe), platforms.get(pf["budget"].get("platform"))

    def one(name):
        was = copies.here(m, name)
        g = plat.run(shlex.split(command), budget, cwd=copies.folder(m, name), env=dict(env, **copies.surroundings(m, name, env)), timeout=3600)
        return name, was, (g["guard"].get("reason") or _said(g)) if g["guard"]["killed"] or g["returncode"] != 0 else None

    failed = {}
    with _no_timing(m), ThreadPoolExecutor(jobs) as pool:
        done = list(pool.map(one, names))
    for name, was, why in done:
        if name != copies.CONTROL:
            copies.note_generated(m, name, was)
        if why:
            failed[name] = why[-600:]
    return failed


def _note_copies(m: Mission, doc: dict, res: dict, gains: dict, same: bool) -> None:
    """An idea that did not gain in its copy counts as a try at its part; one that did goes on record with its check."""
    seen, had = light.timings(m), {(x.get("attempt") or x.get("unjudged"), x.get("version")) for x in read_jsonl(m.root / "timings.jsonl")}
    for k, r in res.items():
        row = doc[k]
        if (row["idea"], m.baseline()["iteration"]) in had:
            continue
        if r["verdict"] in ("failed", "does not build", "wrong answer"):
            light.note_unjudged(m, m.next_iteration(), row["idea"], f"in a copy: {r['verdict']}: {r['why']}")
        elif r["verdict"] == "not faster" and not same and row["part"].lower() in seen:
            light.note_attempt(m, row["idea"], {row["part"]: seen[row["part"].lower()]}, light.WHOLE_IN_COPY)


def _compare_copies(a, m: Mission) -> None:
    """Build the copies side by side, then time them one after another beside an unchanged copy. Wrong answers and slow ones leave after a round."""
    from aiperf import copies
    _light_only(m)
    doc = {k: r for k, r in copies.load(m).items() if not a.what or k in a.what}
    if not doc:
        sys.exit("perfctl: no copy to compare. Make them with `perfctl copies new`")
    base = m.baseline()
    original = load(read_jsonl(m.baselines_history_path)[0]["source_run"])
    lower = base["direction"] == "lower"
    res, names, links = {}, [], []
    for k, r in sorted(doc.items()):
        if r.get("version") != base["iteration"]:
            bad = copies.update(m, k)
            if bad:
                res[k] = {"verdict": "conflicts with newer best version", "why": f"both changed: {', '.join(bad)}"}
                continue
        if not copies.changed(m, k):
            res[k] = {"verdict": "unchanged", "why": "no file differs from the best version"}
        else:
            names.append(k)
            links = list(dict.fromkeys([*links, *(r.get("links") or [])]))
    if not names:
        out({"copies": res}, True)
        return
    left = lambda: _call_seconds() - (time.monotonic() - STARTED)  # noqa: E731
    one = 0.0
    try:
        copies.control(m, links)
        recipes = {k: copies.recipe_for(m, k) for k in [copies.CONTROL, *names]}
        lost = copies.missing(m, doc[names[0]]["files"], links)
        about = f" Not in the copies, because git ignores it: {', '.join(lost)}. What the program reads: `perfctl copies link <path>`." if lost else ""
        if a.build:
            failed = _build_copies(m, [copies.CONTROL, *names], a.build)
            if copies.CONTROL in failed:
                sys.exit(f"perfctl: nothing was timed: the unchanged best version does not build in a copy.{about} {failed[copies.CONTROL]}")
            res.update({k: {"verdict": "does not build", "why": v} for k, v in failed.items()})
            names = [k for k in names if k not in failed]
        env, times = jobenv.build(load(str(recipes[copies.CONTROL]))), {k: [] for k in [copies.CONTROL, *names]}
        for r in range(copies.ROUNDS):
            if not names or r and one * (len(names) + 1) > left() and not a.long:
                break
            order = [copies.CONTROL, *names]
            began = time.monotonic()
            for k in order[r % len(order):] + order[:r % len(order)]:
                path, was = str(m.root / "runs" / f"copy-{k}-round{r + 1}.json"), copies.here(m, k)
                try:
                    do_capture(m, str(recipes[k]), path, f"copy {k}, round {r + 1}", extra_env=copies.surroundings(m, k, env), repeat=1, snap=False)
                    run, why = load(path), None
                    guard, no = outputs.guard(m.root, original, run)
                    wrong = no or (None if not guard or guard["held"] else guard["check"])
                except SystemExit as e:
                    run, wrong, why = None, None, str(e.code)
                except OSError as e:
                    run, wrong, why = None, None, f"it cannot be started: {e}"
                if k == copies.CONTROL and (why or wrong):
                    sys.exit(f"perfctl: nothing was compared: the unchanged best version {'fails' if why else 'gives another answer'} in a copy.{about} {why or wrong}")
                if k != copies.CONTROL:
                    copies.note_generated(m, k, was)
                if why or wrong:
                    res[k] = {"verdict": "failed" if why else "wrong answer", "why": (why or wrong)[-600:]}
                    names.remove(k)
                    times.pop(k)
                else:
                    times[k].append(stats.median(run["outcome"]["values"]))
            one = (time.monotonic() - began) / len(order)
            now = copies.rank(times, lower)
            names = [k for k in names if stats.median(now[k]) * copies.SLOWER >= 1]
    finally:
        shutil.rmtree(copies.folder(m, copies.CONTROL), ignore_errors=True)
        for p in (m.root / "recipes").glob("copy-*.json"):
            p.unlink(missing_ok=True)
    gains = copies.rank(times, lower)
    same = copies.all_alike(gains)
    for k, v in copies.verdicts(gains).items():
        res[k] = {"verdict": v, "times_better": round(stats.median(gains[k]), 3), "median": stats.median(times[k]), "rounds": len(times[k])}
    _note_copies(m, doc, res, gains, same)
    for r in res.values():
        r["version"] = m.next_iteration()
    copies.keep_results(m, res)
    good = sorted((k for k, r in res.items() if r["verdict"] == "faster"), key=lambda k: -res[k]["times_better"])
    said = {}
    if same:
        said["warning"] = ("every copy ran as fast as the unchanged one. If that cannot be true, the command runs the project's own files, for example through an installed package: then "
                           "check the ideas in the project, one after another. Nothing was recorded as tried")
    if good:
        said["next"] = f"`{copies.check_line(m, good[0])}`: only a check decides and records" + (f". Then the same for {', '.join(good[1:])}, on top of what was kept" if good[1:] else "")
    else:
        said["next"] = "none was clearly faster. `perfctl copies drop`, then another kind of idea" if not same else "`perfctl copies drop` when you are done with them"
    out({"unchanged_best_version": stats.median(times[copies.CONTROL]) if times[copies.CONTROL] else None, "unit": base.get("unit"),
         "copies": {k: dict({x: y for x, y in r.items() if x != "version"}, idea=doc[k]["idea"], files=list(copies.changed(m, k))) for k, r in res.items()}, **said}, True)


def cmd_wait(a, m: Mission):
    """Wait until the perfctl command that runs in the background has ended, then say the next step."""
    from aiperf import copies
    while copies.busy(m):
        if time.monotonic() - STARTED > _call_seconds():
            sys.exit(f"perfctl: {copies.busy(m)} is still working: run `perfctl wait` again")
        time.sleep(0.5)
    cmd_next(a, m)


def _time_too(a, m: Mission, began: float, title: str, done: str) -> bool:
    """The part times in the same call as the step before them. A failure here takes nothing back."""
    if time.time() - began > _call_seconds() / 2:
        print(f"perfctl: the part times were left for a call of their own, because this one took long already: `perfctl time -- {a.time}`")
        return False
    print(title)
    try:
        cmd_time(argparse.Namespace(cmd_args=shlex.split(a.time), guide=None, parallel=False, runs=None, tried=None, part=None, json=a.json), m)
    except SystemExit as e:
        print(f"perfctl: {done}, but its part times are not on record. {e.code}")
        return False
    return True


def _check(a, m: Mission):
    """Time the program as it is now, compare its answer with the original's, and keep it or put the best version back."""
    _light_only(m)
    base = m.baseline()
    if not base:
        sys.exit("perfctl: nothing to compare with yet: run `perfctl measure` on the original program first")
    doc = light.leftovers(m)
    try:
        parts, timed = light.parse_parts([p for p in ",".join(a.part or []).split(",") if p.strip()], base, light.timings(m),
                                         {p["name"]: p["share"] for p in doc["parts"]} if doc else {}, untimed=True)
    except ValueError as e:
        sys.exit(f"perfctl: --part {e}")
    if not parts:
        known = ", ".join(p["name"] for p in doc["parts"]) if doc else ""
        sys.exit(f"perfctl: add {light.PART}: the part of the best version that this change speeds up. The record needs it: what was slow, "
                 f"what you changed and why it should help. {f'Its parts: {known}' if known else light.TIME}")
    if a.outside and not light.in_system(m) and m.mission().get("provisional"):
        sys.exit("perfctl: not timed. The goal is provisional, and perfctl cannot take back a change outside this folder, so this one needs the user's yes first: show them the goal and the change, and ask "
                 "them to run `perfctl confirm-slo --by <name>` (you cannot run it). Changes to the files here go on without it")
    a.outside = a.outside or light.in_system(m)
    if light.unguarded(m):
        sys.exit(f"perfctl: not timed yet. {light.unguarded(m)}. If the system was changed already, take the change back first")
    a.does = light.paired((m.mission().get("constraints") or {}).get("work_to_keep") or [], a.does or [])
    order = light.order_of(m, parts, a.why)
    if a.untimed:
        order["untimed"] = a.untimed
    claimed = set(parts) - timed
    keep = (m.mission().get("constraints") or {}).get("work_to_keep") or []
    if keep and (a.less or "").strip().lower() != "none":
        sys.exit(f"perfctl: does this version skip, shorten, sample or take from an earlier run any of the work that has to stay ({'; '.join(keep)}), or other "
                 "work the program did? If not, add --less none. "
                 + ("If it does, it is not a faster version of the same program: put that work back. " if a.less else "If it does, put that work back. ")
                 + "Only the user can drop it: change constraints.work_to_keep in .perf/mission.json and ask them to confirm the goal again")
    if light.spent(m):
        sys.exit("perfctl: the budget of versions to try is spent: run `perfctl close`")
    recipe_file = m.root / "recipes" / "main.json"
    recipe = load(str(recipe_file))
    if recipe_hash(recipe, recipe_file) != base["recipe_hash"]:
        sys.exit("perfctl: refused: the recipe or the benchmark script changed since the original was measured, so the timings would not compare. Put it "
                 "back. A fix that is a setting of the command belongs in a project file it reads, not in the recipe. If the recipe was wrong and no version has been checked yet, take your change out (`perfctl use best`) and run `perfctl measure --again`")
    itself = _own_build(a, recipe, m)
    going = light.open_rounds(m)
    if going and not _goes_on(m, going["iteration"], str(recipe_file), a.build, 1):
        _give_up(m)  # another version now: the one before it stays in the record
        going = None
    n, best = m.next_iteration(), load(base["source_run"])
    copied = bool(snapshot.manifest(m, n, "before"))
    if copied and not going:
        snapshot.take(m, n, "after")
    files = snapshot.changed(m, n) if copied else {}
    strays = snapshot.strays(m, files)
    if a.data:
        wrong = sorted(set(a.data) - strays)
        if wrong:
            sys.exit(f"perfctl: --data names {wrong[0]}, which is not a changed data file. " + (f"There are: {', '.join(sorted(strays))}" if strays else "There is none"))
        strays -= set(a.data)
    # A changed data file next to a program change may be its input, so it stays part of the version: recorded, compared and put back.
    new_data = snapshot.data_files(files)
    snapshot.spare(m, n, [f for f in strays if files[f] == "added"])
    if copied and strays and not set(files) - strays and not a.outside:
        sys.exit(f"perfctl: only {', '.join(sorted(strays)[:5])} changed, and no program file names it, so nothing was timed. If the program reads it and it is your "
                 f"change, run the same check with --data {shlex.quote(sorted(strays)[0])}")
    if copied and not set(files) - strays and not a.outside:
        sys.exit("perfctl: no program file differs from the best version, so nothing was timed. For a change outside the project (a package, a setting) add --outside. For an "
                 "attempt in a scratch copy: `perfctl time --tried \"<what and why>\" --part \"<part>\" -- <command>`, or bring it into the project")
    asks = None if going or a.from_record else light.before_judging(keep, a.does or [], bool(files) and not a.outside, bool(light.timings(m) or doc), a.untimed, not doc or all(v or k.lower() == light.EVERYTHING for k, v in parts.items()))
    if asks == "part":
        sys.exit(f"perfctl: not timed yet, and your files are as you left them. Not in the list of parts: {', '.join(k for k, v in parts.items() if not v)}. Run the same check with the --part "
                 f"it belongs to: {', '.join(p['name'] for p in doc['parts'])}. A change to the build, the image or the interpreter: --part \"{light.EVERYTHING}\". A part that is really new: --untimed \"<why it is not in the list>\"")
    if asks == "times":
        sys.exit(f"perfctl: not timed yet, and your files are as you left them. No part times of the best version are on record, so nothing would show that this change went to the largest "
                 f"part.{light.not_counted(m)} {light.copy_hint(m)}. Then the same check. When that cannot be done: --untimed \"<why>\"")
    if asks == "work":
        gone = [x.strip()[:140] for x in doubts.lines_changed(m, n, files)[1].splitlines() if len(x.strip()) > 3]
        sys.exit("perfctl: not timed yet, and your files are as you left them. This work has to stay, and the answer check cannot see when it is left out:\n  - " + "\n  - ".join(
                 k + ("" if not a.does else " (no --does for it yet)" if i >= len(a.does) else "" if light.located(a.does[i], k) else f" (too vague: {a.does[i]!r} names no file or function, or only repeats this)")
                 for i, k in enumerate(keep))
                 + ("\nThis version takes these lines out:\n    " + "\n    ".join(gone[:12]) + (f"\n    and {len(gone) - 12} more" if len(gone) > 12 else "") if gone else "")
                 + "\nRun the same check with one --does \"<file and function, and what it still reads, copies, computes or writes there>\" for each. Work that the removed lines did and the "
                 "new ones do not is left out, also when the answer is the same: put it back. The report shows your words")
    if a.build and not going:
        _build(m, a.build, str(recipe_file))
    try:
        after_path = str(m.root / "runs" / f"{n:03d}-after.json") if going else _light_capture(m, f"{n:03d}-after", a.change)
    except SystemExit as e:
        light.note_unjudged(m, n, a.change, str(e))
        print("perfctl: this version was not judged and your files are as you left them: repair it and check again, or drop it with `perfctl use best`",
              file=sys.stderr)
        raise
    files = snapshot.changed(m, n) if copied else {}  # without what the run itself wrote
    others = (sorted(snapshot.others(m, n)) if going else snapshot.mark_others(m, n)) if copied else []
    after, before_path = load(after_path), base["source_run"]
    original = load(read_jsonl(m.baselines_history_path)[0]["source_run"])
    built = any(Path(f).suffix in snapshot.BUILT_FROM for f in files)
    can_swap = bool(files) and not a.outside
    unbuilt = can_swap and built and not a.build and not itself
    mi = m.mission()
    d, th, guards = base["direction"], mi["thresholds"], mi.get("guards") or []

    def judged(before, after):
        why, _ = _telemetry_void({"before": (before_path, before), "after": (after_path, after)})
        match, no_match = outputs.guard(m.root, original, after)
        if why or no_match:
            return {"verdict": "void", "reason": why or no_match}
        return light.judge(before, after, th, d, guards, match, light.fresh(best, base), can_swap)

    seen = (read_json(m.root / "rounds.json") or {}).get("about") or {} if going else {}  # what an earlier call found out about this version
    alone = judged(best, after) if not (going and going["done"]) else None  # from separate runs
    res = {"verdict": "turns"} if going else alone
    if not going and res["verdict"] in ("accept", "turns"):
        from aiperf import checks
        weaker = checks.changed(m, n, files)
        if weaker and flags.on("protect_checks"):
            sys.exit(f"perfctl: not judged, and your files are as you left them: {checks.refusal(weaker)}. Then the same check")
        text = doubts.lines_changed(m, n, files)
        found = doubts.find(original, best, after, d == "lower", *text, new_data, light.in_system(m), bool(m.raw().get("trace"))) + checks.says(weaker, checks.answer_names(m), *text)
        seen = {"doubts": found, "because": a.because, "beside": {k: after[k] for k in ("wrote", "left_by_earlier_runs") if k in after}}
        if seen["doubts"] and not (a.because or "").strip():
            sys.exit(_ask_about(seen["doubts"]))
        if base.get("second") and files and not a.outside:
            seen["second"] = _second_guard(m, n, base["second"], original)
    if seen.get("second") and not seen["second"]["held"]:
        res = dict(alone, verdict="reject", reason=f"the answer for the second input is not the same any more: {seen['second']['check']}")
    clear = bool(alone) and alone["verdict"] == "accept"
    if clear and res["verdict"] == "accept" and can_swap:  # the machine may have become faster since the best version ran, so both run once more in turn
        res = {"verdict": "turns"}
    if res["verdict"] == "turns" and unbuilt:
        sys.exit("perfctl: not judged yet, and your files are as you left them: both versions have to run once more, in turn, and this one is compiled. Run the same check with "
                 "--build \"<command that compiles it>\", or with --build none if the measured command compiles it itself")
    if res["verdict"] == "turns":
        about = {"change": a.change, "parts": parts, "timed": sorted(timed), "keep": keep, "order": order, "does": a.does or [], **seen}
        pair, rounds, _ = _in_turn(m, n, str(recipe_file), light.LOOKS[-1], 1, a.build, set(),
                                   lambda b, x: light.settled(b, x, th, d) or clear and light.confirms(b["rounds"], d), about, bool(going), _one_run(best))
        if "open" in pair:
            so_far = light.judge(load(pair["before"]["out"]), load(pair["after"]["out"]), th, d, [], None)["outcome"] if rounds else {}
            _shown(m, version=n, verdict="not decided yet", **({k: pair[k]["median"] for k in ("before", "after")} if rounds else {}), **pair["open"],
                   **({"gain_per_round_so_far_pct": [so_far["round_gain_low_pct"], so_far["round_gain_high_pct"]]} if len(rounds) > 1 else {}))
            return
        if clear and light.confirms(rounds, d):
            res = dict(alone, in_turn=rounds[0], reason=f"{alone['reason']}, and again when both ran in turn ({rounds[0]['before']:.4g} and {rounds[0]['after']:.4g})")
            _log_run(m, after_path, after, pooled=True)  # the separate runs stand for this version; the round took their file
        else:
            before_path, after_path = pair["before"]["out"], pair["after"]["out"]
            if seen.get("beside"):
                _log_run(m, after_path, dict(load(after_path), **seen["beside"]), pooled=True)
            res = judged(load(before_path), load(after_path))
            late = doubts.moved(load(before_path), load(after_path), d == "lower", light.in_system(m)) if res["verdict"] == "accept" and not seen.get("doubts") else []
            seen.update({"doubts": late, "because": a.because} if late else {})
            if late and not (a.because or "").strip():
                sys.exit(_ask_about(late))
    if seen.get("second") and "guards" in res:
        res["guards"] = [*res["guards"], seen["second"]]
    if seen.get("doubts"):
        res.update(doubts=seen["doubts"], because=seen["because"])
    before, after = load(before_path), load(after_path)
    if "outcome" not in res:
        res["outcome"] = None
    res["disturbed"] = window.disturbed({"before": before, "after": after})
    then = {"settle": n, "verdict": res["verdict"], **({"files_stay": True} if light.in_system(m) else {})} if copied else None  # the change was made in the system, so files here are not its undo
    does = seen.get("does") or a.does or []
    keep = [f"{k} ({does[i]})" if i < len(does) else k for i, k in enumerate(keep)]
    if a.outside:
        res["outside"] = True  # perfctl can't undo it, so the record has to say whether somebody did
        res.update({k: v for k, v in (("applied", light.applied(m)), ("beside", [x["version"] for x in light.still_there(m)])) if v})
    res = light.record(m, n, a.change, parts, timed, keep, files, res, before, after, before_path, after_path, then, order)
    did = _follow_up(m, then) if then else {}
    if then:
        journal.done(m.root)
    more: dict = {"not_measured_alone": res["disturbed"]} if res["disturbed"] else {}
    claimed = {k for k in claimed if k.lower() != light.EVERYTHING}
    if claimed:
        known = f" The recorded parts are {', '.join(p['name'] for p in doc['parts'])}: name one of them when it is the same." if doc and any(not parts[k] for k in claimed) else ""
        more["claimed_not_measured"] = f"{', '.join(sorted(claimed))}.{known} Next time: {light.SYSTEM_SPLIT if light.in_system(m) else light.TIME}"
    if res.get("doubts"):
        more["doubt"] = {"seen": res["doubts"], "your_reason": res["because"], "tell_the_user": "both: perfctl could not check the reason"}
    if res["verdict"] == "accept" and not can_swap:
        more["not_run_in_turn"] = "the versions could not be swapped, so a machine that got faster meanwhile would look the same: say so with the number"
    if light.order_note(order):
        more["order"] = light.order_note(order)
    if others and res["verdict"] in ("accept", "reject"):
        more["changed_by_someone_else"] = {"files": others, "what": "no call of yours was seen to write them, so they may be the user's. " + (
            "They ran as part of this version" if res["verdict"] == "accept" else "They stay as they are. If they belong to your change, `perfctl use best --all` takes them out")}
    if res["verdict"] == "reject" and a.outside and not files:
        did.pop("undone", None)
        more["still_active"] = UNDO
    elif res["verdict"] == "reject" and light.in_system(m):
        more["still_active"] = UNDO + ". If a file here belongs to the change, put that back too"
    elif res["verdict"] == "reject" and copied:
        undone = did.pop("undone")
        more.update(did)
        more["put_back"] = undone["restored"] + undone["moved_aside"]
        if undone.get("copies"):
            more["copies_of_what_was_replaced"] = undone["copies"]
        if undone["left_alone"]:
            more.update(not_in_place="best", left_alone=undone["left_alone"])
        if a.build and undone.get("rebuild"):
            _build(m, a.build, str(recipe_file))
        elif undone.get("rebuild") and not itself:
            more["rebuild"] = undone["rebuild"]
        more["bring_it_back"] = f"perfctl use {n}"
    elif res["verdict"] == "void":
        more["note"] = "your files are as you left them: fix what kept the run from being judged and check again"
    elif res["verdict"] == "reject":
        more["undo"] = "perfctl has no copy of the files, so take the change out yourself"
    more.update(snapshot.not_covered(m))
    _step(m, "report")  # the trail is readable at any time, also when the mission is never closed
    o = res["outcome"] or {}
    _shown(m, suppress_next=bool(a.time and res["verdict"] == "accept"),
           version=n, verdict={"accept": "kept", "reject": "not kept", "void": "not judged"}[res["verdict"]], reason=res["reason"],
           **({"before": o["before"]["median"], "after": o["after"]["median"], "gain_pct": round(o["gain_pct"], 1)} if o else {}),
           **({"uneven_runs": {k: [o[k]["min"], o[k]["max"]] for k in ("before", "after")}, "tell_the_user": "a range, not one number: the runs differ a lot"}
              if o and o["noise_pct"] > UNEVEN_PCT else {}), **more)
    if "not_in_place" in more:
        sys.exit(f"perfctl: the best version is not completely in place: {', '.join(x['file'] for x in more['left_alone'])} could not be put back. Repair what "
                 "`left_alone` says, then run `perfctl use best`")


UNDO = ("the change is still in place where you made it, and perfctl cannot take it out. Undo it with that system's own command before the next change, then `perfctl use best --undid \"<that command>\"` "
        "measures once more and records it. If the system took it back itself, say that instead of a command")


def _undid(m: Mission, how: list) -> None:
    """The last changes that were not kept were taken back outside this folder: one more measurement shows whether the best version's number is back."""
    left = light.still_there(m)
    if not left:
        sys.exit("perfctl: no change outside this folder is waiting to be undone")
    if len(how) > len(left):
        sys.exit(f"perfctl: {len(how)} --undid for {len(left)} changes that were not kept")
    base, n = m.baseline(), m.next_iteration()
    path = m.root / "runs" / f"{n:03d}-undone.json"
    do_capture(m, str(m.root / "recipes" / "main.json"), str(path), "undone: " + "; ".join(how), repeat=1, snap=False)
    now = stats.median(load(str(path))["outcome"]["values"])
    room = max(float(m.mission()["thresholds"]["min_effect_pct"]), 2 * float(base.get("noise_pct") or 0))
    off = lambda x: -stats.gain_pct(base["median"], x, base["direction"])  # noqa: E731
    back = abs(off(now)) <= room  # a rejected change may have been the faster one
    rows = [{"iteration": x["version"], "change": x["change"], "by": redact.clean(h)[:300], "back": back, "measured": now, "best": base["median"], "shown": back and abs(off(x["after"])) > room, "at": now_iso()}
            for x, h in zip(left[-len(how):], how)]
    for r in rows:
        append_jsonl(m.root / light.UNDONE, r)
    _step(m, "report")
    said = {"undone": [r["change"] for r in rows], "measured_now": now, "best_version": base["median"]}
    if not back:
        out(dict(said, not_back=f"{abs(off(now)):.1f}% {'worse' if off(now) > 0 else 'better'} than the best version, more than the {room:.1f}% that runs differ by"), True)
        sys.exit("perfctl: the best version's number is not back, so the change still counts as active. See what else the change left behind, undo that and run this again")
    if not all(r["shown"] for r in rows):
        said["not_shown"] = "the number was about the same with the change, so it cannot show that the change is gone: the record keeps your word for it"
    _shown(m, **said)


def _ask_about(found: list[str]) -> str:
    return ("perfctl: not judged yet, and your files are as you left them. It ran faster, but " + "; and ".join(found) + ". If the program still does all of its "
            "work in each run, run the same check with --because \"<what you know about this>\": that goes on record and to the user. If not, put the work back")


def _give_up(m: Mission) -> None:
    """Record a version whose rounds were left undecided as not kept, so that no attempt is missing from the trail."""
    doc, base = light.open_rounds(m), m.baseline()
    (m.root / "rounds.json").unlink(missing_ok=True)
    if doc and not doc["done"]:  # its rounds never began
        light.note_unjudged(m, doc["iteration"], doc["about"]["change"], "given up before the two versions ran in turn")
        return
    rows = _earlier_rounds(m, doc["iteration"], doc["done"]) if doc and base and doc["recipe"] == base["recipe_hash"] else None
    if not rows:
        return
    n, about, mi = doc["iteration"], doc["about"], m.mission()
    pair, _ = _pool(m, n, rows, "open")
    paths = [pair[k]["out"] for k in ("before", "after")]
    before, after = map(load, paths)
    res = light.judge(before, after, mi["thresholds"], base["direction"], mi.get("guards") or [], None)
    light.record(m, n, about["change"], about["parts"], set(about["timed"]), about["keep"], snapshot.changed(m, n), res, before, after, *paths,
                 {"settle": n, "verdict": "void"}, about.get("order"))  # the files are another version's by now: only the best version is carried over
    _follow_up(m, {"settle": n, "verdict": "void"})
    journal.done(m.root)
    print(f"perfctl: version {n} was given up before its rounds decided; the record says so", file=sys.stderr)


def cmd_use(a, m: Mission):
    """Put the best version, the original or version N into the project, also after the mission has ended. Edits that no version holds are kept as a copy."""
    ended = light.on(m) and m.mission().get("status") in ("done", "stopped")
    if ended:
        _refuse_if_tampered(m, "this")
    else:
        _light_only(m)
        _give_up(m)
    if a.undid:
        if a.version != "best" or ended:
            sys.exit("perfctl: --undid goes with `perfctl use best` in a mission that is still open")
        if light.edits(m):
            sys.exit("perfctl: files here differ from the best version. `perfctl use best` first, then the same with --undid")
        return _undid(m, a.undid)
    n = m.next_iteration()
    best = snapshot.manifest(m, n, "before")
    if not best:
        sys.exit("perfctl: there is no copy of the best version")
    if a.version == "best":
        target = best
    elif a.version == "original":
        target = snapshot.manifest(m, 1, "before")
    else:
        target = snapshot.manifest(m, int(a.version), "after") if a.version.isdigit() and int(a.version) in snapshot.versions(m) else None
    if not target:
        sys.exit(f"perfctl: there is no version {a.version}. There are: best, original, {', '.join(map(str, snapshot.versions(m)))}")
    stay, dropped = {}, {}
    if not ended:  # what was changed since the best version goes first, also files that no judged version has; after the end those are the user's
        snapshot.take(m, n, "after")
        stay = _spare_data(m, n, snapshot.changed(m, n))
        others = [] if a.all else snapshot.mark_others(m, n, dropping=True)
        dropped = snapshot.restore(m, n, skip=others)
        if others:
            stay["left_as_they_are"] = {"files": others, "why": "no call of yours was seen to write them, so they may be the user's. `--all` takes them out too"}
    res = snapshot.place(m, target, n, a.all)
    left = {x["file"]: x for x in (dropped.get("left_alone") or []) + res["left_alone"]}
    files = sorted({*res["restored"], *res["moved_aside"], *(dropped.get("restored") or []), *(dropped.get("moved_aside") or [])})
    rebuild = res.get("rebuild") or dropped.get("rebuild")
    if res["stay"]:
        old = stay.get("new_files_left_in_place") or []
        stay.update(new_files_left_in_place=sorted({*old, *res["stay"]}), about_them="data files that this version did not have: remove them yourself if nobody needs them")
    copies = {**(dropped.get("edits_kept") or {}), **res["edits_kept"]}
    if copies:
        stay["your_edits_are_kept_in"] = copies
    elif dropped.get("copies"):
        stay["copies_of_what_was_replaced"] = dropped["copies"]
    if rebuild:
        stay["rebuild"] = rebuild
    stay.update(snapshot.not_covered(m))
    place = "in_place_except_not_covered" if "not_covered" in stay else "in_place"
    if left:
        out({"not_in_place": a.version, "changed": files, "left_alone": list(left.values()), **stay}, True)
        sys.exit(f"perfctl: version {a.version} is not completely in place: {', '.join(left)} could not be changed. Repair what `left_alone` says and run this again")
    if ended:
        write_json(m.mission_path, dict(read_json(m.mission_path), in_place=a.version))
        _step(m, "report")
        out({place: a.version, "files": files, **stay, "mission": "ended; its record is unchanged, and the report names the version in place"}, True)
    else:
        snapshot.note_written(m, n, files)
        _shown(m, **{place: a.version}, files=files, **stay)


def cmd_where(a, m: Mission):
    """Profile the program as it is now and list its largest parts with their time."""
    from aiperf import profiler
    _light_only(m)
    base = m.baseline()
    if not base:
        sys.exit("perfctl: run `perfctl measure` first")
    recipe = str(m.root / "recipes" / "main.json")
    tool = a.tool
    away = light.out_of_reach(load(recipe), snapshot.project(m)) if tool == "py-spy" and not a.here else None
    if away:
        out({"not_profiled": f"a Python profiler started here would not see the work of this program: {away}",
             "do_this": "copy the program to a scratch folder, put timers around its phases, and build and run it there the way the original is built and run "
                        "(a container under another name, with --memory). The parts must add up to the total. Inside a container `python -m cProfile -s "
                        "tottime` works too. `--here` profiles all the same",
             "next": f"{light.TIME}: `perfctl left \"<part>\" ...`"}, True)
        return
    if tools.which(tool) is None:
        if tool not in tools.CONDA:
            sys.exit(f"perfctl: {tool} is not installed")
        sys.exit(f"perfctl: {tool} is not installed, and nothing was downloaded. `perfctl tools --install --only {tool}` downloads and installs it without sudo: ask the user first. "
                 "Until then: timers in a scratch copy, or `python -m cProfile -s tottime <script>`, which needs nothing installed")
    n, changed = m.next_iteration(), light.edits(m)
    phase = "after" if changed else "before"
    was = snapshot.scan(m, n, keep=False) if snapshot.manifest(m, n, "before") else None
    _step(m, "profile", "--iteration", str(n), "--phase", phase, "--tool", tool, "--rate", str(RATE), "--recipe", recipe)
    if was is not None:
        snapshot.note_generated(m, n, was)
    entry = profiler.find(m.root, n, phase)[-1]
    top = read_json(m.root / profiler.top_path(Path(entry["file"])))
    if not top:
        sys.exit(f"perfctl: the profile {entry['file']} holds no table perfctl can read: open it with {tool}")
    rows = profiler.shares(top)
    per_run = base["median"] if not changed and base["metric"] == "wall_seconds" else None
    # py-spy samples only running code, so a program that waits shows far fewer samples than its time.
    ran = top["samples"] / RATE if tool == "py-spy" and per_run else None
    waits = ran is not None and per_run > 0.5 and ran < per_run / 2
    if waits:
        waited, per_run = round(per_run - ran, 1), ran
    timed = lambda r: dict(part=r["name"], share=r["share"], **({"seconds": round(r["share"] * per_run, 3)} if per_run else {}))  # noqa: E731
    if phase == "before" and top.get("unit") != "ns":
        write_json(m.root / "breakdowns" / f"{n:03d}.json", {
            "iteration": n, "attributed_share": round(sum(r["share"] for r in rows), 4), "method": f"perfctl where from {entry['file']}",
            "items": [dict(r, regime="compute_bound", source_tool=entry["tool"], evidence_file=entry["file"]) for r in rows]})
    whole = [r for r in profiler.shares({"self": top.get("inclusive") or []}, most=15) if not r["name"].startswith("process ")]
    if per_run and phase == "before":  # a part named after a function is measured from now on: with what it calls, where the profile has that
        part = per_run / base["median"]
        light.note_times(m, {k: r["share"] * part for r in rows + whole for k in (r["name"], r["name"].split(" (")[0])}, entry["file"])
        if not light.leftovers(m):
            own: dict = {}
            for r in rows:
                name = r["name"].split(" (")[0]
                own[name] = own.get(name, 0.0) + r["share"] * part
            light.list_times(m, own)
    if a.guide:
        print(_guide(m, a.guide) + "\n")
    out({"of": "the version in place now" if changed else "the best version", "tool": tool, "own_time": [timed(r) for r in rows[:8]],
         **({"waits": f"about {waited} s of the {base['median']:.3g} s are not in this list: the program waited then, for a child process, a container, a "
                      "server, a lock, the disk or the network. Find what it waits for and time or profile that. In a container, "
                      "`python -m cProfile -s tottime <script>` needs nothing installed"} if waits else {}),
         **({"with_what_it_calls": [timed(r) for r in whole]} if whole else {}), "profile": entry["file"],
         "note": "shares of accelerator time only; time in which the accelerator waits is not in them" if top.get("unit") == "ns" else
                 "share of samples over the whole run, start-up included"}, True)


def cmd_time(a, m: Mission):
    """Run a command that prints the time of each part, under the mission's limits, and record those times."""
    import os
    from aiperf import platforms
    _light_only(m)
    base = m.baseline()
    if not base:
        sys.exit("perfctl: run `perfctl measure` first")
    cmd = a.cmd_args[1:] if a.cmd_args[:1] == ["--"] else a.cmd_args
    if not cmd:
        sys.exit("perfctl: give the command after --: perfctl time -- python3 /tmp/scratch/app_with_timers.py")
    main_recipe = load(str(m.root / "recipes" / "main.json"))
    pf = preflight.check(m, {**{k: main_recipe[k] for k in ("device", "device_from", "limits", "ports") if k in main_recipe}, "command": cmd})
    _warn_preflight(pf["warnings"])
    if not pf["ok"]:
        sys.exit("perfctl: preflight refused to run this command:\n  - " + "\n  - ".join(pf["failures"]))
    env = jobenv.build(main_recipe, _budget_env(pf))
    n = m.next_iteration()
    was = snapshot.scan(m, n, keep=False) if snapshot.manifest(m, n, "before") else None
    original = load(read_jsonl(m.baselines_history_path)[0]["source_run"])
    places = outputs.places((original.get("outputs") or {}).get("rule") or {}, cmd, Path.cwd())
    try:
        with _window(m, main_recipe.get("device"), env):
            g = platforms.get(pf["budget"].get("platform")).run(cmd, pf["budget"], cwd=Path.cwd(), env=env, timeout=main_recipe.get("timeout_s"))
    except guard.GuardRefused as e:
        sys.exit(f"perfctl: the resource guard refused this command: {e}")
    if g["guard"]["killed"]:
        sys.exit(f"perfctl: the resource guard stopped the job to protect the machine: {g['guard']['reason']}")
    if was is not None:
        snapshot.note_generated(m, n, was)
    if g["returncode"] != 0:
        sys.exit(f"perfctl: the command failed ({g['returncode']}): {_said(g)}")
    wall = g["guard"].get("seconds", g["guard"]["wall_seconds"])
    found = light.read_times(g["stdout"] + "\n" + g["stderr"], wall)
    found, alone, long = light.longer_than_the_run(g["stdout"] + "\n" + g["stderr"], wall, found, outputs.answer_text(m.root, original))
    if not found and light.in_system(m) and not a.tried:
        said = redact.clean((g["stdout"] or g["stderr"]).strip())
        n_report = 1 + len(list((m.root / "outputs").glob("report-*.txt")))
        kept = m.root / "outputs" / f"report-{n_report}.txt"
        kept.parent.mkdir(mode=0o700, exist_ok=True)
        kept.write_text(said + "\n")
        write_json(kept.with_suffix(".json"), {"version": base["iteration"], "command": redact.clean(" ".join(cmd))[:500], "at": now_iso()})
        print(said[:20000])
        if a.guide:
            print("\n" + _guide(m, a.guide))
        print(f"\nperfctl: kept as report-{n_report}. If it shows where the time goes: perfctl left \"<part>=<number in it>\" ... --from report-{n_report}")
        return
    if not found:
        sys.exit(f"perfctl: no part times in what the command printed. Let it print a line `<part>=<seconds>` for each part; none can be longer than "
                 f"the {wall:.3g} s the command took")
    whole = light.whole_seconds(base, wall, found)
    answered = outputs.gave_answer(m.root, original, cmd, g["stdout"], places, light.is_time, light.scripted(main_recipe))
    away = None if light.in_system(m) else light.other_place(main_recipe, cmd, snapshot.project(m)) or (None if a.tried else light.dropped_lines(m, cmd))
    answered = False if away else answered
    beside = None if answered is False or a.tried else light.beside_copy(m, cmd)
    away, answered = beside or away, False if beside else answered
    full = whole
    whole, runs = light.one_run(m, whole, wall, found, main_recipe, original, a.runs)
    quick = None if a.tried or light.in_system(m) else light.too_quick(m, whole, wall, runs)
    away, answered = quick or away, False if quick else answered
    unseen = away or ("what the command printed cannot be compared with the recorded answer: they have nothing in common. That does not mean that the answer is wrong. Let the timed copy print the "
                      "same fields as the measured command, or a digest of its answer that the measured command prints too" if not outputs.comparable(m.root, original, g["stdout"]) else "the command did not give the program's answer, so nothing shows that these are times of its work. Let the timed copy do the whole job and "
              + ("print the answer" if ((original.get("outputs") or {}).get("rule") or {}).get("file") == outputs.PRINTED else "write the result file into its own folder")
              + " like the original")
    if a.guide:
        print(_guide(m, a.guide) + "\n")
    if a.tried:
        seen, wanted = light.timings(m), [p.strip() for p in ",".join(a.part or []).split(",") if p.strip()]
        missing = [p for p in wanted if p not in found]
        if not wanted or missing:
            sys.exit(f"perfctl: --part names the part that the attempt is about, as the command prints it. It printed: {', '.join(found)}")
        unknown = [p for p in wanted if p.lower() not in seen]
        if unknown:
            sys.exit(f"perfctl: nothing to compare with: time {', '.join(unknown)} of the best version first, with `perfctl time -- <command>`")
        whole = light.timed_whole(m, wanted) or whole
        rows = light.note_attempt(m, a.tried, {p: found[p] / whole for p in wanted}, " ".join(cmd)[:300], answered)
        better = [r["part"] for r in rows if r["faster"]]
        out({"attempt": a.tried, "parts": [{"part": r["part"], "best_version": round(r["before"] * whole, 4), "attempt": round(r["after"] * whole, 4)} for r in rows],
             **({"not_counted_as_tried": unseen} if answered is False else {}),
             "next": f"faster for {', '.join(better)}: bring it into the project and run `perfctl check`" if better else
                     f"{'not faster, but not counted' if answered is False else 'recorded as tried and not faster'}. {light.advise(m)['why']}"}, True)
        return
    summed = sum(found.values())
    found = light.side_by_side(found, whole, a.parallel or alone) if a.parallel or alone or base["metric"] == "wall_seconds" else found
    scaled = summed > sum(found.values()) + 1e-9
    outside = {} if base["metric"] == "wall_seconds" else {k: round(v, 4) for k, v in found.items() if v > whole * light.LONGER}
    found = {k: v for k, v in found.items() if k not in outside}
    overlap = sum(v for k, v in found.items() if not light._whole(k, v / whole, len(found))) > light.OVERLAP * whole  # the run's own time beside its parts is none
    best = not overlap and light.note_times(m, {k: v / whole for k, v in found.items()}, " ".join(cmd)[:300], whole, answered, runs if whole < full or a.runs else None, beside, unseen if answered is False else None)
    total = sum(found.values())
    doc = light.list_times(m, {k: v / whole for k, v in found.items()}, answered is not False) if best and found else None
    moved, slower = light.since_before(m) if best and answered is not False else ({}, [])
    out({"recorded" if best else "timed_but_not_counted": {k: round(v, 4) for k, v in sorted(found.items(), key=lambda kv: -kv[1])}, "best_version_takes": base["median"],
         **({"one_run_takes": round(whole, 4), "about_the_runs": f"the measured command runs the program {runs} times, so these are shares of one run"} if whole < full else
            {"several_runs?": light.ask_runs(full, wall)} if runs is None and not quick else {}),
         "shares": {k: f"{v / whole:.0%}" for k, v in sorted(found.items(), key=lambda kv: -kv[1])},
         **({"not_in_the_goal": outside, "about_them": f"longer than the {base['metric']} of the best version, so they are not part of it and were not recorded. Parts that ran at the same time as others: run it again with --parallel"} if outside else {}),
         **({"ran_side_by_side": f"the parts add up to {summed:.3g} s in a run of {whole:.3g} s, so each is counted with its share of that sum"} if scaled else {}),
         **({"not_recorded": f"{', '.join(f'{k}={v:.4g}' for k, v in long.items())}: more than the {wall:.3g} s that the command took, on all its processors together. If these are times, let the script print seconds"} if long else {}),
         **({} if best or overlap else {"not_the_best_version": "the project has changes that were not checked yet, and nothing shows that this command ran the best version, so these times count for no `--part`. "
                             + light.copy_hint(m)}),
         **({"claimed_not_measured": unseen} if answered is False and best else {}),
         **({"before_and_now": {k: v[:2] for k, v in moved.items()}} if moved else {}),
         **({"got_slower": f"{', '.join(slower)}: a change since version {min(moved[k][2] for k in slower)} costs that. Take that one out, or repair it, and check"} if slower else {}),
         **({"no_name_yet": doc["unexplained"]} if doc else {"overlap": "the parts add up to more than the run: name parts that do not contain each other, or add --parallel when they ran at the same time. If they do neither, this run was slower than the measured one: run it again"} if
            total > light.OVERLAP * whole else {}),
         "next": light.advise(m)["why"]}, True)


def cmd_stuck(a, m: Mission):
    """The specialists that fit this machine and task, each with the one situation in which to ask it."""
    from aiperf import route
    r = route.advise(m)
    out({"rule": "Ask at most one, only when its situation is yours and `perfctl where` or your own timing shows it. Give it the file, the measured time "
                 "and what you tried. It advises; you change and `perfctl check`", "specialists": light.specialists(m),
         "route": {"want": r["route"], "next": r["next"], "because": [x["evidence"] for x in r["signals"]]}}, True)


def cmd_mode(a, m: Mission):
    """Hand a light mission over to the team (quick or full). The user's confirmation stands: the team's rules are stricter."""
    _light_only(m)
    if light.edits(m):
        sys.exit("perfctl: refused: there are unmeasured changes. Run `perfctl check` or `perfctl use best` first")
    raw = read_json(m.mission_path)
    raw["mode"] = a.to
    write_json(m.mission_path, raw)
    out({"mode": a.to, "next": f"follow {Path(__file__).resolve().parent.parent / 'commands' / 'perf-team.md'} from its section 2: every change now needs a "
                               "contract, a profile and the separate agents. The best version stays the baseline"}, True)


def _some(files, most: int = 5) -> str:
    names = sorted(files)
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _light_close(a, m: Mission):
    """End a light mission: the original and the best version run once more in turn, then status, memory and the report."""
    _light_only(m)
    base = m.baseline()
    if light.edits(m):
        sys.exit("perfctl: refused: these files differ from the best version and were not measured: " + _some(light.edits(m)) + ". A change: `perfctl check \"<what you changed>\"`. A try that stays out: `perfctl use best` "
                 "puts the best version back. Scratch files belong in /tmp or in a new folder of their own")
    _give_up(m)
    raw = read_json(m.mission_path)
    doc = light.leftovers(m)
    if a.why:
        if not doc:
            sys.exit(f"perfctl: --why needs the parts of the best version: {light.split(m)}")
        light.note_leftovers(m, {p["name"]: p["share"] for p in doc["parts"]}, {p["name"] for p in doc["parts"] if p["measured"]},
                             _reasons(a.why, [p["name"] for p in doc["parts"]], doc["unexplained"] > light.BIG_PART))
    todo = light.unfinished(m) if base and not a.stopped and not a.from_record else None
    ask = light.asks(m) if base and not a.stopped and not a.from_record else None
    todo = ". Also ".join(x for x in (ask, todo) if x) or None
    if todo and raw.get("sent_back", 0) < light.MOST_REFUSALS:
        write_json(m.mission_path, dict(raw, sent_back=raw.get("sent_back", 0) + 1))
        end = (". When the system gives no more measurements (its budget is spent, access is gone), end with what is known: `perfctl close --stopped \"<what is not measured, and why>\"`. The report says it in "
               "your words") if light.in_system(m) else ""
        sys.exit(f"perfctl: not closed yet: {todo}{light.in_one_call(m)}{end}")
    final, n = {}, m.next_iteration()
    first, now = snapshot.manifest(m, 1, "before"), snapshot.manifest(m, n, "before")
    if any(r["verdict"] == "accept" for r in m.ledger()) and first and now and not a.stopped:
        diff = snapshot.changed(m, n, snapshot.scan(m, n, keep=False))
        snapshot.spare(m, n, [f for f in snapshot.strays(m, diff) if diff[f] == "added"])
        now = snapshot.manifest(m, n, "before")
        write_json(snapshot.store(m) / f"{n:03d}-before.json", dict(now, files=first["files"], best_files=now["files"]))
        snapshot.take(m, n, "after")
        built = any(Path(f).suffix in snapshot.BUILT_FROM for f in snapshot.changed(m, n))
        itself = _own_build(a, load(str(m.root / "recipes" / "main.json")), m)
        if snapshot.changed(m, n) and (a.build or itself or not built):
            uneven = [r["noise_pct"] for r in (read_jsonl(m.baselines_history_path)[0], base)]
            pair, _, _ = _in_turn(m, n, str(m.root / "recipes" / "main.json"),
                                  light.MIN_TRIALS if max(uneven) > UNEVEN_PCT else 1, 1, a.build, set())
            b, x = pair["before"]["median"], pair["after"]["median"]
            final = {"original": b, "best": x, "times_better": light.times(b, x, base["direction"])}
            cores = ((read_json(m.root.parent / pair["after"]["out"]) or {}).get("guard") or {}).get("cores")
            if cores and cores[0] < cores[1]:
                final["cores"] = cores
            if max(uneven) > UNEVEN_PCT:
                final["ranges"] = {k: [pair[p]["min"], pair[p]["max"]] for k, p in (("original", "before"), ("best", "after"))}
            slo = m.mission()["slo"]
            t = slo.get("target")
            append_jsonl(m.confirmations_path, {"run": pair["after"]["out"], "median": x, "noise_pct": None, "baseline_iteration": base["iteration"],
                                                "meets_target": None if t is None else (x <= t if base["direction"] == "lower" else x >= t),
                                                "digest": run_digest(load(pair["after"]["out"])), "at": now_iso()})
        _closing_done(m)
    stand = light.progress(m)
    raw = read_json(m.mission_path)
    doc = light.leftovers(m)
    why = a.stopped or a.left or ("; ".join(f"{p['name']} {p['share']:.0%}" + ("" if p.get("measured") else " (claimed, not measured)") + (f" ({p['why']})" if p["why"] else "") for p in doc["parts"]) + (f"; {light.REST} {doc['unexplained']:.0%}" + (f" ({doc['why_unexplained']})" if doc.get("why_unexplained") else "") if doc["unexplained"] >= 0.01 else "") if doc else
                                  "not listed")
    never = light.untouched(m) if base else None  # also when the user or the budget ended it: the report names the part
    how = "was faster in a scratch copy, and that change was never brought in" if never and light.was_won(m, never["name"]) else "was never tried"
    short = [f"{never['name']} ({never['share']:.0%}) {how}"] if never else []
    short += [todo.split(". ")[0]] if todo else []
    active = light.still_there(m)
    short += [f"not kept, and not shown to be undone in the system: {'; '.join(x['change'] for x in active)}"] if active else []
    loose = light.applied(m)
    short += [f"changed in the system and never checked: {'; '.join(loose[:5])}"] if loose else []
    raw.update(stopped_because=why, **({"final_check": final} if final else {}), **({"unfinished": "; ".join(short)} if short else {}))
    m.set_status(raw, "done" if stand.get("target_met") else "stopped")
    _step(m, "memory", "promote")
    _step(m, "report")
    if (m.mission().get("slo") or {}).get("nobody_named_a_number"):
        stand = {k: v for k, v in stand.items() if k not in ("target", "target_met")}  # the default is no wish of the user that could be missed
    res = dict(stand, status=m.status(), goal=light.confirmed(m), why=why, report=str(m.root / "reports" / "report.md"))
    res.update(snapshot.not_covered(m))
    if raw.get("unfinished"):
        res["tell_the_user"] = f"closed before the work on everything big was finished: {raw['unfinished']}"
    if final:
        res["original_and_best_in_turn"] = final
        runs = light.known_runs(m)
        each = f" for {runs} runs of the program, so {final['original'] / runs:.4g} and {final['best'] / runs:.4g} for one" if runs > 1 else ""
        res["claim"] = (f"tell the user this result, not one from your own timings: {final['times_better']} times better, from {final['original']:.4g} to {final['best']:.4g} {base.get('unit') or base['metric']}{each}. Both ran in turn just now, so no further timing is needed, also "
                        "not for a result file: timings of your own, made minutes apart, are not comparable")
        if final["times_better"] and stand["times_better"] and final["times_better"] < 1 + (stand["times_better"] - 1) / 2:
            res["warning"] = "the closing comparison shows much less than the runs before it: tell the user this lower number"
        res = {"claim": res.pop("claim"), **res}  # first, because the end of a long answer is often cut off
    out(res, True)


def _text(name: str) -> str:
    root = Path(__file__).resolve().parents[1]
    text = (root / name).read_text(encoding="utf-8")
    text = text.split("---\n", 2)[2] if text.startswith("---\n") else text
    return text.replace("${CLAUDE_PLUGIN_ROOT}", str(root)).strip()


def cmd_agent(a, m: Mission):
    """An agent's instructions, printed for the agent itself: Claude Code lists one entry for all of them."""
    here = Path(__file__).resolve().parents[1] / "roles"
    name = (a.name or "").split(":")[-1].strip().lower()
    if not name or not (here / f"{name}.md").is_file() or "/" in name:
        rows = [f"{p.stem}: {re.search(r'^description: (.*)$', p.read_text(encoding='utf-8'), re.M).group(1)}" for p in sorted(here.glob("*.md"))]
        (sys.exit if name else print)((f"perfctl: there is no agent {name!r}. " if name else "") + "Agents, called with the Agent tool, subagent_type aiperf:specialist, the prompt starts with the name:\n" + "\n".join(rows))
        return
    print(_text(f"roles/{name}.md"))


def cmd_skill(a, m: Mission):
    """A skill's text, when a guide or an agent names it: the 45 of them are not in every session's context."""
    all_ = sorted(p.parent.name for p in (Path(__file__).resolve().parents[1] / "skills").glob("*/SKILL.md"))
    names = [x.split(":")[-1] for x in a.name]
    gone = [x for x in names if x not in all_]
    if gone or not names:
        (sys.exit if gone else print)((f"perfctl: there is no skill {gone[0]!r}. " if gone else "") + "Skills: " + ", ".join(all_))
        return
    print("Settings and rules of thumb below are places to start. Only a measurement on this system decides, and a part that is not the user's to change is handed over, not worked around.\n")
    print("\n\n".join(_text(f"skills/{x}/SKILL.md") for x in names))


def _leave_times(m: Mission) -> bool:
    path = m.root / "recipes" / "main.json"
    doc = read_json(path) or {}
    if (doc.get("outputs") or {}).get("file") != outputs.PRINTED:
        return False
    write_json(path, dict(doc, outputs=dict(doc["outputs"], leave_times=True)))
    return True


def cmd_finish(a, m: Mission):
    """Everything that a mission does step by step, done once after the work, from the copies that code kept (aiperf/trace.py)."""
    back = trace.mended(m)
    if back:
        print(f"perfctl: {back}", file=sys.stderr)
    d = trace.folder(m) if m.tracing() else None
    if d is None:
        if m.exists() and m.raw().get("trace") and (m.root / "reports" / "report.md").is_file():
            from aiperf import ending
            got = ending.recorded(m)
            sys.exit(f"perfctl: the record is closed already, " + (f"with a recorded gain of {got:.3g} times" if got else "without a proven gain") + f". The report is {m.root / 'reports' / 'report.md'}. After another change of the program a new comparison goes on from the same original")
        sys.exit("perfctl: no record of this kind is open. It opens with /perf; a mission from `perfctl start` ends with `perfctl close`")
    trace.look(m, d)
    if not trace.changed_here(d):
        sys.exit("perfctl: no program file here differs from the original, so there is nothing to compare. The record of a system closes by itself when you end your turn")
    if modes := trace.only_modes(d):
        sys.exit(f"perfctl: only the permissions of {', '.join(modes[:4])} differ from the original. The program is the same, so there is nothing to compare")
    if a.less and a.less.strip().lower() != "none":
        sys.exit("perfctl: work of the original was dropped. Put it back, or ask the user: only they can drop it")
    cmd = a.run or trace.command(d)[0]
    if not cmd:
        sys.exit("perfctl: name the command to make faster with --run")
    _refuse_live(m, cmd, "--run")
    other = trace.start_with(d, a.run) if a.run else None
    write_json(d / "start-run.json", other)
    write_json(d / "end-run.json", trace.end_with(d, cmd))
    if re.match(r"[A-Za-z_]\w*=\S*\s", cmd):
        cmd = "env " + cmd
    writes = {f for v in (read_json(d / "results.json") or {}).values() for f in v}
    if a.output and a.output != outputs.PRINTED and Path(a.output).name not in cmd and not any(Path(f).name == Path(a.output).name for f in writes):
        print(f"perfctl: no command here was seen writing {a.output}, so comparing it would prove nothing. What the command prints is compared instead", file=sys.stderr)
        a.output = None
    compiled = sorted(f for f in trace.changed_here(d) if snapshot.needs_build(f))
    where = trace.ran_in(m, d, cmd)
    if compiled and not a.build and trace._builds_itself(m, d, cmd):
        a.build = "none"
    build, at = (a.build, trace.ran_in(m, d, a.build)) if a.build and a.build != "none" else (trace.built_by(m, d) or (None, ".")) if compiled and not a.build else (None, ".")
    if build:
        a.build = build if at == "." and "&&" not in build else f"bash -c {shlex.quote(f'cd {shlex.quote(at)} && {build}')}"
    if compiled and not a.build and not any(trace.COMPILES.search(p) for r in trace.rows(d) for p, _ in trace._pieces_at(m, r)):
        a.build = "none"
        print(f"perfctl: {compiled[0]} takes effect only after a build, and no build was seen here, so the measured command has to build it itself. If it does not: --build \"<command that compiles it>\"", file=sys.stderr)
    if compiled and not a.build:
        sys.exit(f"perfctl: {compiled[0]} takes effect only after a build, so add --build \"<command that compiles it>\", or --build none if the measured command compiles it itself")
    last, doc = trace.versions(d), read_json(d / "begun.json") or {}
    todo = trace.judged(d, trace.key(cmd))
    if a.build:  # each version is built anew, so what a compiler wrote is no version of its own
        made = [n for n in range(1, last + 1) if trace.only_built(d, n)]
        todo = sorted({max((k for k in range(1, n + 1) if k not in made), default=n) for n in todo})
    leave = trace.only_new(d, cmd)
    goal = doc.get("goal") or a.did or "make it faster"
    timed = any(r.get("parts") for r in trace.rows(d))
    left = "the parts were timed by other commands than perfctl's, see the sizes under What was slow" if timed else "not known, because no part was timed"
    own = trace.per_run(m, d, cmd) if not a.metric and not a.guard else None
    if own:  # the time of one run, as the benchmark gives it, and not of the whole call with its start and repeats
        a.metric, a.unit, a.better = own[0], own[1] or a.unit, "higher" if own[2] else a.better
    lower = a.better != "higher" and not (a.metric and not a.better and light.RATE.search(a.metric))
    target = fields.target(doc.get("wanted"), a.metric or "wall_seconds", a.unit or (None if a.metric else "s"), not lower)
    build = ["--build", a.build] if a.build else []
    stated = "nobody stated it: only the compared answers show it" if a.at_stop or not a.less else "stated by the agent with --less none"
    write_json(d / "lent.json", {"back_to": last, "pid": os.getpid()})
    (d / "no-gpu.json").unlink(missing_ok=True)
    try:
        trace.give_way(m, "`perfctl finish` compares its versions in a mission of their own")
        trace.put(m, d, 0, leave)
        _step(m, "start", goal[:200], "--run", cmd, "--output", a.output or trace.result_file(d, cmd) or outputs.PRINTED, "--keep", "all the work that the original program did", "--cwd", where, *target,
              *[x for k in ("compare", "rtol", "metric", "unit", "better", "device") if getattr(a, k) is not None for x in (f"--{k}", str(getattr(a, k)))], *[x for g in a.guard or [] for x in ("--guard", g)])
        write_json(m.mission_path, dict(read_json(m.mission_path), trace=d.name))
        if a.build and a.build != "none":
            _build(m, a.build, str(m.root / "recipes" / "main.json"))
        own_times = bool(own) or trace.prints_other_times(d, cmd)
        if own_times:
            _leave_times(m)
        try:
            _step(m, "measure")
        except SystemExit as e:  # its answer stands beside its times
            if own_times or "same answer twice" not in str(e.code) or not _leave_times(m):
                raise
            _step(m, "measure")
        base = m.baseline() or {}
        doubt = trace.off_start(d, cmd, base["median"]) if base.get("median") and not a.metric and (m.raw().get("slo") or {}).get("outcome_metric") == trace.WALL else None
        write_json(d / "start-doubt.json", doubt)
        for n in todo:
            trace.put(m, d, n, leave)
            files = ", ".join(trace.changed_up_to(d, n))
            what = (f"in the agent's words: {a.did}" if n == todo[-1] and a.did and not a.at_stop and not proof._figures(d, a.did).get("figures", {}).get("not_measured") else f"the program as it was after change {n}" if n != todo[-1] else "the program at the end") + f" ({files})"
            for _ in range(4):  # an undecided pair goes on in the next call
                _step(m, "check", what[:400], "--part", light.EVERYTHING, "--less", "none", "--from-record", "--untimed", "compared after the work; " + ("the commands that timed parts are listed in the report" if timed else "no part was timed"),
                      "--does", stated, "--because", "not asked: compared after the work", *build)
                if not light.open_rounds(m):
                    break
        _step(m, "close", "--from-record", "--left", left, *build)
    except BaseException as e:
        trace.note_the_gpu(d, str(e))
        if m.exists() and light.on(m) and m.status() not in ("done", "stopped"):
            m.set_status(dict(read_json(m.mission_path), stopped_because=f"the comparison did not finish: {str(e)[:300]}"), "stopped")
        nothing = not m.exists() or not m.baseline()
        trace.put(m, d, last)
        gone = m.archive() if nothing else None  # nothing was measured in it, so it is no part of the history
        trace.reopen(m, d)
        if gone:
            shutil.rmtree(gone)
        raise
    finally:
        (d / "lent.json").unlink(missing_ok=True)
    write_json(d / "closed.json", {"at": now_iso()})
    _finished(a, m, d, last, todo, cmd)


def _held(m: Mission, n: int) -> bool:
    """Did the answer of this version stay the same?"""
    v = read_json(m.verdict_path(n)) or {}
    return bool(v.get("guards")) and all(g.get("held") for g in v["guards"])


def _finished(a, m: Mission, d: Path, last: int, todo: list, cmd: str) -> None:
    """The result, for Claude to pass on: every number from the record."""
    mi, base, led = m.mission(), m.baseline(), m.ledger()
    first, unit = read_jsonl(m.baselines_history_path)[0]["median"], base.get("unit") or ""
    final, stand = mi.get("final_check") or {}, light.progress(m)
    L = []
    for p in sorted((m.root / "verdicts").glob("[0-9]*.json")):
        v = read_json(p) or {}
        o = v.get("outcome") or {}
        L.append(f"- {v['change'][:160]}: {({'accept': 'faster, and the answer is the same' if not v.get('doubts') else 'faster, and the compared output is the same', 'reject': 'not kept', 'void': 'not judged'})[v['verdict']]}"
                 + (f"; {o['before']['median']:.4g} to {o['after']['median']:.4g} {unit} ({o['gain_pct']:+.1f}%)" if o else "") + ("" if v["verdict"] == "accept" else f". {v.get('reason')}")
                 + "".join(f". Doubt, tell the user: {x}" for x in v.get("doubts") or []))
    if final:
        head = f"{final['times_better']:.3g} times better: {final['original']:.4g} {unit} for the original, {final['best']:.4g} {unit} for the best version. Both ran in turn with `{cmd}`"
    elif any(r["verdict"] == "accept" for r in led):
        head = f"{stand['times_better']:.3g} times better: {first:.4g} to {base['median']:.4g} {unit}, with `{cmd}`"
    else:
        head = f"no version was proven better than the original ({first:.4g} {unit} with `{cmd}`)"
    kept = base["iteration"]
    doubt = read_json(d / "start-doubt.json") or trace.disagrees(m, d, final.get("times_better") or (1.0 if not kept else None), cmd) or trace.uneven(m)
    if not kept and doubt and led and _held(m, led[-1]["iteration"]):
        _step(m, "use", str(led[-1]["iteration"]))
        L.append("- Your version stays in the project: the comparison did not show the gain, but it contradicts your own runs, so it proves nothing. `perfctl use original` puts the original back")
        kept = None
    where = "" if kept is None else ("The original is back in the project" if not kept else "" if kept == len(todo) else f"Version {kept} is in the project now, not your last one") if led or not kept else ""
    if where:
        where += f". `perfctl use {len(todo)}` puts yours back, for a repair or when the user wants it for another reason than speed"
    slo = mi.get("slo") or {}
    met = "" if slo.get("target") is None or slo.get("nobody_named_a_number") else f"The target of {slo['target']:g} {unit} is {'met' if stand.get('target_met') else 'not met'}"
    if flags.on("proof"):
        from aiperf import steps
        steps.write(m)
    if other := read_json(d / "start-run.json"):
        L.append(f"- The start was first measured with `{other}`; this compares with `{cmd}`, as you asked. If a part of the change shows only in the first, run `finish --run {shlex.quote(other)}` in its place next time and tell the user")
    if ended := read_json(d / "end-run.json"):
        L.append(f"- Your last version ran as `{proof.short(ended, 300)}`, and this comparison ran `{proof.short(cmd, 200)}`. What only the first one sets (another interpreter, a variable, an environment) is not in this number: tell the user")
    if not a.at_stop and not a.less:
        L.append("- Does the new version skip, shorten, sample or store work that the original did? If so, tell the user")
    text = "\n".join([f"Result: {head}.", *([f"Doubt, tell the user: {doubt}."] if doubt else []), *L, *[f"{x}." for x in (met, where) if x], f"Report: {m.root / 'reports' / 'report.md'}"])
    if flags.on("checker") and not a.at_stop:
        text += "\n" + trace.check_call(m)
    out({"result": text} if a.json else text, a.json)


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
    """Also before a mission is open: `start` and `guard` stop at a GPU that cannot be used, and this is the way out that they name."""
    path = m.root / "approvals" / f"fallback-{a.to}.json"
    waits = not m.exists() or m.status() in ("done", "stopped")
    row = {"fallback_to": a.to, "approved_by": a.by, "reason": a.reason, "approved_at": now_iso(), "revoked": False, **({"for_the_next_mission": True} if m.exists() and waits else {})}
    write_json(path, row)
    out(dict(row, project=str(m.root.resolve().parent), holds_for="the next mission in this project" if waits else "this mission"), True)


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
        out({"mission": mi, "baseline": base, "ledger_tail": led[-5:], "open_contracts": m.open_contracts(), "stop_check": sc,
             **({"next": __import__("aiperf.steps", fromlist=["steps"]).following(m)} if mi.get("mode") == trace.MODE else {}), "integrity": integrity.verify(m.root), "blocked_actions": len(read_jsonl(m.root / "audit.jsonl"))}, True)
        return
    slo = mi.get("slo") or {}
    lines = [f"AI-perf mission: {mi.get('title')} [{mi.get('status')}]" + ("" if mi.get("confirmed_by_user") else " (SLO CHANGED SINCE CONFIRMATION)" if mi.get("confirmation_stale") else " (SLO NOT CONFIRMED)"),
             "Goal: the best " + str(slo.get("outcome_metric")) + "; nobody named a number" if slo.get("nobody_named_a_number") else f"SLO: {slo.get('outcome_metric')} {('<=' if slo.get('direction') == 'lower' else '>=')} {slo.get('target')} {slo.get('unit') or ''}".rstrip()]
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
        bad = C.usable(m)[1]
        if bad:
            lines.append(f"INVALID: {bad}")
    for f in [] if light.on(m) else sc["fired"]:  # these rules end a team mission; a light one ends with its second pass
        lines.append(f"STOP RULE {f['rule']} -> {f['outcome']}: {f['detail']}")
    if loosened(mi["thresholds"]):
        lines.append("note: thresholds looser than the defaults: " + "; ".join(loosened(mi["thresholds"])))
    for n in sc["notes"]:
        lines.append(f"note: {n}")
    found = integrity.verify(m.root)["problems"]
    if found:
        lines.append(f"INTEGRITY: {len(found)} protected file problem(s); verdicts are refused until a human runs `perfctl verify` and accepts")
    blocked = len(read_jsonl(m.root / "audit.jsonl"))
    if blocked:
        lines.append(f"Blocked actions logged: {blocked} (.perf/audit.jsonl)")
    out("\n".join(lines), False)


ROUNDS_HELP = "run exactly this many rounds and look once (default: up to 12, with looks after 3, 5, 8 and 12; a slow program goes on in the next call)"
# These read the mission's record, decide and write it, or swap the project's files.
ONE_AT_A_TIME = {"baseline", "capture-pair", "check", "close", "confirm", "measure", "snapshot", "try", "use", "verdict"}  # `finish` runs several of these, each with its own turn


def main(argv=None):
    global COMMAND
    from aiperf import recipes
    p = argparse.ArgumentParser(prog="perfctl", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--perf-dir", help="path to the .perf directory (default: nearest .perf upward, or $PERF_DIR)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--version", action="version", version=f"aiperf {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create .perf/ with a draft mission; picks light or full mode from the hardware")
    s.add_argument("--title", default=""); s.add_argument("--mode", choices=["auto", "light", "quick", "full"], default="auto"); s.set_defaults(f=cmd_init)
    s = sub.add_parser("stats", help="median and robust noise of numbers, or of one run file"); s.add_argument("values", nargs="+"); s.set_defaults(f=cmd_stats)
    s = sub.add_parser("recipe-hash", help="stable hash of a recipe JSON"); s.add_argument("file"); s.set_defaults(f=cmd_recipe_hash)
    s = sub.add_parser("baseline", help="set or show the baseline")
    s.add_argument("action", choices=["set", "show"]); s.add_argument("--run"); s.add_argument("--allow-noisy", action="store_true")
    s.add_argument("--rebaseline", action="store_true"); s.add_argument("--reason"); s.set_defaults(f=cmd_baseline)
    s = sub.add_parser("capture", help="run a recipe and write a run capture (identical before/after)",
                       formatter_class=argparse.RawDescriptionHelpFormatter, epilog=recipes.HELP)
    s.add_argument("--recipe", required=True); s.add_argument("--out", required=True); s.add_argument("--label", default=None)
    s.set_defaults(f=cmd_capture)
    s = sub.add_parser("capture-pair", help="alternate before and after runs of an open contract by swapping the changed files, so drift hits both alike")
    s.add_argument("--contract", required=True); s.add_argument("--recipe", required=True)
    s.add_argument("--rounds", type=int, help=ROUNDS_HELP)
    s.add_argument("--build", help="command that rebuilds the program after each swap (needed for compiled sources)"); s.set_defaults(f=cmd_capture_pair)
    s = sub.add_parser("snapshot", help="the before and after copies of the project's files for a contract: list, diff, take, restore; reapply puts back accepted changes that were lost")
    s.add_argument("action", choices=["list", "diff", "take", "restore", "reapply"]); s.add_argument("--iteration", type=int)
    s.add_argument("--to", choices=["before", "after"], default="before")
    s.add_argument("--all", action="store_true", help="restore: also files that changed meanwhile but that change.files does not name")
    s.set_defaults(f=cmd_snapshot)
    s = sub.add_parser("rank", help="Amdahl ranking of a time breakdown"); s.add_argument("breakdown"); s.set_defaults(f=cmd_rank)
    s = sub.add_parser("contract", help="validate a contract or get the next iteration number")
    s.add_argument("action", choices=["check", "next"]); s.add_argument("file", nargs="?"); s.set_defaults(f=cmd_contract)
    s = sub.add_parser("verdict", help="judge before/after runs against a contract and record it")
    s.add_argument("--contract", required=True); s.add_argument("--before", required=True); s.add_argument("--after", required=True)
    s.add_argument("--rerun", action="store_true", help="second judgment after a 'suspicious' verdict, on an after run captured after it")
    s.add_argument("--check-run", help="with --before baseline: a short fresh capture of the same recipe that rules out drift")
    s.add_argument("--keep-changes", action="store_true", help="on a reject, do not put the project's files back to the before snapshot")
    s.set_defaults(f=cmd_verdict)
    s = sub.add_parser("delegations", help="each agent's requests, finishes, answers and repeated requests since the last verdict")
    s.add_argument("--all", action="store_true", help="the whole mission"); s.set_defaults(f=cmd_delegations)
    s = sub.add_parser("route", help="whether the record calls for going on alone, one specialist, or the team, with the evidence")
    s.set_defaults(f=cmd_route)
    s = sub.add_parser("allow-live-load", help="human only: allow load on a system that serves live users, or say that it serves none")
    s.add_argument("--by", required=True); s.set_defaults(f=cmd_allow_live_load)
    s = sub.add_parser("decline", help="the user wants no record of this work: no reminders until /perf is called again"); s.set_defaults(f=cmd_decline)
    s = sub.add_parser("takeaways", help="every key takeaway of the book and what brings it into a job")
    s.add_argument("--markdown", action="store_true", help="the table of docs/KEY_TAKEAWAYS.md"); s.add_argument("--chapter", help="one chapter, or A for the appendix"); s.set_defaults(f=cmd_takeaways)
    s = sub.add_parser("routes", help="which problem leads to each agent and skill")
    s.add_argument("--markdown", action="store_true", help="the table of docs/ROUTES.md"); s.set_defaults(f=cmd_routes)
    s = sub.add_parser("brief", help="light mission: what the named specialist needs to answer; `next` writes the call out")
    s.add_argument("agent"); s.set_defaults(f=cmd_brief)
    s = sub.add_parser("stop-check", help="evaluate the seven stop rules (exit 3 with --exit-code when the mission should stop)")
    s.add_argument("--exit-code", action="store_true"); s.set_defaults(f=cmd_stop_check)
    s = sub.add_parser("confirm", help="record a confirming run of the baseline recipe (needed for target_met)")
    s.add_argument("--run", help="a run already captured; without it, perfctl captures one now"); s.add_argument("--recipe", help="default .perf/recipes/main.json")
    s.set_defaults(f=cmd_confirm)
    s = sub.add_parser("reproduce", help="print what experiment N ran on, its result, and the commands that run it again; --to also writes both versions into a new folder")
    s.add_argument("iteration", type=int, nargs="?", help="without it: the whole work, from a record that /perf kept"); s.add_argument("--to", metavar="FOLDER", help="a new folder outside the project"); s.set_defaults(f=cmd_reproduce)
    s = sub.add_parser("escalate", help="record an escalation")
    s.add_argument("--type", required=True, choices=["guard_conflict", "ideas_exhausted", "budget", "other"])
    s.add_argument("--bottleneck", default=None); s.add_argument("--note", required=True); s.set_defaults(f=cmd_escalate)
    s = sub.add_parser("approve", help="HUMAN ONLY: approve live command prefixes for an iteration")
    s.add_argument("--iteration", type=int); s.add_argument("--command", action="append")
    s.add_argument("--by", required=True); s.add_argument("--rollback")
    s.add_argument("--last", action="store_true", help="show the newest request in .perf/approval-requests/ and ask y/N on the terminal")
    s.add_argument("--not-production", action="store_true", help="the target serves no production traffic and holds no production data (needed for clusters)")
    s.set_defaults(f=cmd_approve)
    s = sub.add_parser("confirm-slo", help="HUMAN ONLY: confirm the SLO, guards, budget and thresholds in mission.json and activate the mission")
    s.add_argument("--by", required=True); s.add_argument("--revoke", action="store_true")
    s.add_argument("--no-answer-check", metavar="REASON", help="accept faster versions without any check that the answer is still right; the report says so")
    s.set_defaults(f=cmd_confirm_slo)
    s = sub.add_parser("sandbox", help="HUMAN ONLY: mark this host or a kube context as a sandbox where live changes may run")
    s.add_argument("--host", choices=["on", "off"]); s.add_argument("--kube-context", action="append"); s.add_argument("--clear", action="store_true")
    s.add_argument("--by", required=True); s.set_defaults(f=cmd_sandbox)
    for name in ("pause", "resume"):
        s = sub.add_parser(name, help="HUMAN ONLY: turn the contract gate on edits off (pause) or back on (resume)")
        s.add_argument("--by", default="user"); s.set_defaults(f=cmd_pause)
    s = sub.add_parser("doctor", help="check this machine before anything heavy runs: one line per check, with the fix (exit 4 on a blocking failure)")
    s.add_argument("--python", help="the workload's Python, to check that its torch sees the GPU"); s.set_defaults(f=cmd_doctor)
    s = sub.add_parser("tools", help="profilers the method needs here; --install sets up missing ones without sudo (nsys, ncu, py-spy)")
    s.add_argument("--install", action="store_true"); s.add_argument("--only", nargs="+", choices=["nsys", "ncu", "py-spy"])
    s.add_argument("--python", help="the workload's Python, to check its torch profiler"); s.set_defaults(f=cmd_tools)
    s = sub.add_parser("recipe", help="recipe init --kind vllm|sglang|triton|torchserve|onnxruntime|train|script|...: a recipe with device and limits from the inventory")
    s.add_argument("action", choices=["init"]); s.add_argument("--kind", required=True, choices=["vllm", "sglang", "train", "script", "jax", "torch_xla", "trtexec", "tflite", "triton", "torchserve", "onnxruntime"])
    s.add_argument("--model"); s.add_argument("--port", type=int); s.add_argument("--out"); s.add_argument("--force", action="store_true")
    s.set_defaults(f=cmd_recipe)
    s = sub.add_parser("checklist", help="quick wins that apply to this machine and task and are not yet checked")
    s.add_argument("--set", action="append", metavar="ID=met|unmet|na"); s.add_argument("--full", action="store_true", help="also how to check each item")
    s.set_defaults(f=cmd_checklist)
    s = sub.add_parser("scenario", help="what to measure first, and how the result splits the causes: lists the scenarios; with an id prints that card; 'general' for any other problem")
    s.add_argument("id", nargs="?", default=""); s.add_argument("--markdown", action="store_true", help="the text of docs/SCENARIOS.md")
    s.set_defaults(f=cmd_scenario)
    s = sub.add_parser("report", help="write .perf/reports/report.md from the ledger, verdicts and baseline")
    s.add_argument("--out"); s.add_argument("--print", action="store_true"); s.set_defaults(f=cmd_report)
    s = sub.add_parser("sweep", help="try the values of a contract's change.sweep (one parameter, at most six values) and name the best")
    s.add_argument("--contract", required=True); s.add_argument("--recipe"); s.add_argument("--trials", type=int, default=2)
    s.set_defaults(f=cmd_sweep)
    s = sub.add_parser("search", help="hybrid search (flag parallel_search): one round of a contract's change.search candidates on a cheap layer")
    s.add_argument("--contract", required=True); s.add_argument("--recipe"); s.add_argument("--add", help="JSON with the next round's candidates")
    s.add_argument("--jobs", type=int, help="parallel builds and checks (GPU: one per device)")
    s.add_argument("--devices", help="GPU indexes for parallel builds and checks, the first also times every candidate")
    s.add_argument("--trials", type=int, default=2, help="trials per screening run")
    s.add_argument("--confirm-trials", type=int, default=3); s.add_argument("--confirm-rounds", type=int, default=3)
    s.set_defaults(f=cmd_search)
    s = sub.add_parser("ncu-label", help="name a kernel's regime from an Nsight Compute CSV export, citing the counters")
    s.add_argument("file"); s.add_argument("--kernel", help="regex for the kernel name"); s.set_defaults(f=cmd_ncu_label)
    s = sub.add_parser("flags", help="experimental engine flags and their current values"); s.set_defaults(f=cmd_flags)
    s = sub.add_parser("story", help="the mission step by step, also while it runs: what was measured, decided and why, what AIPERF used, and the time, tokens and estimated cost of each step; writes .perf/reports/story.md")
    s.set_defaults(f=cmd_story)
    s = sub.add_parser("missions", help="every mission below these folders in one table, and which ones need a look: left open, never measured, a changed record")
    s.add_argument("folders", nargs="*", help="default: this project, with its earlier missions"); s.set_defaults(f=cmd_missions)
    s = sub.add_parser("distmatch", help="compare token log probabilities of a changed build with the stock model's (JSONL per prompt)")
    s.add_argument("--ref", required=True, help="stock model's per-position log probabilities"); s.add_argument("--cand", required=True)
    s.add_argument("--max-kl", type=float, default=0.005); s.add_argument("--min-top1", type=float, default=0.99)
    s.add_argument("--row", action="store_true", help="print one JSON line of dist_* values for a recipe's parse.guards")
    s.add_argument("--strict", action="store_true", help="exit 3 when the limits are not met"); s.set_defaults(f=cmd_distmatch)
    s = sub.add_parser("regress", help="capture the baseline recipe and compare with the baseline (exit 3 when worse beyond noise)")
    s.add_argument("--recipe", required=True); s.add_argument("--out"); s.set_defaults(f=cmd_regress)
    s = sub.add_parser("roster", help="the agent roster; --applicable filters it by the hardware inventory and the task")
    s.add_argument("--applicable", action="store_true"); s.set_defaults(f=cmd_roster)
    s = sub.add_parser("handoff", help="check or write a request to another team; refused unless every claim quotes a registered profile, captured run, verdict or perfctl record")
    s.add_argument("action", choices=["check", "write"]); s.add_argument("file"); s.set_defaults(f=cmd_handoff)
    s = sub.add_parser("platform", help="the platform adapter this mission uses (inventory, telemetry, run, profilers, guard) and every adapter built or planned")
    s.set_defaults(f=cmd_platform)
    s = sub.add_parser("inventory", help="probe hardware/OS/drivers and write .perf/inventory/hardware.json (exit 4 on a blocking finding)")
    s.add_argument("--cluster", action="store_true", help="probe every node of a cluster mission through its launcher (read-only) and write inventory/cluster.json")
    s.add_argument("--edge", action="store_true", help="probe the edge device of an edge-remote mission over ssh or adb (read-only) and write inventory/edge.json")
    s.set_defaults(f=cmd_inventory)
    s = sub.add_parser("model", help="what kind of model the workload is: detect (static read, writes inventory/model.json), show (the type in use and its metrics, checks and agents), types")
    s.add_argument("action", choices=["detect", "show", "types"]); s.add_argument("--path", help="detect: read this folder instead of the project (writes nothing)")
    s.set_defaults(f=cmd_model)
    s = sub.add_parser("cluster", help="cluster helpers that run nothing: 'manifest' renders a Kubernetes Job for a human to apply; 'nccl-log' reads NCCL_DEBUG=INFO output")
    s.add_argument("action", choices=["manifest", "nccl-log"]); s.add_argument("file", nargs="?")
    s.add_argument("--image"); s.add_argument("--name", default="aiperf-capture")
    s.add_argument("cmd_args", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_cluster)
    s = sub.add_parser("preflight", help="list failure points for a recipe before it runs (exit 4 if refused)")
    s.add_argument("--recipe", required=True); s.set_defaults(f=cmd_preflight)
    s = sub.add_parser("guard", help="run a heavy command under preflight and the resource guard: perfctl guard --memory-gb N --device gpu|cpu [--vram-gb V] -- cmd ...")
    s.add_argument("--memory-gb", type=_memory_gb); s.add_argument("--cpus", type=int); s.add_argument("--timeout", type=float)
    s.add_argument("--device", choices=["gpu", "tpu", "cpu"]); s.add_argument("--vram-gb", type=_memory_gb); s.add_argument("--disk-gb", type=float)
    s.add_argument("--port", type=int, action="append"); s.add_argument("--pass-env", action="append", metavar="NAME", help="a variable of this shell the job needs, such as HF_TOKEN")
    s.add_argument("cmd_args", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_guard)
    s = sub.add_parser("profile", help="run a profiler under the guard and register its output: perfctl profile --iteration N --phase before|after --tool py-spy --recipe .perf/recipes/main.json")
    s.add_argument("--recipe", help="profile this recipe's command, with its cwd, env, device and limits (then nothing else is needed after --)")
    s.add_argument("--iteration", type=int, required=True); s.add_argument("--phase", choices=["before", "after"], required=True)
    s.add_argument("--tool", required=True, choices=["py-spy", "nsys", "ncu", "torch-profiler", "perf", "callgrind", "rocprof", "rocprofv3",
                                                    "jax-profiler", "torch-xla-metrics", "trtexec", "tflite-benchmark"])
    s.add_argument("--out", help="file the profiler writes; with --out the command after -- runs the profiler itself (a tool perfctl does not wrap, or py-spy inside a container)")
    s.add_argument("--rate", type=int, default=100, help="py-spy samples per second")
    s.add_argument("--memory-gb", type=_memory_gb); s.add_argument("--cpus", type=int); s.add_argument("--timeout", type=float)
    s.add_argument("--device", choices=["gpu", "tpu", "edge", "cpu"]); s.add_argument("--vram-gb", type=_memory_gb)
    s.add_argument("cmd_args", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_profile)
    s = sub.add_parser("breakdown", help="write .perf/breakdowns/NNN.json from the registered profile of an iteration")
    s.add_argument("--iteration", type=int, required=True); s.add_argument("--phase", choices=["before", "after"], default="before")
    s.add_argument("--regime", default="compute_bound", choices=list(C.REGIMES)); s.add_argument("--force", action="store_true")
    s.add_argument("--busy", type=float, help="GPU or TPU tables: the measured fraction of the step in which the accelerator runs kernels")
    s.set_defaults(f=cmd_breakdown)
    s = sub.add_parser("measure", help="one command: the baseline if there is none, the before profile of the next iteration, and its breakdown")
    s.add_argument("--recipe", help="default .perf/recipes/main.json"); s.add_argument("--tool", choices=["py-spy", "nsys"], help="default nsys for a gpu recipe, else py-spy")
    s.add_argument("--allow-noisy", action="store_true", help="as for `baseline set`"); s.add_argument("--busy", type=float, help="as for `breakdown`")
    s.add_argument("--again", action="store_true", help="light mission: time the original anew, before the first change")
    s.add_argument("--second", metavar="COMMAND", help="light mission: the program on another, small input that gives the same kind of answer; each version is checked with it, not timed")
    s.add_argument("--time", metavar="COMMAND", help="light mission: then run this copy of the program with timers and record its part times, as `perfctl time -- <command>` does")
    s.set_defaults(f=cmd_measure)
    s = sub.add_parser("start", help="open a light mission in one command: machine check, goal, recipe",
                       formatter_class=argparse.RawDescriptionHelpFormatter, epilog=recipes.LIGHT_HELP)
    s.add_argument("title", help="the goal in a few words"); s.add_argument("--run", required=True, help="the command to make faster, from the project's root")
    s.add_argument("--output", help="result file that must stay the same, or - for what the command prints")
    s.add_argument("--guide", metavar="ID", help="print this scenario card with the answer; without it the nearest one is printed")
    s.add_argument("--compare", choices=outputs.KINDS, help="default exact"); s.add_argument("--rtol", type=float, help="with --compare text or json: allowed relative difference")
    s.add_argument("--system", action="store_true", help="what you change is a system that is reached only through commands (a cluster, a service, a remote machine), not files here")
    s.add_argument("--changes-with", metavar="COMMAND", help="with --system: the first words of the command that changes the system, so that no change goes without a check")
    s.add_argument("--metric", help="field the command prints as JSON lines, one per trial (default: perfctl times the command)")
    s.add_argument("--better", choices=["lower", "higher"], help="default: lower, or higher for a metric whose name says that it is a rate, such as tokens_per_s"); s.add_argument("--unit")
    s.add_argument("--target", type=float); s.add_argument("--ratio", type=float, help="target as a share of today's value (default 0.5)")
    s.add_argument("--guard", action="append", metavar="NAME=KIND:LIMIT", help="another printed field that must hold, such as errors=max:0")
    s.add_argument("--device", choices=["gpu", "tpu", "cpu"]); s.add_argument("--memory-gb", type=_memory_gb); s.add_argument("--vram-gb", type=_memory_gb)
    s.add_argument("--port", type=int, action="append"); s.add_argument("--timeout", type=float, default=1800); s.add_argument("--cwd", help=argparse.SUPPRESS); s.add_argument("--keep", action="append", metavar="WORK", help="work the program must go on doing, in the user's words; repeat for more")
    s.add_argument("--pass-env", action="append", metavar="NAME", help="a variable of this shell the program needs, such as DATABASE_URL or HF_TOKEN; its value is not stored"); s.set_defaults(f=cmd_start)
    s = sub.add_parser("check", help="light mission: time the program as it is now, compare its answer, keep it or put the best version back")
    s.add_argument("change", help="what you changed and why it should help, in one line")
    s.add_argument("--part", metavar="PART", action="append", help="the part it speeds up, as `perfctl time` or `where` recorded it; several with commas, or repeat --part. score=1.1 or score=40%% without a recording is stored as claimed")
    s.add_argument("--why", metavar="REASON", help="why this version changes several parts at once, or a part that is not the largest open one")
    s.add_argument("--less", metavar="none", help="none: this version does all the work the original did")
    s.add_argument("--does", metavar="WHERE", action="append", help="where the new code still does the work that --keep named, one for each in the same order; it goes on record as your statement")
    s.add_argument("--untimed", metavar="REASON", help="why the parts of the best version cannot be timed before this change is judged")
    s.add_argument("--build", help="command that rebuilds a compiled program; none: the measured command compiles it itself"); s.add_argument("--outside", action="store_true", help="the change is not in the project's files")
    s.add_argument("--because", metavar="REASON", help="answers the doubt that `check` named about this version; it goes on record as your statement")
    s.add_argument("--data", metavar="FILE", action="append", help="a changed data file that belongs to this version although no program file names it")
    s.add_argument("--time", metavar="COMMAND", help="when the version is kept, run this copy of it with timers and record its part times, as `perfctl time -- <command>` does")
    s.add_argument("--from-record", action="store_true", help=argparse.SUPPRESS)  # `finish`: the work is over, so nothing is asked that had to be known before it
    s.add_argument("--close", action="store_true", help="with --time: end the mission in the same call when nothing big is left")
    s.add_argument("--from", dest="copy", metavar="COPY", help="first bring in the change that was written in this copy (`perfctl copies`); --part is then the one it was made for")
    s.set_defaults(f=cmd_check)
    s = sub.add_parser("use", help="light mission, also after its end: put the best version, the original or version N into the project")
    s.add_argument("version", metavar="best|original|N"); s.add_argument("--all", action="store_true", help="also files that no call of the agent was seen to write")
    s.add_argument("--undid", action="append", metavar="COMMAND", help="the command that took back a change outside this folder that was not kept; measures once more")
    s.set_defaults(f=cmd_use)
    s = sub.add_parser("where", help="light mission: profile the program as it is now and list its largest parts")
    s.add_argument("--tool", choices=["py-spy", "nsys"], default="py-spy", help="py-spy shows Python code; nsys shows GPU kernels")
    s.add_argument("--here", action="store_true", help="profile although the work seems to run in a container")
    s.add_argument("--guide", metavar="ID", help="also print this scenario card"); s.set_defaults(f=cmd_where)
    s = sub.add_parser("time", help="light mission: run a command that prints <part>=<seconds> lines and record these times: perfctl time -- <command>")
    s.add_argument("--guide", metavar="ID", help="also print the scenario card that fits what you see; `perfctl scenario` lists them")
    s.add_argument("--parallel", action="store_true", help="the parts ran at the same time, so they add up to more than the run")
    s.add_argument("--runs", type=int, choices=range(1, 10001), metavar="N", help="how often the measured command runs the program, when it takes much longer than this one")
    s.add_argument("--tried", metavar="WHAT AND WHY", help="the command runs an attempt in a scratch copy: compare --part with the best version and record it")
    s.add_argument("--part", action="append", help="with --tried: the part the attempt is about; several with commas, or repeat --part"); s.add_argument("cmd_args", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_time)
    s = sub.add_parser("left", help="light mission: the parts of the best version with their times, and which are worth an attempt")
    s.add_argument("parts", nargs="*", help="part names as `perfctl time` or `where` recorded them, or \"<part>=<time>\" as a claim; without any, the last list is shown")
    s.add_argument("--from", dest="report", metavar="REPORT", help="the numbers stand in this report of the system, which `perfctl time` kept")
    s.add_argument("--why", action="append", metavar="PART=REASON", help="what you measured that shows a part cannot get faster"); s.set_defaults(f=cmd_left)
    s = sub.add_parser("copies", help="light mission: write several ideas at once, each in its own copy of the best version, and time them one after another")
    s.add_argument("action", choices=["new", "compare", "link", "list", "drop"], help="new \"<part>: <idea>\" ... makes the copies; compare builds them side by side and times them in turn; link lets all copies use a path of the project that git ignores; drop removes them")
    s.add_argument("what", nargs="*", metavar="IDEA|COPY|PATH")
    s.add_argument("--link", metavar="PATH", action="append", help="with new: something that git ignores and the program reads, such as a data folder")
    s.add_argument("--build", metavar="COMMAND", help="with compare: the command that compiles the program, run in each copy")
    s.add_argument("--long", action="store_true", help="with compare: go on although it takes longer than one call may, for a run in the background")
    s.set_defaults(f=cmd_copies)
    s = sub.add_parser("wait", help="light mission: wait for the perfctl command that runs in the background, then print the next step"); s.set_defaults(f=cmd_wait)
    s = sub.add_parser("stuck", help="light mission: the specialists that fit here, and when to ask one"); s.set_defaults(f=cmd_stuck)
    s = sub.add_parser("mode", help="light mission: hand it over to the team"); s.add_argument("to", choices=["quick", "full"]); s.set_defaults(f=cmd_mode)
    s = sub.add_parser("try", help="one command: alternating before/after runs of the open contract, the after profile and the mechanism metric; --judge adds the verdict")
    s.add_argument("--iteration", type=int); s.add_argument("--recipe", help="default .perf/recipes/main.json"); s.add_argument("--tool", choices=["py-spy", "nsys"])
    s.add_argument("--rounds", type=int, help=ROUNDS_HELP); s.add_argument("--build", help="as for `capture-pair`")
    s.add_argument("--frame", action="append", help="function whose share of samples is the mechanism metric (default: the contract's bottleneck)")
    s.add_argument("--judge", action="store_true", help="also run the verdict (for the verification agent)"); s.set_defaults(f=cmd_try)
    s = sub.add_parser("close", help="end a finished mission: status, memory and the report")
    s.add_argument("--stopped", metavar="REASON", help="the user ends it before a stop rule does, or the system gives no more measurements")
    s.add_argument("--left", metavar="TEXT", help="light mission: the largest part left, its time and why it stays"); s.add_argument("--build", help="light mission: as for `check`")
    s.add_argument("--why", action="append", metavar="PART=REASON", help="light mission: what you measured that shows a part cannot get faster; repeat for more")
    s.add_argument("--from-record", action="store_true", help=argparse.SUPPRESS); s.set_defaults(f=cmd_close)
    s = sub.add_parser("finish", help="after /perf: run the original and the changed versions of the program in turn, compare their answers, keep the best and write the report")
    s.add_argument("did", nargs="?", metavar="WHAT AND WHY", help="what you changed and why it helps, in one line"); s.add_argument("--run", help="the command to make faster (default: the one that ran on most versions)")
    s.add_argument("--device", choices=["gpu", "tpu", "cpu"], help="device used by the program for both versions, as for start (default: from inventory)")
    s.add_argument("--output", help="the result file that must stay the same, or - for what the command prints (default)"); s.add_argument("--compare", choices=outputs.KINDS); s.add_argument("--rtol", type=float)
    s.add_argument("--less", metavar="none", help="none: no work is skipped, shortened, sampled or stored; it goes on record as your statement"); s.add_argument("--build", help="command that rebuilds a compiled program, or none")
    s.add_argument("--metric", help="field that the command prints as JSON (default: perfctl times the command)"); s.add_argument("--unit"); s.add_argument("--better", choices=["lower", "higher"])
    s.add_argument("--guard", action="append", metavar="NAME=KIND:LIMIT"); s.add_argument("--at-stop", action="store_true", help=argparse.SUPPRESS); s.set_defaults(f=cmd_finish)
    s = sub.add_parser("review", help="what an agent that did not do the work reads to check the finished record"); s.set_defaults(f=lambda a, m: print(trace.review(m)))
    s = sub.add_parser("agent", help="print an agent's instructions; without a name, the list"); s.add_argument("name", nargs="?"); s.set_defaults(f=cmd_agent)
    s = sub.add_parser("skill", help="print the text of one or more skills; without a name, the list")
    s.add_argument("name", nargs="*"); s.set_defaults(f=cmd_skill)
    s = sub.add_parser("how", help="print how the light route's own commands work (start, measure, time, check, close), for work that you want to judge step by step"); s.set_defaults(f=lambda a, m: print(_text("contexts/light-route.md")))
    s = sub.add_parser("interaction", help="analyze matched baseline/A/B/A+B experiment blocks")
    s.add_argument("--blocks", required=True, help="JSON list of blocks with baseline, a, b and both values")
    s.add_argument("--direction", required=True, choices=["lower", "higher"])
    s.set_defaults(f=cmd_interaction)
    s = sub.add_parser("timeline", help="analyze GPU overlap within a step window in a Chrome trace")
    s.add_argument("--trace", required=True)
    s.add_argument("--start-us", type=float, required=True, help="step start in trace timestamp microseconds")
    s.add_argument("--end-us", type=float, required=True, help="step end in trace timestamp microseconds")
    s.add_argument("--device", required=True, help="GPU device identifier from trace event args")
    s.add_argument("--frame", action="append", required=True, help="selected GPU event name substring")
    s.set_defaults(f=cmd_timeline)
    s = sub.add_parser("mechanism", help="set a run's mechanism metric from a registered profile (py-spy, callgrind, nsys or torch profiler kernel table): perfctl mechanism --run runs/001-before.json --name hot_share --iteration 1 --phase before --frame 'fn (file.py'")
    s.add_argument("--run", required=True); s.add_argument("--name", required=True)
    s.add_argument("--iteration", type=int, required=True); s.add_argument("--phase", choices=["before", "after"], required=True)
    s.add_argument("--frame", action="append", required=True, help="substring of the frames to sum (repeatable)")
    s.add_argument("--kind", choices=["self", "inclusive", "memcpy", "cuda_api"], default="inclusive",
                   help="which table: py-spy/callgrind self or inclusive; for GPU tables, self = kernels, memcpy = memory "
                        "copies (HtoD, DtoH), cuda_api = CUDA runtime calls on the host")
    s.add_argument("--giga-instructions", action="store_true",
                   help="callgrind only: the metric is the matched functions' instructions in billions, not their share "
                        "(use --frame 'PROGRAM TOTALS' for the whole program, e.g. for a build-flag change)")
    s.add_argument("--kernel-ms", action="store_true",
                   help="nsys / torch profiler only: the metric is the matched rows' GPU time in milliseconds (kernels, or copies with --kind memcpy), not their share "
                        "(use --frame 'ALL KERNELS' for all kernel time, e.g. for a fusion or precision change)")
    s.add_argument("--count", action="store_true",
                   help="PyTorch/XLA metrics report only: the metric is the matched rows' count, e.g. --frame CompileTime for the "
                        "number of compilations or --frame aten:: for ops that fell back to the CPU")
    s.set_defaults(f=cmd_mechanism)
    s = sub.add_parser("session", help="start Claude Code inside one memory-capped cgroup: perfctl session -- claude ...")
    s.add_argument("--memory-gb", type=_memory_gb, help="lower the cap below the safe budget")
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
    s.add_argument("action", choices=["search", "promote", "forget", "dead-ends"]); s.add_argument("query", nargs="*")
    s.add_argument("--regime", choices=sorted(C.REGIMES)); s.add_argument("--limit", type=int, default=5)
    s.add_argument("--include-untraced", action="store_true", help="also store results whose runs did not come from perfctl capture")
    s.add_argument("--mission", help="mission id to forget"); s.set_defaults(f=cmd_memory)
    s = sub.add_parser("next", help="the next step of the loop, why, and how many agents it deserves"); s.set_defaults(f=cmd_next)
    s = sub.add_parser("failures", help="recurring failures across missions, with evidence and where to look")
    s.add_argument("--also", nargs="+", metavar="PERF_DIR", help="more .perf directories to learn from")
    s.add_argument("--min-count", type=int, default=3, help="how often a failure must recur to be reported"); s.set_defaults(f=cmd_failures)
    s = sub.add_parser("verify", help="check that ledgers, verdicts, the baseline and approvals match what perfctl last wrote (exit 5 if not)")
    s.add_argument("--accept", action="store_true", help="HUMAN ONLY: accept the protected files as they stand now, with --by and --reason")
    s.add_argument("--by"); s.add_argument("--reason"); s.set_defaults(f=cmd_verify)
    s = sub.add_parser("steps", help="the steps of the job and the state of each; with --json for a program"); s.set_defaults(f=cmd_steps)
    s = sub.add_parser("step", help="say why a step was left out, or what was found, in words")
    from aiperf import practices
    s.add_argument("name", choices=("goal", "goodput", "baseline", "split", "layers", "keep", "hardware", "sources", "next", *practices.NAMES))
    g = s.add_mutually_exclusive_group(required=True)
    for k in ("--not-measured", "--not-applicable", "--says"):
        g.add_argument(k, metavar="WHY" if k != "--says" else "WORDS")
    s.set_defaults(f=cmd_step)
    s = sub.add_parser("goodput", help="the share of a run in which the GPU works, and what runs while it waits, from a PyTorch trace or an Nsight Systems sqlite export")
    s.add_argument("file"); s.set_defaults(f=cmd_goodput)
    s = sub.add_parser("limit", help="limits for the job that /perf opened; `next` says stop when one is reached")
    s.add_argument("--minutes", type=float); s.add_argument("--changes", type=int); s.add_argument("--gpu-hours", type=float); s.set_defaults(f=cmd_limit)
    s = sub.add_parser("status", help="mission summary"); s.set_defaults(f=cmd_status)

    argv = list(sys.argv[1:] if argv is None else argv)
    if "--json" in argv and not {"guard", "profile", "session", "cluster"} & set(argv):  # accept it after the subcommand too
        argv = ["--json", *[x for x in argv if x != "--json"]]
    typed = [x for i, x in enumerate(argv) if not (x == "--perf-dir" or i and argv[i - 1] == "--perf-dir")]
    word = next((x for x in typed if not x.startswith("-")), None)
    if word in livecheck.HUMAN_COMMANDS and argv[-1] in ("-h", "--help"):
        argv = [word, "-h"]  # a question never decides anything, whatever stands before it
    elif word and not {"-h", "--help"} & set(typed[:typed.index("--")] if "--" in typed else typed):
        from aiperf import inrecord
        m = trace.where(Mission(Path(argv[argv.index("--perf-dir") + 1]) if "--perf-dir" in argv[:-1] else None), "--perf-dir" in argv)
        if m.tracing() and trace.folder(m):
            plain = f"python3 {Path(__file__).resolve()}"
            if (no := inrecord.instead(typed, plain)):
                sys.exit(f"perfctl {word}: {no}")
            if word in inrecord.WORKS:
                tools.add_to_path()
                return _in_record(typed, m)
    argv = [x for x in argv if x != "--replace-record"]
    a = p.parse_args(argv)
    COMMAND = COMMAND or a.cmd  # the command that was typed, not the steps it runs
    tools.add_to_path()
    m = trace.where(Mission(Path(a.perf_dir) if a.perf_dir else None), bool(a.perf_dir))
    if a.cmd not in ("init", "start", "stats", "interaction", "timeline", "recipe-hash", "check-live", "status", "inventory", "guard", "session", "memory", "roster", "doctor", "goodput", "tools", "platform", "ncu-label", "flags", "distmatch", "model", "scenario", "routes", "takeaways", "skill", "agent", "how", "allow-live-load", "decline", "approve-fallback", "story", "missions") and not m.exists():
        sys.exit(f"perfctl: no mission at {m.root}; run `perfctl.py init` first")
    try:
        if (m.root / integrity.INTENT).exists() and a.cmd != "verify":
            with contextlib.suppress(integrity.Busy), integrity.alone(m.root, "next"):  # busy: the one who writes it is alive
                _finish_interrupted(m)
        with integrity.alone(m.root, a.cmd) if a.cmd in ONE_AT_A_TIME else contextlib.nullcontext():
            if a.cmd in ONE_AT_A_TIME:
                keep_out_of_git(m.root, ".mission.lock", integrity.INTENT)
            a.f(a, m)
    except integrity.Busy as e:
        sys.exit(f"perfctl: refused: {e} is still working on this mission, and two at once would count one change twice or swap files under each other. "
                 "Nothing was changed. Wait until it has ended, then run this again")
    except snapshot.Incomplete as e:
        sys.exit(f"perfctl: refused: perfctl keeps copies of the project's files, and now it cannot: {e}. Nothing was judged, and your files are as you left them")
    except Damaged as e:
        sys.exit(f"perfctl: {e}. Nothing was judged on top of it. A crash can cut off the last line of a file. mission.json may be written again as valid JSON; "
                 "any other file is the user's to repair: restore it, for example from git, or remove the damaged line, then run `perfctl verify`")


def _cli():
    """The command that was typed, with one row in .perf/trace.jsonl when it has ended (aiperf/sessionlog.py)."""
    from aiperf import sessionlog
    began, code = time.time(), 0
    try:
        main()
    except SystemExit as e:
        code = e.code
        raise
    finally:
        sessionlog.command(sys.argv[1:], began, time.time(), code)


if __name__ == "__main__":
    _cli()
