"""What the user sees -> where to measure first. One short card per scenario, and a general method for everything else.

Cards live in spec/scenarios.json and are printed one at a time by `perfctl scenario`, so they cost nothing until someone asks.
A card names candidate causes and how to tell them apart; the measurement decides, never the card. A problem that fits no card
gets the general method, which needs no list. `closest` finds the card whose words are nearest, so that one is always shown; the reader may
choose another.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

SPEC = Path(__file__).resolve().parent.parent.parent / "spec" / "scenarios.json"
LEVELS = {"session": "used in a real session with before and after", "checks": "only its code is tested, no real session",
          "never": "guidance only, never tested"}
GENERAL = "general"
CLEAR = 3.6  # one word that several fields share, such as "load" or "compute", stays below it


def load() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def card(s: dict) -> str:
    t = s["tested"]
    return "\n".join([f"{s['title']} [{s['id']}]", f"Measure first: {s['first']}", "Then:",
                      *(f"- {r['if']} -> {r['cause']}. Fix: {r['fix']}." for r in s["read"]),
                      f"Proof: {s['proof']}", f"Read if needed: `perfctl skill {' '.join(s['more'])}`. Cause not clear after measuring: before the first change ask agent {s['stuck']} (aiperf:specialist, prompt starts with that name).",
                      f"Tested: {LEVELS[t['level']]} ({t['note']})."])


def specialists() -> dict:
    """{agent: the situations in which to ask it}, from the cards; research-scout is for when no card fits."""
    asks: dict = {}
    for s in load()["scenarios"]:
        asks.setdefault(s["stuck"], []).append(s["title"])
    return {**{k: "; ".join(v) for k, v in asks.items()}, "research-scout": "You measured where the time goes and have no idea left to try"}


def method(doc: dict) -> str:
    m = doc["method"]
    return "\n".join([m["title"], *(f"{i}. {x}" for i, x in enumerate(m["steps"], 1))])


def answer(text: str) -> str:
    """The card with this id, the general method, or the list to choose from. Never a guess from words: the reader knows the case better."""
    doc, key = load(), text.strip().lower()
    if key == GENERAL:
        return method(doc)
    s = next((s for s in doc["scenarios"] if s["id"] == key), None)
    return card(s) if s else listing(doc)


def listing(doc: dict) -> str:
    return "\n".join(["Choose the one closest to what you see, then `perfctl scenario <id>`. None fits, or not sure: `perfctl scenario general`.",
                      *(f"{s['id']}: {s['title']}" for s in doc["scenarios"])])


def ids() -> str:
    """Only the ids, by area: short enough to be shown in every mission."""
    areas: dict = {}
    for s in load()["scenarios"]:
        areas.setdefault(s["area"], []).append(s["id"])
    return "; ".join(f"{k}: {', '.join(v)}" for k, v in areas.items()) + f"; anything else: {GENERAL}"


def stuck_agent(key: str) -> str | None:
    """The one agent that this card names for when its fixes did nothing."""
    return next((s["stuck"] for s in load()["scenarios"] if s["id"] == key), None)


COMMON = set("a an and are as at be by for from get give had has have how i in into is it its make me my no not of off on or our out so than that the their them then they this to too up "
             "us use was we what when where which while why will with you your faster slow slower speed time takes long better".split())


def _words(text: str) -> set:
    one = (re.sub(r"(?<=[a-z]{3})(?<!s)s$", "", w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in COMMON)
    return {re.sub(r"(ing|ed|er|e)$", "", w) if len(w) > 4 else w for w in one}


def _scores(text: str, beside: str = "", failures: bool = True) -> list[dict]:
    """[{id, score, hint, words}] for every card that shares a word with the text, the best first."""
    cards = {s["id"]: (_words(" ".join([s["title"], s["id"].replace("-", " "), *s["seen_as"]])), _words(" ".join([s["first"], *(r["if"] for r in s["read"])]))) for s in load()["scenarios"]
             if failures or s["area"] not in ("operations", "correctness")}
    want = _words(text)
    worth = {w: math.log(len(cards) / (1 + sum(w in names for names, _ in cards.values()))) + 0.2 for w in want}
    score = {k: sum(v * (1.0 if w in names else 0.4 if w in rest else 0.0) for w, v in worth.items()) for k, (names, rest) in cards.items()}
    whole = {}
    for s in (s for s in load()["scenarios"] if s["id"] in cards):  # a phrase that is there as a whole says more than the same words spread over the card
        whole[s["id"]] = max(len(p & want) / len(p) if p else 0 for p in map(_words, [*s["seen_as"], s["id"].replace("-", " ")]))
        score[s["id"]] += 1.5 * max(len(p & want) / len(p) if p else 0 for p in map(_words, s["seen_as"])) if score[s["id"]] else 0
    hint = _words(beside) - want
    rows = [{"id": k, "score": v, "hint": 0.3 * len(hint & cards[k][0]), "words": len(want & cards[k][0]), "of": len(want), "whole": whole[k] == 1} for k, v in score.items() if v]
    return sorted(rows, key=lambda r: -(r["score"] + r["hint"]))


def closest(text: str, bar: float = 0.0, beside: str = "", failures: bool = True) -> str | None:
    """The id of the card whose own words cover these words best, rare words counting more. None when nothing is above the
    bar. `beside`: words that only decide between cards which `text` names already. Without `failures` no card about a failure or a wrong
    answer: the words are a goal of speed, or a part of the time."""
    rows = _scores(text, beside, failures)
    return rows[0]["id"] if rows and rows[0]["score"] > bar else None


def sure(text: str, beside: str = "") -> str | None:
    """The card that a part's name points to clearly: two of its words are the card's own, or all that it says is one of the card's phrases. One shared word is a coincidence too often."""
    rows = [r for r in _scores(text, beside, failures=False) if r["score"] > CLEAR]
    best = rows[0] if rows else None
    return best["id"] if best and (best["words"] >= 2 or best["whole"] and best["words"] == best["of"]) else None


# Cards that are about a GPU or an AI library, and those that are about several GPUs or machines. A job that names neither is shown none of them (D-042).
FOR_ACCELERATORS = {"training", "framework", "memory", "distributed", "kernel"}
ALSO_ON_A_CPU = {"tail-latency", "load-changes", "serving-failures", "cpu-only-inference", "fixed-output-serving", "agents-and-retrieval"}
NEEDS_AN_ACCELERATOR = {"slow-or-sick-gpu", "gpu-not-used", "shared-gpu", "tpu-and-other-accelerators", "wrong-after-speedup"}
SERVICE = {"tail-latency", "load-changes", "serving-failures"}  # about requests, so for a program that serves none they cannot fit
FOR_SEVERAL = {"weak-multi-gpu-scaling", "weak-multi-node-scaling", "straggler", "large-model-layout", "served-model-over-gpus", "lost-training-time", "rl-post-training"}


def fits(s: dict, ai: bool, several: bool, serves: bool = True) -> bool:
    """Can this card be about the job: one that names a GPU or an AI library (`ai`), one on several GPUs or machines (`several`), one that answers requests (`serves`)?"""
    if s["id"] in FOR_SEVERAL and not several:
        return False
    if ai:
        return True
    return not (s["area"] in FOR_ACCELERATORS or s["id"] in NEEDS_AN_ACCELERATOR or s["area"] == "inference" and (s["id"] not in ALSO_ON_A_CPU or not serves))


def candidates(text: str, beside: str = "", most: int = 3, ai: bool = True, several: bool = True, serves: bool = True) -> list[dict]:
    """The cards to choose from when none is sure: the nearest ones to the part's name, then to the goal. Only those that can be about the job (`fits`)."""
    by = {s["id"]: s for s in load()["scenarios"]}
    ok = lambda rows: [r["id"] for r in rows if fits(by[r["id"]], ai, several, serves) and (serves or by[r["id"]]["id"] not in SERVICE)]  # noqa: E731
    part, goal = ok(_scores(text, beside, failures=False)), ok(_scores(beside))  # a part of the time is no failure, but the user's words may name one
    near = part[:1] + goal[:1] + part[1:2] + goal[1:]  # the best for the part and the best for the goal, then the rest
    return [by[k] for k in dict.fromkeys(near)][:most]


def area(key: str) -> str | None:
    return next((s["area"] for s in load()["scenarios"] if s["id"] == key), None)


def exists(key: str) -> bool:
    return key == GENERAL or any(s["id"] == key for s in load()["scenarios"])


def markdown() -> str:
    """docs/SCENARIOS.md, written from the same file so the two cannot differ."""
    doc = load()
    sc = doc["scenarios"]
    n = {k: sum(s["tested"]["level"] == k for s in sc) for k in LEVELS}
    out = ["# Scenarios", "", "Written by `perfctl scenario --markdown > docs/SCENARIOS.md` from `spec/scenarios.json`. Do not edit it by hand.", "",
           "What a user sees, the first cheap measurement, how its result separates the causes, the kind of fix, the proof, and the one agent to call "
           "when stuck. During work, `perfctl scenario` lists them and `perfctl scenario <id>` prints one card. A card lists candidates; the measurement decides.", "",
           f"{len(sc)} scenarios: {n['session']} used in a real session, {n['checks']} with only their code tested, {n['never']} never tested.", "",
           "## " + doc["method"]["title"], "", *(f"{i}. {x}" for i, x in enumerate(doc["method"]["steps"], 1)), "", "## Overview", "",
           "| Scenario | Area | If stuck | Tested | Book chapters |", "| --- | --- | --- | --- | --- |"]
    out += [f"| [{s['title']}](#{s['id']}) | {s['area']} | `{s['stuck']}` | {s['tested']['level']}: {s['tested']['note']} | {s['book']} |" for s in sc]
    for s in sc:
        out += ["", f"<a id=\"{s['id']}\"></a>", f"## {s['title']}", "", f"**Often described as.** {', '.join(s['seen_as'])}.", "",
                f"**Measure first.** {s['first']}", "",
                "| Result | Points to | Kind of fix |", "| --- | --- | --- |", *(f"| {r['if']} | {r['cause']} | {r['fix']} |" for r in s["read"]),
                "", f"**Proof.** {s['proof']}", "", f"**More.** `perfctl skill {' '.join(s['more'])}`."]
    return "\n".join(out)
