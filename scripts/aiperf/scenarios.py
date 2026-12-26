"""What the user sees -> where to measure first. One short card per scenario, and a general method for everything else.

Cards live in spec/scenarios.json and are printed one at a time by `perfctl scenario`, so they cost nothing until someone asks.
A card names candidate causes and how to tell them apart; the measurement decides, never the card. A problem that fits no card
gets the general method, which needs no list. The reader chooses the card from the list; nothing here guesses it from words.
"""
from __future__ import annotations

import json
from pathlib import Path

SPEC = Path(__file__).resolve().parent.parent.parent / "spec" / "scenarios.json"
LEVELS = {"session": "used in a real session with before and after", "checks": "only its code is tested, no real session",
          "never": "guidance only, never tested"}
GENERAL = "general"


def load() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def card(s: dict) -> str:
    t = s["tested"]
    return "\n".join([f"{s['title']} [{s['id']}]", f"Measure first: {s['first']}", "Then:",
                      *(f"- {r['if']} -> {r['cause']}. Fix: {r['fix']}." for r in s["read"]),
                      f"Proof: {s['proof']}", f"Read if needed: skills {', '.join(s['more'])}. If two fixes did nothing: agent {s['stuck']}.",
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
                "", f"**Proof.** {s['proof']}", "", f"**More.** Skills: {', '.join(f'`{k}`' for k in s['more'])}."]
    return "\n".join(out)
