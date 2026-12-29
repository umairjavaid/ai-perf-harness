"""The light route: one agent works freely on one machine, and the engine only measures, compares and keeps the best version.

There are no contracts, hand-offs or separate roles. What stays: a goal the user confirms once, the resource guard and the
live-change gates, the same recipe before and after, the same-answer check, and a verdict on record for every version tried.
A version is kept when it is faster beyond noise and its answer still matches the ORIGINAL program's, so small
tolerated differences cannot add up over several changes. A version that fails is copied, and the best one is put back.

The work goes from the largest part to the smallest, one change per version, so that each gain is known on its own. Claude chooses the
change. `perfctl time` records the parts, `check` compares one version and names the next largest part, and a version that changes
several parts at once or passes over a larger one is still judged: the record says so, with the reason if there is one (`order_of`).
Every version leaves a record: the part and its measured time, what was changed and why, the runs before and after, the same-answer
check and the decision. `close` waits until each big part was tried or has a measured reason to stay.

Iteration N compares `snapshots/NNN-before` (the best version so far) with `NNN-after` (the version tried).
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import shlex
from pathlib import Path

from . import hwprobe, journal, snapshot, stats
from . import verdict as V
from .redact import likely
from .state import Mission, append_jsonl, now_iso, read_json, read_jsonl, write_json

UNDONE = "undone.jsonl"  # changes in a system that were taken back, and the measurement after it
MIN_TRIALS, MAX_TRIALS = 3, 5
QUIET_PCT = 2.0      # with MIN_TRIALS runs this close together, more of them say nothing new
CLEAR_GAIN_PCT = 20  # from here a gain may be judged against the earlier runs; below it the two versions run in turn
FRESH_MINUTES = 60   # how long earlier runs stand for the machine as it is now
LOOKS = (3, 5, 8, 12)  # after how many rounds in turn the gain per round is looked at; the last one ends it
CALL_SECONDS = 480     # no new round starts when it would end after this, so that a command ends within one Bash call; the next call goes on
STALLED = 3          # versions in a row that were not kept

HUGE_PART = 0.50     # a part of this share hides its own largest step
WHOLE_IN_COPY = "perfctl copies compare: the whole program, timed beside an unchanged copy"
LARGE_PART = 1 / 3    # the largest part is not given up after one lost try while it takes this much
BIG_PART = 0.10      # a leftover part of this share is worth an attempt, and so is time nobody can name
SMALL_GAIN_PCT = 5   # a kept version of the second pass that won less than this ends it
MOST_REFUSALS = 2    # how often one mission's `close` may send Claude back
WHOLE = 0.97         # a claimed time from this share on is the whole run's, not a part's

SAME_SIZE = 0.02     # parts whose shares differ by less than this are equally large: either may go first
OVERLAP = 1.1        # parts that add up to more than this contain each other

EVERYTHING = "whole program"  # the part of a change to the build, the image or the interpreter: it reaches all parts
WHOLE_NAMES = {"main", "<module>", "__main__", "total", "whole", "all", "run"}

WHERE = "`perfctl where` profiles when your own timings do not show it"
SPLIT = "Time every part of the best version with `perfctl time -- <command>`; the parts must add up to the total"
# The same for a system that is reached only through commands: nothing here can be copied, timed inside or put back.
SYSTEM_SPLIT = ("Let the system say where its time goes: `perfctl time -- <its command that shows that>` prints and keeps the report; then `perfctl left \"<part>=<number in "
                "it>\" ... --from <report>` makes the list. A number is a time in the goal's unit, or a share with %")
# A guide narrows what is measured to what it covers, so a system gets one look at everything before it.
WIDE_LOOK = ("before the guide narrows it, one short look at every layer, with commands that only read, several in one call: the work itself (how much, how large, what waits for what), the limits "
             "set on it (CPU, memory, quotas, priorities), the host and what else runs there, the devices (use, clocks, errors), the storage, the network. What is out of line there, and time "
             "that no part explains, counts also when the guide does not name it")
TIME = ("`perfctl time -- <command>` runs a scratch copy with timers that prints a line `<part>=<seconds>` for each part and still gives the program's answer, and records them; "
        "then name the part without a number")
PART = '--part "<part>"'
TRY = ("An attempt that ends in an error was not measured: repair it. One run cannot show that a gain is lost in noise: `perfctl check` "
       "decides")
KINDS = ("work done twice, or not needed for the answer", "another method for the same step: how its data is moved, copied, laid out or ordered",
         "many at once: in batches, or beside another part", "another place: the device, library or build it runs with")  # ideas for one part, one at a time
# how a change is told apart, by the words Claude gave it; the first that fits. Without one it counts as the next kind in line
KIND_WORDS = (re.compile(r"\b(once|twice|cach\w*|reus\w*|duplicat\w*|redundan\w*|memoi\w*)\b", re.I),
              re.compile(r"\b(copy\w*|copies|copied|layout|(?:re)?order\w*|sort\w*|index\w*|lay out|laid out)\b", re.I),
              re.compile(r"\b(batch\w*|parallel\w*|concurren\w*|thread\w*|worker\w*|processes|chunk\w*|side by side)\b", re.I),
              re.compile(r"\b(librar\w*|(?:re)?buil[dt]\w*|compil\w*|flags?|gpu|device|image)\b", re.I))

ANSWER_SCRIPT = ("write `.perf/bench/answer.sh` with `set -eo pipefail`, the program's own command, and a last line that prints the answer without that "
                 "value (such as `python3 app.py | grep -v '^took '`, or a line that prints the result file without one field). In .perf/recipes/main.json set "
                 "command to [\"bash\", \".perf/bench/answer.sh\"] and outputs to {\"file\": \"-\", \"compare\": \"exact\"}. Everything else in the answer stays "
                 "compared, and the user is told what is left out")


def in_system(m: Mission) -> bool:
    """Do the changes happen in a system that is reached only through commands (`start --system`)?"""
    return bool((read_json(m.mission_path, {}) or {}).get("in_system"))


def still_there(m: Mission) -> list:
    """Changes that were not kept, were made outside this folder, and that no measurement shows as undone: perfctl cannot take them out itself."""
    back = {r["iteration"] for r in read_jsonl(m.root / UNDONE) if r["back"]}
    out = []
    for r in m.ledger():
        if r["verdict"] != "reject" or r["iteration"] in back:
            continue
        v = read_json(m.verdict_path(r["iteration"]), {}) or {}
        if in_system(m) or v.get("outside") and not v.get("files"):
            out.append({"version": r["iteration"], "change": r["change"], "after": r["after"]})
    return out


def undo_first(m: Mission) -> str | None:
    """What to do about them, in one sentence."""
    left = still_there(m)
    if not left:
        return None
    return (f"not kept, and as far as the record shows still active where you made it: {'; '.join(x['change'][:80] for x in left)}. perfctl cannot undo what was changed outside this folder. Undo it with "
            f"that system's own command, then `perfctl use best --undid \"<that command>\"`{', one --undid for each,' if len(left) > 1 else ''} measures once more and records it")


def split(m: Mission) -> str:
    return SYSTEM_SPLIT if in_system(m) else SPLIT


def split_again(m: Mission) -> str:
    """How to time the parts of a version that was just kept: with the copy that has timers already, when there is one."""
    used = next((r["source"] for r in reversed(read_jsonl(m.root / "timings.jsonl")) if r.get("best") and r.get("shares") and r.get("of_seconds") and not r.get("of_the_copy")), None)
    if in_system(m) or not used:
        return split(m)
    return (f"{SPLIT}. You timed the version before with `{used[:120]}`: make the same change in that copy and run it again with `perfctl time --`; from the next change on, `check ... --time \"<that command>\"` does both in one call. One change moves time between "
            "parts, so nothing is worked out from the old times")


def not_in(report: str, items: list) -> list:
    """The numbers in "<part>=<number>" that the system's own report does not show."""
    shown = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", report))}
    out = []
    for p in items:
        mm = re.search(r"=\s*(\d[\d,]*(?:\.\d+)?)", p)
        if not mm or float(mm.group(1).replace(",", "")) not in shown:
            out.append(p)
    return out


def empty(answer) -> bool:
    """Is there nothing to compare? A line from which every field was left out says nothing either."""
    return not re.sub(rb"(?m)^\{\}$", b"", answer.read_bytes()).strip()


def watch_scripts(recipe: dict, project) -> bool:
    """Name the benchmark scripts of the command in `hash_files`, also when the command was corrected by hand. True if any was missing."""
    known = recipe.get("hash_files") or []
    new = [f"../../{t}" for t in recipe.get("command") or [] if ".perf/bench/" in str(t) and (project / t).is_file() and f"../../{t}" not in known]
    if new:
        recipe["hash_files"] = [*known, *dict.fromkeys(new)]
    return bool(new)


def answer_changed(m: Mission, recipe: dict) -> str | None:
    """The user confirmed what must stay the same. If the recipe was corrected before the first measurement, they get to hear it."""
    was, now = m.mission().get("started_with"), recipe.get("outputs") or {}
    if not was or (shlex.split(was["command"]), was["outputs"]) == (recipe.get("command"), now.get("file")):
        return None
    say = lambda f: "nothing" if not f else "what the command prints" if f == "-" else f  # noqa: E731
    return (f"the answer check was changed before the first measurement. At the start it compared {say(was['outputs'])} of `{was['command']}`; now it compares "
            f"{say(now.get('file'))} of `{shlex.join(map(str, recipe.get('command') or []))}`. Say what is no longer compared, and why")


PROVISIONAL = ("provisional: the user has not confirmed it. Go on with {what}; the report says that nobody confirmed the goal. Give them the goal and their `confirm-slo` line with your result. Less work, lower accuracy and "
               "changes to a live system still need their yes")


def confirmed(m: Mission) -> str:
    who = m.switches().get("slo_confirmed") or {}
    if not who and m.mission().get("provisional"):
        return PROVISIONAL.format(what="changes that a command can undo, and note that command" if in_system(m) else "the files here, which perfctl can put back")
    if not m.mission().get("confirmed_by_user"):
        return f"changed after {who['by']} confirmed it, so it needs a new yes" if who.get("by") else "never confirmed by the user"
    return f"confirmed by {who.get('by')} on {str(who.get('at'))[:16].replace('T', ' ')} UTC; nothing is left to confirm"


def on(m: Mission) -> bool:
    return (read_json(m.mission_path, {}) or {}).get("mode") == "light"


def enough(values: list) -> bool:
    return len(values) >= MAX_TRIALS or len(values) >= MIN_TRIALS and stats.noise_pct(values) <= QUIET_PCT


def edits(m: Mission) -> dict:
    """What differs from the best version: {path: added|removed|modified}, without new data files that the program never names, and without
    what the last dropped version left alone because it may be the user's."""
    n = m.next_iteration()
    if in_system(m) or not m.baseline() or not snapshot.manifest(m, n, "before"):
        return {}  # what is judged there is the system, not the files of this folder
    now = snapshot.scan(m, n, keep=False)
    diff = snapshot.changed(m, n, now)
    skip = snapshot.strays(m, diff) | snapshot.still_others(m, n, now)
    return {f: how for f, how in diff.items() if f not in skip}


CUT_OFF = ("a `perfctl check` or `close` is still running or was cut off, and another version's files are in place. If none is running, run the same command "
           "again: it puts your version back and goes on. `perfctl use best` drops it instead")


def closed(m: Mission) -> str | None:
    """Why the project may not change now, or None. After the first measurement edits are free."""
    if snapshot.swapped(m):
        return CUT_OFF
    if m.baseline():
        from . import copies
        running = copies.busy(m)
        return (f"{running} is timing the project's files now, and an edit would change what it measures. Prepare the next change in a copy meanwhile: "
                "`perfctl copies new \"<part>: <idea>\"`, or wait for it: `perfctl wait`") if running and "perfctl copies" not in running else None
    return ("the program has not been measured yet, so there would be nothing to compare with. Run `perfctl measure` first; after that you may "
            "edit freely. Benchmark scripts go in `.perf/bench/` and scratch copies in /tmp")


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


def settled(before: dict, after: dict, th: dict, direction: str, asked: dict | None = None) -> bool:
    """Is it clear by now, at one of the looks, that the version is faster, or that it is not faster by enough to matter?

    `asked` is a contract's acceptance_bar."""
    if len(after["rounds"]) not in LOOKS:
        return False
    o = V._outcome({"outcome_metric": {"direction": direction}, "acceptance_bar": asked}, before, after, th, stats.T_LOOKS)
    return o["moved"] or o["round_gain_high_pct"] < o["min_effect_pct"]


def confirms(rounds: list, direction: str) -> bool:
    """A clear gain from separate runs needs one round in turn that shows it too: else the machine changed, not the program."""
    return len(rounds) == 1 and stats.gain_pct(rounds[0]["before"], rounds[0]["after"], direction) >= CLEAR_GAIN_PCT


def open_rounds(m: Mission) -> dict | None:
    """The rounds in turn of the next iteration that a call ended before they decided."""
    doc = read_json(m.root / "rounds.json")
    return doc if doc and doc["light"] and doc["iteration"] == m.next_iteration() else None


def judge(before: dict, after: dict, th: dict, direction: str, guards: list, output: dict | None, is_fresh: bool = True,
          turns: bool = True) -> dict:
    """accept, reject, or `turns`: too close, or too long ago, to tell without running both versions in turn.

    `turns` is False when the versions cannot be swapped; then only a clear gain counts.
    """
    o = V._outcome({"outcome_metric": {"direction": direction}}, before, after, th, stats.T_LOOKS)
    held = V._guards({"guards": guards}, before, after) + ([output] if output else [])
    res = {"outcome": o, "guards": held, "flags": []}
    broken = [g for g in held if not g["held"]]
    if broken:
        return dict(res, verdict="reject", reason="the result is not the same any more: " + "; ".join(f"{g['name']}: {g['check']}" for g in broken))
    b, a = before["outcome"]["values"], after["outcome"]["values"]
    if min(len(b), len(a)) < MIN_TRIALS and not o.get("undecided"):
        return dict(res, verdict="void", reason=f"each version needs at least {MIN_TRIALS} timed runs")
    if after.get("rounds"):
        k = len(o.get("round_gains_pct") or [])
        span = V.span(o) if k else ""
        if k and o["moved"]:
            return dict(res, verdict="accept", reason=f"faster: {span}")
        if not k:
            return dict(res, verdict="reject", reason="the two versions' rounds do not belong together")
        what = ("given up before it was decided" if o.get("undecided") else "not faster" if o["round_gain_high_pct"] <= 0 else
                f"not kept because the rounds differ too much to be sure of a gain, not because the gain is small ({sum(o['round_gains_pct']) / k:.1f}% on average)" if sum(o["round_gains_pct"]) / k > o["min_effect_pct"] else
                f"the gain is under the smallest one that counts, {o['min_effect_pct']:.1f}%")
        return dict(res, verdict="reject", reason=f"{what}: {span}", flags=["undecided"] if o["round_gain_high_pct"] >= o["min_effect_pct"] else [])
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


def record(m: Mission, n: int, change: str, parts: dict, timed: set, keep: list, files: dict, res: dict, before: dict, after: dict, before_path: str,
           after_path: str, then: dict | None = None, order: dict | None = None) -> dict:
    """The verdict file and ledger row, in the form the other modes use; an accept moves the baseline.

    `order` is what `order_of` said about the version before it was timed."""
    slo, base = m.mission().get("slo") or {}, m.baseline()
    d, o = slo.get("direction", "lower"), res["outcome"]
    hours = round(sum(float(r.get("gpu_hours") or 0) for r in ((before, after) if after.get("rounds") else (after,))), 4)
    was = m.baseline()["median"]
    rows = {k: {"part": k, "share": round(v, 4), **({"time": round(v * was, 4)} if d == "lower" else {})} for k, v in parts.items()}
    rows.update({k: {"part": k, "share": None} for k, v in parts.items() if not v and k not in timed})
    order = order or {}
    res = dict(res, light=True, iteration=n, change=change, files=files, work_kept=keep, measured=[r for k, r in rows.items() if k in timed],
               claimed=[r for k, r in rows.items() if k not in timed],
               order=order, judged_at=now_iso(), before_run=before_path, after_run=after_path, traced=True,
               **({"provenance": {"before": before["provenance"], "after": after.get("provenance")}} if before.get("provenance") else {}))
    writes, what = [(m.verdict_path(n), res, False)], f"the verdict on version {n}"
    if res["verdict"] == "void":
        journal.commit(m.root, what, [*writes, (m.voids_path, {"iteration": n, "reason": res["reason"], "at": now_iso(), "gpu_hours": hours}, True)], then)
        return res
    part = ", ".join(parts)
    key = re.sub(r"[^a-z0-9]+", "-", change.lower()).strip("-")[:60] or f"version-{n}"
    writes.append((m.tried_path, {"iteration": n, "change_key": key, "bottleneck": part, "verdict": res["verdict"], "flags": res.get("flags") or [],
                                "context_hash": m.context_hash(), "context": m.context(), "at": now_iso()}, True))
    if res["verdict"] == "accept":
        base = {**base, "values": after["outcome"]["values"], "median": o["after"]["median"], "noise_pct": o["after"]["noise_pct"], "source_run": after_path,
                "iteration": n, "boot_id": hwprobe.boot_id(), "set_at": now_iso(), "reason": "faster version kept", "guards": after.get("guards") or {}}
        writes += [(m.baseline_path, base, False), (m.baselines_history_path, base, True)]
    gap = None if slo.get("target") is None else round(stats.gain_pct(base["median"], slo["target"], d), 3)
    writes.append((m.ledger_path, {
        "iteration": n, "bottleneck": part, "regime": None, "share": round(min(1.0, sum(parts.values())), 4) if all(v or k in timed for k, v in parts.items()) else None, "change": change, "change_key": key, "owner_agent": "main",
        "before": o["before"]["median"], "after": o["after"]["median"], "gain_pct": round(o["gain_pct"], 3), "verdict": res["verdict"], "flags": res.get("flags") or [],
        "predicted_mid_pct": None, "baseline_after": base["median"], "remaining_gap_pct": gap, "gpu_hours": hours, "at": now_iso()}, True))
    journal.commit(m.root, what, writes, then)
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


def usable(doc, keys: tuple = ()) -> bool:
    """left.json may have been written by hand: a list that cannot be read counts as none."""
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    return isinstance(doc, dict) and number(doc.get("unexplained", 0)) and isinstance(doc.get("parts"), list) and all(
        isinstance(p, dict) and isinstance(p.get("name"), str) and number(p.get("share")) and set(keys) <= set(p)
        and isinstance(p.get("why"), (str, type(None))) and isinstance(p.get("measured", False), bool) for p in doc["parts"])


def leftovers(m: Mission) -> dict | None:
    """The parts of the best version as Claude timed them, or None when there is no list for this version."""
    doc = read_json(m.root / "left.json")
    return doc if usable(doc, ("measured", "why")) and "unexplained" in doc and doc.get("version") == (m.baseline() or {}).get("iteration") else None


TOTAL_WORDS = {"total", "whole", "overall", "elapsed", "wall"}


def _whole(name: str, share: float, of: int) -> bool:
    """Is this line the total of the run, printed beside its parts?"""
    words = set(re.split(r"[^a-z<>]+", name.lower()))
    return name.strip().lower() in WHOLE_NAMES or (of > 1 and (share >= WHOLE or share >= HUGE_PART and bool(words & TOTAL_WORDS)))


def _says_total(name: str) -> bool:
    return name.strip().lower() in WHOLE_NAMES or bool(set(re.split(r"[^a-z<>]+", name.lower())) & TOTAL_WORDS)


def list_times(m: Mission, shares: dict, measured: bool = True) -> dict | None:
    """Make the list of parts from times that perfctl just recorded, so that nobody has to name them again. None when they overlap.

    A timing of only some parts, or of the steps inside one, completes the list that is there: those steps replace the part they add up to."""
    fits = sum(shares.values()) <= 1 + SAME_SIZE  # a total beside its parts would count the time twice; one part may well be nearly all of it
    new = {k: v for k, v in shares.items() if not _whole(k, 0.0 if fits and not _says_total(k) else v, len(shares))} or shares
    if sum(new.values()) > OVERLAP:
        return None
    have = {k.lower() for k in new}
    old = {p["name"]: p for p in (leftovers(m) or {}).get("parts") or [] if p["name"].lower() not in have}
    if old and sum(new.values()) + sum(p["share"] for p in old.values()) > 1 + SAME_SIZE:
        gap = lambda k: abs(old[k]["share"] - sum(new.values()))  # noqa: E731
        inside = min(old, key=gap)
        if gap(inside) <= 0.2 * old[inside]["share"]:
            old.pop(inside)
        if sum(new.values()) + sum(p["share"] for p in old.values()) > OVERLAP:
            old = {}
    return note_leftovers(m, {**new, **{k: p["share"] for k, p in old.items()}}, {*(new if measured else ()), *(k for k, p in old.items() if p["measured"])}, {})


def order_of(m: Mission, parts: dict, why: str | None = None) -> dict:
    """Is this version one change to the largest part still open? Nothing is refused here; the record says what it was.

    A part that was tried without a gain, or has a measured reason to stay, no longer counts as open."""
    doc = leftovers(m)
    res: dict = {"parts_at_once": len(parts), **({"why": why} if why else {})}
    if EVERYTHING in {k.lower() for k in parts}:
        return dict(res, largest_first=None, whole=True)
    if not doc or not all(parts.values()):
        return dict(res, largest_first=None)  # no times to compare, or a part that nobody timed
    first = max(open_parts(m, doc), key=lambda p: p["share"], default=None)
    larger = bool(first) and not any(first["name"].lower() in _names(k) for k in parts) and first["share"] > max(parts.values()) + SAME_SIZE
    return dict(res, largest_first=not larger, **({"larger": {"part": first["name"], "share": first["share"]}} if larger else {}))


def order_note(order: dict) -> str | None:
    """What `check` says about a version that was not one change to the largest open part, unless it gave the reason."""
    if order.get("why"):
        return None
    says = []
    if order["parts_at_once"] > 1:
        says.append(f"{order['parts_at_once']} parts changed at once, so nobody knows what each gained. Next time check them one by one")
    if order.get("larger"):
        says.append(f"{order['larger']['part']} ({order['larger']['share']:.0%}) was larger and still open. Take the largest first")
    return ". ".join(says) + ", or give the reason with --why \"<reason>\"" if says else None


def in_order(v: dict) -> bool | None:
    """Was this version one change to the largest open part? None when the parts were not known."""
    o = v.get("order") or {}
    return None if o.get("largest_first") is None else o["largest_first"] and o["parts_at_once"] == 1


def _names(text: str) -> set:
    """The parts in a list such as "load, score+print": each one, and a joined name as a whole."""
    whole = [p.strip().lower() for p in text.split(",")]
    return {x for p in whole for x in [p, *(q.strip() for q in p.split("+"))] if x}


LINE = re.compile(r"^\s*(?:part\s+)?([^\W\d][^=:]{0,59}?)\s*[=:]\s*(\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s*(ms|s|sec|secs|seconds)?\s*$")


def read_times(text: str, wall: float) -> dict:
    """{part: seconds} from lines such as `load=0.52`, `load: 520 ms` or {"load": 0.52}. A name printed again is added up.

    What took longer than the command itself is not a time of it."""
    lines, fields = {}, {}  # fields of a JSON line that also reports counts or a total may be anything: they count only when nothing else does
    for line in _with_quoted(text):
        mm = LINE.match(line)
        if mm:
            k, v = mm.group(1).strip(), float(mm.group(2)) / (1000 if mm.group(3) == "ms" else 1)
            lines[k] = lines.get(k, 0.0) + v
        numbers = {k: v for k, v in _fields(line).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        to = fields if any(isinstance(v, int) or NO_PART.match(k) for k, v in numbers.items()) else lines
        for k, v in numbers.items():
            if not NO_PART.match(k):
                to[k] = to.get(k, 0.0) + v
    keep = lambda d: {k: v for k, v in d.items() if 0 <= v <= wall}  # noqa: E731
    return keep({k: v for k, v in lines.items() if not NO_PART.match(k)}) or keep(fields)


def longer_than_the_run(text: str, wall: float, found: dict, answer: str = "") -> tuple[dict, bool, dict]:
    """(the times with those added that several processes or threads used together, whether there are such, what stays out).

    A part timed in every worker and added up is longer than the run. Dropping it without a word would call a small part the largest."""
    import os
    known = {x.strip() for x in _with_quoted(answer)}  # a number of the answer is no time, and one in a JSON line may be anything
    lines = "\n".join(x for x in _with_quoted(text) if LINE.match(x) and x.strip() not in known)
    more = {k: v for k, v in read_times(lines, float("inf")).items() if wall < v < float("inf") and k not in found}
    timed = {k: v for k, v in more.items() if v <= wall * (os.cpu_count() or 1) and v != int(v)}  # a count is a whole number
    return {**found, **timed}, bool(timed), {k: v for k, v in more.items() if k not in timed and v != int(v)}


NO_PART = re.compile(r"(?:seconds|secs?|elapsed|duration|wall|wall_seconds|return_?code|exit_?(?:code|status)|status|code|rc|pid|seed|count|runs?|trials?|repeats?|threads|cpus)$", re.I)


def side_by_side(found: dict, whole: float, said: bool = False) -> dict:
    """Parts that ran at the same time add up to more than the run. Each gets its share of the sum. Known when one alone is longer than the run,
    or when Claude says so (`time --parallel`); otherwise parts that add up to too much may contain each other."""
    total = sum(found.values())
    if total > whole and (said or any(v > whole * LONGER for v in found.values())):
        return {k: v * whole / total for k, v in found.items()}
    return found


def _fields(line: str) -> dict:
    try:
        doc = json.loads(line) if line.lstrip().startswith("{") else {}
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _with_quoted(text: str) -> list[str]:
    """The lines, and those inside a text field of a JSON line: a script that measures a program often passes on what it printed that way."""
    out = []
    for line in text.splitlines():
        out += [line, *(x for v in _fields(line).values() if isinstance(v, str) for x in v.splitlines())]
    return out


def said_numbers(text: str) -> dict:
    """{name: [numbers]} from lines such as `p95 latency: 412 ms, throughput 38 req/s`; a name is written like a field: p95_latency. A list of readings gives its median."""
    from . import fields
    return {k: [x[0] for x in v] for k, v in fields.in_words(text).items()}


def is_time(line: str) -> bool:
    return bool(LINE.match(line)) or any(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in _fields(line).values())


def note_attempt(m: Mission, change: str, shares: dict, source: str, answered: bool | None = None) -> list[dict]:
    """An attempt in a scratch copy, timed by perfctl. A part that did not get faster there counts as tried, unless the copy did not give the
    program's answer (`answered` is False): then nobody knows that it did the work."""
    seen = timings(m)
    rows = [{"part": k, "before": seen[k.lower()], "after": round(v, 4), "faster": v < seen[k.lower()] * (1 - SMALL_GAIN_PCT / 100)} for k, v in shares.items()]
    append_jsonl(m.root / "timings.jsonl", {"version": m.baseline()["iteration"], "best": False, "attempt": change, "parts": rows, "source": source, "at": now_iso(),
                                            **({"answer": False} if answered is False else {})})
    return rows


def attempts(m: Mission, also_unanswered: bool = False) -> list[dict]:
    return [r for r in read_jsonl(m.root / "timings.jsonl") if r.get("attempt") and (also_unanswered or r.get("answer") is not False)]


def note_unjudged(m: Mission, n: int, change: str, why: str) -> None:
    """A version that failed while it was timed has no verdict, but the trail names it."""
    append_jsonl(m.root / "timings.jsonl", {"version": m.baseline()["iteration"], "best": False, "unjudged": change, "as": n, "why": " ".join(why.split())[:300], "at": now_iso()})


def unjudged(m: Mission) -> list[dict]:
    return [r for r in read_jsonl(m.root / "timings.jsonl") if r.get("unjudged")]


def note_times(m: Mission, shares: dict, source: str, whole: float | None = None, answered: bool | None = None, runs: int | None = None, beside: str | None = None, why: str | None = None) -> bool:
    """Store part times that perfctl saw itself. True when they are about the best version, False when the project was already edited.

    `whole`: the seconds that the shares are of. `answered` is False when the timed copy did not give the program's answer: such times are
    kept as claimed, because nothing shows that they are the program's."""
    changed = bool(edits(m))
    copied = changed and not beside and answered is not False and snapshot.copy_folder(m, m.next_iteration()).is_dir()  # `check` gave Claude the best version in a folder to time
    best = copied or not changed
    append_jsonl(m.root / "timings.jsonl", {"version": m.baseline()["iteration"], "best": best, "shares": {k: round(v, 4) for k, v in shares.items()},
                                            **({"of_seconds": whole} if whole else {}), **({"runs": runs} if runs else {}), "source": source, "at": now_iso(),
                                            **({"answer": False} if answered is False else {}), **({"of_the_copy": True} if copied else {}),
                                            **({"why": why or "the project held a change that was not checked yet"} if not best or answered is False else {})})
    return best


def beside_copy(m: Mission, cmd: list) -> str | None:
    """Why these times do not count for the best version: the project holds a change that was not checked, `check` has put the best version into a
    folder, and this command does not use that folder. It may run the changed files, or the image that they name."""
    folder = snapshot.copy_folder(m, m.next_iteration())
    if not folder.is_dir() or not edits(m) or folder.resolve() in (Path.cwd(), *Path.cwd().parents) or any(re.search(r"(?<![\w.-])" + re.escape(folder.name) + r"(?![\w.-]|/\.\.)", t) for t in _command_texts({"command": cmd}, snapshot.project(m))[0]):
        return None
    return f"the project has changes that were not checked yet, and this command does not use the best version in {folder}, so nothing shows which version it timed"


def timed_whole(m: Mission, parts: list) -> float | None:
    """The seconds that the recorded shares of these parts are of, so that an attempt is compared in the same terms."""
    now, wanted = (m.baseline() or {}).get("iteration"), {p.lower() for p in parts}
    rows = [r for r in read_jsonl(m.root / "timings.jsonl") if r["best"] and r["version"] == now and wanted & {k.strip().lower() for k in r["shares"]}]
    return rows[-1].get("of_seconds") if rows else None


def timings(m: Mission) -> dict:
    """{part, in lower case: share} of the best version, as perfctl recorded it; a later timing of a part replaces an earlier one."""
    now, out = (m.baseline() or {}).get("iteration"), {}
    for r in read_jsonl(m.root / "timings.jsonl"):
        if r["best"] and r["version"] == now and r.get("answer") is not False:
            out.update({k.strip().lower(): v for k, v in r["shares"].items()})
    return out


def part_history(m: Mission) -> dict:
    """{part: {version: seconds}} of the best versions, as perfctl timed them: each part's own before and after."""
    out: dict = {}
    for r in read_jsonl(m.root / "timings.jsonl"):
        if r["best"] and r.get("of_seconds") and r.get("answer") is not False:
            for k, v in r["shares"].items():
                out.setdefault(k.strip().lower(), {})[r["version"]] = round(v * r["of_seconds"], 4)
    return out


def since_before(m: Mission) -> tuple[dict, list]:
    """({part: [seconds before, seconds now, version of the time before]}, the parts that got slower) for the best version.

    One gain for the whole run can hide a part that a change made slower."""
    now, moved = m.baseline()["iteration"], {}
    for k, seen in part_history(m).items():
        old = [v for v in seen if v < now]
        if now in seen and old:
            moved[k] = [seen[max(old)], seen[now], max(old)]
    total = max(sum(x[1] for x in moved.values()), timed_whole(m, list(moved)) or 0.0)
    return moved, [k for k, (b, a, _) in moved.items() if a > b * (1 + 2 * SMALL_GAIN_PCT / 100) and a - b > total * SAME_SIZE]


def same_part(name: str, known) -> str:
    """The recorded name that is meant: the same one, or the only one that contains it or that it contains."""
    low = {k.lower(): k for k in known}
    if name.lower() in low or len(name) < 3:
        return low.get(name.lower(), name)
    near = [k for x, k in low.items() if len(x) >= 3 and (name.lower() in x or x in name.lower())]
    return near[0] if len(near) == 1 and "+" not in name else name


def recorded(name: str, seen: dict) -> float | None:
    """The recorded share of a part, or of parts joined with +; None when perfctl never saw one of them timed."""
    if name.lower() in seen:
        return seen[name.lower()]
    each = [seen.get(q.strip().lower()) for q in name.split("+")]
    return None if None in each else sum(each)


class NoUnit(ValueError):
    """A time with a unit, and a goal whose number has none."""


def parse_parts(items: list, base: dict, seen: dict, claimed: dict | None = None, untimed: bool = False) -> tuple[dict, set]:
    """({part: share of the best version's time}, the parts perfctl saw timed itself) from "score", "score=1.1" or "score=40%".

    A recorded time wins over a number that is given. Without one the number is only a claim, and a claim cannot be the whole run.
    `claimed` is the current list, whose parts need no number again. With `untimed` a part that nobody timed, or that is given the time of the
    whole run, gets the share 0, which `record` stores as not known: the change is made by then, and a refusal would cost several steps."""
    out, timed, unit = {}, set(), base.get("unit") or "the unit of the metric"
    claimed = claimed or {}
    for p in items:
        name, eq, t = p.rpartition("=")
        name, t = (name.strip(), t.strip()) if eq else (t.strip(), "")
        if not eq and recorded(name, seen) is None:
            name = same_part(name, claimed or seen)
        share = recorded(name, seen)
        if share is not None:
            out[name] = share
            timed.add(name)
            continue
        if not eq and name in claimed:
            out[name] = claimed[name]
            continue
        if not eq and untimed and name:
            out[name] = 0.0
            continue
        if not eq:
            raise ValueError(f"{name!r}: perfctl has recorded no time for this part of the best version. {'Recorded: ' + ', '.join(claimed or seen) + '. ' if claimed or seen else ''}Several parts go with commas: \"load, score\". {TIME}. Without a recording write "
                             f"<part>=<time in {unit}>, or <part>=<percent>%, and the record says claimed, not measured")
        try:
            share = float(t[:-1]) / 100 if t.endswith("%") else _in_unit(t, base.get("unit")) / base["median"]
        except NoUnit:
            raise
        except ValueError:
            share = -1.0
        if not name or share < 0:
            raise ValueError(f"{p.strip()!r}: write <part>=<time in {unit} that you measured>, or <part>=<percent>%")
        if not t.endswith("%") and base["direction"] != "lower":
            raise ValueError(f"{p.strip()!r}: this metric is not a time, so give the share of the time: \"decode=40%\"")
        if share >= WHOLE and untimed:
            share = 0.0
        if share >= WHOLE:
            raise ValueError(f"{p.strip()!r}: that is the time of the whole run, not of one part. {TIME}")
        out[name] = share
    return out, timed


SECONDS = {"min": 60.0, "s": 1.0, "sec": 1.0, "secs": 1.0, "second": 1.0, "seconds": 1.0, "ms": 1e-3, "millisecond": 1e-3, "milliseconds": 1e-3, "us": 1e-6, "microsecond": 1e-6, "microseconds": 1e-6}


def unit_of(metric: str, rows: list | None = None) -> str | None:
    """The unit of a number that nobody named one for: what is printed beside it, or what its name says (`p95_ms`)."""
    said = next((r["unit"] for r in rows or [] if isinstance(r.get("unit"), str) and 0 < len(r["unit"]) <= 20), None)
    return said or (None if RATE.search(metric) else next((w for w in re.split(r"[^a-z]+", metric.lower()) if w in SECONDS), None))


def _in_unit(text: str, unit: str | None) -> float:
    """A time in the unit of the goal's number. A unit that is written counts: 103.7 s are not 103.7 ms."""
    found = re.fullmatch(r"(\d*\.?\d+(?:e[+-]?\d+)?|\d+\.)\s*([a-z]*)", re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text.strip()), re.I)
    if not found:
        raise ValueError(text)
    number, own = found.groups()
    if own and own.lower() not in SECONDS:
        raise ValueError(own)
    if own and (unit or "").lower() not in SECONDS:
        raise NoUnit(f"the goal's number has {f'the unit {unit}' if unit else 'no unit on record'}, so {text.strip()} cannot be compared with it. Give the part as a share of the time: <part>=<percent>%")
    return float(number) * (SECONDS[own.lower()] / SECONDS[unit.lower()] if own else 1.0)


LONGER = 1.1  # a part this many times longer than the goal's time is not inside it


def whole_seconds(base: dict, wall: float, found: dict) -> float:
    """The seconds that a part is a share of: the best version's time in the goal's own metric.

    The timing command also compiles, starts containers or loads what the goal does not count, so its own time would make every part look small.
    It is used only when the goal is not a time, or no part fits into the goal's time."""
    if base["metric"] == "wall_seconds":
        return base["median"]
    unit = SECONDS.get(str(base.get("unit") or unit_of(base["metric"])).lower())
    if unit is None or base["direction"] != "lower" or base["median"] <= 0:
        return wall
    whole = base["median"] * unit
    return whole if any(0 < v <= whole * LONGER for v in found.values()) else wall


RUNS = re.compile(r"--(?:trials|runs|repeats?|rounds|reps|repetitions)[\s=\"',]+(\d{1,4})\b")
MANY = 1.5  # the measured command takes this many times longer than the timed one: it may run the program several times


def runs_inside(recipe: dict, root, answer: str) -> int:
    """How often the measured command runs the program: by the same answer printed again and again, or by an option such as --trials 5."""
    from . import outputs
    said = {int(x) for x in RUNS.findall(_command_texts(recipe, root)[0][0])} or {int(x) for t in _command_texts(recipe, root)[0][1:] for x in RUNS.findall(t)}
    return max(outputs.once(answer)[1], *(said if len(said) == 1 else ()), 1)


def known_runs(m: Mission) -> int:
    """How many runs of the program the measured time holds, as recorded with a timing; 0 when that never came up."""
    return next((r["runs"] for r in reversed(read_jsonl(m.root / "timings.jsonl")) if r.get("runs")), 0)


def one_run(m: Mission, whole: float, wall: float, found: dict, recipe: dict, original: dict, said: int | None = None) -> tuple[float, int | None]:
    """(the seconds of one run of the program, how many runs the measured time holds). None: the measured command took much longer than the timed
    one and nothing says why. It may run the program again and again, or do other work such as a build."""
    if whole <= wall * MANY and not said:
        return whole, 1  # the timed command did as much as the measured one
    known = said or known_runs(m) or None
    if known is None and m.baseline()["metric"] != "wall_seconds":
        return whole, None  # the program's own number is that of one run already, as far as anybody can tell
    if known is None:
        copy = m.root / str((original.get("outputs") or {}).get("copy"))
        rule = (original.get("outputs") or {}).get("rule") or {}
        known = runs_inside(recipe, snapshot.project(m), copy.read_text(errors="replace") if rule.get("file") == "-" and copy.is_file() else "")
        known = known if known > 1 else None
    if not known or known == 1:
        return whole, known
    parts = min(sum(found.values()), wall)  # parts that ran at the same time add up to more than the run
    if parts * known > whole * MANY:
        return whole, None  # that many runs do not fit into the measured time
    return max(whole / known, parts), known


def too_quick(m: Mission, whole: float, wall: float, runs: int | None) -> str | None:
    """Why this command cannot have done the work of the best version: all of it took much less time than the program itself reports for one run."""
    b = m.baseline()
    if runs == 1 or b["metric"] == "wall_seconds" or whole <= wall * MANY:
        return None
    return (f"the whole command took {wall:.3g} s, and the best version's own {b['metric']} is {whole:.3g} s. So this was another version, or it did less work" + ("" if runs else ". If that number holds several runs, "
            "repeat this with --runs <how many>"))


def copy_hint(m: Mission) -> str:
    """Where the best version is when the project already holds a change, and how to time it."""
    folder = snapshot.best_copy(m, m.next_iteration())
    gone = [f for f in ((snapshot.manifest(m, m.next_iteration(), "before") or {}).get("files") or {}) if not (folder / f).exists()]
    return (f"The best version without your change is in {folder}{' (without ' + ', '.join(gone[:3]) + ', too large to be kept: link to the project' + chr(39) + 's own)' if gone else ''}: put timers around its parts there, let it print a line `<part>=<seconds>` for each and still "
            "give the answer, and run it from that folder the way the original runs, with `perfctl time -- <command>`. Your change stays in the project meanwhile")


def edited_early(m: Mission) -> str | None:
    """Said once, when the program was changed before any part time is on record: afterwards the times are of another version."""
    if not on(m) or in_system(m) or m.status() != "active" or not m.baseline() or m.ledger() or timings(m) or leftovers(m) or snapshot.copy_folder(m, m.next_iteration()).is_dir() or not edits(m):
        return None
    return f"aiperf: the program was changed before any part time is on record, and `perfctl check` will ask for them. {copy_hint(m)}"


def not_counted(m: Mission) -> str:
    """Why the last part times for this version are not on record as measured, for a `check` that misses them."""
    row = next((r for r in reversed(read_jsonl(m.root / "timings.jsonl")) if r.get("shares")), None)
    return f" The last timing ({', '.join(row['shares'])}) did not count: {row['why']}." if row and row.get("why") and row["version"] == m.baseline()["iteration"] else ""


def ask_runs(whole: float, wall: float) -> str:
    return (f"the measured command takes {whole:.3g} s and this one took {wall:.3g} s. If the measured command runs the program several times, these shares are too small: repeat this as "
            "`perfctl time --runs <how many times> -- <command>`. If it runs it once, the rest is other work, such as a build: add `--runs 1`")


ELSEWHERE = re.compile(r"\b(docker|podman|nerdctl|kubectl)\b")


def elsewhere(recipe: dict, root) -> bool:
    """Does this command do its work in a container?"""
    return any(ELSEWHERE.search(t) for t in _command_texts(recipe, root)[0])


def other_place(recipe: dict, cmd: list, root) -> str | None:
    """Why the times of this command are not times of the measured one: that runs in a container with its own limits, and this does not."""
    inside = lambda r: any(ELSEWHERE.search(t) for t in _command_texts(r, root)[0])  # noqa: E731
    return ("the measured command runs in a container and this one does not, so it had other processors, memory and files. Run the timed copy in a container with the "
            "same limits") if inside(recipe) and not inside({"command": cmd}) else None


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


BUILDS = re.compile(r"(?:^|[\s;&|(\"'/])(?:gcc|g\+\+|cc|c\+\+|clang|clang\+\+|nvcc|rustc|javac|cythonize|make|ninja|cargo|cmake\s+--build|go\s+(?:build|run)|"
                    r"(?:docker|podman|buildx)\s+build|compose\b[^\n]*(?:\bbuild\b|--build))(?=$|[\s;&|)\"'])")


def builds_itself(recipe: dict, root) -> bool:
    """Does the measured command compile the program? Then each version is built when it is timed. A wrong yes times one binary twice, and nothing is kept."""
    return any(BUILDS.search(t) for t in _command_texts(recipe, root)[0])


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
    todo = "compare the threads that the program, its math libraries and its worker pools start with that limit, and time it with threads equal to it"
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
    """What earlier missions in this project tried, newest first: a line for each version, or what a mission without a judged version had measured."""
    rows = []
    for d in sorted((m.root / "history").glob("[0-9]*"), reverse=True):
        if not (d / "ledger.jsonl").exists():
            base, doc = read_json(d / "baseline.json") or {}, read_json(d / "left.json") or {}
            parts = "; ".join(f"{p['name']} {p['share']:.0%}" for p in (doc.get("parts") or [])[:4] if isinstance(p, dict) and "share" in p)
            tried = "; ".join(str(r["attempt"])[:80] for r in read_jsonl(d / "timings.jsonl")[-20:] if r.get("attempt"))
            if base.get("median") is not None:
                rows.append(f"measured, no change judged: {base.get('metric')} {base['median']:.4g} {base.get('unit') or ''}".rstrip() + (f"; parts: {parts}" if parts else "") + (f"; tried in a copy: {tried}" if tried else ""))
        for r in reversed(read_jsonl(d / "ledger.jsonl")):
            rows.append(f"{'kept' if r['verdict'] == 'accept' else 'dropped'} ({r['gain_pct']:+.0f}%, {r['bottleneck']}): {r['change']}")
    return rows[:most]


def earlier_records(m: Mission, most: int = 3) -> list[str]:
    """Where the whole story of those missions is: the changed files, the numbers and the reasons."""
    return [str(p) for d in sorted((m.root / "history").glob("[0-9]*"), reverse=True) if (p := d / "reports" / "report.md").is_file()][:most]


def reach(m: Mission) -> str:
    """Before the first change towards a number: can it be reached at all? What the parts allow, and the question about the hardware that only a measurement answers."""
    slo, b = m.mission().get("slo") or {}, m.baseline() or {}
    if m.ledger() or slo.get("nobody_named_a_number") or slo.get("target") is None or not b.get("median"):
        return ""
    want, now, doc = float(slo["target"]), float(b["median"]), leftovers(m)
    lower = b["direction"] == "lower"
    if want <= 0 < now and lower and (b.get("unit") in ("s", "ms", "us", "ns") or b.get("metric") == "wall_seconds"):
        return " The target is 0, and no work takes no time: it cannot be reached. Ask the user for the number they need before any change."
    if want <= 0 or (now <= want if lower else now >= want):
        return ""
    need = now / want if lower else want / now
    said = f"The target asks for {need:.3g} times"
    if doc:
        fixed = sum(p["share"] for p in doc["parts"] if NOT_OURS.match(p["why"] or ""))
        if lower and fixed * now > want:
            return f" {said}, and what may not be changed alone takes {fixed * now:.4g} of the {want:.4g} {b.get('unit') or ''}: it cannot be reached. Tell the user this number before any change."
        top = doc["parts"][0] if doc["parts"] else None
        most = 1 / (1 - min(top["share"], 0.999)) if top and top["measured"] else need
        if most < need:
            said += (f", and with {top['name']} gone altogether it would be {most:.3g} times" + (", so more than one part has to shrink" if lower else " with as much running at once as now, so more than one part has "
                     "to shrink, or more has to run at once"))
    return (f" {said}. Before the first change compare it with the hardware's limit: the least work or data there is, divided by the rate this hardware was measured to give. If the target is beyond that, try nothing: tell the user "
            "both numbers and what can be reached, and `perfctl close --stopped \"<both numbers>\"`.")


def remembered(m: Mission, part: str, most: int = 2) -> str:
    """What earlier missions on this program found for this part, until it has a try of its own here."""
    from . import memory
    if _in(part, _tried(m)) or _in(part, _attempted(m)):
        return ""
    try:
        rows = [e for e in memory.same_program(m) if any(same_part(x, [part]) == part for x in _names(str(e.get("bottleneck") or "")))]
        said = "; ".join(memory.line(e) for e in rows[:most])
    except (OSError, ValueError, KeyError, TypeError):
        return ""  # the store is a help, not a condition
    return f" An earlier mission on this program tried here: {said}. Do not repeat what was not kept unless something changed." if said else ""


REST = "time without a name"


def located(does: str, keep: str) -> bool:
    """Does it name a place in the code, and is it more than the words of `--keep` again?"""
    words = lambda t: set(re.findall(r"\w+", t.lower()))  # noqa: E731
    return (len(does.split()) >= 2 or bool(re.search(r"\w:+[A-Za-z_]", does))) and any(words(place) - words(keep) for place in re.findall(r"[\w./:-]*\w(?:\(|\.\w|/\w|_\w|:\d)[\w./:-]*", does))


def paired(keep: list, does: list) -> list:
    """The `--does` lines in the order of the `--keep` lines they speak of, by the words they share; as given when the words do not say it for every one."""
    words = lambda t: {w[:5] for w in re.findall(r"[a-z]{3,}", t.lower())}  # noqa: E731
    if len(does) != len(keep) or len(does) < 2:
        return does
    fit = [[len(words(k) & words(d)) for d in does] for k in keep]
    best = [max(range(len(does)), key=lambda i: row[i]) for row in fit]
    clear = all(row[b] and row.count(row[b]) == 1 for row, b in zip(fit, best))
    return [does[b] for b in best] if clear and len(set(best)) == len(best) else does


def applied(m: Mission) -> list:
    """The commands that changed the system since the last version was judged, as the hook saw them run."""
    named = (read_json(m.mission_path, {}) or {}).get("changes_with")
    if not named or not in_system(m):
        return []
    from . import nudge
    times = [str((read_json(p) or {}).get("judged_at") or "") for p in (m.root / "verdicts").glob("[0-9]*.json")]
    since = max([str((m.baseline() or {}).get("set_at") or ""), *times])
    plain = lambda t: " ".join(likely(t).replace("`", "'").split())[:300]  # noqa: E731  as the hook writes it down
    tries = read_jsonl(m.root / UNDONE)
    done = {r["iteration"] for r in tries if r["back"]}  # an undo that did not bring the number back is a change like any other
    back = {plain(r["by"]) for r in tries if r["iteration"] in done}
    rows = [re.match(r"- (\S+) `([^`]*)`", x) for x in nudge.rows(m)]
    return [r.group(2) for r in rows if r and r.group(1) > since and nudge.same_start(r.group(2), named) and r.group(2) not in back]


def before_judging(keep: list, does: list, changed: bool, known: bool, untimed: str | None, listed: bool = True) -> str | None:
    """What `check` asks before it times a version, so that it is on record in time: `times` of the parts, a `part` of the list, `work` that has to stay, or None.

    `listed`: every named part stands in the list. Under another name the part that was tried would still count as not tried."""
    if changed and not known and not (untimed or "").strip():
        return "times"
    if changed and not listed and not (untimed or "").strip():
        return "part"
    if changed and (len(does) < len(keep) or not all(located(d, k) for d, k in zip(does, keep))):
        return "work"
    return None


def note_leftovers(m: Mission, parts: dict, timed: set, whys: dict) -> dict:
    """Store the list. A reason given for a part before stays, unless the part is named again with a new one."""
    old = read_json(m.root / "left.json")
    old = {p["name"]: p.get("why") for p in old["parts"]} if usable(old) else {}
    rows = [{"name": k, "share": round(v, 4), "measured": k in timed, "why": whys.get(k) or old.get(k)} for k, v in sorted(parts.items(), key=lambda kv: -kv[1])]
    before = read_json(m.root / "left.json") or {}
    rest = whys.get(REST) or (before.get("why_unexplained") if before.get("version") == m.baseline()["iteration"] else None)
    doc = {"version": m.baseline()["iteration"], "parts": rows, "unexplained": round(max(0.0, 1 - sum(parts.values())), 4), "at": now_iso(),
           **({"why_unexplained": rest} if rest else {})}
    write_json(m.root / "left.json", doc)
    return doc


def _tries(m: Mission, since_gain: bool = False) -> list:
    """The part of each version that was measured and was not faster, and of each attempt that was not. A crash or a wrong answer needs a repair, so it
    does not count. `since_gain`: only tries after the last kept change to that part."""
    gained, everywhere = {}, -1  # a kept change to the whole program reached every part
    for r in m.ledger() if since_gain else []:
        if r["verdict"] == "accept" and EVERYTHING in _names(str(r["bottleneck"])):
            everywhere = r["iteration"]
        elif r["verdict"] == "accept":
            gained.update({p: r["iteration"] for p in _names(str(r["bottleneck"]))})
    def same_answer(n: int) -> bool:
        return all(g["held"] for g in (read_json(m.verdict_path(n)) or {}).get("guards") or [])
    return [p for r in m.ledger() if r["verdict"] == "reject" and same_answer(r["iteration"]) for p in _names(str(r["bottleneck"])) if r["iteration"] > max(everywhere, gained.get(p, -1))] + [
        p["part"].lower() for r in attempts(m) for p in r["parts"] if not p["faster"] and r["version"] >= max(everywhere, gained.get(p["part"].lower(), -1))]


def _tried(m: Mission, since_gain: bool = False) -> set:
    return set(_tries(m, since_gain))


def _in(name: str, done: set) -> bool:
    """Was this part, or every part that it joins with +, named in one of those versions?"""
    return name.lower() in done or all(q.strip().lower() in done for q in name.split("+"))


def _attempted(m: Mission) -> set:
    return _tried(m) | {p for r in m.ledger() if r["verdict"] == "accept" for p in _names(str(r["bottleneck"]))}


def won_in_copy(m: Mission) -> set:
    """Parts of the best version that an attempt made faster in a scratch copy, and that no version has brought into the project."""
    now = (m.baseline() or {}).get("iteration")
    return {p["part"].lower() for r in attempts(m) if r.get("version") == now for p in r["parts"] if p["faster"]}


def was_won(m: Mission, name: str) -> bool:
    return _in(name, won_in_copy(m))


NOT_OURS = re.compile(r"\s*not ours\b[\s:,.]+\S+\s+\S+", re.I)  # with a few words on what it is and who says that it stays


def open_parts(m: Mission, doc: dict) -> list[dict]:
    tried, attempted = _tried(m), _attempted(m)
    largest = doc["parts"][0]["name"]
    explained = lambda p: p["why"] and (p["name"] != largest or _in(p["name"], attempted) or NOT_OURS.match(p["why"]))  # noqa: E731
    return [p for p in doc["parts"] if p["share"] >= BIG_PART and not explained(p) and not _in(p["name"], tried)]


def _state(m: Mission, name: str) -> str:
    """What the record says about a big part that is still open."""
    kept = {p for r in m.ledger() if r["verdict"] == "accept" for p in _names(str(r["bottleneck"]))}
    dropped = {p for r in m.ledger() if r["verdict"] != "accept" for p in _names(str(r["bottleneck"]))}
    now = m.baseline()["iteration"]
    scratch = {p["part"].lower(): r["version"] for r in attempts(m) for p in r["parts"] if p["faster"]}
    parts = {name.lower(), *(q.strip().lower() for q in name.split("+"))}
    if any(scratch.get(p) == now for p in parts):
        return "tried in a scratch copy, where its own timer showed less time: bring it into the project and check it"
    if parts & kept:
        return "changed in a version that was kept, and still big"
    if parts & scratch.keys():
        return "tried in a scratch copy of an earlier version"
    if parts & dropped:
        return "tried in a version that did not count, because it failed, was not judged or gave another answer"
    return "not tried yet"


def untouched(m: Mission) -> dict | None:
    """The largest open part that no version and no attempt was ever about, by the last list there is: {"name", "share"}.

    Time without a name counts too when it is more than every part that has one. A list of an earlier version still says which parts nobody
    looked at."""
    last = read_json(m.root / "left.json")
    if not usable(last, ("measured", "why")) or "unexplained" not in last or not last["parts"]:
        return None
    attempted = _attempted(m)
    never = [p for p in open_parts(m, last) if not _in(p["name"], attempted)]
    if last["unexplained"] > max(BIG_PART, last["parts"][0]["share"]) and not last.get("why_unexplained"):
        return {"name": REST, "share": last["unexplained"]}
    return {k: never[0][k] for k in ("name", "share")} if never else None


def unfinished(m: Mission) -> str | None:
    """Everything that is still missing, in one answer, or None when the mission may end.

    It ends when every big part was tried or has a reason, or when the budget is spent. When versions stop being kept, or a gain was
    small, one attempt at every big part is enough: neither says anything about a part that nobody touched."""
    led = m.ledger()
    if spent(m):
        return None
    seen, doc = (m.root / "left.json").exists(), leftovers(m)
    todo = open_parts(m, doc) if doc else []
    if seen and not untouched(m) and (misses(m) >= STALLED or (led and led[-1]["verdict"] == "accept" and led[-1]["gain_pct"] < SMALL_GAIN_PCT)):
        return None
    if not doc:
        return (f"a new best version is in place, so its parts have changed. {split_again(m)}" if seen else f"the parts of the best version are not known. {split(m)}")
    missing = []
    if doc["unexplained"] > BIG_PART and not doc.get("why_unexplained"):
        missing.append(f"{doc['unexplained']:.0%} of the time has no name yet. Find it ({WHERE}) and time all parts. When it is known and nothing here can change it, such as a "
                       f"container that starts: `perfctl close --why \"{REST}=<what you measured that shows it>\"`")
    guessed = [p for p in doc["parts"] if p["share"] >= BIG_PART and not p.get("measured")]
    if guessed:
        missing.append(f"only claimed, not measured: {', '.join(p['name'] for p in guessed)}. {split(m)}")
    if todo:
        first = todo[0]["name"]
        how = "Make one change to the largest, then check it" if in_system(m) else (
            f"Now {first}. {idea(m, first)}That the step has to stay does not mean that its method has to. Then `perfctl check \"<what and why>\" --part \"{first}\" --less none{does(m)}`. {TRY}")
        parts = ", ".join(f"{p['name']} ({p['share']:.0%}, {_state(m, p['name'])})" for p in todo)
        missing.append(f"big parts still open: {parts}. {how}. For a part that cannot get "
                       "faster: `perfctl close --why \"<part>=<what you measured that shows it>\"`. A part is at its limit only when its rate is near what this "
                       "hardware is known to reach, or when changing what could move it (threads against the CPU limit, block or batch size, library, build) "
                       "gained nothing. The largest part needs an attempt all the same, unless it may not be changed at all, such as the measuring script or a container that "
                       "starts: `--why \"<part>=not ours: <what it is and who says it stays>\"`")
    return ". Also ".join(missing) or None


FAILED_TRIES = 2  # tries at one part that gained nothing, from which another view helps more than a third idea of one's own


def failed_tries(m: Mission) -> dict:
    """{part: measured tries that gained nothing since the last kept change to it}"""
    count: dict = {}
    for r in m.ledger():
        if r["verdict"] == "accept" and EVERYTHING in _names(str(r.get("bottleneck") or "")):
            count.clear()  # it reached every part
        for k in _names(str(r.get("bottleneck") or "")):
            count[k] = 0 if r["verdict"] == "accept" else count.get(k, 0) + (r["verdict"] == "reject")
    now = (m.baseline() or {}).get("iteration")
    for r in attempts(m):
        for p in r["parts"]:
            if r.get("version") == now and not p["faster"]:
                count[p["part"].lower()] = count.get(p["part"].lower(), 0) + 1
    return count


def stuck_on(m: Mission) -> str | None:
    """After two tries at one part that gained nothing and without a guide: the guide."""
    count = failed_tries(m)
    part = max(count, key=count.get, default=None)
    if part is None or count[part] < FAILED_TRIES:
        return None
    from . import scenarios
    read = [g for g in guided(m, ever=True, shown=False) if g != scenarios.GENERAL]
    if read:
        return None  # the specialist comes from specialist.py
    return (f"{count[part]} tries at {part} gained nothing. Before another try, read the guide that fits what you measured: `perfctl scenario <id>` (without an id it lists them). It says how "
            "to tell the causes apart, and names one specialist")


TIMER = re.compile(r"perf_counter|monotonic|time\.time\(|clock_gettime|steady_clock|\bprint\(")  # a copy with timers has these of its own


def dropped_lines(m: Mission, cmd: list) -> str | None:
    """Why the files that this command names are not the best version with timers: they hold lines that only a version that was not kept has.

    Files inside an image or behind a script are not seen."""
    from pathlib import Path
    from . import doubts
    top = snapshot.project(m).resolve()
    places = {Path(x) for t in cmd for x in re.split(r"[:=,]", str(t)) if x.startswith("/")}
    places = {p for p in places if p.exists() and len(p.parts) > 2 and p.resolve() != top and top not in p.resolve().parents}
    for r in reversed(m.ledger()):
        n = r["iteration"]
        files = snapshot.changed(m, n) if r["verdict"] == "reject" and snapshot.manifest(m, n, "after") else {}
        best = {x.strip() for f in ((snapshot.manifest(m, m.next_iteration(), "before") or {}).get("files") or {}).values() for x in snapshot.text(m, (f or {}).get("sha"))} if files else set()
        gone = {x.strip() for x in doubts.lines_changed(m, n, files)[0].splitlines() if len(x.strip()) > 8 and not TIMER.search(x)} - best
        names = {Path(f).name for f in files}
        for p in places:
            for f in ([p] if p.is_file() else [p / x for x in names if (p / x).is_file()]):
                try:
                    has = gone & {x.strip() for x in f.read_text(errors="replace").splitlines()} if f.stat().st_size < 2**20 else set()
                except OSError:
                    continue
                if has:
                    return (f"{f} holds lines of version {n}, which was not kept (such as `{sorted(has, key=len)[-1][:100]}`), so these are not times of the best version. Put the timers "
                            "into a fresh copy of it")
    return None


SPAN = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?(?:e[-+]?\d+)?)\s*(us|microseconds?|ms|milliseconds?|s|secs?|seconds?)\b", re.I)


NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def explains_rest(m: Mission, doc: dict) -> bool:
    """Is there a number in the reason for the time without a name, and when it is a time, does it cover at least half of that time?"""
    said = [float(x) * SECONDS[u.lower()] for x, u in SPAN.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", doc["why_unexplained"]))]
    whole = timed_whole(m, [p["name"] for p in doc["parts"]])
    if not said or not whole:
        return bool(re.search(r"\d", doc["why_unexplained"]))
    return sum(said) >= doc["unexplained"] * whole / 2


def only_said(m: Mission) -> str | None:
    """The largest part, when only a sentence without a rate says that it cannot get faster: no try since its last gain, and no two numbers to compare."""
    doc = leftovers(m)
    p = doc["parts"][0] if doc and doc["parts"] else None
    if p and doc["unexplained"] > BIG_PART and doc.get("why_unexplained") and not in_system(m) and not explains_rest(m, doc):
        return REST
    if not p or p["share"] < BIG_PART or not p["why"] or in_system(m) or NOT_OURS.match(p["why"]) or _in(p["name"], _tried(m, since_gain=True)):
        return None
    return None if len(NUMBER.findall(p["why"])) >= 2 else p["name"]


def asks(m: Mission) -> str | None:
    """What `close` asks before a part is given up on words, or after one lost try. It asks at most twice in a mission, and `next` says it too."""
    if (read_json(m.mission_path, {}) or {}).get("sent_back", 0) >= MOST_REFUSALS:
        return None
    there = undo_first(m)
    if there or in_system(m) and not leftovers(m) or spent(m):
        return there
    said, once = only_said(m), tried_once(m)
    if said == REST:
        first = (f"the reason for the {leftovers(m)['unexplained']:.0%} without a name has no number, or one that covers less than half of it. Measure it, such as the same command with an empty program, "
                 f"and write: `perfctl close --why \"{REST}=<what it is>, <seconds you measured> s\"`")
    elif said:
        first = (f"{said} is the largest part, and its reason gives no rate to compare. {idea(m, said)}Try one change to it (`perfctl check`, or `perfctl time --tried` in a copy). When it "
                 f"really is at its limit, give both numbers: `perfctl close --why \"{said}=<the rate you measured> of <the rate this hardware is known to reach>\"`")
    else:
        first = second_try(m, once) if once else None
    return ". Also ".join(x for x in (against_record(m), first) if x) or None


def against_record(m: Mission) -> str | None:
    """A reason whose times are far below what perfctl measured for that part. A time per item is no such thing."""
    doc = leftovers(m)
    whole = timed_whole(m, [p["name"] for p in doc["parts"]]) if doc and not in_system(m) else None
    for p in doc["parts"] if whole else []:
        said = [float(x) * SECONDS[u.lower()] for x, u in SPAN.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", p["why"] or ""))]
        took = p["share"] * whole
        if p["measured"] and p["share"] >= BIG_PART and said and (sum(said) < took / 2 or min(said) > 2 * took) and not re.search(r"\b(per|each|every)\b|\ba (?:row|request|step|call|item)\b", p["why"], re.I):
            return (f"the reason for {p['name']} names {min(said) if min(said) > took else max(said):.3g} s, but perfctl measured {took:.3g} s for it. Give the numbers of the best version's own run, or time the parts again: "
                    f"`--why \"{p['name']}=<what you measured>\"`")
    return None


def tried_once(m: Mission) -> dict | None:
    """The largest part, when it is still a third of the time and fewer than two tries since its last gain say that it cannot get faster.

    One lost try says something about that idea, not about the part. Two rates that were compared do, and so does a part that is not ours."""
    doc = leftovers(m)
    p = doc["parts"][0] if doc and doc["parts"] else None
    if not p or p["share"] < LARGE_PART or in_system(m) or spent(m) or misses(m) >= STALLED or not _in(p["name"], _tried(m)) or p["why"] and (
            NOT_OURS.match(p["why"]) or len(NUMBER.findall(p["why"])) >= 2):
        return None
    tries = _tries(m, since_gain=True)
    lost = max(tries.count(p["name"].lower()), min(tries.count(q.strip().lower()) for q in p["name"].split("+")))
    return p if lost < FAILED_TRIES else None


def second_try(m: Mission, p: dict) -> str:
    """What to do with a part that was given up after one idea."""
    return (f"{p['name']} is still the largest part ({p['share']:.0%}), and fewer than two tries since its last gain say that it cannot get faster. {idea(m, p['name'])}If the try changed only some of what this part does, time its "
            f"steps and take the largest. Then `perfctl check \"<what and why>\" --part \"{p['name']}\" --less none{does(m)}`, or `perfctl time --tried` in a copy. When it really is at its limit, give "
            f"both numbers: `perfctl close --why \"{p['name']}=<the rate you measured> of <the rate this hardware is known to reach>\"`")


def in_one_call(m: Mission) -> str:
    """The one line that supplies everything `close` still misses. Every call of its own makes Claude read the whole conversation again."""
    doc = leftovers(m)
    if not doc or in_system(m):
        return ""
    steps, whys = [], []
    if any(p["share"] >= BIG_PART and not p.get("measured") for p in doc["parts"]):
        steps.append("perfctl time -- <the best version with timers>")
    todo, said = [p["name"] for p in open_parts(m, doc)], only_said(m)
    once = tried_once(m)
    largest = said if said and said != REST else once["name"] if once else todo[0] if todo else None
    if largest:
        steps.append(f"perfctl time --tried \"<what and why>\" --part \"{largest}\" -- <a copy with that one change>")
    whys += [f"--why \"{n}=<what you measured>\"" for n in todo if n != largest]
    if said == REST or doc["unexplained"] > BIG_PART and not doc.get("why_unexplained"):
        whys.append(f"--why \"{REST}=<what it is>, <seconds you measured> s\"")
    if not steps and not whys:
        return ""
    return f". All of it in one call: `{'; '.join([*steps, ' '.join(['perfctl close', *whys])])}`" + (
        ". If the try is faster, bring it into the project and `perfctl check` it instead" if len(steps) and "--tried" in steps[-1] else "")


def next_open(m: Mission) -> dict | None:
    """The largest part of the best version that is still open."""
    doc = leftovers(m)
    return next(iter(open_parts(m, doc)), None) if doc else None


def does(m: Mission) -> str:
    """The part of a `check` command that says where the work that has to stay is done."""
    keep = (m.mission().get("constraints") or {}).get("work_to_keep") or []
    return "" if in_system(m) else "".join(f" --does \"<file:function where the new code still {k[:60].strip()}>\"" for k in keep)


OWN_TIME = re.compile(r"""["']((?:\w+_)?(?:seconds|secs|elapsed|elapsed_s|duration|duration_s|latency|latency_ms|time_s|time_ms|wall_s|ms))["']\s*[:\]]""")


RATE = re.compile(r"(?:^|_)(?:per_s(?:ec(?:ond)?)?|throughput|goodput|tps|rps|qps|(?:tok(?:en)?s?|reqs?|requests?|items|images|imgs?|samples|steps|its?|frames|rows|[kmg]i?b)_s(?:ec)?|hit_?rate|hit_?ratio|bandwidth|efficiency|util(?:ization|isation)?(?:_pct)?)(?:_|$)", re.I)


def scripted(recipe: dict) -> bool:
    """Does the measured command go through a script that Claude wrote for the mission?"""
    return any(".perf/bench/" in str(t) for t in recipe.get("command") or [])


def own_time(recipe: dict, root) -> str | None:
    """The field in which the measured command seems to print its own time, by the text of its scripts."""
    found = [f for t in _command_texts(recipe, root)[0] if "json" in t for f in OWN_TIME.findall(t)]
    return found[0] if found else None


def measures_itself(cmd: list, root) -> str | None:
    """The field with the time, when the command is a script that starts another program and times that: what the script itself adds is not the program's."""
    texts, _ = _command_texts({"command": cmd}, root)
    return next((f for t in texts[1:] if "subprocess" in t and "json" in t for f in OWN_TIME.findall(t)), None)  # of that script, not of the program it starts


def idea(m: Mission, name: str) -> str:
    """One kind of idea for this part, another one after each version or attempt that was about it."""
    parts = _names(name)
    about = [(str(r.get("change") or ""), r["verdict"] != "accept") for r in m.ledger() if parts & _names(str(r["bottleneck"]))]
    about += [(str(r["attempt"]), not p["faster"]) for r in attempts(m) for p in r["parts"] if p["part"].lower() in parts]
    again = ""
    if about and about[-1][1] and re.search(r"\d", about[-1][0]) and sum(bool(lost and re.search(r"\d", said)) for said, lost in about) == 1:
        again = "That try used one setting: a clearly different value may do better. "  # said once for a part
    if len(about) >= len(KINDS):
        return again
    kinds = [next((i for i, words in enumerate(KIND_WORDS) if words.search(said)), None) for said, _ in about]
    left = [i for i in range(len(KINDS)) if i not in kinds]
    return f"{again}An idea not taken yet: {KINDS[left[min(kinds.count(None), len(left) - 1)]]}. " if left else again


def next_part(m: Mission, hint: bool = True) -> str | None:
    """The largest part that is still open, and what to do with it."""
    doc = leftovers(m)
    todo = open_parts(m, doc) if doc else []
    if not todo:
        return None
    p, b = todo[0], m.baseline()
    if doc["unexplained"] > max(p["share"], BIG_PART):
        return None  # the largest part may be the one without a name
    hidden = f". {doc['unexplained']:.0%} of the time has no name yet: find it too" if doc["unexplained"] > BIG_PART else ""
    took = f", {p['share'] * b['median']:.3g} {b.get('unit') or ''}".rstrip() if b["direction"] == "lower" else ""
    how = "" if p["measured"] else " (claimed)"
    inside = "" if in_system(m) else " It is half of the time or more: time the steps inside it, and change the largest." if p["share"] >= HUGE_PART and p["measured"] else ""
    from . import copies
    more = copies.hint(m, len(todo), failed_tries(m).get(p["name"].lower(), 0))
    if was_won(m, p["name"]):
        return (f"The largest part still open is {p['name']} ({p['share']:.0%}{took}){how}. It was faster in a scratch copy: bring that change into the project, then "
                f"`perfctl check \"<what and why>\" --part \"{p['name']}\" --less none{does(m)}`{hidden}")
    return (f"The largest part still open is {p['name']} ({p['share']:.0%}{took}){how}.{inside}{reach(m)}{remembered(m, p['name'])} {'' if in_system(m) or not m.ledger() else idea(m, p['name'])}Make one change to it, then `perfctl check \"<what and why>\" "
            f"--part \"{p['name']}\" --less none{does(m)}`{'' if guided(m) or not hint else '. Its guide: ' + GUIDE}{hidden}{'.' + more if more else ''}")


GUIDE = "`perfctl scenario <id>`, the one that fits what you measured (without an id it lists them)"


def note_guide(m: Mission, key: str, shown: bool = False) -> None:
    """Which guide was read for the best version's parts, for the record. `shown`: perfctl printed it without being asked."""
    append_jsonl(m.root / "timings.jsonl", {"version": (m.baseline() or {}).get("iteration"), "best": False, "guide": key, **({"shown": True} if shown else {}), "at": now_iso()})


def guided(m: Mission, ever: bool = False, shown: bool = True) -> list[str]:
    """The guides read since the best version is in place, or in the whole mission; without `shown` only those Claude asked for."""
    now = (m.baseline() or {}).get("iteration")
    return [r["guide"] for r in read_jsonl(m.root / "timings.jsonl") if r.get("guide") and (shown or not r.get("shown")) and (ever or r["version"] == now)]


def unguarded(m: Mission) -> str | None:
    """A system whose command prints nothing that shows whether the work is still done. The record is open and the original can be measured, but no change can be judged."""
    if not in_system(m) or m.mission().get("guards") or (read_json(m.root / "recipes" / "main.json") or {}).get("outputs"):
        return None
    return ("Nothing shows that the work is still done, so no change could be judged. Before the first change run the same `perfctl start` again with `--guard <field>=min:<limit>` (or max) for a number that the command "
            "prints. If it prints none, let a script in .perf/bench/ run it and one more reading command of the system, such as finished or failed requests, and print both as one JSON line")


def advise(m: Mission) -> dict:
    """The next step, from the files on disk."""
    if not m.baseline():
        return {"action": "baseline", "why": "nothing has been measured yet: run `perfctl measure`"}
    if unguarded(m) and not m.ledger():
        from . import specialist
        return {"action": "guard", "why": ". ".join(filter(None, (unguarded(m), specialist.call(m))))}
    if snapshot.swapped(m):
        return {"action": "check", "why": CUT_OFF}
    try:
        changed = edits(m)
    except snapshot.Incomplete as e:
        return {"action": "check", "why": f"perfctl cannot copy the project's files any more: {e}"}
    going = open_rounds(m)
    if changed and going:
        return {"action": "check", "why": f"version {going['iteration']} is not decided yet after {going['done']} of at most {LOOKS[-1]} rounds: leave the files as they "
                                          "are and run the same `perfctl check` again to go on, or `perfctl use best` to give it up"}
    if changed:
        return {"action": "check", "why": f"{', '.join(list(changed)[:5])} changed since the best version: run `perfctl check \"<what you changed>\"`, "
                                          "or `perfctl use best` to drop the change"}
    led = m.ledger()
    todo = unfinished(m)
    from . import specialist
    stuck = specialist.call(m) or stuck_on(m)
    stuck = stuck + ". " if stuck else ""
    ask = asks(m)
    if not todo and not ask:
        last = specialist.review_call(m)
        return {"action": "close", "why": stuck + "Every big part was tried or has a reason. " + (f"{last}. Then run `perfctl close`" if last else "Run `perfctl close`")}
    if (read_json(m.mission_path, {}) or {}).get("sent_back", 0) >= MOST_REFUSALS:
        return {"action": "close", "why": f"{stuck}`close` has asked twice and will not ask again: the report names what is open. Open now: {todo}. Go on with that if you have an idea left, otherwise run `perfctl close`"}
    but = ", except what `not_covered` names" if snapshot.not_covered(m) else ""
    there = undo_first(m)
    back = (there + ". " if there and there != ask else "" if there or not misses(m) or in_system(m) else
            f"not kept, so the best version is back in place{but}; `perfctl use {led[-1]['iteration']}` brings yours back for a repair. ")
    back += stuck
    from . import copies
    waiting = copies.standing(m)
    if waiting:
        return {"action": "change", "why": back + waiting}
    if not leftovers(m):
        b = m.baseline()
        if led and led[-1]["verdict"] == "accept" and "," in str(led[-1]["bottleneck"]):
            back += "several parts changed at once, so time them again: each gets its own before and after. "
        if in_system(m):
            return {"action": "change", "why": f"{back}where do the {b['median']:.4g} {b.get('unit') or ''} go? {'' if led or stuck else WIDE_LOOK[0].upper() + WIDE_LOOK[1:] + '. '}{SYSTEM_SPLIT}. Then make one change to the largest part and `perfctl check` it"}
        again = split_again(m)
        if again != split(m):
            return {"action": "change", "why": f"{back}where do the {b['median']:.3g} {b.get('unit') or ''} go now? {again}. Then one change to the largest part"}
        return {"action": "change", "why": f"{back}where do the {b['median']:.3g} {b.get('unit') or ''} go? Time the parts in a scratch copy with timers that prints `<part>=<seconds>` lines and still gives the program's answer: "
                                            f"`perfctl time --guide <id> -- <command>`, with the id of the guide that fits. Then change one thing in the largest part. {WHERE}; `perfctl scenario <id>` prints a guide alone, when the system "
                                            "has its own metrics instead of timers"}
    return {"action": "change", "why": back + (ask or next_part(m, not stuck) or todo)}


# The whole list, for `perfctl stuck`. `next` names the one that fits by itself (specialist.py).
def specialists(m: Mission) -> list[dict]:
    from . import scenarios, specialist
    return [{"agent": f"aiperf:{k}", "call_when": v} for k, v in scenarios.specialists().items() if specialist.fits(m, k)]
