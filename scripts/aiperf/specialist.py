"""The one specialist for the largest open part of a light mission: when to call it, which one, and the brief it gets (D-032).

The guides (spec/scenarios.json) name one agent each. perfctl knows the largest part and the guide that fits it, so it names the agent
as the next step, instead of leaving the choice to Claude. The agent asks for its own brief (`perfctl brief <agent>`), so the
main conversation, which is read again at every step, holds one line for the call and one short answer.

It is called before the first change to a part of a field, again when the largest part is of another field, and again when a try since the last
call gained nothing: then the agent that looks for causes across fields, then the one that looks outside the book. An ordinary program needs none until two tries at a part
gained nothing. MOST calls at most. It advises: nothing here refuses a step. Flag `specialists`: off leaves only the call after two tries.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path

from . import delegation, doubts, flags, light, memory, roster, scenarios, snapshot
from .preflight import inventory_path
from .state import Mission, read_json, read_jsonl

MOST = 3
WORTH = 0.20        # a smaller part is not worth a second reading
UNEXPLAINED = 0.33  # from here the time without a name is the question, not a part
ALONE = {"ordinary-program", scenarios.GENERAL}  # one Claude solved these in real sessions
NEXT = ("diagnosis", "research-scout")  # when the field's own agent did not help
REVIEWER = "correctness-numerics"
KERNELS = {".cu", ".cuh", ".cl", ".metal", ".ptx"}
# What a version writes when it changes precision, a kernel or the compiler's rules for floating point.
NUMBERS = re.compile(r"-Ofast\b|-ffast-math\b|-funsafe-math\S*|-fp-model\b|\buse_fast_math\b|\bfastmath\b|\b(?:float16|bfloat16|float8\w*|fp16|bf16|fp8|fp4|int8|int4|nf4)\b|\.half\(|\bautocast\b"
                     r"|\bload_in_[48]bit\b|\b(?:GPTQ|AWQ|GGUF)\b|\b[Qq]uanti[sz]\w*|\bset_float32_matmul_precision\b|\ballow_tf32\b|\btriton\.jit\b|\b(?:load_inline|cpp_extension)\b")
HARNESS = Path(__file__).resolve().parent.parent.parent


def _agents() -> dict:
    return {a["id"]: a for a in roster.load()["agents"]}


GONE = {"gpu-not-used", "slow-start", "shared-gpu", "lost-training-time", "rl-post-training"}  # guides that apply also, or just then, when the hardware their agent names is not there


def fits(m: Mission, name: str, key: str | None = None) -> bool:
    """Can this agent help here? The kind of model is known from the guide `key` that names the agent. The hardware counts only when the work runs on this machine."""
    agent = _agents().get(name)
    if not agent:
        return False
    if light.in_system(m) or key in GONE and scenarios.stuck_agent(key) == name:
        return True
    needs = {k: v for k, v in (agent.get("applies_when") or {}).items() if not k.startswith("model_types")}
    return roster.why_not(dict(agent, applies_when=needs), roster.facts(m)) is None


def may_be_asked(m: Mission, name: str) -> bool:
    """For the hook: an agent that fits, that a guide read here names, or that `next` names as the reviewer."""
    return fits(m, name) or (review(m) or {}).get("agent") == name or any(fits(m, name, g) for g in light.guided(m, ever=True))


def words_count(m: Mission) -> bool:
    """Do the names of the parts say which field they are in? The parts of an ordinary program share words with other fields."""
    if light.in_system(m):
        return True
    recipe = read_json(m.root / "recipes" / "main.json", {}) or {}
    seen = ((read_json(Path((m.baseline() or {}).get("source_run") or m.root / "none")) or {}).get("telemetry") or {}).get("job_seen_on_gpu")
    return bool(recipe.get("device") != "cpu" and (not recipe.get("device_from") or seen))


def calls(m: Mission) -> list[dict]:
    """[{agent, at}] of the specialists asked in this mission: from the hook, or from the briefs when no hook runs. Another agent, such as the report writer, is no specialist call."""
    advise = {*NEXT, "profiling-triage", *scenarios.specialists()}
    known = roster.agent_ids()
    rows = [{"agent": delegation.role_of(r.get("subagent_type") or "", known), "at": str(r.get("at") or "")} for r in m.delegations() if r.get("phase", "requested") == "requested"]
    rows = [r for r in rows if r["agent"]] or [{"agent": r["agent"], "at": r["at"]} for r in read_jsonl(m.root / "briefs.jsonl")]
    return [r for r in rows if r["agent"] in advise]


def card(m: Mission, part: str) -> str | None:
    """The guide for this part, when there is a reason for it: Claude read it since the best version is in place, so after a look at the numbers; the part's name clearly
    points to it; or Claude chose it earlier. None when only words of the goal speak for one: then `due` lets Claude choose."""
    names = {r["agent"] for r in calls(m)}
    read = [g for g in light.guided(m, shown=False) if g != scenarios.GENERAL and scenarios.exists(g)]
    if read and scenarios.stuck_agent(read[-1]) not in names:
        return read[-1]
    near = scenarios.sure(part, m.mission()["title"]) if part and words_count(m) else None
    if near:
        return near
    ever = [g for g in light.guided(m, ever=True, shown=False) if scenarios.exists(g)] or [g for g in light.guided(m, ever=True) if g in ALONE]
    return next((g for g in reversed(ever) if g != scenarios.GENERAL), ever[-1] if ever else None)


def _missed_since(m: Mission, at: str) -> bool:
    """Did a try gain nothing after this time?"""
    return any(r["verdict"] == "reject" and str(r.get("at") or "") > at for r in m.ledger()) or any(
        str(r.get("at") or "") > at and not any(p["faster"] for p in r["parts"]) for r in light.attempts(m))


def due(m: Mission) -> dict | None:
    """{agent, card, part, why} when a specialist is the next step; {choose, part, why} when Claude has to pick the guide first; None when there is none."""
    if not m.exists() or not light.on(m) or not m.baseline() or m.mission().get("status") != "active":
        return None
    asked, auto = calls(m), flags.on("specialists")
    names = {r["agent"] for r in asked}
    if len(asked) >= (MOST if auto else 1):
        return None

    def first(chain, key, **more):
        name = next((a for a in chain if a not in names and fits(m, a, key)), None)
        return dict(more, card=key, agent=name) if name else None

    doc, p = light.leftovers(m), light.next_open(m)
    named = doc and doc["unexplained"] < max(UNEXPLAINED, p["share"] if p else 0)

    def field():
        """The field of the largest open part, once."""
        if not auto or not named or not p or p["share"] < WORTH:
            return None
        key, why = card(m, p["name"]), dict(part=p["name"], why=f"{p['name']} is the largest part ({p['share']:.0%})")
        if key in ALONE - {scenarios.GENERAL} or not key and not words_count(m):
            return None
        if not key or key == scenarios.GENERAL:
            return None if asked else dict(why, choose=scenarios.candidates(p["name"], m.mission()["title"]))
        return first((scenarios.stuck_agent(key),), key, **why)

    tries = light.failed_tries(m)
    part = max(tries, key=tries.get, default=None)
    if part and tries[part] and _missed_since(m, max((r["at"] for r in asked), default="")):
        shares = {x["name"].lower(): x["share"] for x in (doc or {}).get("parts") or []}
        share = shares.get(part, 1.0)  # not in the list any more: it was worth a try
        ahead = field() if p and p["share"] >= share and p["name"].lower() != part else None
        if ahead:
            return ahead
        key, n = card(m, part), tries[part]
        if key and key != scenarios.GENERAL and n >= (light.FAILED_TRIES if key in ALONE or not auto else 1) and (share >= WORTH or n >= light.FAILED_TRIES and key in ALONE):
            view = first((scenarios.stuck_agent(key), *NEXT), key, part=part, why=f"{n} {'try' if n == 1 else 'tries'} at {part} gained nothing")
            if view:
                return view
    if auto and doc and not named and (words_count(m) or p and card(m, p["name"]) != "ordinary-program"):
        return first(("profiling-triage",), card(m, p["name"] if p else ""), part=light.REST, why=f"{doc['unexplained']:.0%} of the time has no name")
    if auto and not doc and light.in_system(m) and not m.ledger():
        return _unsplit(m, asked, first)
    return field()


def review(m: Mission) -> dict | None:
    """{agent, card, part, why, version} when a kept version changed how numbers are worked out and nobody looked at that yet, in the shape of `due`. The timings and the compared answer
    say nothing about inputs that never ran. Behind the flag `second_review`. Asked once for each such version, before `close`, on top of the MOST calls; it advises, `close` does not wait for it."""
    if not flags.on("second_review") or not m.exists() or not light.on(m) or not m.baseline() or m.mission().get("status") != "active":
        return None
    for r in reversed([r for r in m.ledger() if r["verdict"] == "accept"]):
        n = int(r["iteration"])
        files = {} if light.in_system(m) else snapshot.changed(m, n)
        new = "\n".join([str(r.get("change") or ""), *(doubts.lines_changed(m, n, files) if files else [])])  # a line that is gone, such as one that kept TF32 off, counts too
        hit = NUMBERS.search(new)
        kernel = next((f for f in files if Path(f).suffix.lower() in KERNELS), None)
        if hit or kernel:
            asked = any(c["agent"] == REVIEWER and c["at"] >= str(r.get("at") or "") for c in calls(m))
            return None if asked or not fits(m, REVIEWER) else {
                "agent": REVIEWER, "card": "wrong-after-speedup", "part": r["bottleneck"], "version": n, "why": f"version {n} is kept and changes how numbers are worked out ({hit.group(0) if hit else kernel})"}
    return None


def _written_out(m: Mission, name: str) -> str:
    run = f"python3 {shlex.quote(str(HARNESS / 'scripts' / 'perfctl.py'))} --perf-dir {shlex.quote(str(m.root.resolve()))} brief {name}"
    return f"call the Agent tool once with subagent_type \"aiperf:{name}\" and prompt \"Run `{run}` and answer as it says.\""


def review_call(m: Mission) -> str | None:
    """The review in one sentence, for the step before `close`."""
    d = review(m)
    return d and (f"{d['why'][0].upper() + d['why'][1:]}: before `perfctl close`, {_written_out(m, d['agent'])} It looks for inputs on which the answer would now be wrong. Its answer decides nothing: run the check it "
                  "names, and tell the user what it found")


def _unsplit(m: Mission, asked: list, first) -> dict | None:
    """A system that was measured, and nothing says where the number comes from. The goal's words name a symptom, not a cause (in open training goals one
    guide was the nearest for very different causes), so the agent that finds the largest part looks first, in its own context. A guide that Claude chose names its own agent."""
    b, chosen = m.baseline(), [g for g in light.guided(m, ever=True, shown=False) if g not in ALONE and scenarios.exists(g)]
    why = dict(part="", why=f"nothing says yet where the {b['median']:.4g} {b.get('unit') or ''}".rstrip() + " come from")
    return chosen and first((scenarios.stuck_agent(chosen[-1]),), chosen[-1], **why) or (None if asked else first(("profiling-triage",), None, **why))


def call(m: Mission) -> str | None:
    """The step in one sentence, with the whole call written out."""
    d = due(m)
    if not d:
        return None
    if "choose" in d:
        return (f"{d['why'][0].upper() + d['why'][1:]}. Which guide fits what you measured there (what it waits for or computes, on which device)? " + ("; ".join(f"{c['id']} ({c['title'][0].lower() + c['title'][1:]})" for c in d["choose"])
                + ". Read that one, or another of the list: `perfctl scenario <id>`." if d["choose"] else "No name is near: `perfctl scenario` lists them, then `perfctl scenario <id>`.") + " After it `next` names its specialist")
    other = f" (by the guide {d['card']}; if another guide fits better, read that one first and `next` names its agent)" if d["card"] else ""
    return (f"{d['why'][0].upper() + d['why'][1:]}{other}: before the next change, as a step of this mission that the user asked for with /perf, {_written_out(m, d['agent'])} "
            "It reads in its own context and answers in a few lines with the cause, the proof and the change to try. Wait for the answer; do not take the same readings yourself meanwhile. You make that change and check it, or say what you measured against it")


def _where_to_read(m: Mission, n: int) -> str:
    files = snapshot.changed(m, n)
    return (f"Read the change in {', '.join(list(files)[:8])}; the version before it: `perfctl snapshot diff --iteration {n}`." if files else "The change was made outside this folder.")


def _machine(m: Mission) -> str:
    mi, recipe = m.mission(), read_json(m.root / "recipes" / "main.json", {}) or {}
    cmd = recipe.get("command")
    cmd = " ".join(map(str, cmd)) if isinstance(cmd, list) else str(cmd or "")
    if light.in_system(m):
        return (f"Where: a system that is reached only through commands. `{cmd}` measures the number; perfctl runs it, so do not run it yourself"
                + (f"; commands that begin with `{mi['changes_with']}` change it, so do not run those either" if mi.get("changes_with") else "") + ".")
    hw = read_json(inventory_path(m), {}) or {}
    acc, cpu = hw.get("accelerator") or {}, hw.get("cpu") or {}
    gpus = [str(g.get("name")) for g in acc.get("devices") or acc.get("gpus") or [] if isinstance(g, dict) and g.get("name")]
    return (f"Where: this machine, folder {m.root.resolve().parent}. Measured command: `{cmd}`. CPU: {cpu.get('model') or cpu.get('name') or 'see the inventory'}. "
            f"Accelerator: {', '.join(gpus) or acc.get('status') or 'not known'}. All of it: {inventory_path(m)}.")


def brief(m: Mission, name: str) -> str:
    """What the specialist needs, from the record: measured parts, the place, what was tried, its guide and the form of its answer."""
    d, look = due(m), review(m)
    look = look if look and look["agent"] == name and (d or {}).get("agent") != name else None
    d = look or d
    p = light.next_open(m)
    part = d["part"] if d and d.get("agent") == name else p["name"] if p else ""
    tries = light.failed_tries(m)
    if not (d and d.get("agent") == name) and _missed_since(m, (calls(m) or [{"at": ""}])[-1]["at"]) and tries:
        part = max(tries, key=tries.get)
    own = [s["id"] for s in scenarios.load()["scenarios"] if s["stuck"] == name]
    key = d["card"] if d and d.get("agent") == name else card(m, part)
    key = key if key in own or name in NEXT + ("profiling-triage",) or not own else next((g for g in reversed(light.guided(m, ever=True)) if g in own), None)
    base, slo, mi = m.baseline() or {}, m.mission().get("slo") or {}, m.mission()
    unit = base.get("unit") or ""
    L = ["You are asked as an adviser. These rules go before those of your own file:",
         "- Change nothing: no file of the project, no setting, nothing in the system. Commands that only read are fine; anything heavy goes through `perfctl guard`.",
         "- Read what decides the cause and stop there, in about eight calls. Write no hand-off file and call nobody.",
         "- Perfctl measures and decides. Do not claim a gain that nobody measured.", "",
         f"Goal: {mi.get('title')}. Now {base.get('median', 0):.4g} {unit} ({slo.get('outcome_metric')}, {base.get('direction')} is better)"
         + (f", target {slo['target']:g}" if slo.get("target") is not None else "") + ".",
         "Must stay: " + "; ".join([*((mi.get("constraints") or {}).get("work_to_keep") or []), *(f"{g['name']} {g['kind']} {g['limit']:g}" for g in mi.get("guards") or [] if g.get("limit") is not None),
                                    "the same answer; anything that changes accuracy needs the user's yes"]) + ".", _machine(m), ""]
    doc = light.leftovers(m)
    if doc:
        still = {x["name"] for x in light.open_parts(m, doc)}
        L += ["Parts of the time now: " + "; ".join(f"{x['name']} {x['share']:.0%}{'' if x['measured'] else ' (claimed, not measured)'}{'' if x['name'] in still else ' (tried, small or explained)'}" for x in doc["parts"])
              + f"; without a name {doc['unexplained']:.0%}."]
    reports = sorted((m.root / "outputs").glob("report-*.txt"), key=lambda f: f.stat().st_mtime)[-3:]
    L += ["What the system printed: " + ", ".join(str(f.resolve()) for f in reports) + "."] if reports else []
    L += ([f"Your question: version {look['version']} is kept and changes how numbers are worked out: {next(r['change'] for r in m.ledger() if int(r['iteration']) == look['version'])}. The answer was "
           f"compared on the measured input only. On which other inputs (shapes, lengths, ranges, rare tokens, empty or very large ones) could the answer now be wrong? {_where_to_read(m, look['version'])}"] if look else
          [f"Your question: why does {part or 'the largest part'} take this long, and which one change is likely to cut it most?" if part or not light.in_system(m) or doc else
           f"Your question: where does this number come from, and which one change is likely to help most? Take {light.WIDE_LOOK}. Name the largest cause that you saw in a reading, not one that would fit the goal's words."])
    old = [r["change"][:80] for r in m.ledger()[:-8] if r["verdict"] != "accept"] + [r["attempt"][:80] for r in light.attempts(m)[:-5]]
    done = [f"- earlier, not kept: {'; '.join(old)}"] if old else []
    done += [f"- {'kept' if r['verdict'] == 'accept' else 'not kept'} ({r['gain_pct']:+.0f}%, {r['bottleneck']}): {r['change']}" for r in m.ledger()[-8:]]
    done += [f"- in a copy, {'faster' if any(x['faster'] for x in r['parts']) else 'not faster'} ({', '.join(x['part'] for x in r['parts'])}): {r['attempt']}" for r in light.attempts(m)[-5:]]
    L += ["Tried in this mission (do not propose a rejected one again):", *done] if done else ["Nothing was tried yet."]
    try:
        mine = memory.same_program(m)[:3]
        past = [] if mine else [h for h in memory.search(f"{part} {mi.get('title')}", limit=8) if h["mission"] != mi.get("title")]
    except (OSError, ValueError, KeyError):
        mine = past = []
    past = [h for h in past if len(h["why"]["words"]) > 1][:3]
    L += ["Earlier missions on this program:", *(f"- {memory.line(e)}" for e in mine)] if mine else []
    L += ["Missions on other programs, a hint only, because the conditions may differ:", *(f"- {h['result']} ({h['gain_pct']:+.0f}%, {h['bottleneck']}): {h['change']}" for h in past)] if past else []
    if key:
        L += ["", "The guide that fits:", *(x for x in scenarios.answer(key).splitlines() if not x.startswith(("Read if needed:", "Tested:")))]
    agent = _agents().get(name) or {}
    more = [s for s in (next((c["more"] for c in scenarios.load()["scenarios"] if c["id"] == key), []) if key else []) if s not in agent.get("harness_skills", [])]
    if more:
        L += ["Not loaded with you, read it if the guide points there: " + ", ".join(str(HARNESS / "skills" / s / "SKILL.md") for s in more) + "."]
    if look:
        return "\n".join([*L, "", "End with exactly these lines, 150 words at most in all, and nothing after them:", "Finding: <safe as far as you can see, or what can go wrong>", "Proof: <the line or number that shows it, and where "
                          "you read it>", "Check: <the one command or input that would show it, with what it has to give>", "Say so when you could not tell. The measured verdict stands either way."])
    L += ["", "End with exactly these lines, 150 words at most in all, and nothing after them:", "Cause: <what limits it>", "Proof: <the number or line that shows it, and where you read it>",
          "Change: <the one change to make, with the exact file and lines, setting or command>", "Expect: <which part falls, and roughly how far>", "If not: <what the result would mean, and what to look at next>",
          "When nothing you read shows the cause, say so in Cause and name the one measurement that would show it in Change."]
    return "\n".join(L)


# Agents that no guide names: the step that calls each, and the file that says so. perfctl itself does their work on /perf.
METHOD = {
    "intake": ("a goal that has no number yet, on the team routes", "commands/perf-team.md"),
    "context-inventory": ("the description of the workload, on the team routes", "commands/perf-team.md"),
    "chief-performance-engineer": ("the role the main session takes", "commands/perf-mission.md"),
    "optimization-planner": ("the contract for one change, on the team routes", "commands/perf-team.md"),
    "verification": ("judging a change, on the team routes", "commands/perf-team.md"),
    "recorder": ("the ledger, on the full team route", "commands/perf-mission.md"),
    "explainer-report": ("the summary for the user, `/perf-report`", "commands/perf-report.md"),
    "guardrails-governance": ("a change to a live system, `/perf-approve`", "commands/perf-approve.md"),
    "deployment": ("a model that nothing serves yet, `/perf-deploy`", "commands/perf-deploy.md"),
}


def routes() -> dict:
    """Which problem leads to each agent and skill: {agents: {id: {perf: [guide], step, where}}, skills: {name: {guides, agents}}}."""
    doc, agents = scenarios.load()["scenarios"], _agents()
    a = {k: {"guides": [s["id"] for s in doc if s["stuck"] == k], "step": "", "where": ""} for k in agents}
    a["profiling-triage"].update(step="a third of the time or more has no name", where="scripts/aiperf/specialist.py")
    a["diagnosis"].update(step="a change gained nothing, although the agent of that field was asked", where="scripts/aiperf/specialist.py")
    a["research-scout"].update(step="the changes that `diagnosis` named gained nothing either", where="scripts/aiperf/specialist.py")
    for k, (step, where) in METHOD.items():
        a[k].update(step=step, where=where)
    s = {p.parent.name: {"guides": [c["id"] for c in doc if p.parent.name in c["more"]], "agents": [k for k, v in agents.items() if p.parent.name in v["harness_skills"]]}
         for p in sorted((HARNESS / "skills").glob("*/SKILL.md"))}
    return {"agents": a, "skills": s}


def on_perf(r: dict) -> set:
    """The agents that `/perf` itself can lead to: by a guide, or by a rule of `due`."""
    return {k for k, v in r["agents"].items() if v["guides"] or v["where"].endswith("specialist.py")}


def markdown() -> str:
    """docs/ROUTES.md, written from the roster and the guides so that they cannot differ."""
    r = routes()
    perf = on_perf(r)
    skills = {k: [a for a in v["agents"] if a in perf] for k, v in r["skills"].items()}
    reach = [k for k, v in r["skills"].items() if v["guides"] or skills[k]]
    out = ["# Which problem leads to which agent and skill", "", "Written by `perfctl routes --markdown > docs/ROUTES.md` from `spec/roster.json` and `spec/scenarios.json`. Do not edit it by hand.", "",
           "On `/perf`, perfctl names the agent as the next step (`scripts/aiperf/specialist.py`, D-032). A route is a way to be called. It does not show that the call helps: that is not measured yet.", "",
           f"`/perf` can lead to {len(perf)} of {len(r['agents'])} agents and to {len(reach)} of {len(r['skills'])} skills. The others belong to a step that perfctl does itself on `/perf`, or to another command.", "",
           "## Agents", "", "| Agent | Called on `/perf` for these guides | Other step that calls it |", "| --- | --- | --- |"]
    out += [f"| `{k}` | {', '.join(v['guides']) or ('see the step' if k in perf else 'no')} | {v['step']} |" for k, v in r["agents"].items()]
    out += ["", "## Skills", "", "| Skill | Guides that name it | Loaded with these agents |", "| --- | --- | --- |"]
    out += [f"| `{k}` | {', '.join(v['guides'])} | {', '.join(v['agents'])} |" for k, v in r["skills"].items()]
    return "\n".join(out)
