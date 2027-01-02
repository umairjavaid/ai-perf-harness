"""The steps that every job goes through, and the state of each (D-040, docs/COMPONENTS.md).

Code decides a state from what was printed and done. Where only a person or Claude can know it, a line `name: ...` in Claude's own words counts, and a step that nobody did or explained is `missing`."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from . import flags, nudge, practices, proof, trace
from .redact import likely
from .state import Mission, append_jsonl, now_iso, read_json, read_jsonl, write_json

SCHEMA = "aiperf.steps/1"
NAMES = ("goal", "goodput", "baseline", "split", "ranking", "layers", "choice", "change", "check", "keep", "gains", "hardware", "sources", "record", "repeat", "next")
STATES = ("done", "stated", "not_applicable", "not_measured", "missing")
FIRST = ("goodput", "baseline", "split")  # asked for before the first change
LAST = ("goodput", "split", "keep", "hardware", "sources", "next")  # asked for when the turn ends, those of FIRST only if they were not asked before
ASK = {"goodput": f"the useful share of the time and what the rest waits for (a GPU: `python3 {nudge.PERFCTL} profile --device gpu -- <command>` takes a short profile, and `goodput <file>` reads a trace of the PyTorch profiler or Nsight Systems; not from nvidia-smi)", "baseline": "the number of now, from a command", "split": f"a measured split of the time into parts (a Python program: `python3 {nudge.PERFCTL} profile -- <command>`, with nothing to set up; another one: its own profiler or timers)",
       "layers": "which layers you looked at and which not (GPU, CPU, memory, storage, network, libraries, algorithm, scheduling)", "keep": "whether each change that did not help was taken back",
       "hardware": "the numbers that show why software was not enough", "sources": "the current source for what you said about a version, or why none was needed", "next": "what is left, largest first, and why you stop here"}
LINE = re.compile(rf"^[\s>*_`|#-]*({'|'.join(NAMES + practices.NAMES)})[\s*_`|]*(?::|\||\u2014|-\s)[\s*_`|]*(\S.*?)[\s|]*$", re.I | re.M)
NOT_HERE = re.compile(r"\b(?:does(?:n't| not) apply|not applicable|n/a|not needed|no need|none (?:was |were )?needed|not relevant)\b", re.I)
NOT_MEASURED = re.compile(r"\b(?:not (?:be )?measur\w*|(?:could|can)(?:not|n't| not)|unable|no (?:tool|profiler|counter|command|number)\w*|not available|not exposed|unmeasured)\b", re.I)


def lines(texts: list[str]) -> dict:
    """{step: Claude's last words on it}. Words that are too short, or the same for several steps, say nothing."""
    got: dict = {}
    for t in texts:
        for name, says in LINE.findall(t):
            got[name.lower()] = " ".join(says.split())[:600]
    plain = {k: re.sub(rf"\W+|\b{k}\b", " ", v.lower()).split() for k, v in got.items()}
    return {k: likely(v) for k, v in got.items() if len(plain[k]) >= 4 and sum(plain[k] == x for x in plain.values()) == 1}


def _told(d: Path, name: str) -> dict | None:
    says = (read_json(d / "lines.json") or {}).get(name)
    if not says:
        return None
    how = says.get("as") or ("not_applicable" if NOT_HERE.search(says["text"]) else "not_measured" if name in ("goodput", "baseline", "split", *practices.NAMES) and NOT_MEASURED.search(says["text"]) else "stated")
    return {"state": how, "by": says.get("by", "claude"), "reason": says["text"], **proof._figures(d, says["text"])}


def tell(d: Path, name: str, text: str, how: str | None, by: str) -> None:
    doc = read_json(d / "lines.json") or {}
    write_json(d / "lines.json", dict(doc, **{name: {"text": text, "by": by, **({"as": how} if how else {})}}))


def note_lines(d: Path, texts: list[str]) -> None:
    for k, v in lines(texts).items():
        if ((read_json(d / "lines.json") or {}).get(k) or {}).get("by") != "command":
            tell(d, k, v, None, "claude")


def candidates(d: Path, rows: list[dict], split: tuple | None = None) -> list[dict]:
    """The measured parts that no change went after yet, largest first, with the most that each can gain when its share is known."""
    todo = proof.changes(d, rows)
    words = "\n".join(x["text"] or "" for x in todo)
    got, by = proof._sized(rows, len(rows), max((x["row"] for x in todo), default=0))
    if not got:
        got, by = proof._sized(rows, len(rows), 0)
    if split:  # as it was before the first change
        got, by = split
    return [{"part": p["name"], "size": proof._size(p), "share_pct": round(p["share"], 2) if "share" in p else None, "at_most_times_better": round(1 / (1 - p["share"] / 100), 3) if 0 < p.get("share", 0) < 100 else None,
             "named_for_a_change": proof._named(p["name"], words), "printed_by": by[:3]} for p in got]


SHARE = re.compile(r"\d(?:\.\d+)?\s?(?:%|percent\b)", re.I)
GPU_SHARE = re.compile(r"gpu_(?:working|copy|idle)_share_pct$")  # what `perfctl profile --device gpu` and `perfctl goodput` print: the GPU's time, split


def _back_to(d, v: dict) -> int | None:
    """The earlier version with the same content of the changed files, when this change went back to one."""
    if not v.get("to") or not v.get("from") or v["to"][0] <= v["from"][0]:
        return None
    ours = trace._ours(d)
    of = lambda n: {f: x["sha"] for f, x in trace.version(d, n)["files"].items() if f in ours}  # noqa: E731
    return next((n for n in range(v["from"][0] - 1, -1, -1) if of(n) == of(v["to"][0])), None)


def _still_there(verdicts: list[dict], d=None) -> tuple[list, list, list]:
    """(changes that are not shown to help and still in place, numbers of those that the system took back itself, numbers of those that a later command undid)."""
    open_, itself, undone = [], [], []
    for v in sorted(verdicts, key=lambda x: x.get("iteration") or 0):
        did = str(v.get("change") or "")
        same = _back_to(d, v) if d is not None else None
        if same is not None:
            back = [x for x in open_ if (x.get("to") or [0])[0] > same]
            undone += [str(x.get("iteration")) for x in back]
            open_ = [x for x in open_ if x not in back]
        elif proof.UNDOES.search(did):
            back = _undoes(did, open_)
            undone += [str(x.get("iteration")) for x in back]
            open_ = [x for x in open_ if x not in back]
        elif v.get("taken_back"):
            itself.append(str(v.get("iteration")))
        elif v.get("verdict") != "accept":
            open_.append(v)
    return open_, itself, undone


PLAIN = {"all", "everything", "config", "configuration", "setting", "settings", "default", "defaults", "last", "previous", "change", "changes", "version", "to", "the", "it", "now", "force", "yes", "y", "f", "set", "apply", "and", "rollout"}


def _undoes(did: str, open_: list) -> list:
    """The open changes that this command takes back: those that name what it names, all of them for `reset` or `undo all`, or the last one when it names nothing."""
    hit = proof.UNDOES.search(did)
    words = lambda x: {w for w in re.findall(r"[a-z\d]+", x.lower()) if not w.isdigit()}  # noqa: E731
    named = words(did[hit.end():]) - PLAIN
    if not named:
        return open_[:] if re.search(r"\b(?:all|everything|reset)\b", did, re.I) else open_[-1:]
    return [x for x in open_ if named & words(re.sub(r"^\S+", "", str(x.get("change") or "")))]


def evaluate(m: Mission, session: str | None = None) -> dict:
    """The states now. Reads only."""
    raw, d = m.raw(), trace.top(m) / str(m.raw().get("trace") or "none")
    if not d.is_dir():
        return {"schema": SCHEMA, "steps": [], "note": "this mission was not opened with /perf, so its steps are in its ledger: see `perfctl next` and `perfctl report`"}
    rows, slo = proof.without_the_whole(m, d, trace.rows(d)), raw.get("slo") or {}
    todo = proof.changes(d, rows)
    metric, first = slo.get("outcome_metric"), todo[0]["row"] if todo else len(rows)
    verdicts = [read_json(p) or {} for p in sorted((m.root / "verdicts").glob("[0-9]*.json"))]
    out: dict = {}

    def put(name: str, state: str, reason: str | None = None, by: str = "code", **evidence) -> None:
        out[name] = {"step": name, "state": state, "by": by, **({"reason": reason} if reason else {}), **({"evidence": evidence} if evidence else {})}

    def else_told(name: str, why: str) -> None:
        got = _told(d, name)
        put(name, **got) if got else put(name, "missing", why)

    if not metric and trace._program(d) and (own_ := trace.per_run(m, d, trace.command(d)[0])):  # `finish` was asked for and has not run: the benchmark's own time is the number, not the time of the whole call
        metric = own_[0]
    name_known = metric and (trace.course(m, session) or m.baseline())
    put("goal", "done", metric=metric, direction=slo.get("direction"), target=None if slo.get("nobody_named_a_number") else slo.get("target"), user_wrote=slo.get("user_wrote")) if name_known else else_told("goal", "AIPERF recognised no printed number that the goal names")
    good = proof._goodput(rows)
    put("goodput", "done", numbers=good) if not good.startswith("**not") else else_told("goodput", good.replace("**", ""))
    before = [r for r in rows[:first] if not r.get("change")]
    own = next((r for r in rows if r.get("change")), {}).get("pairs")
    timed = (trace._program(d) or slo.get("nobody_named_a_number") and not any(r.get("change") for r in rows)) and trace.command(d)[0] and any("ms" in r and r["version"] == 0 for r in before)
    base = m.baseline()
    start = proof._start(d, metric)
    if any(metric in (r.get("values") or {}) for r in before) or own or timed or start and start[2] == "user":
        history = read_jsonl(m.baselines_history_path) if m.baselines_history_path.is_file() else []
        history = [h for h in history if h.get("metric") in (None, metric)] or history
        if not history and not base:  # nothing was compared yet: what was printed or timed first
            first_ = next((r["values"][metric]["value"] for r in before if metric in (r.get("values") or {})), None)
            took = trace._program(d) and next((r["ms"] / 1000 for r in before if "ms" in r and r["key"] == trace.command(d)[0]), None)
            metric, base = (metric, {"median": first_}) if first_ is not None else (metric or trace.WALL, {"median": took}) if took and metric in (None, trace.WALL) else (metric, None)
        put("baseline", "done", metric=metric, value=(raw["final_check"]["original"] if raw.get("final_check") and raw.get("trace") else (history or [base or {}])[0].get("median")) if not start or start[3] is None else f"{start[3]:.5g} (in seconds, or as a rate; near what the user named)", runs=len((history or [{}])[0].get("values") or []) or (start or (0, None))[1], measured_with=(raw.get("started_with") or {}).get("command") if raw.get("final_check") and raw.get("trace") and (raw.get("started_with") or {}).get("command") else (start or [(raw.get("started_with") or {}).get("command") or trace.command(d)[0]])[0])
    else:
        else_told("baseline", "AIPERF recognised no measurement of the number before the first change" + ("; what the user said about it is no measurement" if re.search(r"\d", str(raw.get("goal_in_the_users_words") or "")) else ""))
    got, by = proof._sized(rows, first, 0)
    if any(proof.says_larger(got, x["text"]) for x in todo[:1]):
        got, by = [], []
    of_the_gpu = any(GPU_SHARE.match(k) for r in rows[:first] for k in r.get("values") or {})
    if len(got) > 1 or got and (proof.CODE.search(got[0]["name"]) or of_the_gpu):  # a profile may show one function alone, and the GPU's time may be one kernel
        put("split", "done", parts=[{"part": p["name"], "size": proof._size(p)} for p in got[:10]], printed_by=by[:4], **({"written_during_the_job": mine} if (mine := [x for c in by if (x := proof.written_here(d, c))]) else {}))
        put("ranking", "done", largest=got[0]["name"], candidates=candidates(d, rows, (got, by))[:10])
    elif todo and not _told(d, "split") and (said := next((x["text"] for x in todo if x["text"] and SHARE.search(x["text"])), None)):
        put("split", "stated", "no command printed it. In the reason for a change: " + " ".join(said.split())[:400], by="claude", **proof._figures(d, said))
        put("ranking", "stated", "by the same words; code could not compare it with a measurement", by="claude")
    else:
        else_told("split", "AIPERF recognised no sizes of parts in what was printed before the first change")
        same = out["split"]["state"]
        if same == "stated" and any(x["text"] for x in todo):
            put("ranking", "stated", "in the agent's words for the split and the changes; code could not compare it with a measurement", by="claude")
        else:
            put("ranking", "missing" if same in ("missing", "stated") else same, "AIPERF recognised no measured split to rank" if same in ("missing", "stated") else "no split: " + out["split"]["reason"])
    told = _told(d, "layers")
    by_name = proof._layers(d, rows)
    put("layers", **told, evidence_by_name=by_name) if told else put("layers", "missing", "nothing was measured or named", found_by_name=by_name) if by_name.startswith("numbers or commands about: none. Only named in a reason: none") else put("layers", "done", how=by_name)
    if not todo:
        for k in ("choice", "change", "check", "keep", "gains", "hardware"):
            put(k, "not_applicable", "nothing was changed")
    else:
        silent = [n for n, x in enumerate(todo, 1) if not x["text"] and not x.get("new")]
        put("choice", "missing" if silent else "done", f"no reason before change {', '.join(map(str, silent))}" if silent else None, reasons=len(todo) - len(silent), changes=len(todo))
        put("change", "done", changes=[x["what"][:300] for x in todo])
        if verdicts:
            open_ = [v for v in verdicts if v.get("verdict") == "void"]
            judged = [{"n": v.get("iteration"), "verdict": v.get("verdict"), "before": ((v.get("outcome") or {}).get("before") or {}).get("median"), "after": ((v.get("outcome") or {}).get("after") or {}).get("median")} for v in verdicts]
            noise, same, _ = proof.sure(m, d)
            put("check", "not_measured" if open_ else "done", "; ".join(f"change {v.get('iteration')}: {v.get('reason')}" for v in open_)[:600] or None, verdicts=judged, varies=noise, results_the_same=same)
        else:
            put("check", "missing", "no change was compared yet")
        bad, itself, undone = _still_there(verdicts, d)
        by_code = trace._program(d) and bool(verdicts) and not any(v.get("trace") for v in verdicts)
        if verdicts and (not bad or by_code):
            helped = [str(v.get("iteration")) for v in verdicts if v.get("verdict") == "accept"]
            says = [f"change {', '.join(helped)} helped and was kept"] * bool(helped) + [f"the system took change {', '.join(itself)} back itself"] * bool(itself) + [f"a later command undid change {', '.join(undone)}, by its name"] * bool(undone)
            put("keep", "done", how="perfctl put the best version in place" if by_code else "; ".join(says) or "nothing had to be taken back")
        else:
            else_told("keep", f"not shown to be taken back: change {', '.join(str(v.get('iteration')) for v in bad)}" if bad else "no change was compared yet")
            if bad and out["keep"]["state"] == "missing" and trace._program(d) and all(v.get("verdict") == "void" for v in bad):
                put("keep", "not_measured", f"change {', '.join(str(v.get('iteration')) for v in bad)} was not measured on its own, so nobody knows whether it helped")
            if bad and out["keep"]["state"] == "stated":
                out["keep"]["evidence"] = {"not_seen": f"no command that takes back change {', '.join(str(v.get('iteration')) for v in bad)} was seen"}
        led = m.ledger()
        put("gains", "done", each_pct=[r["gain_pct"] for r in led if r["verdict"] == "accept"], times_better=trace.gain(m) if not by_code else (raw.get("final_check") or {}).get("times_better"), measured="as the commands printed it" if not by_code else "the original and the best version ran in turn, under the same limits") if led else put("gains", "missing" if not verdicts else "not_measured", "no change has a before and an after")
        doubt = trace.disagrees(m, d, (raw.get("final_check") or {}).get("times_better"), (raw.get("started_with") or {}).get("command")) if by_code else None
        if by_code and (doubt := doubt or read_json(d / "start-doubt.json") or trace.uneven(m)):
            out["gains"].update(reason=doubt, **({"state": "not_measured"} if "do not take either" in doubt or not out["gains"].get("evidence", {}).get("times_better") else {}))
        hard = [n for n, x in enumerate(todo, 1) if proof.MORE_HARDWARE.search(re.sub(r"[_-]", " ", x["what"]))]
        else_told("hardware", f"change {', '.join(map(str, hard))} adds hardware by its name, and nobody said why software was not enough") if hard else put("hardware", "done", how="no change adds hardware, by their names")
    seen, words = read_json(d / "sources.json") or [], str(read_json(d / "last-words.json") or "")
    claim = proof.needs_a_source(d, words)
    if seen or claim or _told(d, "sources"):
        put("sources", "done", opened=seen) if seen else else_told("sources", f"no page was opened for what the agent said about a version: {claim}")
    else:
        put("sources", "not_applicable", "no page was opened, and AIPERF recognised no sentence of the agent about what a version does")
    lost = read_jsonl(d / "trouble.jsonl") if (d / "trouble.jsonl").is_file() else []
    put("record", "missing" if lost else "done", f"AIPERF could not write down everything: {lost[-1]['where']}: {lost[-1]['what']}"[:400] if lost else None, report=str(m.root / "reports" / "report.md"), log=str(d / "log.jsonl"))
    again, needs = proof.again(m, d, rows)
    put("repeat", "done", steps=len(again), needs=needs) if again else put("repeat", "not_applicable", "no command measured or changed something")
    end = trace.course(m, session)
    met = slo.get("target") is not None and end and (end[-1] >= slo["target"] if slo.get("direction") == "higher" else end[-1] <= slo["target"])
    left = proof.what_is_left(words)
    if met and not trace._program(d):
        put("next", "done", stop="target_met")
    elif left and not _told(d, "next"):
        put("next", "stated", left, "claude", **proof._figures(d, left))
    else:
        else_told("next", "AIPERF recognised no sentence that says what is left and why the work stops")
    more = {"practices": practices.evaluate(m, d, rows, lambda name: _told(d, name))} if flags.on("practices") else {}
    plain = not practices.accelerated(d)
    return {"schema": SCHEMA, "mission": raw.get("title"), "status": m.status(), "closed": (d / "closed.json").exists(), "steps": [out[k] for k in NAMES], "missing": [k for k in NAMES if out[k]["state"] == "missing"], **more, **({"plain": True} if plain else {})}


def write(m: Mission, session: str | None = None) -> dict:
    """Store the states, one line for each that changed, and hand those lines on."""
    now = evaluate(m, session)
    if not now["steps"]:
        return now
    was = {x["step"]: x for x in (read_json(m.root / "steps.json") or {}).get("steps") or []} if (read_json(m.root / "steps.json") or {}).get("trace") == m.raw().get("trace") else {}
    n = len(read_jsonl(m.root / "steps.jsonl")) if (m.root / "steps.jsonl").is_file() else 0
    for x in now["steps"]:
        if was.get(x["step"]) != x:
            n += 1
            row = {"id": n, "at": now_iso(), "trace": m.raw().get("trace"), **x}
            append_jsonl(m.root / "steps.jsonl", row)
            _hand_on(row, m)
    now = dict(now, trace=m.raw().get("trace"))
    write_json(m.root / "steps.json", now)
    return now


def _hand_on(row: dict, m: Mission) -> None:
    """Give the line to the program that AIPERF_ON_STEP names. Only the environment can name it, never a file of the project. It cannot hold the work up."""
    import json
    import shlex
    cmd = os.environ.get("AIPERF_ON_STEP")
    if cmd:
        try:
            subprocess.run(shlex.split(cmd), input=json.dumps(row) + "\n", text=True, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=m.root.parent)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass


def lacking(m: Mission, names: tuple, session: str | None = None) -> list[str]:
    return [x["step"] for x in evaluate(m, session)["steps"] if x["step"] in names and x["state"] == "missing"]


ASK_PLAIN = {"goodput": "the useful share of the time and what the rest waits for (from a profile or from timers around the phases)"}


def request(names: list[str], plain: bool = False) -> str:
    """The question for what is missing. `plain`: an ordinary program, which is asked nothing about GPUs."""
    return "; ".join(f"`{k}:` {(ASK_PLAIN.get(k) if plain else None) or ASK.get(k) or practices.ASK[k]}" for k in names)


def following(m: Mission) -> dict:
    """The next step of a job that /perf opened, or the reason to stop, for a person or a program."""
    d = trace.top(m) / str(m.raw().get("trace") or "none")
    if (m.root / nudge.DECLINED).exists():
        return {"action": "stop", "code": "declined", "why": "the user wanted no record"}
    if (d / "closed.json").exists():
        return {"action": "stop", "code": "closed", "why": str(m.raw().get("stopped_because") or "the record is closed"), "report": str(m.root / "reports" / "report.md")}
    from . import stoprules
    spent = next((f for f in stoprules.evaluate(m)["fired"] if f["rule"] == "budget_spent"), None)
    if spent:
        return {"action": "stop", "code": "budget_spent", "why": spent["detail"]}
    now = {x["step"]: x for x in evaluate(m)["steps"]}
    if (now["next"].get("evidence") or {}).get("stop") == "target_met":
        return {"action": "stop", "code": "target_met", "why": "the last printed number meets the user's target", "missing": [k for k, x in now.items() if x["state"] == "missing"]}
    rows = proof.without_the_whole(m, d, trace.rows(d))
    changed = now["change"]["state"] == "done"
    for k in ("baseline", "goodput", "split") if not changed else ():
        if now[k]["state"] == "missing":
            return {"action": k, "why": now[k]["reason"], "do": ASK[k]}
    if changed and trace._program(d):
        return {"action": "check", "why": "the program was changed and not compared yet", "do": "perfctl finish"}
    last = next((i for i in range(len(rows) - 1, -1, -1) if rows[i].get("change")), None)
    if last is not None and not rows[last].get("pairs") and not any((r.get("values") or {}).get(now["goal"].get("evidence", {}).get("metric")) for r in rows[last + 1:]):
        return {"action": "check", "why": "nothing was measured after the last change", "do": "run the same measurement again"}
    left = [c for c in candidates(d, rows) if not c["named_for_a_change"]]
    if left:
        return {"action": "choice", "why": f"{left[0]['part']} is the largest measured part that no change went after ({left[0]['size']})", "candidates": left[:10]}
    return {"action": "stop", "code": "nothing_left", "why": "every measured part was named for a change, or no part was measured", "missing": [k for k, x in now.items() if x["state"] == "missing"]}


def table(doc: dict) -> list[str]:
    L = ["## The steps of this job", "", "| Step | State | Said by | Why, or what shows it |", "| --- | --- | --- | --- |"]
    for x in doc["steps"]:
        ev = x.get("evidence") or {}
        shown = x.get("reason") or ev.get("numbers") or ev.get("how") or "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in ev.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool))
        shown = "; ".join(f"{p['part']} {p['size']}" for p in ev["parts"][:5]) if ev.get("parts") else "; ".join(proof.short(c, 120) for c in ev["changes"][:5]) if isinstance(ev.get("changes"), list) else shown
        shown += f" ({ev['not_seen']})" if ev.get("not_seen") else ""
        loose = (ev.get("figures") or {}).get("not_measured")
        shown = proof._cell(shown, 280 if loose else 400) + (f" **Not backed by a measurement: {', '.join(loose[:6])}**" if loose else "")
        L.append(f"| {x['step']} | {'**missing**' if x['state'] == 'missing' else x['state'].replace('_', ' ')} | {x['by']} | {shown} |")
    return L + [""]
