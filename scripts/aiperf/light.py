"""The light route: one agent works freely on one machine, and the engine only measures, compares and keeps the best version.

There are no contracts, hand-offs or separate roles. What stays: a goal the user confirms once, the resource guard and the
live-change gates, the same recipe before and after, the same-answer check, and a verdict on record for every version tried.
A version is kept when it is faster beyond noise and its answer still matches the ORIGINAL program's, so small
tolerated differences cannot add up over several changes. A version that fails is copied, and the best one is put back.

Claude chooses what to try and how often. Every version leaves a record: the part and its measured time, what was changed and why,
the runs before and after, the same-answer check and the decision. Where Claude would stop, `perfctl left` takes the parts that
are left with their times, and `close` waits until each big one was tried or has a measured reason to stay.

Iteration N compares `snapshots/NNN-before` (the best version so far) with `NNN-after` (the version tried).
"""
from __future__ import annotations

import datetime as _dt
import re

from . import hwprobe, snapshot, stats
from . import verdict as V
from .state import Mission, append_jsonl, now_iso, read_json, read_jsonl, write_json

MIN_TRIALS, MAX_TRIALS = 3, 5
QUIET_PCT = 2.0      # with MIN_TRIALS runs this close together, more of them say nothing new
CLEAR_GAIN_PCT = 20  # from here a gain may be judged against the earlier runs; below it the two versions run in turn
FRESH_MINUTES = 60   # how long earlier runs stand for the machine as it is now
NOISY_ROUNDS = 5     # rounds in turn when the spread between runs is larger than the gain
STALLED = 3          # versions in a row that were not kept

BIG_PART = 0.10      # a leftover part of this share is worth an attempt, and so is time nobody can name
SMALL_GAIN_PCT = 5   # a kept version of the second pass that won less than this ends it
MOST_REFUSALS = 2    # how often one mission's `close` may send Claude back

WHERE = "`perfctl where` profiles when your own timings do not show it"
SECOND = ("When you see nothing more to fix, start the second pass: time every part of the best version and run "
          "`perfctl left \"<part>=<seconds>\" ...`")
PART = '--part "<part>=<seconds you measured>"'
TRY = ("An attempt that ends in an error was not measured: repair it. One run cannot show that a gain is lost in noise: `perfctl check` "
       "decides")
ASK = ("For each: is it needed at all, done more than once, could it run at the same time as another part, produce its result straight in the form "
       "the next part needs, or work in batches; is it on the right device; what would it cost at the speed of the hardware? Preparation, setup and "
       "conversion count too: that a step has to stay does not mean it cannot be faster. Then `perfctl check \"<what and why>\" --part \"<part>, <part>\"`")


def on(m: Mission) -> bool:
    return (read_json(m.mission_path, {}) or {}).get("mode") == "light"


def enough(values: list) -> bool:
    return len(values) >= MAX_TRIALS or len(values) >= MIN_TRIALS and stats.noise_pct(values) <= QUIET_PCT


def edits(m: Mission) -> dict:
    """What differs from the best version: {path: added|removed|modified}."""
    n = m.next_iteration()
    if not m.baseline() or not snapshot.manifest(m, n, "before"):
        return {}
    return snapshot.changed(m, n, snapshot.scan(m, n, keep=False))


def closed(m: Mission) -> str | None:
    """Why the project may not change yet, or None. After the first measurement edits are free."""
    if m.baseline():
        return None
    return ("the program has not been measured yet, so there would be nothing to compare with. Run `perfctl measure` first; after that you may "
            "edit freely. Benchmark scripts go in `.perf/bench/`")


def fresh(run: dict, base: dict) -> bool:
    """Do the best version's runs still speak for this machine: the same boot, and not long ago?"""
    try:
        age = _dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(run["captured_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return bool(base.get("boot_id")) and base["boot_id"] == hwprobe.boot_id() and age < _dt.timedelta(minutes=FRESH_MINUTES)


def beyond_noise(o: dict, before: list, after: list, lower: bool) -> bool:
    """A gain above the noise bar, or a program that times unevenly while every new run beats every old one.

    With 8 runs in all, equal versions fall apart like that by chance less than once in 50 times."""
    apart = max(after) < min(before) if lower else min(after) > max(before)
    return o["moved"] or (apart and o["gain_pct"] >= CLEAR_GAIN_PCT and min(len(before), len(after)) >= MIN_TRIALS
                          and len(before) + len(after) >= MIN_TRIALS + MAX_TRIALS)


def rounds_needed(o: dict) -> int:
    return MIN_TRIALS if o["gain_pct"] > o["bar_pct"] else NOISY_ROUNDS


def judge(before: dict, after: dict, th: dict, direction: str, guards: list, output: dict | None, is_fresh: bool = True,
          turns: bool = True) -> dict:
    """accept, reject, or `turns`: too close, or too long ago, to tell without running both versions in turn.

    `turns` is False when the versions cannot be swapped; then only a clear gain counts.
    """
    o = V._outcome({"outcome_metric": {"direction": direction}}, before, after, th)
    held = V._guards({"guards": guards}, before, after) + ([output] if output else [])
    res = {"outcome": o, "guards": held, "flags": []}
    broken = [g for g in held if not g["held"]]
    if broken:
        return dict(res, verdict="reject", reason="the result is not the same any more: " + "; ".join(f"{g['name']}: {g['check']}" for g in broken))
    b, a = before["outcome"]["values"], after["outcome"]["values"]
    if min(len(b), len(a)) < MIN_TRIALS:
        return dict(res, verdict="void", reason=f"each version needs at least {MIN_TRIALS} timed runs")
    if after.get("rounds"):
        if beyond_noise(o, b, a, direction == "lower"):
            return dict(res, verdict="accept", reason="faster in every round, beyond noise")
        return dict(res, verdict="reject", reason="not faster beyond noise when both versions ran in turn")
    lower = direction == "lower"
    apart = max(a) < min(b) if lower else min(a) > max(b)
    if is_fresh and beyond_noise(o, b, a, lower) and o["gain_pct"] >= CLEAR_GAIN_PCT and apart:
        return dict(res, verdict="accept", reason="clearly faster than the best version so far")
    if is_fresh and o["gain_pct"] < -o["bar_pct"]:
        return dict(res, verdict="reject", reason="slower than the best version so far")
    if turns:
        return dict(res, verdict="turns", reason="too close to call from separate runs")
    return dict(res, verdict="reject", reason=f"not clearly faster, and the two versions could not be run in turn: a gain under {CLEAR_GAIN_PCT}% "
                                              "cannot be told from drift that way")


def record(m: Mission, n: int, change: str, parts: dict, keep: list, files: dict, res: dict, before: dict, after: dict, before_path: str,
           after_path: str) -> dict:
    """The verdict file and ledger row, in the form the other modes use; an accept moves the baseline."""
    slo, base = m.mission().get("slo") or {}, m.baseline()
    d, o = slo.get("direction", "lower"), res["outcome"]
    hours = round(sum(float(r.get("gpu_hours") or 0) for r in ((before, after) if after.get("rounds") else (after,))), 4)
    was = m.baseline()["median"]
    res = dict(res, light=True, iteration=n, change=change, files=files, work_kept=keep,
               measured=[{"part": k, "share": round(v, 4), **({"time": round(v * was, 4)} if d == "lower" else {})} for k, v in parts.items()], judged_at=now_iso(), before_run=before_path, after_run=after_path, traced=True)
    write_json(m.verdict_path(n), res)
    if res["verdict"] == "void":
        append_jsonl(m.voids_path, {"iteration": n, "reason": res["reason"], "at": now_iso(), "gpu_hours": hours})
        return res
    part = ", ".join(parts)
    key = re.sub(r"[^a-z0-9]+", "-", change.lower()).strip("-")[:60] or f"version-{n}"
    append_jsonl(m.tried_path, {"iteration": n, "change_key": key, "bottleneck": part, "verdict": res["verdict"], "flags": [],
                                "context_hash": m.context_hash(), "context": m.context(), "at": now_iso()})
    if res["verdict"] == "accept":
        base = {**base, "values": after["outcome"]["values"], "median": o["after"]["median"], "noise_pct": o["after"]["noise_pct"], "source_run": after_path,
                "iteration": n, "boot_id": hwprobe.boot_id(), "set_at": now_iso(), "reason": "faster version kept", "guards": after.get("guards") or {}}
        write_json(m.baseline_path, base)
        append_jsonl(m.baselines_history_path, base)
    gap = None if slo.get("target") is None else round(stats.gain_pct(base["median"], slo["target"], d), 3)
    append_jsonl(m.ledger_path, {
        "iteration": n, "bottleneck": part, "regime": None, "share": round(min(1.0, sum(parts.values())), 4), "change": change, "change_key": key, "owner_agent": "main",
        "before": o["before"]["median"], "after": o["after"]["median"], "gain_pct": round(o["gain_pct"], 3), "verdict": res["verdict"], "flags": [],
        "predicted_mid_pct": None, "baseline_after": base["median"], "remaining_gap_pct": gap, "gpu_hours": hours, "at": now_iso()})
    return res


def times(first: float, now: float, direction: str) -> float | None:
    a, b = (first, now) if direction == "lower" else (now, first)
    return round(a / b, 2) if b else None


def progress(m: Mission) -> dict:
    """Where the mission stands: the original, the best version and how many times faster it is."""
    base, slo = m.baseline(), m.mission().get("slo") or {}
    if not base:
        return {}
    first = read_jsonl(m.baselines_history_path)[0]["median"]
    d = slo.get("direction", "lower")
    met = slo.get("target") is not None and (base["median"] <= slo["target"] if d == "lower" else base["median"] >= slo["target"])
    return {"original": first, "best": base["median"], "unit": base.get("unit"), "times_better": times(first, base["median"], d), "target": slo.get("target"),
            "target_met": met}


def misses(m: Mission) -> int:
    """Versions in a row, up to now, that were not kept."""
    k = 0
    for r in reversed(m.ledger()):
        if r["verdict"] == "accept":
            break
        k += 1
    return k


def spent(m: Mission) -> bool:
    most = (m.mission().get("budget") or {}).get("max_iterations")
    return bool(most) and len(m.ledger()) >= int(most)


def leftovers(m: Mission) -> dict | None:
    """The parts of the best version as Claude timed them, or None when there is no list for this version."""
    doc = read_json(m.root / "left.json")
    return doc if doc and doc["version"] == (m.baseline() or {}).get("iteration") else None


def parse_parts(items: list, base: dict, known: dict | None = None) -> dict:
    """{part: share of the best version's time} from "score=1.1" or "score=40%"; a part of the current list needs no number."""
    out, unit = {}, base.get("unit") or "the unit of the metric"
    for p in items:
        name, eq, t = p.rpartition("=")
        name, t = name.strip(), t.strip()
        if not eq and t in (known or {}):
            out[t] = known[t]
            continue
        try:
            share = float(t[:-1]) / 100 if t.endswith("%") else float(re.sub(r"\s*s$", "", t)) / base["median"]
        except ValueError:
            share = -1.0
        if not name or share < 0:
            raise ValueError(f"{p.strip()!r}: write <part>=<time in {unit} that you measured>, or <part>=<percent>%")
        if not t.endswith("%") and base["direction"] != "lower":
            raise ValueError(f"{p.strip()!r}: this metric is not a time, so give the share of the time: \"decode=40%\"")
        out[name] = share
    return out


ELSEWHERE = re.compile(r"\b(docker|podman|nerdctl|kubectl)\b")


def _command_texts(recipe: dict, root) -> tuple[list, bool]:
    """The command and the text of the scripts it names, without comments; and whether it starts a compiled program directly."""
    from pathlib import Path
    cmd = [str(t) for t in recipe.get("command") or []]
    texts, compiled = [" ".join(cmd)], False
    for i, t in enumerate(cmd):
        p = Path(root) / t
        try:
            if p.is_file() and p.stat().st_size < 200_000:
                head = p.read_bytes()
                compiled = compiled or (head[:4] == b"\x7fELF" and i == 0)
                if p.suffix in (".sh", ".py", "") and b"\0" not in head:
                    texts.append("\n".join(x for x in head.decode(errors="replace").splitlines() if not x.lstrip().startswith("#")))
        except OSError:
            pass
    return texts, compiled


CPUS = re.compile(r"--cpus[\"',=\s]+([\d.]+)|\bcpus:\s*[\"']?([\d.]+)")


def cpu_limit(recipe: dict, root, inv: dict) -> str | None:
    """A limit on CPUs that libraries do not see: they start one thread per core of the machine. None when there is no limit."""
    import os
    from pathlib import Path
    texts, _ = _command_texts(recipe, root)
    box = any(ELSEWHERE.search(t) for t in texts)
    if box:
        for p in [*Path(root).glob("*compose*.y*ml")]:
            try:
                texts.append(p.read_text(errors="replace"))
            except OSError:
                pass
    found = [float(a or b) for t in texts for a, b in CPUS.findall(t) if (a or b).strip(".")]
    own = ((inv.get("host") or {}).get("cgroup_limits") or {}).get("cpu_quota_cores")
    limit, cores = min(found + ([own] if own else []), default=None), os.cpu_count() or 1
    todo = "compare the threads that the program and its libraries start (OpenMP, OpenBLAS, MKL, worker pools) with that limit, and time it with threads equal to it"
    if limit is not None and limit < cores:
        return f"the program may use {limit:g} of {cores} cores, but libraries see all {cores}: {todo}"
    if box and limit is None:
        return f"the program runs in a container. Read its CPU limit inside it (/sys/fs/cgroup/cpu.max): if there is one, {todo}"
    return None


def out_of_reach(recipe: dict, root) -> str | None:
    """Why a Python profiler started here would not see the program that does the work, or None."""
    texts, compiled = _command_texts(recipe, root)
    if compiled:
        return "it is a compiled program"
    mm = next((ELSEWHERE.search(t) for t in texts if ELSEWHERE.search(t)), None)
    return f"it runs in a container (through {mm.group(1)}), and here is only the client that waits for it" if mm else None


def earlier(m: Mission, most: int = 8) -> list[str]:
    """What earlier missions in this project tried, newest first: a line for each version."""
    rows = []
    for d in sorted((m.root / "history").glob("[0-9]*"), reverse=True):
        for r in reversed(read_jsonl(d / "ledger.jsonl")):
            rows.append(f"{'kept' if r['verdict'] == 'accept' else 'dropped'} ({r['gain_pct']:+.0f}%, {r['bottleneck']}): {r['change']}")
    return rows[:most]


def note_leftovers(m: Mission, parts: dict, whys: dict) -> dict:
    """Store the list. A reason given for a part before stays, unless the part is named again with a new one."""
    old = {p["name"]: p.get("why") for p in (read_json(m.root / "left.json") or {}).get("parts") or []}
    rows = [{"name": k, "share": round(v, 4), "why": whys.get(k) or old.get(k)} for k, v in sorted(parts.items(), key=lambda kv: -kv[1])]
    doc = {"version": m.baseline()["iteration"], "parts": rows, "unexplained": round(max(0.0, 1 - sum(parts.values())), 4), "at": now_iso()}
    write_json(m.root / "left.json", doc)
    return doc


def _tried(m: Mission) -> set:
    """Parts named in a version that was measured and was not faster. A crash or a wrong answer needs a repair, so it does not count."""
    def same_answer(n: int) -> bool:
        return all(g["held"] for g in (read_json(m.verdict_path(n)) or {}).get("guards") or [])
    return {p.strip().lower() for r in m.ledger() if r["verdict"] == "reject" and same_answer(r["iteration"]) for p in str(r["bottleneck"]).split(",")}


def open_parts(m: Mission, doc: dict) -> list[dict]:
    tried = _tried(m)
    attempted = tried | {p.strip().lower() for r in m.ledger() if r["verdict"] == "accept" for p in str(r["bottleneck"]).split(",")}
    largest = doc["parts"][0]["name"]
    explained = lambda p: p["why"] and (p["name"] != largest or p["name"].lower() in attempted)  # noqa: E731
    return [p for p in doc["parts"] if p["share"] >= BIG_PART and not explained(p) and p["name"].lower() not in tried]


def unfinished(m: Mission) -> str | None:
    """What the second pass still asks for, or None when the mission may end.

    It ends when every big part was tried or has a reason, when versions stop being kept, when a gain of the pass was small,
    or when the budget is spent."""
    led = m.ledger()
    if spent(m):
        return None
    seen = (m.root / "left.json").exists()
    if seen and (misses(m) >= STALLED or (led and led[-1]["verdict"] == "accept" and led[-1]["gain_pct"] < SMALL_GAIN_PCT)):
        return None
    doc = leftovers(m)
    if not doc:
        return ("a new best version is in place, so its parts have changed: time them and run `perfctl left` again" if seen else
                "the second pass has not been made. Time every part of the best version and run `perfctl left \"<part>=<seconds>\" ...`")
    if doc["unexplained"] > BIG_PART:
        return f"{doc['unexplained']:.0%} of the time has no name yet. Find it ({WHERE}) and run `perfctl left` with all parts"
    todo = open_parts(m, doc)
    if todo:
        return ("not tried yet: " + ", ".join(f"{p['name']} ({p['share']:.0%})" for p in todo) + f". {ASK}. {TRY}. For a part that cannot get "
                "faster: `perfctl left --why \"<part>=<what you measured that shows it>\"`. A part is at its limit only when its rate is near what this "
                "hardware is known to reach, or when changing what could move it (threads against the CPU limit, block or batch size, library, build) "
                "gained nothing. The largest part needs an attempt all the same")
    return None


def advise(m: Mission) -> dict:
    """The next step, from the files on disk."""
    if not m.baseline():
        return {"action": "baseline", "why": "nothing has been measured yet: run `perfctl measure`"}
    changed = edits(m)
    if changed:
        return {"action": "check", "why": f"{', '.join(list(changed)[:5])} changed since the best version: run `perfctl check \"<what you changed>\"`, "
                                          "or `perfctl use best` to drop the change"}
    led = m.ledger()
    todo = unfinished(m)
    if not todo:
        return {"action": "close", "why": "the second pass is done. Run `perfctl close`"}
    if (m.root / "left.json").exists():
        return {"action": "change", "why": todo}
    if not led:
        return {"action": "change", "why": f"measured. Work as you would without the harness: change whatever is worth it, then `perfctl check \"<what you changed>\"`. {WHERE}"}
    k = misses(m)
    if k:
        return {"action": "change", "why": f"not kept, so the best version is back in place. `perfctl use {led[-1]['iteration']}` brings yours back if it "
                f"only needs a repair. {SECOND}. {WHERE}"}
    b = m.baseline()
    return {"action": "change", "why": f"where do the remaining {b['median']:.3g} {b.get('unit') or ''} go? Time the parts, take the largest and fix it"}


# No agent is part of the route. When the main agent is stuck, one specialist may help: the one named by the scenario that was measured.
def specialists(m: Mission) -> list[dict]:
    from . import roster, scenarios
    ok = {a["id"] for a in roster.applicable(m)["applicable"]}
    return [{"agent": f"aiperf:{k}", "call_when": v} for k, v in scenarios.specialists().items() if k in ok]
