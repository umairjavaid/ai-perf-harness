"""Which route the record calls for now: go on alone (light), ask one specialist, or hand over to the team.

The route is chosen at the start from the machine (`perfctl init --mode auto`: one GPU or none is light). That is a guess
before anything is measured. This reads what the mission has learned since and says when the evidence calls for more help,
or for less. It advises: `perfctl route` prints it, `perfctl stuck` and `perfctl next` repeat it. It never moves a mission.

Signals, each from a record perfctl keeps (none from what an agent says about itself):

  repeated_failures  the largest open part, or one bottleneck, had FAILS_STRONG or more measured attempts that were not faster
  many_layers        LAYERS or more parts of a tenth or more each, or as many regimes in the latest breakdown
  unexplained        a third of the time or more has no measured part (left.json), or the breakdown attributes too little
  wide_hardware      more than one accelerator or more than one node
  engine             the program runs inside a serving or training engine with its own settings (vLLM, SGLang, TensorRT,
                     DeepSpeed, torchrun, ...): changes interact and a specialist knows the knobs

Strong signal: repeated_failures. Medium: the others but engine, which is weak. Team: a strong and a medium signal, or three
medium ones. One specialist: the strong one alone, two medium ones, or a medium one with the weak one. Otherwise stay.
A light mission on one machine is never sent to the team: three parts and two misses are ordinary there. `perfctl next` says it in its own words
(light.stuck_on: the guide first, then the specialist it names); the team is for a user who asks for it, or for several machines.
"""
from __future__ import annotations

import re

from .state import Mission, read_json

FAILS_STRONG = 2
LAYERS = 3
UNEXPLAINED = 0.33
ENGINES = re.compile(r"\b(vllm|sglang|tensorrt|trtllm|trtexec|tritonserver|torchserve|deepspeed|torchrun|accelerate launch|megatron|"
                     r"jax\.distributed|horovod|ray)\b", re.I)
STRENGTH = {"repeated_failures": "strong", "many_layers": "medium", "unexplained": "medium", "wide_hardware": "medium", "engine": "weak"}


def _failures(m: Mission) -> tuple[int, str | None]:
    """Most measured attempts on one part (light) or one bottleneck (team) since its last kept gain that were not faster, and its name."""
    from . import light
    count = light.failed_tries(m)
    k = max(count, key=count.get, default=None)
    return (count[k], k) if k and count[k] else (0, None)


def _latest_breakdown(m: Mission) -> dict:
    files = sorted((m.root / "breakdowns").glob("*.json"))
    doc = read_json(files[-1]) if files else None
    return doc if isinstance(doc, dict) and isinstance(doc.get("items"), list) else {}


def signals(m: Mission) -> list[dict]:
    from . import light
    out = []
    n, part = _failures(m)
    if n >= FAILS_STRONG:
        out.append({"signal": "repeated_failures", "evidence": f"{n} measured attempts at '{part}' were not faster"})
    left = read_json(m.root / "left.json")
    left = left if light.usable(left) else {}
    big = [p["name"] for p in left.get("parts") or [] if p["share"] >= 0.10]
    bd = _latest_breakdown(m)
    regimes = {i.get("regime") for i in bd.get("items") or [] if float(i.get("share") or 0) >= 0.10 and i.get("regime")}
    if len(big) >= LAYERS or len(regimes) >= LAYERS:
        what = f"{len(big)} parts of a tenth or more ({', '.join(big[:5])})" if len(big) >= LAYERS else f"{len(regimes)} regimes ({', '.join(sorted(regimes))})"
        out.append({"signal": "many_layers", "evidence": what})
    th = (m.mission().get("thresholds") or {}) if m.exists() else {}
    if float(left.get("unexplained") or 0) >= UNEXPLAINED:
        out.append({"signal": "unexplained", "evidence": f"{float(left['unexplained']):.0%} of the time has no measured part"})
    elif bd.get("items") and float(bd.get("attributed_share", 1)) < float(th.get("min_attributed_share") or 0.7):
        out.append({"signal": "unexplained", "evidence": f"the latest breakdown attributes {float(bd['attributed_share']):.0%} of the time"})
    from . import roster
    f = roster.facts(m)  # the same reading of the inventory and workload.json as the agent filter, safe for any shape
    wl = m.inventory() if m.exists() else {}
    gpus, nodes = f["gpus"], f["nodes"]
    if gpus > 1 or nodes > 1:
        out.append({"signal": "wide_hardware", "evidence": f"{gpus} accelerators, {nodes} node(s)"})
    recipe = read_json(m.root / "recipes" / "main.json")
    cmd = recipe.get("command") if isinstance(recipe, dict) else None
    cmd = " ".join(map(str, cmd)) if isinstance(cmd, list) else str(cmd or "")
    hit = ENGINES.search(" ".join([cmd, str(wl.get("engine") or ""), str(wl.get("framework") or "")]))
    if hit:
        out.append({"signal": "engine", "evidence": f"runs inside {hit.group(1)}"})
    return out


def decide(sig: list[dict]) -> str:
    s = [STRENGTH[x["signal"]] for x in sig]
    strong, medium, weak = s.count("strong"), s.count("medium"), s.count("weak")
    if (strong and medium) or medium >= 3:
        return "team"
    if strong or medium >= 2 or (medium and weak):
        return "specialist"
    return "stay"


def advise(m: Mission) -> dict:
    sig = signals(m)
    want = decide(sig)
    mode = (m.mission().get("mode") if m.exists() else None) or "light"
    from . import roster
    nodes = roster.facts(m)["nodes"]
    team_cmd = "/perf-mission" if nodes > 1 else "/perf-team"
    if want == "team" and mode == "light" and nodes == 1:  # an ordinary program with three parts and two misses looks like this too
        want = "specialist"
    if want == "team" and mode == "light":
        step = (f"the program spans several machines: `perfctl mode full` keeps the goal, baseline and record, then {team_cmd}. "
                "Ask the user first: it costs several times the tokens")
    elif want == "specialist" and mode == "light":
        step = ("read the guide that fits what you measured (`perfctl scenario <id>`), then ask the one specialist it names: `perfctl stuck` lists those that fit. "
                "Give it the part, its measured time and what you tried")
    elif want == "stay" and mode in ("full", "quick"):
        step = ("nothing measured so far calls for specialists: keep to the method agents (profiling, diagnosis, planning, "
                "verification) and call a specialist or lead only when a signal appears here")
    else:
        step = "go on with this route"
    return {"route": want, "mode": mode, "signals": sig, "next": step,
            "rule": "team: a strong and a medium signal, or three medium; one specialist: the strong one, two medium, or a medium and a weak"}
