"""Decide the next step of the loop from the files on disk, and how much agent effort it deserves.

The four method-engine roles (profiling, diagnosis, planning, verification) run at every effort
level. Effort only changes how many specialists and rival ideas surround them.
"""
from __future__ import annotations

from . import contract, roster, stats, stoprules
from .preflight import inventory_path
from .state import Mission, read_json

# A real session read "not confirmed", did other work, and gave up on that old answer after the user had confirmed.
LOOK_AGAIN = ". They may do so while you work: run `perfctl next` once more, alone, just before you end your turn"

EFFORT = {
    # Quick mode (one GPU or none, one node): `diagnosis` profiles, confirms the cause and proposes in one call.
    "solo": {"specialists": 0, "lead_merge": False, "rival_causes": 1, "plan_critic": False, "one_call": "diagnosis"},
    "low": {"specialists": 1, "lead_merge": False, "rival_causes": 1, "plan_critic": False},
    "medium": {"specialists": 2, "lead_merge": True, "rival_causes": 2, "plan_critic": False},
    "high": {"specialists": 4, "lead_merge": True, "rival_causes": 3, "plan_critic": True},
}


def effort(item: dict | None, rejects: int, th: dict, mode: str | None = None) -> dict:
    """Spend more on big ceilings and on bottlenecks that already resisted a fix."""
    if mode == "quick" and not rejects:
        return dict(EFFORT["solo"], tier="solo", why="quick mode and no rejected fix on this bottleneck yet")
    if not item:
        return dict(EFFORT["medium"], tier="medium", why="no ranked bottleneck yet")
    if item.get("share_basis") != "elapsed_exposed" and not rejects:
        return dict(EFFORT["medium"], tier="medium", why="elapsed-time share is unconfirmed; measure the critical path")
    ceiling = (stats.amdahl_ceiling(float(item.get("share", 0))) - 1) * 100 if item.get("share_basis") == "elapsed_exposed" else 0
    if rejects:
        tier, why = "high", f"{rejects} rejected fix(es) on this bottleneck in this context"
    elif ceiling >= float(th["effort_high_ceiling_pct"]):
        tier, why = "high", f"ceiling {ceiling:.0f}% >= {th['effort_high_ceiling_pct']:g}%"
    elif ceiling < float(th["effort_low_ceiling_pct"]):
        tier, why = "low", f"ceiling {ceiling:.0f}% < {th['effort_low_ceiling_pct']:g}%"
    else:
        tier, why = "medium", f"ceiling {ceiling:.0f}%"
    return dict(EFFORT[tier], tier=tier, why=why)


def _rejects(m: Mission, name: str | None) -> list[dict]:
    ctx = m.context_hash()
    return [t for t in m.tried() if t.get("bottleneck") == name and t.get("verdict") == "reject" and t.get("context_hash") == ctx]


def _untried(m: Mission, iteration: int) -> list[str]:
    """Proposals the division lead ranked for this iteration that were never judged."""
    from .contract import norm_key
    lead = read_json(m.root / "proposals" / f"{iteration:03d}-lead.json", {}) or {}
    tried = {norm_key(t.get("change_key")) for t in m.tried()}
    return [p["change_key"] for p in lead.get("proposals") or [] if p.get("change_key") and norm_key(p["change_key"]) not in tried]


def _after_verdict(m: Mission, last: dict) -> tuple[str, str, list[str]]:
    """What the last final verdict says about where to resume: (action, why, proposals worth another look)."""
    flags, n = last.get("flags") or [], int(last["iteration"])
    if last["verdict"] == "accept":
        return "profile", "the last change was accepted, so the time breakdown is out of date", []
    if "bottleneck_shifted" in flags:
        return "profile", "the mechanism moved but the outcome did not: the bottleneck is somewhere else", []
    why = ("the hypothesis was disproved: test rival causes before another fix" if "hypothesis_disproved" in flags
           else "a guard broke: look for a fix with the same effect that respects it")
    return "profile", why + ". Reuse the last breakdown if nothing else changed", _untried(m, n)


def _flag_hints(m: Mission) -> dict:
    """What the experimental flags add to a planning step: the do-not-try list and where parallel search is allowed."""
    from . import contract, flags, memory
    extra = {}
    if flags.on("dead_ends"):
        dead = memory.dead_ends(memory.environment(m))
        extra["dead_ends"] = sorted({d["change_key"] for d in dead})
    if flags.on("parallel_search"):
        extra["parallel_search_layers"] = sorted(contract.PARALLEL_LAYERS)
    return extra


def _mechanism_unmeasured(m: Mission, n: int) -> str | None:
    """How to add the mechanism metric when the runs do not carry it: judged without it, a real gain comes out `suspicious`."""
    name = ((read_json(m.contract_path(n)) or {}).get("mechanism_metric") or {}).get("name")
    lacking = [p for p in ("before", "after")
               if ((read_json(m.root / "runs" / f"{n:03d}-{p}.json") or {}).get("mechanism") or {}).get(name) is None]
    if not name or not lacking:
        return None
    return (f"the {' and '.join(lacking)} run does not carry the contract's mechanism metric `{name}`, and without it a gain is judged suspicious. "
            f"If a profile can show it, take the after profile (`perfctl profile --iteration {n} --phase after ...`, same tool as before), then for each "
            f"run `perfctl mechanism --run .perf/runs/{n:03d}-<phase>.json --name {name} --iteration {n} --phase <phase> --kind self "
            "--frame '<function name>'`; `predicted_after` is then a share of samples from 0 to 1")


def decide(m: Mission) -> dict:
    mission = m.mission()
    th = mission["thresholds"]
    mode = mission.get("mode")

    def step(action: str, why: str, **extra) -> dict:
        res = dict({"action": action, "why": why}, **extra)
        if action in ("diagnose", "propose", "merge", "plan"):
            res.update(_flag_hints(m))
        return res

    if mission.get("tracing") and mission.get("status") == "active":
        return step("trace", "work as you see fit: code writes down each command, its numbers and every version of the program. Time the parts first and take the largest; `perfctl scenario` lists the guides. "
                             "A changed program is compared with the original when you end your turn, or now with `perfctl finish`")
    if not mission.get("may_work"):
        if mission.get("confirmation_stale"):
            return step("intake", "the SLO, guards, budget or thresholds changed after the user confirmed them: "
                                  "show the change and ask the user to run `perfctl confirm-slo` again" + LOOK_AGAIN)
        from . import flags
        if mission.get("provisional_over") and m.baseline() and not (m.switches().get("provisional") or {}).get("refused") and flags.on("provisional_goal"):
            return step("intake", "the goal, guards, budget or thresholds changed after the original was measured, so the goal is not provisional any more: put them back as they were, or show the user "
                                  "the change and ask them to run `perfctl confirm-slo --by <name>`" + LOOK_AGAIN)
        if mode == "light" and flags.on("provisional_goal") and not mission.get("provisional_over") and not m.baseline():
            return step("intake", "the user has not confirmed the goal: show it with their line, `perfctl confirm-slo --by <name>`, and do not wait: run `perfctl measure` now. Until they confirm it is provisional, and the report says so")
        return step("intake", "the user has not confirmed the SLO: show it and ask them to run `perfctl confirm-slo --by <name>`" + LOOK_AGAIN)
    from . import snapshot
    lost = snapshot.lost_text(m) if mission.get("status") != "paused" else None
    if lost:
        return step("reapply", lost)
    if mission.get("status") in ("done", "stopped", "paused"):
        again = (". For a new goal run `perfctl init --title \"<goal>\"`: it keeps this mission under .perf/history/ and starts a fresh one"
                 if mission["status"] != "paused" else "")
        return step("none", f"the mission is {mission['status']}{again}")
    if not inventory_path(m).exists():
        return step("inventory", "the hardware has not been studied: run `perfctl inventory`")
    from . import integrity
    damaged = integrity.verify(m.root)["problems"]
    if damaged:
        return step("verify", "protected mission files were changed outside perfctl, so nothing can be measured or judged on top of them: "
                              + "; ".join(damaged) + ". Tell the user now; only they can accept the files as they stand, with "
                              "`perfctl verify --accept --by NAME --reason \"...\"`")
    if mode == "light":
        from . import light
        res = light.advise(m)
        return step(res["action"], res["why"])
    if not m.inventory():
        return step("inventory", "the workload fingerprint is missing: write .perf/workload.json (in full mode context-inventory does it)")
    from . import flags, modeltypes
    if flags.on("model_types") and modeltypes.effective(m)["type"] is None:
        return step("inventory", "the model type is unknown, so the metrics, accuracy check and agents cannot be chosen: run "
                                 "`perfctl model detect`, or have context-inventory write \"model_type\" in .perf/workload.json "
                                 f"(one of {', '.join(modeltypes.TYPES)})")
    if not m.baseline():
        return step("baseline", "there is no baseline: write the recipe and the benchmark script, then `perfctl measure` sets the baseline, profiles and writes the breakdown")

    numbers = [int(p.stem) for p in (m.root / "contracts").glob("*.json") if p.stem.isdigit()]
    n = max(numbers, default=0)
    new = f"{m.next_iteration():03d}"
    started = (m.root / "breakdowns" / f"{new}.json").exists()

    # Finish the experiment in progress first, even if a stop rule fired meanwhile.
    if n and not started:
        v = read_json(m.verdict_path(n))
        tag = f"{n:03d}"
        if not v:
            errs = contract.check(read_json(m.contract_path(n)) or {}, m) if not (m.root / "runs" / f"{tag}-after.json").exists() else []
            if errs:
                return step("fix_contract", f"contract {tag} is not valid, so no verdict can be given on it: " + "; ".join(errs), iteration=n)
            for name, action, why in (("before", "capture_before", "the contract is open and nothing has been measured. If the recipe starts "
                                       "the program from the project's files, make the change and have verification run `perfctl try --judge` instead: "
                                       "before and after in turn, the after profile, the mechanism metric and the verdict"),
                                      ("after", "change_and_capture_after", "the before run exists. Each file is copied before the change, so a reject is undone by perfctl")):
                if not (m.root / "runs" / f"{tag}-{name}.json").exists():
                    return step(action, why, iteration=n)
            hint = _mechanism_unmeasured(m, n)
            return step("verdict", "both runs exist", iteration=n, **({"hint": hint} if hint else {}))
        if v.get("verdict") == "suspicious":
            hint = _mechanism_unmeasured(m, n)
            return step("rerun_after", "the gain is unexplained: capture the after run once more and judge with --rerun (`perfctl try --judge` does both)", iteration=n,
                        **({"hint": "try this first, then judge without --rerun: " + hint} if hint else {}))
        if v.get("verdict") == "void":
            return step("recapture", f"the last verdict was void: {v.get('reason')}", iteration=n)

    stop = stoprules.evaluate(m)
    ledger = m.ledger()
    if stop["stop"] and ledger and ledger[-1].get("verdict") == "accept" and not started:
        # The book's loop ends with a profile of what was shipped: the before/after is shown in profiles, not only timings.
        return step("profile", "take the after profile of the accepted deployment (same profiler, same load) before closing, "
                               f"as .perf/breakdowns/{new}.json, so the report shows the bottleneck before and after: `perfctl measure`",
                    iteration=int(new), final=True)
    if stop["stop"]:
        return step("close", "; ".join(f"{f['rule']}: {f['detail']}" for f in stop["fired"]) + ". Run `perfctl close`")
    confirm = [x for x in stop["notes"] if "not yet confirmed" in x]
    if confirm:
        return step("confirm", confirm[0] + ". In one command: `perfctl confirm`")

    extra: dict = {"iteration": int(new)}
    if not started:
        ledger = m.ledger()
        action, why, again = _after_verdict(m, ledger[-1]) if ledger else ("profile", "first iteration", [])
        if again:
            extra["untried_proposals"] = again
        last = ledger[-1]["bottleneck"] if ledger and ledger[-1]["verdict"] == "reject" else None
        item = next((i for i in (m.latest_breakdown() or {}).get("items", []) if i.get("name") == last), None)
        if item and last not in stoprules.parked_bottlenecks(m.tried(), m.context_hash(), th):
            extra["effort"] = effort(item, len(_rejects(m, last)), th, mode)
        elif mode == "quick":
            extra["effort"] = effort(None, 0, th, mode)
        if action == "profile":
            from . import tools as T
            inv = read_json(inventory_path(m)) or {}
            missing = [t for t in T.required(inv) if t in T.CONDA and not T.which(t)]
            if missing:
                extra["setup"] = f"missing profilers {', '.join(missing)}: run `perfctl tools --install` first (no sudo)"
        if extra.get("effort", {}).get("tier") == "solo":
            extra["hint"] = ("quick mode: one `diagnosis` call writes the breakdown, the work order and its proposal "
                             f"(.perf/proposals/{new}-diagnosis.json); then the planner. Profile first; then check `perfctl checklist` items against the measured shares")
        return step(action, why, **extra)

    bd = read_json(m.root / "breakdowns" / f"{new}.json")
    ranked = stoprules.rank(bd, stoprules.parked_bottlenecks(m.tried(), m.context_hash(), th))
    top = next((r for r in ranked if not r["parked"]), None)
    if not top:
        return step("escalate", "every bottleneck in the breakdown is parked", also_call=["research-scout"],
                    hint="before giving up, ask research-scout for ideas outside the team's playbook (at most three, with sources)", **extra)
    order = read_json(m.root / "work-orders" / f"{new}.json")
    # The work order says what is being worked on, which may differ from the top of the ranking.
    if order and order.get("bottleneck") != top["name"]:
        top = next((r for r in ranked if r["name"] == order.get("bottleneck")), top)
    extra.update(bottleneck=top["name"], effort=effort(top, len(_rejects(m, top["name"])), th, mode))
    if not order:
        if extra["effort"]["tier"] not in ("low", "solo"):
            extra.update(also_call=["code-intelligence"],
                         hint="first ask code-intelligence to map the top breakdown items to source lines, config keys or flags")
        return step("diagnose", "the breakdown is ready", **extra)
    rt = roster.route(m, order.get("owning_division"))
    solo = extra["effort"]["tier"] == "solo"
    if rt and not solo:
        extra["route"] = rt
    rejected = len(_rejects(m, top["name"]))
    if rejected >= max(1, int(th["attempt_limit"]) - 1):
        extra.update(also_call=["research-scout"],
                     hint=f"{rejected} fixes were already rejected on this bottleneck: add research-scout for ideas outside the playbook")
    if not list((m.root / "proposals").glob(f"{new}-*.json")):
        if solo:
            extra.setdefault("hint", f"quick mode: `diagnosis` writes the proposal itself, in .perf/proposals/{new}-diagnosis.json; no specialist is needed")
        return step("propose", "the cause is confirmed", **extra)
    if extra["effort"]["lead_merge"] and (not rt or rt["lead"]) and not (m.root / "proposals" / f"{new}-lead.json").exists():
        return step("merge", "specialist proposals are waiting for the division lead", **extra)
    extra.pop("route", None)  # nobody is left to call but the planner
    return step("plan", "proposals are ready for a contract", **extra)
