"""One mission told step by step, and many missions in one table (`perfctl story`, `perfctl missions`).

What was decided and measured comes from the record (verdicts, ledger, baselines); what AIPERF did and what it cost comes from the log beside
it (sessionlog.py). Whatever is missing is said, not guessed: a story without token counts says so, and a mission left open is named as such."""
from __future__ import annotations

import functools
import json
import os
import re
import time
from pathlib import Path

from . import delegation, ending, integrity, light, nudge, prices, redact, sessionlog
from .report import _answer, _fmt, _undone
from .state import Mission, read_json, read_jsonl, write_json

SCHEMA = "aiperf.story/1"
OPEN_TOO_LONG = 24 * 3600  # an open mission without any activity for this long was left, not paused
BY_A_PERSON = {"confirm-slo", "approve", "sandbox", "pause", "resume", "approve-fallback", "allow-live-load"}
SKIP = {"node_modules", ".git", ".venv", "venv", "__pycache__", "site-packages"}
OFTEN = 5  # reasons that `missions` lists
DEPTH = 5  # how many folders below the named one `missions` looks
WORDS = {"accept": "kept", "reject": "dropped", "void": "could not be judged"}
ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ small words

def _span(s: float | None) -> str:
    if s is None:
        return "?"
    s = round(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s" if s < 600 else f"{round(s / 60)} min" if s < 5400 else f"{s / 3600:.1f} h"


def _count(n: int | None) -> str:
    return "?" if n is None else str(n) if n < 1000 else f"{n / 1000:.3g}k" if n < 999_500 else f"{n / 1e6:.3g}M"


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _clock(t: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "?"


def _first(text: str) -> str:
    """The first sentence of what perfctl said when it refused."""
    text = re.sub(r"^perfctl: (?:refused: )?", "", text or "")
    return re.split(r"(?<=[^.\d])[.:;] ", text)[0][:160].rstrip(". ")


# ------------------------------------------------------------------ who helped

@functools.lru_cache(maxsize=None)
def _loads(agent: str) -> tuple:
    """The skills whose text the client gives this agent when it starts, from its own file."""
    try:
        head = (ROOT / "agents" / f"{agent}.md").read_text(encoding="utf-8").split("---")[1]
    except (OSError, IndexError):
        return ()
    return tuple(re.findall(r"^  - ([\w-]+)$", head.partition("skills:")[2], re.M))


def _agents(m: Mission, usage: dict) -> list[dict]:
    """Every agent that was asked for: when, for what, whether it answered, and what it used."""
    tokens: dict = {}
    for s in usage.values():
        for c in s["calls"]:
            if c[1]:
                got = tokens.setdefault(c[1], {"calls": 0, "read": 0, "written": 0, "from": c[0], "to": c[0]})
                got.update(calls=got["calls"] + 1, read=got["read"] + sum(c[3:6]), written=got["written"] + c[6], to=max(got["to"], c[0]))
    deleg = m.delegations()
    ids = {r.get("tool_use_id"): r.get("agent_id") for r in deleg if r.get("phase") == "launched"}
    done = {r.get("agent_id"): r for r in deleg if r.get("phase") == "finished"}
    out, seen = [], set()
    for r in deleg:
        if r.get("phase", "requested") != "requested":
            continue
        aid = ids.get(r.get("tool_use_id"))
        seen.add(aid)
        end = done.get(aid)
        out.append({"agent": str(r.get("subagent_type") or "general-purpose").split(":")[-1], "task": r.get("description"), "at": sessionlog.epoch(r.get("at")), "id": aid,
                    "answered": delegation.valid(end) if end else None})
    for s in usage.values():  # agents the hooks did not see being asked for
        out += [{"agent": a["type"].split(":")[-1], "task": a["task"], "at": tokens[i]["from"], "id": i, "answered": None}
                for i, a in s["agents"].items() if i not in seen and i in tokens]
    for a in out:
        t = tokens.get(a["id"])
        a.update({"calls": t["calls"], "tokens_read": t["read"], "tokens_written": t["written"], "seconds": round(t["to"] - (a["at"] or t["from"]), 1)} if t else {},
                 loaded=list(_loads(a["agent"])))
    return sorted(out, key=lambda a: a["at"] or 0)


# ------------------------------------------------------------------ the steps

def _ended(m: Mission) -> float | None:
    """When the mission was closed; a status that is only written again does not move it."""
    at = None
    for r in read_jsonl(m.status_path):
        at = (at or sessionlog.epoch(r.get("at"))) if r.get("status") in integrity.ENDED else None
    return at


OPENING, FIRST, JUDGING, ENDING = {"start", "init"}, {"measure", "baseline"}, {"check", "try", "verdict", "search"}, {"close", "stop-check", "decline"}


def _after(t: float, commands: list[dict], kinds: set) -> float:
    """The end of the command that wrote something at t: the step lasts until it has ended. The record's times are cut to the second."""
    return min([c["to"] for c in commands if c["command"] in kinds and c["from"] < t + 1 and c["to"] >= t], default=t)


def _cost(a: float, b: float, calls: list, asked: list, commands: list) -> dict:
    """What happened from a to b: working time, time that Claude waited for a person's next message, and tokens."""
    mine = [c for c in calls if a < c[0] <= b]
    waited = 0.0
    if calls:
        acts = [c[0] for c in calls] + [c["to"] for c in commands if c["command"] not in BY_A_PERSON]
        for p in asked:
            if a < p <= b and not any(c["from"] < p < c["to"] for c in commands):
                before = [x for x in acts if x < p]
                waited += p - max(max(before), a) if before and max(before) > a else p - a if before else 0
    out = {"seconds": round(max(0.0, b - a - waited), 1), "waited_seconds": round(waited, 1) if calls else None,
           "perfctl_seconds": round(sum(max(0.0, min(b, c["to"]) - max(a, c["from"])) for c in commands), 1)}
    return dict(out, **({"model_calls": len(mine), "tokens_read": sum(sum(c[3:6]) for c in mine), "tokens_from_cache": sum(c[4] for c in mine),
                         "tokens_written": sum(c[6] for c in mine), "tokens_by_agents": sum(sum(c[3:7]) for c in mine if c[1]), "usd": prices.total(mine, prices.table()[0])[0]} if calls else
                        dict.fromkeys(("model_calls", "tokens_read", "tokens_from_cache", "tokens_written", "tokens_by_agents", "usd"))))


def _priced(calls: list) -> dict:
    """What the dollars rest on, for the reader."""
    table, source = prices.table()
    return {"estimate": True, "from": source, "page": prices.SOURCE, "without_a_price": prices.total(calls, table)[1]}


def _parts(m: Mission, n: int, until: float, timed: list) -> str | None:
    """Where the time went, as known when version n was judged."""
    bd = read_json(m.root / "breakdowns" / f"{n:03d}.json") or {}
    items = {i.get("name"): float(i.get("share") or 0) for i in bd.get("items") or []}
    if not items:
        rows = [r for r in timed if r.get("shares") and r["best"] and r.get("answer") is not False and r.get("version") != n and (sessionlog.epoch(r["at"]) or 0) <= until]
        items = dict(rows[-1]["shares"]) if rows else {}
    return ", ".join(f"{k} {v:.0%}" for k, v in sorted(items.items(), key=lambda x: -x[1])[:4]) or None


def _version(m: Mission, v: dict, until: float, timed: list, unit: str) -> dict:
    """What one judged version was, from its verdict and, on the team route, its contract."""
    n = int(v["iteration"])
    row = next((r for r in m.ledger() if int(r["iteration"]) == n), {})
    c = read_json(m.contract_path(n), {}) or {}
    change = v.get("change") or row.get("change") or (c.get("change") or {}).get("summary") or f"iteration {n}"
    change = change if isinstance(change, str) else change.get("summary") or str(change)
    o, order = v.get("outcome") or {}, v.get("order") or {}
    L = []
    parts = _parts(m, n, until, timed)
    L.append(f"Where the time went before it: {parts}." if parts else "Where the time went before it: nobody measured the parts.")
    target = row.get("bottleneck") or ", ".join(p["part"] for k in ("measured", "worked_out", "claimed") for p in v.get(k) or [])
    if target:
        larger = order.get("larger")
        L.append(f"Aimed at: {target}" + (f", although {larger['part']} ({larger['share']:.0%}) was larger: {order.get('why') or 'no reason was given'}" if larger else
                                          ", the largest part still open" if order.get("largest_first") else "") + ".")
    if c.get("hypothesis"):
        L.append(f"Expected because: {c['hypothesis']}.")
    gain = float(o.get("gain_pct") or 0)
    if o.get("before") and o.get("after"):
        L.append(f"Measured: {_fmt(o['before'].get('median'), unit)} before, {_fmt(o['after'].get('median'), unit)} after ({abs(gain):.1f}% {'better' if gain >= 0 else 'worse'}).")
    L.append(f"Decision: {WORDS.get(v.get('verdict'), v.get('verdict'))}, because {str(v.get('reason') or 'no reason is on record').rstrip('.')}.")
    if v.get("verdict") == "accept":
        L.append(f"The answer: {_answer(v).replace('**', '')}.")
    if v.get("verdict") == "reject" and not v.get("light"):
        L.append(_undone(v).replace("**", "") + ".")
    if v.get("doubts"):
        L.append(f"Doubt: {'; '.join(v['doubts'])}. The agent's reason, not checked: {v.get('because')}.")
    return {"version": n, "change": change, "verdict": v.get("verdict"), "before": (o.get("before") or {}).get("median"), "after": (o.get("after") or {}).get("median"),
            "gain_pct": o.get("gain_pct"), "lines": L}


def _named(commands: list, agents: list) -> list[dict]:
    """Each time perfctl named a specialist as the next step, once until it named another one or the agent was called, and whether it was called after that."""
    out: list = []
    for c in commands:
        if c["named"] and not (out and out[-1]["agent"] == c["named"] and not any(a["agent"] == c["named"] and out[-1]["at"] <= (a["at"] or 0) + 1 <= c["to"] + 1 for a in agents)):
            out.append({"agent": c["named"], "because": c["because"], "at": c["to"]})
    for i, x in enumerate(out):
        until = next((y["at"] for y in out[i + 1:]), float("inf"))
        x["called"] = any(a["agent"] == x["agent"] and x["at"] <= (a["at"] or 0) + 1 and (a["at"] or 0) <= until for a in agents)  # the hook's times are cut to the second
    return out


def _helped(step: dict, commands: list, named: list, guides: list, agents: list, skills: list, refused: list, reminders: list) -> list[str]:
    """What AIPERF brought to one step, and where it held Claude up."""
    a, b = step["from"], step["to"]
    here = lambda rows, key="at": [r for r in rows if r[key] is not None and a < r[key] <= b]  # noqa: E731
    L = []
    for g in here(guides):
        L.append(f"Guide {'printed by perfctl' if g['shown'] else 'opened by the agent'}: {g['guide']}.")
    for s in dict.fromkeys(s["skill"] for s in here(skills)):
        L.append(f"Skill opened: {s}.")
    for x in here(agents):
        cost = f"; {_n(x['calls'], 'model call')}, {_count(x['tokens_read'])} tokens read, {_count(x['tokens_written'])} written, {_span(x['seconds'])}" if x.get("calls") else ""
        got = {True: "it answered", False: "it ended without an answer", None: "no answer is on record"}[x["answered"]]
        L.append(f"Agent {x['agent']}" + (f" (\"{x['task']}\")" if x.get("task") else "") + f": {got}{cost}." + (f" It starts with {_n(len(x['loaded']), 'skill')}: {', '.join(x['loaded'])}." if x["loaded"] else ""))
    for x in here(named):
        L.append(f"perfctl named the specialist {x['agent']} as the next step ({x['because']}): the agent {'called it' if x['called'] else 'did not call it'}.")
    back: dict = {}
    for c in here(commands, "to"):
        if c["said"]:
            back.setdefault((c["command"], _first(c["said"])), []).append(c)
    L += [f"`perfctl {k}` sent the agent back{f' {len(v)} times' if len(v) > 1 else ''}: {why}." for (k, why), v in back.items()]
    stop: dict = {}
    for r in here(refused):
        stop[r["what"]] = stop.get(r["what"], 0) + 1
    L += [f"A hook {what}{f' {k} times' if k > 1 else ''} (see .perf/audit.jsonl)." for what, k in stop.items()]
    if here(reminders):
        L.append(f"Hooks reminded the agent {_n(len(here(reminders)), 'time')} of what the record lacked.")
    return L


HOOKED = {"PostToolUse": "sent back a mission file with faults", "Stop": "asked the agent to go on instead of ending its turn",
          "SubagentStop": "sent an agent back for its answer"}


def _refusal(r: dict) -> str:
    """What a hook did, without the command: that stays in the audit log, which is not shared."""
    if r.get("event") != "PreToolUse":
        return HOOKED.get(r.get("event"), "refused something")
    gate = re.match(r"aiperf ([a-z-]+(?: [a-z-]+)? gate)", str(r.get("reason") or ""))
    return f"blocked a call of {r.get('tool') or 'a tool'}" + (f" ({gate[1]})" if gate else "")


def _whys(commands: list, refused: list) -> dict:
    """{what stopped Claude: how often}, without the numbers and names of the one case, so that the same reason counts together across missions."""
    out: dict = {}
    for what in [f"perfctl {c['command']}: {_first(c['said'])}" for c in commands if c["said"]] + [f"a hook {r['what']}" for r in refused]:
        what = re.sub(r"\d[\d.,]*%?|'[^']*'|\"[^\"]*\"|`[^`]*`|(?<=[\s(])[\w.-]*/[\w./-]+", "..", what)
        out[what] = out.get(what, 0) + 1
    return out


def _most_often(rows: list) -> list[str]:
    """What sent Claude back in more than one place, or again and again in one: a step that is hard to get right costs tokens in every mission."""
    n, where = {}, {}
    for r in rows:
        for what, k in (r["held_up"].get("why") or {}).items():
            n[what], where[what] = n.get(what, 0) + k, where.get(what, 0) + 1
    top = sorted((w for w in n if n[w] > 1), key=lambda w: (-where[w], -n[w], w))[:OFTEN]
    return [f"- {_n(n[w], 'time')} in {_n(where[w], 'mission')}: {w}." for w in top]


def _concerns(m: Mission, mi: dict, doc: dict, verdicts: list, last: float, now: float) -> list[str]:
    """What a reader must know before relying on this mission, the gravest first."""
    out, kept = [], [v for v in verdicts if v.get("verdict") == "accept"]
    bad = ending.changed(m)
    out += [bad] if bad else []
    if _unwanted(mi):
        return [*out, "The user wanted no record of this work, so it was not followed any further. That is their choice and no fault."]
    if doc["status"] not in integrity.ENDED:
        idle = f"; nothing happened for {_span(now - last)}" if now - last > OPEN_TOO_LONG else ""
        out.append(f"The mission was never closed{idle}: its result is not final." if idle else "The mission is still open: its result is not final.")
    if not mi.get("confirmed_by_user"):
        out.append("Nobody confirmed the goal: it is the agent's reading of the request, and the work went on with it." if mi.get("provisional") else "Nobody confirmed the goal as it stands.")
    if not m.baseline():
        own = nudge.readings(m)
        out.append("Nothing was measured, so there is no before and after." + (f" What the system printed itself: {own}." if own else ""))
    free = [str(v["iteration"]) for v in kept if "not checked" in _answer(v)]
    if free:
        out.append(f"Kept without a check that the answer is the same: version {', '.join(free)}.")
    if light.on(m):
        there = light.still_there(m)
        out += [f"Dropped, but not shown to be undone in the system: {'; '.join(x['change'] for x in there)}."] if there else []
        if kept and doc["status"] in integrity.ENDED and not mi.get("final_check"):
            out.append("The original and the final version were not compared once more at the end.")
        blind = [str(v["iteration"]) for v in verdicts if not v.get("measured") and not v.get("worked_out") and not (v.get("order") or {}).get("whole")]
        out += [f"The time of the part that was changed was claimed or not known, not measured: version {', '.join(blind)}."] if blind else []
    out += [f"Closed before everything big was finished: {str(mi['unfinished']).rstrip('.')}."] if mi.get("unfinished") else []
    loose = len(nudge.rows(m))
    if loose and not verdicts:
        out.append(f"{_n(loose, 'command')} ran outside perfctl and no version was checked, so nothing measured or judged what they did (.perf/{nudge.LOG}).")
    if doc["cost"]["model_calls"] is None:
        out.append("Tokens, skills and the model are not known: " + ("recording is switched off (AIPERF_TRACE=off)." if sessionlog.off() else
                   "no session file of the client was found. It exists only on the machine where the session ran, and only while the AIPERF hooks are on."))
    return out


def _unwanted(mi: dict) -> bool:
    """A mission that the user ended with `perfctl decline`."""
    why = str(mi.get("stopped_because") or "")
    return mi.get("status") == "stopped" and (why == "the user wants no record" or bool(nudge.NO_RECORD.search(why)))


def build(m: Mission, now: float | None = None, write: bool = True) -> dict:
    """The whole story as data. With `write` the token counts are brought up to date on disk first."""
    now = now or time.time()
    mi, slo = m.mission(), m.mission().get("slo") or {}
    usage = sessionlog.collect(m) if write else _saved_usage(m)
    commands = [{"command": r.get("command"), "from": t, "to": t + float(r.get("seconds") or 0), "said": r.get("said"), "named": r.get("named"), "because": r.get("because")}
                for r in sessionlog.rows(m.root, "command") if (t := sessionlog.epoch(r.get("at"))) is not None]
    calls = sorted(c for s in usage.values() for c in s["calls"])
    asked = sorted(p for s in usage.values() for p in s["asked"])
    timed = read_jsonl(m.root / "timings.jsonl")
    verdicts = sorted((v for p in (m.root / "verdicts").glob("[0-9]*.json") if isinstance(v := read_json(p), dict) and v.get("iteration")),
                      key=lambda v: (sessionlog.epoch(v.get("judged_at")) or 0, int(v["iteration"])))
    first = next(iter(read_jsonl(m.baselines_history_path)), None)
    base, unit = m.baseline(), slo.get("unit") or (m.baseline() or {}).get("unit") or ""
    created = sessionlog.epoch(mi.get("created")) or now
    opening = min([c["from"] for c in commands if c["command"] in OPENING and c["from"] < created + 1 and c["to"] >= created], default=created)
    began = max([p for p in asked if p <= opening], default=opening)  # what was read and thought between the request and the mission belongs to it
    past = [t for p in m.root.glob("history/*") if (t := _ended(Mission(p)))]
    began = max([began, *(t for t in past if t <= opening)])
    ended = _ended(m)
    if ended:
        own = any(c["command"] in ENDING and not c["said"] for c in commands)
        ended = _after(ended, commands, ENDING if own else JUDGING)  # `check --close` ends a mission as well
        stop = min([p for p in asked if p > ended], default=now)
        ended = max([ended, *(c[0] for c in calls if ended < c[0] < stop)])  # the message that tells the user the result belongs to it
    last = max([created, *(c["to"] for c in commands), *(c[0] for c in calls), *(sessionlog.epoch(v.get("judged_at")) or 0 for v in verdicts), *([ended] if ended else [])])

    steps, at = [], began - 0.001
    def add(name, to, **more):  # noqa: E306
        nonlocal at
        to = max(at, to)
        steps.append({"name": name, "from": at, "to": to, **more})
        at = to
    conf = (m.switches().get("slo_confirmed") or {}).get("by")
    L = [f"Goal: {mi.get('title')}." + (f" Confirmed by {conf}." if conf and mi.get("confirmed_by_user") else " Provisional, not confirmed by anybody." if mi.get("provisional") else " Not confirmed by anybody." if not mi.get("confirmed_by_user") else "")]
    if first:
        L.append(f"The original was measured: {slo.get('outcome_metric') or first.get('metric')} {_fmt(first['median'], unit)} ({_n(len(first.get('values') or []), 'run')}, {first.get('noise_pct', 0):.1f}% noise).")
    add("Getting started", _after(sessionlog.epoch(first.get("set_at")) or created, commands, FIRST) if first else (ended or last), lines=L)
    for v in verdicts:
        to = _after(sessionlog.epoch(v.get("judged_at")) or at, commands, JUDGING)
        info = _version(m, v, to, timed, unit)
        add(f"Version {info['version']}, {WORDS.get(info['verdict'], info['verdict'])}: {info['change']}", to, **info)
    if first and (ended or last > at):
        check = mi.get("final_check")
        L = [f"The original and the final version ran once more in turn: {_fmt(check['original'], unit)} and {_fmt(check['best'], unit)}, {check['times_better']} times better."] if check else []
        L += [f"What is left: {str(mi['stopped_because']).rstrip('.')}."] if ended and mi.get("stopped_because") else []
        add("Closing" if ended else "Now, not judged yet", ended or last, lines=L)

    guides = [{"guide": r["guide"], "shown": bool(r.get("shown")), "at": sessionlog.epoch(r.get("at"))} for r in timed if r.get("guide")]
    known = {p.name for p in (ROOT / "skills").glob("*") if p.is_dir()}
    skills = [{"skill": s, "at": t, "agent": a} for u in usage.values() for t, a, s in u["skills"] if s in known]
    agents = _agents(m, usage)
    named = _named(commands, agents)
    refused = [{"what": _refusal(r), "event": r.get("event"), "at": sessionlog.epoch(r.get("at"))} for r in read_jsonl(m.root / integrity.AUDIT)]
    reminders = [{"at": sessionlog.epoch(r.get("at"))} for r in sessionlog.rows(m.root, "reminder")]
    end = ended or last
    inside = lambda rows: [r for r in rows if r["at"] is not None and began - 1 < r["at"] <= end]  # noqa: E731
    for s in steps:
        s["lines"] += _helped(s, commands, named, guides, agents, skills, refused, reminders)
        s["cost"] = _cost(s["from"], s["to"], calls, asked, commands)
    total = {k: None if any(s["cost"][k] is None for s in steps) else round(sum(s["cost"][k] for s in steps), 6 if k == "usd" else 1) for k in steps[0]["cost"]}
    real = ending.recorded(m) if light.on(m) else light.times(first["median"], base["median"], slo.get("direction", "lower")) if first and base else None
    kept = sum(v.get("verdict") == "accept" for v in verdicts)
    doc = {"schema": SCHEMA, "title": mi.get("title"), "project": str(_project(m)), "status": mi.get("status"), "mode": mi.get("mode"), "created": mi.get("created"),
           "last_activity": sessionlog.iso(last), "metric": slo.get("outcome_metric") or (base or {}).get("metric"), "unit": unit, "before": first and first["median"], "after": base and base["median"],
           "times_better": real if kept else None, "compared_at_the_end": bool(mi.get("final_check")),
           "versions": {"checked": len(verdicts), "kept": kept, "dropped": sum(v.get("verdict") == "reject" for v in verdicts)},
           "models": sorted({c[2] for c in calls if began - 0.001 < c[0] <= end and c[2]}), "sessions": len(usage) or None, "cost": total, "priced": _priced([c for c in calls if began - 0.001 < c[0] <= end]),
           "used": {"guides": sorted({g["guide"] for g in inside(guides)}), "agents": [{k: v for k, v in a.items() if k != "id"} for a in inside(agents)],
                    "skills": sorted({s["skill"] for s in inside(skills)}) if calls else None,
                    "named": [{k: x[k] for k in ("agent", "because", "called")} for x in inside(named)]},
           "held_up": {"sent_back_by_perfctl": sum(bool(c["said"]) for c in commands), "blocked_by_hooks": sum(r["event"] == "PreToolUse" for r in refused),
                       "sent_back_by_hooks": sum(r["event"] != "PreToolUse" for r in refused), "reminders": len(reminders), "why": _whys(commands, refused)},
           "steps": steps}
    if total["model_calls"] is None:  # a clone holds the record and the saved story, not the log
        old = _saved(m)
        if old.get("created") == doc["created"] and (old.get("cost") or {}).get("model_calls") is not None:
            doc.update({k: old[k] for k in ("cost", "priced", "models", "sessions", "used", "held_up") if k in old}, cost_from="the saved story")
    doc["concerns"] = _concerns(m, mi, doc, verdicts, last, now)
    for s in steps:
        s.update({"from": sessionlog.iso(s["from"]), "to": sessionlog.iso(s["to"])})
    for a in doc["used"]["agents"]:
        a["at"] = sessionlog.iso(a["at"]) if isinstance(a["at"], float) else a["at"]
    return doc


def without(m: Mission, write: bool = True) -> dict | None:
    """What is known where Claude worked after /perf and no mission was opened: how much was done and what it cost, but no result. None when there is nothing."""
    if sessionlog.declined(m):
        return {"schema": SCHEMA, "status": "declined", "title": None, "project": str(_project(m))}
    usage, n = sessionlog.collect(m) if write else _saved_usage(m), len(nudge.rows(m))
    calls = sorted(c for s in usage.values() for c in s["calls"])
    if not n and not calls:
        return None
    asked = sorted(p for s in usage.values() for p in s["asked"])
    began = min([c[0] for c in calls] + asked, default=0) - 0.001
    known = {p.name for p in (ROOT / "skills").glob("*") if p.is_dir()}
    return {"schema": SCHEMA, "status": "no mission", "title": None, "project": str(_project(m)), "commands_outside": n, "printed": nudge.readings(m), "last_activity": sessionlog.iso(calls[-1][0]) if calls else None,
            "models": sorted({c[2] for c in calls if c[2]}), "cost": _cost(began, calls[-1][0] if calls else began, calls, asked, []), "priced": _priced(calls),
            "used": {"agents": [{"agent": a["type"].split(":")[-1], "task": a["task"]} for s in usage.values() for a in s["agents"].values()],
                     "skills": sorted({x[2] for s in usage.values() for x in s["skills"]} & known)}}


def no_mission(doc: dict | None) -> str:
    if not doc:
        return "No mission was opened here, and no work after /perf is on record."
    if doc["status"] == "declined":
        return f"The user wants no record of the work in {doc['project']} (`perfctl decline`), so there is no story to tell. `perfctl start` opens a record at any time.\n"
    u, c = doc["used"], doc["cost"]
    L = [f"# No mission was opened in {doc['project']}", "", "- **Result:** nothing was measured, compared or judged by perfctl. Any gain that was named is the agent's own number."
         + (f" What the system printed itself: {doc['printed']}." if doc["printed"] else ""),
         f"- **Commands:** {_n(doc['commands_outside'], 'command')} ran after /perf. When, what and the end of what they said: .perf/{nudge.LOG}."]
    if doc["models"]:
        L += [f"- **Cost:** {_span(c['seconds'])} of work; {_n(c['model_calls'], 'model call')}, {_count(c['tokens_read'])} tokens read, {_count(c['tokens_written'])} written. Model: {', '.join(doc['models'])}.", *_money(doc),
              f"- **What AIPERF used:** agents: {', '.join(dict.fromkeys(a['agent'] for a in u['agents'])) or 'none'}; skills opened: {', '.join(u['skills']) or 'none'}."]
    else:
        L.append("- **Cost:** not known: no session file of the client was found.")
    return redact.clean("\n".join(L) + "\n")


def _project(m: Mission) -> Path:
    p = m.root.resolve()
    return p.parents[2] if p.parent.name == "history" else p.parent


def _saved_usage(m: Mission) -> dict:
    try:
        return read_json(m.root / sessionlog.USAGE, {}) or {}
    except ValueError:
        return {}


def _saved(m: Mission) -> dict:
    try:
        doc = json.loads((m.root / "reports" / "story.json").read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else {}
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ as text

def result(doc: dict) -> str:
    u = doc["unit"]
    if doc["before"] is None:
        return "nothing was measured"
    if not doc["versions"]["kept"]:
        return f"no version was kept; {doc['metric']} stays at {_fmt(doc['before'], u)}"
    return (f"{doc['times_better']:.3g} times better: {doc['metric']} went from {_fmt(doc['before'], u)} to {_fmt(doc['after'], u)}")


def _paid(c: dict) -> str:
    if c["model_calls"] is None:
        return f"{_span(c['seconds'])} from start to end, {_span(c['perfctl_seconds'])} of it in perfctl; tokens not known"
    wait = f", and {_span(c['waited_seconds'])} waiting for you" if c["waited_seconds"] >= 1 else ""
    part = f" ({c['tokens_from_cache'] / c['tokens_read']:.0%} from the cache)" if c["tokens_read"] and c["tokens_from_cache"] else ""
    return (f"{_span(c['seconds'])} of work, {_span(c['perfctl_seconds'])} of it in perfctl{wait}; {_n(c['model_calls'], 'model call')}, "
            f"{_count(c['tokens_read'])} tokens read{part}, {_count(c['tokens_written'])} written" + (f", about {prices.shown(c['usd'])}" if c.get("usd") is not None else ""))


def _money(doc: dict) -> list[str]:
    """One line on the dollars: an estimate with the day of its prices, or why there is none."""
    p, x = doc.get("priced") or {}, doc["cost"].get("usd")
    if doc["cost"]["model_calls"] is None or not p:
        return []
    if x is None:
        return [f"- **In dollars:** not known: no price for {', '.join(p['without_a_price'])}. AIPERF_PRICES can name a file with it."]
    return [f"- **In dollars:** about {prices.shown(x)}, an estimate at {p['from']}. A subscription is not billed by the token."]


def markdown(doc: dict) -> str:
    v, used, held = doc["versions"], doc["used"], doc["held_up"]
    asked = [f"{a['agent']}" for a in used["agents"]]
    L = [f"# The story of: {doc['title']}", "", f"- **Result:** {result(doc)}.",
         f"- **Versions:** {v['checked']} checked, {v['kept']} kept, {v['dropped']} dropped.",
         f"- **Cost:** {_paid(doc['cost'])}." + (f" Model: {', '.join(doc['models'])}." if doc["models"] else ""), *_money(doc),
         f"- **What AIPERF used:** agents: {', '.join(dict.fromkeys(asked)) or 'none'}; skills opened: "
         + ("not known" if used["skills"] is None else ", ".join(used["skills"]) or "none") + f"; guides: {', '.join(used['guides']) or 'none'}.",
         f"- **Where it held the agent up:** perfctl sent it back {_n(held['sent_back_by_perfctl'], 'time')}, hooks blocked {_n(held['blocked_by_hooks'], 'call')} "
         f"and sent it back {_n(held['sent_back_by_hooks'], 'time')}.", ""]
    if doc["concerns"]:
        L += ["## Know this first", ""] + [f"- {c}" for c in doc["concerns"]] + [""]
    for i, s in enumerate(doc["steps"], 1):
        L += [f"## {i}. {s['name']}", ""] + [f"- {x}" for x in s["lines"]] + [f"- Cost: {_paid(s['cost'])}.", ""]
    L += ["## Where the time and the tokens went", "", "| Step | Work | In perfctl | Model calls | Tokens read | Tokens written | Dollars, about |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for i, s in enumerate(doc["steps"], 1):
        c, name = s["cost"], s["name"].split(":")[0]
        L.append(f"| {i}. {name} | {_span(c['seconds'])} | {_span(c['perfctl_seconds'])} | {'?' if c['model_calls'] is None else c['model_calls']} | {_count(c['tokens_read'])} | {_count(c['tokens_written'])} | {prices.shown(c.get('usd'))} |")
    L += ["", "Decisions and measurements are read from the record that only perfctl writes. Times, tokens, agents and skills are read from the log beside it "
          f"(`.perf/{sessionlog.LOG}`, `.perf/{sessionlog.USAGE}`) and from Claude Code's own session file; everything the session did between two steps counts, also work on something else. "
          "\"Tokens read\" counts the whole conversation again for every model call. AIPERF sends none of this anywhere.", ""]
    return redact.clean("\n".join(L))


def save(m: Mission) -> dict:
    """Write reports/story.md and story.json, and return the story."""
    doc = build(m)
    (m.root / "reports").mkdir(exist_ok=True)
    write_json(m.root / "reports" / "story.json", doc)
    (m.root / "reports" / "story.md").write_text(markdown(doc), encoding="utf-8")
    return doc


def after_turn(m: Mission) -> None:
    """At the end of a turn: count its tokens, and finish the story of a mission that was closed in it."""
    if sessionlog.off() or not (m.root / sessionlog.LOG).exists():
        return
    if m.exists() and m.status() in integrity.ENDED and (m.root / "reports" / "story.json").exists():
        save(m)
    else:
        sessionlog.collect(m)


# ------------------------------------------------------------------ many missions

def find(folders: list[Path]) -> list[Path]:
    """Every mission folder at or below these, with the finished missions kept in its history. Links are not followed."""
    out: list = []
    for top in folders:
        top = Path(top).resolve()
        top = top.parent if top.name == ".perf" else top
        for here, dirs, _ in os.walk(top):
            here = Path(here)
            if ".perf" in dirs:
                perf = here / ".perf"
                out += [*sorted(p for p in perf.glob("history/*") if p.is_dir()), perf]
            deep = len(here.relative_to(top).parts) >= DEPTH
            dirs[:] = [] if deep else sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
    return list(dict.fromkeys(out))


def across(folders: list[Path]) -> dict:
    """One row per mission and what needs a look. Reads only: these may be other people's projects."""
    rows, look, bare, unwanted = [], [], [], []
    for f in folders:
        if not Path(f).is_dir():
            look.append({"where": str(f), "why": ["there is no such folder"]})
    for perf in find([f for f in folders if Path(f).is_dir()]):
        m = Mission(perf)
        where = str(_project(m)) + (f" (earlier mission {perf.name})" if perf.parent.name == "history" else "")
        try:
            if not m.exists():
                d = without(m, write=False)
                if d:
                    (unwanted if d["status"] == "declined" else bare).append(dict(d, where=where))
                continue
            d = build(m, write=False)
        except Exception as e:  # noqa: BLE001  one unreadable mission must not hide the others
            look.append({"where": where, "why": [f"its record cannot be read: {e}"]})
            continue
        rows.append(dict({k: d[k] for k in ("title", "status", "mode", "created", "last_activity", "metric", "unit", "before", "after", "times_better", "versions", "models", "cost", "used", "held_up", "concerns")},
                         where=where, result=result(d)))
        why = [c for c in d["concerns"] if not c.startswith(("Tokens,", "The mission is still open"))]
        if why and not _unwanted(m.mission()):
            look.append({"where": where, "title": d["title"], "why": why})
    return {"schema": "aiperf.missions/1", "missions": sorted(rows, key=lambda r: str(r["created"]), reverse=True), "without_a_mission": bare, "declined": unwanted, "needs_a_look": look}


def table(doc: dict) -> str:
    rows = doc["missions"]
    cell = lambda x: str(x).replace("|", "/").replace("\n", " ")  # noqa: E731
    if rows:
        ended = sum(r["status"] in integrity.ENDED for r in rows)
        better = sum(bool(r["times_better"]) for r in rows)
        L = ["# Missions", "", f"{_n(len(rows), 'mission')}: {ended} closed, {len(rows) - ended} open; {better} with a version that was kept.", "",
             "| Started | Project | Goal | Result | Versions kept | State | Work | Tokens read | Tokens written | Dollars, about |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in rows:
            v, c = r["versions"], r["cost"]
            got = f"{r['times_better']:.3g} times better ({_fmt(r['before'], r['unit'])} to {_fmt(r['after'], r['unit'])})" if r["times_better"] else "not measured" if r["before"] is None else "no gain kept"
            L.append(f"| {_clock(sessionlog.epoch(r['created']))} | {cell(Path(r['where'].split(' (earlier')[0]).name)}{' (earlier)' if '(earlier' in r['where'] else ''} | {cell(r['title'])} | {got} | {v['kept']} of {v['checked']} | {r['status']} | "
                     f"{_span(c['seconds'])} | {_count(c['tokens_read'])} | {_count(c['tokens_written'])} | {prices.shown(c.get('usd'))} |")
        L += ["", f"Dollars are estimates at {prices.table()[1]}; a subscription is not billed by the token."] if any(r["cost"].get("usd") is not None for r in rows) else []
        n = len(rows)
        named = [x for r in rows for x in r["used"].get("named") or []]
        known = [r for r in rows if r["used"]["skills"] is not None]
        L += ["", "## How AIPERF was used", "", f"- An agent was called in {sum(bool(r['used']['agents']) for r in rows)} of {n}: {_tally(a['agent'] for r in rows for a in r['used']['agents'])}.",
              f"- perfctl named a specialist {_n(len(named), 'time')}, and the agent called it {_n(sum(x['called'] for x in named), 'time')}.",
              f"- A skill was opened in {sum(bool(r['used']['skills']) for r in known)} of {len(known)} where this is known: {_tally(s for r in known for s in r['used']['skills'])}.",
              f"- A guide was read or printed in {sum(bool(r['used']['guides']) for r in rows)} of {n}: {_tally(g for r in rows for g in r['used']['guides'])}.",
              f"- perfctl sent the agent back {_n(sum(r['held_up']['sent_back_by_perfctl'] for r in rows), 'time')}; hooks blocked {_n(sum(r['held_up']['blocked_by_hooks'] for r in rows), 'call')}."]
        often = _most_often(rows)
        L += ["", "## What sent the agent back most often", "", *often, "", "Each time costs a model call that reads the whole conversation again. `/perf-improve` can start from this list."] if often else []
    else:
        L = ["No mission was found below these folders."]
    if doc["without_a_mission"]:
        L += ["", "## Work without a record", "", "The agent worked here after /perf and opened no mission, so nothing was measured or judged:", ""]
        L += [f"- {x['where']}: {_n(x['commands_outside'], 'command')}" + (f", {_span(x['cost']['seconds'])}, {_count(x['cost']['tokens_read'])} tokens read, {_count(x['cost']['tokens_written'])} written" if x["models"] else ", cost not known") + "."
              for x in doc["without_a_mission"]]
    if doc["declined"]:
        L += ["", f"No record was wanted in: {', '.join(x['where'] for x in doc['declined'])}."]
    if doc["needs_a_look"]:
        L += ["", "## Needs a look", ""]
        for x in doc["needs_a_look"]:
            L += ["- " + (f"**{x['title']}** in " if x.get("title") else "") + f"{x['where']}:"] + [f"  - {w}" for w in x["why"]]
    return redact.clean("\n".join(L) + "\n")


def _tally(names) -> str:
    n: dict = {}
    for x in names:
        n[x] = n.get(x, 0) + 1
    return ", ".join(f"{k} ({v})" for k, v in sorted(n.items(), key=lambda x: (-x[1], x[0]))) or "none"
