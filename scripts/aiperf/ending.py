"""What is said when Claude ends its turn after /perf: is there a record, is it closed, is it untouched, and is the gain that Claude names the recorded one?

The user gets one line from the record itself, so that it reaches them whatever Claude writes. Claude is sent back once when it names a higher
gain than the record. Nobody is made to keep a record: work without one is only named as such."""
from __future__ import annotations

import re

from . import integrity, light, nudge, trace
from .state import Mission, write_json

FROM = 2  # commands that perfctl did not see, before a session without a mission is named as such
ROOM = 1.05  # a claim this much above the record is only rounded
NUMBER = r"(\d+(?:[.,]\d+)?)"
BETTER = r"(?:faster|quicker|speed-?ups?|improve\w*|better|cheaper|gain\w*|higher|throughput|shorter|less|lower)"
FACTORS = (re.compile(NUMBER + r"\s*(?:x|×|times)(?![\w])[^.,;\n|]{0,25}?\b" + BETTER, re.I), re.compile(r"\b" + BETTER + r"\b[^.,;\n|\d]{0,25}" + NUMBER + r"\s*(?:x|×|times)(?!\w)", re.I))
PERCENT = (re.compile(NUMBER + r"\s*(?:%|percent)\s*" + BETTER, re.I), re.compile(r"\b" + BETTER + r"\s+(?:by|of)\s+(?:about\s+|over\s+)?" + NUMBER + r"\s*(?:%|percent)", re.I))
DENIED = re.compile(r"(?:\bnot|n't|\bnever)\s+(?:\w+\s+){0,2}(?=\d)[^.;\n]{0,40}", re.I)
FROM_TO = re.compile(NUMBER + r"\s*(ms|s|sec|seconds|min)\b[*`]*\s*(?:to|→|->|down to)\s*[*`~]*" + NUMBER + r"\s*(ms|s|sec|seconds|min)\b", re.I)
SECONDS = {"ms": 0.001, "s": 1.0, "sec": 1.0, "seconds": 1.0, "min": 60.0}


def claims(text: str) -> list[tuple[float, ...]]:
    """How many times faster this text says something is. A percentage has two readings, the smaller one first."""
    n = lambda s: float(s.replace(",", "."))  # noqa: E731
    text = DENIED.sub(" ", text)
    out: list = [(n(x),) for p in FACTORS for x in p.findall(text)]
    for x in [n(x) for p in PERCENT for x in p.findall(text)]:
        out.append((1 + x / 100, 100 / (100 - x)) if x < 100 else (1 + x / 100,))
    out += [(n(a) * SECONDS[u.lower()] / (n(b) * SECONDS[v.lower()]),) for a, u, b, v in FROM_TO.findall(text) if n(b)]
    return [c for c in out if c[0] > 1]


def recorded(m: Mission) -> float | None:
    """The gain that counts: the closing comparison, or the best version so far."""
    final = (m.mission().get("final_check") or {}).get("times_better")
    return final or (light.progress(m).get("times_better") if m.baseline() else None)


def too_high(m: Mission, text: str) -> float | None:
    """The highest gain in the text, when it is above the recorded one and the recorded one is not named beside it. A part may well have gained more than the whole."""
    real, said = recorded(m), claims(text)
    if not real or not said or any(abs(v - real) <= 0.02 * real + 0.05 for c in said for v in c):
        return None
    top = max(c[0] for c in said)
    return top if top > max(real, 1) * ROOM else None


def ask(m: Mission, session: str | None, text: str) -> str | None:
    """What Claude is sent back with, once per mission: its message names a higher gain than the record. Whether there is a record at all is the user's choice."""
    if nudge.watched(session) is None or not m.exists() or not light.on(m) or m.status() == "active" or (m.root / nudge.DECLINED).exists():
        return None
    high = too_high(m, text)
    return high and (f"aiperf: your message says {high:.3g} times faster, and the record says {recorded(m):.3g} times for the whole. The recorded gain is the one that counts: write the result again with it. A higher "
                     "number for one part may stay, when it names the part and the recorded gain stands beside it. This reminder comes once.")


FULL = 120_000  # tokens read again by every further call, from where /compact at a natural break pays


def crowded(transcript: str | None) -> str | None:
    """After a kept version the conversation can be shortened without a loss, because the record is on disk. Only the user can do that, so the line is for them."""
    if not transcript or trace.off():
        return None
    try:
        doc = trace.read_session(transcript)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    last = [c for c in (doc or {}).get("calls", []) if not c[1]]  # not those of an agent
    size = sum(last[-1][3:6]) if last else 0
    return (f"Every further step reads more than {FULL:,} tokens of conversation again. A version was just kept and the record is on disk, so this is a good moment to type /compact." if size >= FULL else None)


def tell(m: Mission, session: str | None, text: str, at: str | None = None) -> str | None:
    """The line for the user, from the record and not from Claude; None when it was said already or there is nothing to say."""
    seen = nudge.watched(session)
    if seen is None or (m.root / nudge.DECLINED).exists():
        return None
    status = m.status() if m.exists() else None
    if status in (None, "done", "stopped") and not seen.get("had_one"):
        if seen["alone"] < FROM:
            return None
        line = (f"AIPERF: this session added nothing to the record. The last mission here is closed; its report is {m.root / 'reports' / 'report.md'}. Any gain named above that is not in it is Claude's own number." if status else
                f"AIPERF: no record. No mission was opened, so nothing here was measured or compared by perfctl, and any gain named above is Claude's own number. "
                f"The commands are listed in .perf/{nudge.LOG}.")
        said = nudge.readings(m) if not status else None
        line += f" What the system printed itself: {said}." if said else ""
    elif not m.exists() or not light.on(m):
        return None
    elif not m.mission().get("may_work"):
        said = nudge.readings(m)
        if not said:
            return None
        line = f"AIPERF: the record is open, but its goal was never confirmed, so nothing was measured or compared by perfctl. What the system printed itself: {said}."
    elif not m.baseline():
        line = "AIPERF: the mission was closed before anything was measured." if status in ("done", "stopped") else "AIPERF: the record is open, and nothing is measured yet."
        line += " The goal was never confirmed." if m.mission().get("provisional") else ""
    else:
        kept, led, real = sum(r["verdict"] == "accept" for r in m.ledger()), m.ledger(), recorded(m)
        gain = f"{real:.3g} times better than the original" if real and kept else "no version was kept"
        line = (f"AIPERF record{'' if status in ('done', 'stopped') else ' (still open, not closed)'}: {gain}; {len(led)} version{'' if len(led) == 1 else 's'} checked, {kept} kept. "
                f"Report: {m.root / 'reports' / 'report.md'}")
        line += "\nThe goal was never confirmed, so it is Claude's reading of your request." if m.mission().get("provisional") else ""
        high = too_high(m, text)
        line += f"\nClaude's message says {high:.3g} times; the recorded number counts." if high else ""
        there = light.still_there(m)
        line += f"\nNot kept, and not shown to be undone: {'; '.join(x['change'][:80] for x in there)}." if there else ""
        line += f"\n{full}" if status == "active" and led and led[-1]["verdict"] == "accept" and (full := crowded(at)) else ""
    bad = changed(m)
    line += f"\n{bad}" if bad else ""
    if seen.get("told") == line:
        return None
    write_json(nudge._store(session), dict(seen, told=line))
    return line


def changed(m: Mission) -> str | None:
    """One sentence when the record is not as perfctl last wrote it."""
    found = integrity.verify(m.root)["problems"] if m.exists() else []
    if not found:
        return None
    return (f"The record does not match what perfctl last wrote, so do not rely on it before somebody has looked: {'; '.join(found[:3])}"
            + (f"; and {len(found) - 3} more" if len(found) > 3 else "") + ". `perfctl verify` lists it.")
