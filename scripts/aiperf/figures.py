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
        r"(?:tokens?|tok|requests?|req|rows?|items?|images?|samples?|steps?|frames?|ops|queries|iterations?|it)\s?(?:/|per )\s?(?:s|sec|second)\b|(?:fps|rps|qps|W|MHz|GHz)\b|[x\u00d7](?![\w]|\s*\d)|times\b(?=\s+(?:as|better|faster|more|less|slower|smaller|larger|fewer|quicker|the|higher|lower|cheaper))|-?fold\b")
FIGURE = re.compile(rf"(?<![\w.])({NUM})(?:\s?[-\u2013]?\s?({UNIT}))?", re.I)
RANGE = re.compile(rf"(?<![\w.])({NUM})(\s*(?:to|and|or|-|\u2013|\u2192|->|vs\.?|instead of|down to)\s*)(?=(?:{NUM})\s?({UNIT}))", re.I)
ABOUT = re.compile(r"(?:~|\u2248|\babout|\baround|\broughly|\bnearly|\balmost|\bapprox\w*\.?|\bover|\bunder|\bsome)\s*$", re.I)
TIME = {"ns": 1e-9, "nanosecond": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "microsecond": 1e-6, "ms": 1e-3, "msec": 1e-3, "millisecond": 1e-3, "s": 1, "sec": 1, "second": 1, "min": 60, "m": 60, "minute": 60, "h": 3600, "hour": 3600}
BYTES = {f"{p}{i}b": (1024 if i else 1000) ** (n + 1) for n, p in enumerate("kmgt") for i in ("", "i")}
MOST = 20_000
IN_TITLE = re.compile(rf"\(\s*(?:in\s+|all\s+)?({UNIT})\s*\)", re.I)
WORDS = re.compile(r"[A-Za-z\u00b5%][A-Za-z\u00b5%/]*")
HINTS = [("time", re.compile(r"lat(?:ency|encies)?|time|duration|elapsed|took|wall|real|user|sys|ttft|tpot|itl|rtt|cumtime|tottime|percall|p\d\d(?:\d)?|mean|median|avg|average|max|min|std\w*", re.I)),
         ("%", re.compile(r"ratio|share|frac\w*|util\w*|usage|pct|percent|rate|efficiency|accuracy|hit\w*|miss\w*|overhead|busy|idle|wait\w*", re.I)), ("/s", re.compile(r"throughput|goodput|rate|tps|rps|qps|iops|fps|bandwidth|speed", re.I)),
         ("bytes", re.compile(r"mem\w*|rss|size|bytes|heap|vram|alloc\w*|buffers?|cache", re.I)), ("x", re.compile(r"speedup|times|faster|ratio|factor", re.I))]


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
    u = re.sub(r"s?/(?:s|sec|second)$", "/s", u)
    return {"token/s": "tok/s", "request/s": "req/s", "rps": "req/s", "qps": "req/s", "tps": "tok/s"}.get(u, u), 1


def _all(text: str) -> list[tuple[str, str, str]]:
    """[(number, unit, as written)]; `from 9.1 to 0.7 s` gives both the unit."""
    text = re.sub(r"\b(\d+)m(\d+(?:\.\d+)?)s\b", lambda m: f"{int(m.group(1)) * 60 + float(m.group(2)):.6g} s", text)  # what `time` prints
    text = RANGE.sub(lambda m: f"{m.group(1)} {m.group(3)}{m.group(2)}", text)
    return [(m.group(1).replace(",", ""), m.group(2) or "", ("about " if ABOUT.search(text[max(0, m.start() - 14):m.start()]) else "") + m.group(0).strip()) for m in FIGURE.finditer(text)]


def _name(num: str, unit: str) -> str:
    return f"{float(num):.12g} {_unit(unit)[0]} {_unit(unit)[1]:g}"


def _load(d: Path) -> dict:
    return read_json(d / "figures.json") or {"printed": {}, "typed": {}}


def _units_in(name: str) -> list[tuple[str, float]]:
    """What a bare number under this name or column head may count: `p95_ms` says milliseconds, `latency` only that it is a time ("time?"). A name that says nothing backs no unit."""
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.replace("_", " "))
    words = WORDS.findall(name)
    exact = [_unit(w) for i, w in enumerate(words) if re.fullmatch(UNIT, w, re.I) and w.lower() not in ("x", "min", "times", "m", "h", "it", "ops") or w.lower() in ("pct",)]
    exact = [("%", 1.0) if of == "pct" else (of, by) for of, by in exact]
    if m := re.search(r"\b(\w+?)s? (?:per |/ ?)s(?:ec(?:ond)?)?\b", name, re.I):
        exact = [_unit(f"{m.group(1).lower()}/s"), ("/s?", 1)]
    return exact or [(of + "?", 1) for of, p in HINTS if any(p.fullmatch(w) for w in re.findall(r"[A-Za-z]+\d*", name))]


def _cells(line: str) -> list[str]:
    return [c.strip() for c in (line.strip().strip("|").split("|") if "|" in line else line.split(",") if "," in line else re.split(r"\s{2,}|\t", line.strip()))]


def _numbers(text: str) -> dict:
    """{number with its unit: [the words that stood with it]}. A bare number has the unit that its own name says, or the head of its column."""
    out: dict = {}
    head, last, title = "", "", ""
    for line in str(text)[:300_000].splitlines():
        line, here = line[:4000], []
        found = list(FIGURE.finditer(line))
        if (m := IN_TITLE.search(line)) and len(_cells(line.lstrip("# "))) < 3:  # `timing over 50 steps (ms):` holds for the table below it
            title = m.group(1)
        elif len(WORDS.findall(line)) > 2 and line.rstrip().endswith(":"):
            title = ""
        elif not found and len(_cells(line.lstrip("# "))) > 2:  # the head of a new table: its columns say their units
            title = title if not IN_TITLE.search(line) else ""
        if not found or len(WORDS.findall(line)) > 3 * len(found) and re.search(r"\S\s{2,}\S.*\s{2,}\S", line):
            head = line if len(WORDS.findall(line)) > 1 else head
            last = line if WORDS.search(line) else last
            continue
        for n, u, _ in _all(line):
            if u:
                here.append((_name(n, u), ""))
        cells, heads, end = _cells(line), _cells(head.lstrip("# ")), 0
        for x in found:
            before, end = re.split(r"[,;{}|]", line[end:x.start()])[-1], x.end()
            name = " ".join(WORDS.findall(before.replace("_", " "))[-8:])
            if x.group(2):
                here = [(k, w or name) for k, w in here]
                continue
            num, value = x.group(1).replace(",", ""), x.group(0).strip()
            at = next((i for i, c in enumerate(cells) if value in re.split(r"[\s\"':=]+", c)), None)
            above = heads[at] if at is not None and len(cells) == len(heads) else head
            table = title if len(found) > 2 or len(cells) > 2 else ""
            exact = lambda t: [x for x in _units_in(t) if not x[0].endswith("?")]  # noqa: E731
            own = exact(before) or exact(table) or _units_in(before) or (_units_in(above) if above and len(found) > 0 else []) or ([] if name else _units_in(last))
            here += [(f"{float(num):.12g} {of} {by:g}", name or above) for of, by in own]
        if len(found) == 1 and len(WORDS.findall(line)) > 0 and not found[0].group(2):
            last = line
        for k, w in here:
            if (w := w.lower()) not in out.setdefault(k, []) and len(out[k]) < 8:
                out[k].append(w)
    return out


def bare(text: str) -> list[str]:
    """Every number, whatever stands with it."""
    return list(dict.fromkeys(f"{float(m.group(1).replace(',', '')):.12g}" for m in FIGURE.finditer(str(text)[:300_000])))


def _same_name(a: str, b: str) -> bool:
    """`timeout` and `p95 latency` are two numbers, although both are 200 ms. Without a name on one side nobody can tell."""
    x, y = ({w for w in s.split() if not re.fullmatch(UNIT, w, re.I) and w not in ("to", "of", "in", "is", "at", "the", "a", "p")} for s in (a, b))
    return not x or not y or bool(x & y)


def typed(d: Path, text: str) -> None:
    """Claude wrote these numbers itself, in a command or a file: when they come back in an output, nothing measured them."""
    doc = _load(d)
    old = doc["typed"]
    new = {k: [*old.get(k, []), *w][:12] for k, w in _numbers(text).items() if k not in doc["printed"] and set(w) - set(old.get(k, []))}
    if new and len(doc["typed"]) < MOST:
        doc["typed"].update(new)
        write_json(d / "figures.json", doc)


def printed(d: Path, text: str, cmd: str, sources: list[str] = ()) -> None:
    """`sources`: the command and the files behind it that Claude wrote. A number under the same name in them came from there and not from a measurement."""
    doc = _load(d)
    own = _numbers("\n".join(sources))
    wrote = lambda k: [*doc["typed"].get(k, []), *own.get(k, [])]  # noqa: E731
    new = {k: cmd[:200] for k, w in _numbers(text).items() if k not in doc["printed"] and not ((has := wrote(k)) and all(any(_same_name(a, b) for a in has) for b in w))}
    seen = doc.setdefault("numbers", {})
    others = {n: cmd[:200] for n in bare(text) if n not in seen} if len(seen) < MOST else {}
    if (new or others) and len(doc["printed"]) < MOST:
        doc["printed"].update(new)
        seen.update(others)
        write_json(d / "figures.json", doc)


def as_typed(text: str, sources: list[str]) -> str:
    """The output without the lines that stand word for word in the command or in the script that printed them: `print("p99: 5 ms")` measures nothing."""
    known = "\n".join(sources)
    return "\n".join(x for x in text.splitlines() if not (len(x.strip()) > 3 and re.search(r"\d", x) and re.search(r"[A-Za-z]", x) and x.strip() in known)) if known else text


def _fits(claim: tuple[str, str, str], num: float, kind: str, factor: float, by_us: bool = False) -> bool:
    n, u, says = claim
    of, by = _unit(u)
    v = float(n)
    near = 0.5 * 10 ** -len(n.partition(".")[2]) * 1.0001
    if says.startswith("about") and not by_us:
        near = max(near, 0.05 * v)
    if of == kind:
        return abs(num * factor / by - v) <= near
    if kind.endswith("?") and (of == kind[:-1] or kind == "/s?" and of.endswith("/s") or kind == "bytes?" and of.startswith("bytes")):  # `latency 412`, `ratio 0.42`: the name says what it is and not in which unit
        if of == "%":
            return abs(num - v) <= near or 0 < num < 1 and abs(num * 100 - v) <= near
        scales = (1, 1e3, 1e-3) if of == "time" and len(n.replace(".", "").strip("0")) > 1 else (1,)  # 0.116 under `p99` may be seconds and 116 ms in Claude's words
        return any(abs(num * k - v) <= near for k in scales)
    return False


def _digits(claim: tuple[str, str, str], num: float) -> bool:
    """Was this number printed at all, at the scale of the claim or at a thousand times more or less?"""
    n, u, _ = claim
    v, near = float(n), 0.5 * 10 ** -len(n.partition(".")[2]) * 1.0001
    if len(n.replace(".", "").strip("0")) < 2:
        return v == num
    return any(abs(num * k - v) <= near for k in ((1, 100) if _unit(u)[0] == "%" else (1,) if _unit(u)[0] == "x" else (1, 1e3, 1e-3)))


def check(d: Path, text: str | None, goal: str = "") -> dict:
    """{"printed": {figure: command}, "not_measured": [figure]} for the figures in these words. Those of the user's own request are left out."""
    claims = {c[2]: c for c in _all(text or "") if c[1] and not (float(c[0]) == 100 and _unit(c[1])[0] == "%")}  # "at 100%" is a way of speaking
    wanted = [(float(n), *_unit(u)) for n, u, _ in _all(goal) if u]
    known = [(*_split(k), by) for k, by in [*_own(d).items(), *_load(d)["printed"].items()]] if claims else []
    seen = _load(d).get("numbers") or {}
    out: dict = {"printed": {}, "no_unit": {}, "not_measured": []}
    for says, c in list(claims.items())[:60]:
        if any(_fits(c, *w) for w in wanted):
            continue
        by = next((k[3] for k in known if _fits(c, *k[:3], k[3].startswith("AIPERF's"))), None)
        if by:
            out["printed"][says] = by
        elif by := next((cmd for n, cmd in seen.items() if _digits(c, float(n))), None):
            out["no_unit"][says] = by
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
    slo = (read_json(root / "mission.json") or {}).get("slo") or {}
    unit = slo.get("unit") or ""
    of, by = next(iter([] if unit else _units_in(str(slo.get("outcome_metric") or ""))), _unit(unit))  # `p95_ms` says its unit itself
    for x, u in [(final.get("original"), unit), (final.get("best"), unit), (final.get("times_better"), "x")]:
        if isinstance(x, (int, float)) and x > 0:
            got[f"{x:.12g} {of} {by:g}" if u == unit else _name(f"{x:.12f}", u)] = "AIPERF's own comparison"
    for p in sorted((root / "verdicts").glob("[0-9]*.json")):
        o = (read_json(p) or {}).get("outcome") or {}
        a, b = ((o.get(k) or {}).get("median") for k in ("before", "after"))
        for x, u in [(a, unit), (b, unit), *([(max(a, b) / min(a, b), "x"), (abs(a - b) / a * 100, "%")] if a and b and min(a, b) > 0 else [])]:
            if isinstance(x, (int, float)) and x > 0:
                got[f"{x:.12g} {of} {by:g}" if u == unit else _name(f"{x:.12f}", u)] = "AIPERF's own comparison"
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
    if found.get("no_unit"):
        L.append("Printed, but not seen with this unit: " + "; ".join(f"{says} (`{clean(cmd)[:120]}`)" for says, cmd in list(found["no_unit"].items())[:6]) + ".")
    if found.get("not_measured"):
        L.append(f"**Not backed by a measurement**: {', '.join(found['not_measured'][:20])}. No command that AIPERF saw printed this, so it is the agent's own calculation or estimate.")
    return [" ".join(L), ""]


def without(text: str | None, found: dict | None) -> str:
    """The words without the figures that nothing measured."""
    for x in (found or {}).get("not_measured") or []:
        text = (text or "").replace(x.replace("about ", "", 1), " ")
    return text or ""
