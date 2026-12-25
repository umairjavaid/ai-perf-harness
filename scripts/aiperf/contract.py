"""Experiment contract validation and the anti-loop checks that run before anything is touched."""
from __future__ import annotations

from pathlib import Path

from .state import Mission, read_json, recipe_hash, stable_hash

REQUIRED = {
    "iteration": int,
    "owner_agent": str,
    "bottleneck": dict,
    "hypothesis": str,
    "change": dict,
    "outcome_metric": dict,
    "mechanism_metric": dict,
    "predicted_effect": dict,
    "guards": list,
    "recipe": dict,
    "acceptance_bar": dict,
    "rollback": str,
}

# max/min: absolute limit on the after value.
# max_increase/max_decrease: limit on (after - before) or (before - after), in the metric's units.
# max_increase_pct/max_decrease_pct: the same as a percentage of the before value.
GUARD_KINDS = ("max", "min", "max_increase", "max_decrease", "max_increase_pct", "max_decrease_pct")

REGIMES = {
    "io_bound", "communication_bound", "host_or_launch_bound", "load_imbalance",
    "underutilized", "latency_bound", "memory_bound", "compute_bound", "slo_bound",
}


def validate(c: dict) -> list[str]:
    """Return a list of problems; empty means the contract is well formed."""
    errs: list[str] = []
    for k, t in REQUIRED.items():
        if k not in c:
            errs.append(f"missing field: {k}")
        elif not isinstance(c[k], t):
            errs.append(f"field {k} must be {t.__name__}")
    if errs:
        return errs

    b = c["bottleneck"]
    if not b.get("name"):
        errs.append("bottleneck.name is required")
    if b.get("regime") not in REGIMES:
        errs.append(f"bottleneck.regime must be one of {sorted(REGIMES)} (name the regime before the fix)")
    share = b.get("share")
    if not isinstance(share, (int, float)) or not (0 < share <= 1):
        errs.append("bottleneck.share must be a fraction in (0, 1]")

    ch = c["change"]
    if not ch.get("key"):
        errs.append("change.key is required: a stable, normalized identifier such as 'nccl.NCCL_ALGO=Tree' used by the tried-change ledger")
    if not ch.get("summary"):
        errs.append("change.summary is required")
    files = ch.get("files")
    if files is not None and not (isinstance(files, list) and files and all(isinstance(f, str) and f.strip() for f in files)):
        errs.append("change.files must list the project files the change edits, such as [\"train.py\"]")
    parts = ch.get("parts") or [ch.get("key")]
    if len(parts) > 2:
        errs.append("one change per iteration: change.parts may hold at most two items")
    if len(parts) == 2 and not ch.get("coupled_reason"):
        errs.append("two-part change needs change.coupled_reason explaining why the parts only work together")

    om = c["outcome_metric"]
    if not om.get("name") or om.get("direction") not in ("lower", "higher"):
        errs.append("outcome_metric needs name and direction ('lower' or 'higher' is better)")

    mm = c["mechanism_metric"]
    if not mm.get("name") or mm.get("direction") not in ("increase", "decrease"):
        errs.append("mechanism_metric needs name and direction ('increase' or 'decrease')")
    if "predicted_after" not in mm:
        errs.append("mechanism_metric.predicted_after is required: predict the mechanism before anything runs")

    pe = c["predicted_effect"]
    lo, hi = pe.get("outcome_gain_pct_low"), pe.get("outcome_gain_pct_high")
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)) or lo > hi:
        errs.append("predicted_effect needs outcome_gain_pct_low <= outcome_gain_pct_high")

    if not c["guards"]:
        errs.append("at least one guard metric is required (accuracy, peak memory, p99, cost...)")
    for i, g in enumerate(c["guards"]):
        if not g.get("name") or g.get("kind") not in GUARD_KINDS or not isinstance(g.get("limit"), (int, float)):
            errs.append(f"guards[{i}] needs name, kind (one of {', '.join(GUARD_KINDS)}) and numeric limit")

    r = c["recipe"]
    if not r.get("hash"):
        errs.append("recipe.hash is required (perfctl recipe-hash FILE): before and after must share it")
    trials = r.get("trials")
    if not isinstance(trials, int) or trials < 3:
        errs.append("recipe.trials must be an integer >= 3 (the mission's min_trials, default 5, applies to the runs)")

    if not c["rollback"].strip():
        errs.append("rollback must say how to undo the change")
    return errs


def norm_key(key: str | None) -> str:
    """Change keys are compared without case or spacing, so respelling a rejected change does not revive it."""
    return "".join(str(key or "").split()).lower()


def judging_hash(c: dict) -> str:
    """Hash of the fields that decide the verdict. They are fixed once the after run exists."""
    return stable_hash({k: c.get(k) for k in ("change", "outcome_metric", "mechanism_metric", "predicted_effect", "guards", "acceptance_bar")})


def mission_guards(c: dict, m: Mission) -> list[str]:
    """Every guard the user confirmed must be in the contract, at the mission's limit or tighter."""
    errs = []
    for g in m.mission().get("guards") or []:
        name, kind, lim = g.get("name"), g.get("kind"), g.get("limit")
        if not name:
            continue
        mine = [x for x in c["guards"] if x.get("name") == name]
        if not mine:
            errs.append(f"mission guard '{name}' is missing from the contract, so nothing would check it")
        elif kind in GUARD_KINDS and isinstance(lim, (int, float)):
            if not any(x["kind"] == kind and (x["limit"] >= lim if kind == "min" else x["limit"] <= lim) for x in mine):
                errs.append(f"mission guard '{name}' must keep kind '{kind}' with limit {lim} or tighter")
    return errs


def anti_loop(c: dict, m: Mission) -> list[str]:
    """Tried-change ledger, oscillation block and attempt limit."""
    errs: list[str] = []
    th = m.mission()["thresholds"]
    ctx = m.context_hash()
    key = c.get("change", {}).get("key")
    bname = c.get("bottleneck", {}).get("name")
    tried = m.tried()

    for t in tried:
        if norm_key(t.get("change_key")) == norm_key(key) and t.get("verdict") == "reject" and t.get("context_hash") == ctx:
            errs.append(f"tried-change ledger: '{key}' was rejected in iteration {t.get('iteration')} in this same context; "
                        "it may return only after the environment really changes (new driver, hardware, model or recipe; "
                        "machine facts are read by `perfctl inventory`, not typed in)")

    accepted = {norm_key(t.get("change_key")): t for t in tried if t.get("verdict") == "accept"}
    for rk in c.get("change", {}).get("reverts") or []:
        prior = accepted.get(norm_key(rk))
        if prior and prior.get("context_hash") == ctx:
            errs.append(f"oscillation block: this change reverts accepted change '{rk}' (iteration "
                        f"{prior.get('iteration')}) and the context has not changed")

    rejects = [t for t in tried if t.get("bottleneck") == bname and t.get("verdict") == "reject" and t.get("context_hash") == ctx]
    if len(rejects) >= int(th["attempt_limit"]):
        errs.append(f"attempt limit: bottleneck '{bname}' already has {len(rejects)} rejected fixes; park and escalate it")
    return errs


def recipe_checks(c: dict, m: Mission) -> list[str]:
    """If the contract names its recipe file, prove before/after can actually measure what the contract judges."""
    f = c.get("recipe", {}).get("file")
    if not f:  # not named: judge by the mission's main recipe when that is the one the hash means
        main = m.root / "recipes" / "main.json"
        r = read_json(main)
        if not isinstance(r, dict) or recipe_hash(r, main) != c["recipe"]["hash"]:
            return []
        f = str(main)
    p = Path(f)
    if not p.is_absolute():
        p = (m.root.parent / f) if not (m.root / f).exists() else (m.root / f)
    r = read_json(p)
    if r is None:
        return [f"recipe.file {f} not found"]
    errs = []
    if recipe_hash(r, p) != c["recipe"]["hash"]:
        errs.append(f"recipe.hash does not match {f} (run perfctl recipe-hash on it)")
    parse = r.get("parse")
    if parse is not None:
        mech = c["mechanism_metric"]["name"]
        if mech not in (parse.get("mechanism") or {}) and c["mechanism_metric"].get("source") != "profile":
            errs.append(f"mechanism metric '{mech}' is not captured by the recipe, so the verdict could not judge it. Use one of its parse.mechanism "
                        f"names ({', '.join(parse.get('mechanism') or {}) or 'it has none'}), or take it from the profiles: mechanism_metric.source "
                        "\"profile\", with predicted_after as the bottleneck's share of samples after the change, 0 to 1")
        for g in c["guards"]:
            if g["name"] not in (parse.get("guards") or {}):
                errs.append(f"guard '{g['name']}' is not captured by the recipe (add it to parse.guards); an unmeasured guard counts as broken")
    return errs


SWEEP_MAX_VALUES = 6


def sweep_errors(c: dict) -> list[str]:
    """A sweep explores one parameter. More than one is a search over combinations, which breaks one-change-per-contract."""
    change = c.get("change") or {}
    sw = change.get("sweep")
    if sw is None:
        return []
    if not isinstance(sw, dict):
        return ["change.sweep must be an object: {param, env, values}"]
    errs = []
    if "params" in sw or isinstance(sw.get("param"), (list, dict)):
        errs.append("change.sweep covers one parameter only: use `param` (a name), not several. Sweep the next parameter in a later contract")
    elif not isinstance(sw.get("param"), str) or not sw.get("param"):
        errs.append("change.sweep.param (the one parameter's name) is required")
    if not isinstance(sw.get("env"), str) or not sw.get("env"):
        errs.append("change.sweep.env is required: the environment variable the recipe's command reads the value from")
    vals = sw.get("values")
    if not isinstance(vals, list) or len(vals) < 2:
        errs.append("change.sweep.values needs at least two values")
    elif len(vals) > SWEEP_MAX_VALUES:
        errs.append(f"change.sweep.values has {len(vals)} values; at most {SWEEP_MAX_VALUES} (each value costs a capture)")
    elif any(isinstance(v, (list, dict)) for v in vals):
        errs.append("change.sweep.values must be plain values of the one parameter")
    return errs


def owner_checks(c: dict, m: Mission) -> list[str]:
    """The change is applied by a real agent that fits this machine and task."""
    from . import roster
    agents = {a["id"]: a for a in roster.load()["agents"]}
    owner = str(c.get("owner_agent", "")).split(":")[-1]
    if owner not in agents:
        return [f"owner_agent '{owner}' is not an agent in the roster (see `perfctl roster --applicable`)"]
    why = roster.why_not(agents[owner], roster.facts(m))
    return [f"owner_agent '{owner}' does not apply to this mission: it {why}"] if why else []


def check(c: dict, m: Mission) -> list[str]:
    errs = validate(c)
    if not errs:
        errs += sweep_errors(c)
        errs += search_errors(c)
        errs += owner_checks(c, m)
        errs += recipe_checks(c, m)
        errs += mission_guards(c, m)
        errs += anti_loop(c, m)
        errs += flagged(c, m)[0]
    return errs


def usable(m: Mission) -> tuple[list[int], str | None]:
    """The open contracts a change may be made under, and what is wrong with the others: one that fails its check opens nothing."""
    good, bad = [], []
    for n in m.open_contracts():
        doc = read_json(m.contract_path(n))
        errs = check(doc, m) if isinstance(doc, dict) else ["not a JSON object"]
        if errs:
            bad.append(f"contract {n:03d} is not valid, so no change may be made or measured under it yet. Fix the file first: " + "; ".join(errs))
        else:
            good.append(n)
    return good, " ".join(bad) or None


def warnings(c: dict, m: Mission) -> list[str]:
    """Problems that flags in warn mode report without refusing the contract."""
    return flagged(c, m)[1] if not validate(c) else []


KERNEL_OWNERS = ("kernel-optimizer", "kernel-author", "kernel-analyst")


def _is_kernel_change(c: dict) -> bool:
    ch = c.get("change") or {}
    return ch.get("layer") == "kernel" or c.get("owner_agent") in KERNEL_OWNERS


def flagged(c: dict, m: Mission) -> tuple[list[str], list[str]]:
    """Checks behind flags (aiperf.flags). Each returns (errors, warnings) for its mode."""
    from . import flags
    errs: list[str] = []
    warns: list[str] = []

    def put(mode_blocks: bool, msg: str) -> None:
        (errs if mode_blocks else warns).append(msg)

    mode = flags.get("dead_ends")
    if mode != "off":
        from . import memory
        ch = c.get("change") or {}
        for d in memory.dead_ends(memory.environment(m), ch.get("key")):
            why = str(ch.get("revisit_reason") or "").strip()
            msg = (f"dead end: '{d['change_key']}' was rejected in an earlier mission ('{d['mission']}', iteration {d['iteration']}) "
                   f"in this same environment ({', '.join(d['same_on'])}): {d.get('reason') or 'no gain'}")
            if why and len(why) >= 20:
                warns.append(msg + f". Revisited on purpose: {why}")
            else:
                put(mode == "block", msg + ". Pick another idea, or set change.revisit_reason to what is different now "
                                          "(a recorded reason of 20 characters or more)")

    mode = flags.get("shape_coverage")
    if mode != "off" and _is_kernel_change(c):
        cor = c.get("correctness") or {}
        shapes = cor.get("shapes") if isinstance(cor.get("shapes"), list) else []
        tags = {t for s in shapes if isinstance(s, dict) for t in (s.get("tags") or [])}
        missing = []
        if len(shapes) < 3:
            missing.append(f"at least three shapes checked against the reference (has {len(shapes)})")
        if "max" not in tags:
            missing.append("one shape tagged \"max\": the largest size the deployment allows (max sequence length, hidden size, batch)")
        if "irregular" not in tags:
            missing.append("one shape tagged \"irregular\": not a multiple of the tile or a power of two")
        if missing:
            put(mode == "block", "shape coverage: a kernel change must name correctness.shapes beyond the benchmark's own: "
                                 + "; ".join(missing) + ". A kernel can be right on the benchmark and silently wrong past it")

    mode = flags.get("ncu_label")
    b = c.get("bottleneck") or {}
    if mode != "off" and b.get("regime") in ("compute_bound", "memory_bound", "latency_bound", "underutilized") and _is_kernel_change(c):
        from . import ncu
        f = b.get("ncu_csv")
        if not f:
            put(mode == "check", "ncu label: a kernel regime needs bottleneck.ncu_csv, an Nsight Compute CSV export "
                                 "(ncu --import R.ncu-rep --csv --page details > R.csv), so the counters name the regime")
        else:
            p = Path(f) if Path(f).is_absolute() else m.root / f
            if not p.exists():
                put(mode == "check", f"ncu label: {f} does not exist")
            else:
                res = ncu.label_file(p, b.get("kernel"))
                prim = res.get("primary")
                if not prim:
                    put(mode == "check", f"ncu label: no kernel in {f}" + (f" matches '{b.get('kernel')}'" if b.get("kernel") else ""))
                elif prim["regime"] is None:
                    warns.append(f"ncu label: the counters give no single regime for {prim['kernel']}: {prim['why']}")
                elif prim["regime"] != b["regime"]:
                    put(mode == "check", f"ncu label: the contract says {b['regime']} but the counters for {prim['kernel']} say "
                                         f"{prim['regime']} ({prim['why']})")
    mode = flags.get("distribution_guard")
    ch = c.get("change") or {}
    numerics = ch.get("layer") in NUMERIC_LAYERS or c.get("owner_agent") == "quantization"
    if mode != "off" and numerics and _is_inference(m):
        from . import modeltypes
        mt = modeltypes.effective(m)["type"]
        need = modeltypes.needs_distribution_check(mt)  # None: type unknown, keep the check as it was
        names = {g.get("name") for g in c.get("guards") or []}
        if need is False:
            warns.append(f"distribution guard: not required for a {mt} model (no token or class probabilities to compare); "
                         f"use its accuracy guard instead: {modeltypes.TYPES[mt]['accuracy_guards'][0]}")
        elif not names & DIST_GUARDS:
            what = ("class probabilities (one position per input)" if mt and modeltypes.TYPES[mt]["distribution_check"] == "class_probabilities"
                    else "token probabilities")
            put(mode == "block", "distribution guard: a kernel, compiler, quantization or batching change in an inference mission "
                                 f"needs a guard on {sorted(DIST_GUARDS)}, measured by `perfctl distmatch` against the stock "
                                 f"model's {what}. Accuracy benchmarks can miss a moved distribution")
    return errs, warns


NUMERIC_LAYERS = ("kernel", "compiler_flags", "quantization", "serving_config")
DIST_GUARDS = {"dist_kl_mean", "dist_kl_ub", "dist_top1_agree"}


def _is_inference(m: Mission) -> bool:
    from .roster import task_kind
    wl = m.inventory()
    return "inference" in (task_kind(m.mission().get("task_type")), task_kind(wl.get("task"))) or bool(wl.get("engine"))


SEARCH_MAX_ROUND = 16
SEARCH_MAX_TOTAL = 48
# Layers where a trial is cheap, isolated and quick to measure, so several candidates per round are fair.
PARALLEL_LAYERS = {
    "kernel": "a kernel variant is timed alone and checked against a reference in seconds",
    "compiler_flags": "a compile option changes one build; it is checked and timed without touching the machine",
    "serving_config": "batch size, KV cache, scheduler limits: one server process per candidate, restarted cleanly",
    "framework_options": "framework switches (allocator, cuDNN benchmark, threads) are read at start-up and isolated per run",
    # AlphaEvolve-style: policy code (batching, routing, admission, scheduling heuristics) scored on a replayed trace, not live traffic.
    "policy_code": "a batching, routing or scheduling policy scored offline on a recorded trace (recipe.search.offline_replay), never on live traffic",
}
# Layers where a trial is expensive or changes interact: one change per contract, as always.
SERIAL_LAYERS = {
    "os_host": "host settings outlive the run and change what the next candidate sees",
    "driver_runtime": "driver and runtime changes need restarts and can break the machine",
    "container": "image and runtime changes interact with the host and the scheduler",
    "kubernetes": "cluster changes touch shared, stateful infrastructure",
    "multinode": "multi-node trials are expensive and share the network, so parallel candidates contaminate each other",
    "network": "fabric settings are shared by every job on the link",
    "storage": "caches and file systems carry state from one run to the next",
    "data_pipeline": "loaders share host CPU, memory and disk caches",
}


def search_errors(c: dict) -> list[str]:
    """A search tries several candidates for one decision. Allowed only behind the flag, and only on cheap layers."""
    sr = (c.get("change") or {}).get("search")
    if sr is None:
        return []
    from . import flags
    if not flags.on("parallel_search"):
        return ["change.search needs the parallel_search flag (AIPERF_FLAG_PARALLEL_SEARCH=on); without it, try one value "
                "per contract or use change.sweep"]
    if not isinstance(sr, dict):
        return ["change.search must be an object: {layer, candidates, beam}"]
    errs = []
    if (c.get("change") or {}).get("sweep") is not None:
        errs.append("a contract holds change.sweep or change.search, not both")
    layer = sr.get("layer")
    if layer in SERIAL_LAYERS:
        errs.append(f"change.search is not allowed on layer '{layer}': {SERIAL_LAYERS[layer]}. Change one thing per contract there")
    elif layer not in PARALLEL_LAYERS:
        errs.append(f"change.search.layer must be one of {sorted(PARALLEL_LAYERS)} (heavy layers stay one change at a time)")
    cands = sr.get("candidates")
    if not isinstance(cands, list) or len(cands) < 2:
        errs.append("change.search.candidates needs at least two candidates")
    else:
        if len(cands) > SEARCH_MAX_ROUND:
            errs.append(f"change.search.candidates has {len(cands)}; at most {SEARCH_MAX_ROUND} per round")
        ids = [x.get("id") if isinstance(x, dict) else None for x in cands]
        if any(not isinstance(i, str) or not i for i in ids):
            errs.append("every candidate needs an id and an env object: {\"id\": \"bk128\", \"env\": {\"BLOCK_K\": \"128\"}}")
        elif len(set(ids)) != len(ids):
            errs.append("candidate ids must be unique")
        if any(not isinstance(x, dict) or not isinstance(x.get("env"), dict) or not x.get("env") for x in cands):
            errs.append("every candidate's env must be a non-empty object: the recipe's command reads the candidate from it")
    beam = sr.get("beam", 3)
    if not isinstance(beam, int) or not 1 <= beam <= 8:
        errs.append("change.search.beam must be an integer from 1 to 8 (the candidates kept for the next round)")
    return errs
