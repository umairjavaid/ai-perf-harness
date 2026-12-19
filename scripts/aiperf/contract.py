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
    if not f:
        return []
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
        if mech not in (parse.get("mechanism") or {}):
            errs.append(f"mechanism metric '{mech}' is not captured by the recipe (add it to parse.mechanism), so the verdict could not judge it")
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
        errs += owner_checks(c, m)
        errs += recipe_checks(c, m)
        errs += mission_guards(c, m)
        errs += anti_loop(c, m)
    return errs
