"""Where a figure in Claude's own words comes from: a command that printed it, AIPERF's own comparison, or nothing that was measured.

Claude's reasons, its lines at the end and its last message are quoted in the record. Code looks up each figure in them (a number with a unit, a share or a factor)
among the numbers that commands printed before, and marks one that it finds nowhere. A number that Claude typed itself (`echo "p99 5 ms"`) is not printed by a measurement.
No figure from Claude's words is used for a gain, a size or a verdict."""
from __future__ import annotations

import re
from pathlib import Path

from .state import read_json, write_json

NUM = r"\d[\d,]*(?:\.\d+)?|\.\d+"
UNIT = (r"%|percent\b|(?:ns|us|\u00b5s|ms|msec|milliseconds?|microseconds?|nanoseconds?|sec|secs|seconds?|s|min|minutes?|m(?=\d)|hours?|h)\b|(?:[KMGT]i?B|[KMGT]bps|[KMGT]iB/s|bytes)(?:/s)?\b|"
        r"(?:tokens?|tok|requests?|req|rows?|items?|images?|samples?|steps?|frames?|ops|queries|iterations?|it)\s?(?:/|per )\s?(?:s|sec|second)\b|(?:fps|rps|qps|W|MHz|GHz)\b|[x\u00d7](?![\w])|times\b(?=\s+(?:as|better|faster|more|less|slower|smaller|larger|fewer|quicker|the|higher|lower|cheaper))|-?fold\b")
FIGURE = re.compile(rf"(?<![\w.])({NUM})(?:\s?[-\u2013]?\s?({UNIT}))?", re.I)
RANGE = re.compile(rf"(?<![\w.])({NUM})(\s*(?:to|and|or|-|\u2013|\u2192|->|vs\.?|instead of|down to)\s*)(?=(?:{NUM})\s?({UNIT}))", re.I)
ABOUT = re.compile(r"(?:~|\u2248|\babout|\baround|\broughly|\bnearly|\balmost|\bapprox\w*\.?|\bover|\bunder|\bsome)\s*$", re.I)
TIME = {"ns": 1e-9, "nanosecond": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "microsecond": 1e-6, "ms": 1e-3, "msec": 1e-3, "millisecond": 1e-3, "s": 1, "sec": 1, "second": 1, "min": 60, "m": 60, "minute": 60, "h": 3600, "hour": 3600}
BYTES = {f"{p}{i}b": (1024 if i else 1000) ** (n + 1) for n, p in enumerate("kmgt") for i in ("", "i")}
MOST = 20_000


def _unit(u: str | None) -> tuple[str, float]:
    """(what it counts, the factor to the base unit)"""
    u = re.sub(r"\s+", "", (u or "").lower()).replace("per", "/") if (u or "").lower() != "percent" else "%"
    if u in ("%", ""):
        return u, 1
    if u in ("x", "\u00d7", "times", "fold", "-fold"):
        return "x", 1
    if (one := u if u in TIME else u.rstrip("s")) in TIME:
        return "time", TIME[one]
    if u.split("/")[0] in BYTES:
        return "bytes" + ("/s" if "/" in u else ""), BYTES[u.split("/")[0]]
    return re.sub(r"s?/(?:s|sec|second)$", "/s", u), 1


def _all(text: str) -> list[tuple[str, str, str]]:
    """[(number, unit, as written)]; `from 9.1 to 0.7 s` gives both the unit."""
    text = re.sub(r"\b(\d+)m(\d+(?:\.\d+)?)s\b", lambda m: f"{int(m.group(1)) * 60 + float(m.group(2)):.6g} s", text)  # what `time` prints
    text = RANGE.sub(lambda m: f"{m.group(1)} {m.group(3)}{m.group(2)}", text)
    return [(m.group(1).replace(",", ""), m.group(2) or "", ("about " if ABOUT.search(text[max(0, m.start() - 14):m.start()]) else "") + m.group(0).strip()) for m in FIGURE.finditer(text)]


def _name(num: str, unit: str) -> str:
    return f"{float(num):.12g} {_unit(unit)[0]} {_unit(unit)[1]:g}"


def _load(d: Path) -> dict:
    return read_json(d / "figures.json") or {"printed": {}, "typed": {}}


def _numbers(text: str) -> dict:
    return {_name(n, u): None for n, u, _ in _all(str(text)[:300_000])}


def typed(d: Path, text: str) -> None:
    """Claude wrote these numbers itself, in a command or a file: when they come back in an output, nothing measured them."""
    doc = _load(d)
    new = {k: 1 for k in _numbers(text) if k not in doc["printed"] and k not in doc["typed"]}
    if new and len(doc["typed"]) < MOST:
        doc["typed"].update(new)
        write_json(d / "figures.json", doc)


def printed(d: Path, text: str, cmd: str) -> None:
    doc = _load(d)
    new = {k: cmd[:200] for k in _numbers(text) if k not in doc["printed"] and k not in doc["typed"]}
    if new and len(doc["printed"]) < MOST:
        doc["printed"].update(new)
        write_json(d / "figures.json", doc)


def as_typed(text: str, sources: list[str]) -> str:
    """The output without the lines that stand word for word in the command or in the script that printed them: `print("p99: 5 ms")` measures nothing."""
    known = "\n".join(sources)
    return "\n".join(x for x in text.splitlines() if not (len(x.strip()) > 3 and re.search(r"\d", x) and re.search(r"[A-Za-z]", x) and x.strip() in known)) if known else text


def _fits(claim: tuple[str, str, str], num: float, kind: str, factor: float, by_us: bool = False) -> bool:
    n, u, says = claim
    of, by = _unit(u)
    v, digits = float(n), len(n.replace(".", "").strip("0"))
    near = 0.5 * 10 ** -len(n.partition(".")[2]) * 1.0001
    if says.startswith("about") and not by_us:
        near = max(near, 0.05 * v)
    if of == kind:
        return abs(num * factor / by - v) <= near
    if kind == "" and of != "x" and digits >= 2:  # a column of a table has its unit in the head
        return abs(num - v) <= near or of == "%" and 0 < num < 1 and abs(num * 100 - v) <= near
    return False


def check(d: Path, text: str | None, goal: str = "") -> dict:
    """{"printed": {figure: command}, "not_measured": [figure]} for the figures in these words. Those of the user's own request are left out."""
    claims = {c[2]: c for c in _all(text or "") if c[1]}
    wanted = [(float(n), *_unit(u)) for n, u, _ in _all(goal) if u]
    known = [(*_split(k), by) for k, by in [*_own(d).items(), *_load(d)["printed"].items()]] if claims else []
    out: dict = {"printed": {}, "not_measured": []}
    for says, c in list(claims.items())[:60]:
        if any(_fits(c, *w) for w in wanted):
            continue
        by = next((k[3] for k in known if _fits(c, *k[:3], k[3].startswith("AIPERF's"))), None)
        if by:
            out["printed"][says] = by
        else:
            out["not_measured"].append(says)
    return {k: v for k, v in out.items() if v}


def _split(k: str) -> tuple[float, str, float]:
    n, _, rest = k.partition(" ")
    of, _, factor = rest.rpartition(" ")
    return float(n), of, float(factor)


def _own(d: Path) -> dict:
    """What AIPERF's code measured or worked out itself."""
    root, got = d.parent.parent, {}
    final = (read_json(root / "mission.json") or {}).get("final_check") or {}
    unit = ((read_json(root / "mission.json") or {}).get("slo") or {}).get("unit") or ""
    for x, u in [(final.get("original"), unit), (final.get("best"), unit), (final.get("times_better"), "x")]:
        if isinstance(x, (int, float)) and x > 0:
            got[_name(f"{x:.12f}", u)] = "AIPERF's own comparison"
    for p in sorted((root / "verdicts").glob("[0-9]*.json")):
        o = (read_json(p) or {}).get("outcome") or {}
        a, b = ((o.get(k) or {}).get("median") for k in ("before", "after"))
        for x, u in [(a, unit), (b, unit), *([(max(a, b) / min(a, b), "x"), (abs(a - b) / a * 100, "%")] if a and b and min(a, b) > 0 else [])]:
            if isinstance(x, (int, float)) and x > 0:
                got[_name(f"{x:.12f}", u)] = "AIPERF's own comparison"
    return got


def note(found: dict | None) -> list[str]:
    """The line below a quotation."""
    if not found:
        return []
    by: dict = {}
    for says, cmd in (found.get("printed") or {}).items():
        by.setdefault(cmd, []).append(says)
    clean = lambda x: " ".join(str(x).split()).replace("`", "'")  # noqa: E731
    L = ["Printed by a command: " + "; ".join(f"{', '.join(v)} ({c if c.startswith('AIPERF') else '`' + clean(c)[:120] + '`'})" for c, v in list(by.items())[:6]) + "."] if by else []
    if found.get("not_measured"):
        L.append(f"**Not backed by a measurement**: {', '.join(found['not_measured'][:20])}. No command that AIPERF saw printed this, so it is Claude's own calculation or estimate.")
    return [" ".join(L), ""]


def without(text: str | None, found: dict | None) -> str:
    """The words without the figures that nothing measured."""
    for x in (found or {}).get("not_measured") or []:
        text = (text or "").replace(x.replace("about ", "", 1), " ")
    return text or ""
