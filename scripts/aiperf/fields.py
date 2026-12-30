"""What a measuring command printed, and which of its numbers the user's words mean (D-037).

A hook opens the record from the first command that measures a system. For that it has to read the output as a person would: a number in JSON or in a
sentence, a list of readings, its unit, and names such as `p99_ttft` for "p99 time to first token".
"""
from __future__ import annotations

import json
import re
import statistics

_NUM = r"-?\d+(?:,\d{3})*(?:\.\d+)?"
_UNIT = r"[a-zA-Zµ%]+(?:/[a-zA-Z]+)?"
ASIDE = re.compile(r"\s*\([^()\n]*(?<![A-Za-z\d.])\d[^()\n]*\)")  # "latency (last 50): ..."; "(p95)" is part of the name
LIST = re.compile(rf"([A-Za-z][\w./% -]{{0,60}}?)\s*[:=]\s*\[?\s*({_NUM}(?:\s*(?:,\s+|;\s*|\s/\s){_NUM}){{2,}})\s*\]?\s*({_UNIT})?")
SINGLE = re.compile(rf"(?<![\w.])([A-Za-z][\w./%-]*(?: [A-Za-z(][\w./%()-]*){{0,4}})(?:\s*[:=]\s*|\s+(?=-?\d[\d.,]*\s?(?:{_UNIT})?))({_NUM})(?![\w.]*[:-]\d)(?:\s?({_UNIT})(?![\w=]))?")
COUNT = re.compile(rf"(?<![\w.,])({_NUM})\s+(errors?|failures?|failed|dropped|timeouts?|completed|succeeded|successful)\b", re.I)  # "0 errors, 200 completed"
KINDS = {"time": re.compile(r"^(?:ns|us|µs|ms|s|secs?|seconds?|milliseconds?|microseconds?|min|minutes?)$", re.I),
         "rate": re.compile(r"/(?:s|sec|second|min|minute|h)$|^(?:[tqrf]ps|k?iops|k?hz)$|^(?:.*_)?per_(?:s|sec|second)$", re.I),
         "size": re.compile(r"^[kmgt]?i?b(?:ytes)?$", re.I), "share": re.compile(r"^%$|^(?:pct|percent)$", re.I)}
_THINGS = r"(?:tok(?:en)?s?|reqs?|requests?|items|images|imgs?|samples|steps|its?|frames|rows|[kmg]i?b)"  # `step_s` is a time
RATE_NAME = re.compile(rf"(?:^|[_.]){_THINGS}_s(?:ec)?$|(?:^|[_.])(?:per_s(?:ec(?:ond)?)?|throughput|goodput|tps|rps|qps|iops|fps|[kmg]bps|bandwidth)(?:[_.]|$)", re.I)
TIME_NAME = re.compile(r"(?:^|[_.])(?:ns|us|ms|s|secs?|seconds?|latency|lat|ttft|tpot|itl|time|duration)(?:[_.]|$)", re.I)
SAME = [(r"time[ _-]to[ _-](?:the[ _-])?first[ _-]token", "ttft"), (r"\bfirst[ _-]tokens?\b", "ttft"), (r"(?:inter|between)[ _-]tokens?(?:[ _-]latency)?", "itl"), (r"time[ _-]per[ _-](?:output[ _-])?token", "tpot"),
        (r"\b(\d\d)(?:th|st|nd|rd)[ _-]percentile\b", r"p\1"), (r"\bpercentile[ _-](\d\d)\b", r"p\1"), (r"\bmedian\b", "p50"), (r"\bq(?:uerie|uery|p)s?\b", "req s"), (r"\brps\b", "req s"), (r"\btps\b", "tok s"),
        (r"\b(?:error|failure|drop|timeout|success)s?[ _-]rates?\b", lambda m: re.split(r"[ _-]", m.group())[0])]
WORD = {"tokens": "tok", "token": "tok", "toks": "tok", "requests": "req", "request": "req", "reqs": "req", "seconds": "s", "second": "s", "sec": "s", "secs": "s", "milliseconds": "ms", "millisecond": "ms",
        "lat": "latency", "latencies": "latency", "tput": "throughput", "thpt": "throughput", "mem": "memory", "utilization": "util", "utilisation": "util", "avg": "mean", "average": "mean", "duration": "time"}
ANY_NAME = {"benchmark", "bench", "result", "value", "total", "elapsed", "wall", "run", "time", "latency", "throughput", "mean", "p50", "best", "score", "real", "overall", "end"}  # names that say nothing about what was measured
PAST = re.compile(r"(?:^|_)(?:earlier|previous|before|yesterday|after|history|historical|baseline|target|goal|limit|budget|slo|expected)(?:_|$)", re.I)
STAT = re.compile(r"p\d\d(?:\d|_\d)?|mean|avg|average|median|max|min|std")
TOP = re.compile(rf"^\s*(\d\d(?:\.\d+)?)\s?%(?:\s+in)?\s*[:=]?\s+({_NUM})\s?({_UNIT})?\s*$")  # `99%    45.67ms`, as wrk and hey print a percentile
_STATS = r"(?:min|avg|mean|average|max|mdev|std|stdev|stddev|median|med|p\d\d)"
TOGETHER = re.compile(rf"([A-Za-z][\w %-]*?)?\s*\(?({_STATS}(?:\s?/\s?{_STATS})+)\)?\s*[:=]?\s*({_NUM}(?:\s?/\s?{_NUM})+)\s*({_UNIT})?", re.I)  # `rtt min/avg/max = 1.2/3.4/5.6 ms`
COLUMNS = re.compile(rf"^\s*[A-Za-z][\w./%-]*(?: [A-Za-z][\w./%-]*){{0,2}}\s+{_NUM}\s?(?:{_UNIT})?(?:\s+{_NUM}\s?(?:{_UNIT})?){{2,}}\s*$")  # a row of a table: which column is which stands elsewhere
THOUSANDS = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)([kKMG])(?![\w/%])")
EMPTY = {"s", "ms", "us", "ns", "per", "the", "a", "an", "to", "of", "in", "and", "our", "my", "is", "it", "we", "no", "on", "for", "rate", "pct", "gb", "mb", "at", "with", "more", "than"}


def tokens(text: str) -> list[str]:
    """The words of a goal or of a field's name, in one spelling."""
    text = text.lower()
    for pattern, word in SAME:
        text = re.sub(pattern, word if callable(word) else re.sub(r"^(?=\w)", " ", word) + " ", text)
    out = [WORD.get(w, w) for w in re.findall(r"[a-z]+\d*|\d+", text.replace("_", " "))]
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in out]


def kind(name: str = "", unit: str | None = None) -> str | None:
    """time, rate, size or share, from the unit beside the number or else from the name."""
    found = next((k for k, p in KINDS.items() if unit and p.search(unit)), None)
    return found or ("rate" if RATE_NAME.search(name) else None if re.search(r"(?:^|_)(?:rate|ratio)(?:_|$)", name) else "time" if TIME_NAME.search(name) else "size" if re.search(r"_(?:[kmg]i?b|bytes)$", name, re.I) else "share" if re.search(r"_(?:pct|percent)$", name, re.I) else None)


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _flat(doc: dict, before: str = "", depth: int = 3) -> dict:
    out: dict = {}
    for k, v in doc.items():
        if _number(v):
            out[f"{before}{k}"] = float(v)
        elif isinstance(v, dict) and depth > 1 and "." not in str(k):
            out.update(_flat(v, f"{before}{k}.", depth - 1))
    return out


def _name(words: str) -> str:
    return re.sub(r"\W+", "_", words.lower()).strip("_")


def in_words(text: str) -> dict:
    """{name: [(value, unit, readings)]} from sentences. A list such as `latency: 812, 799, 805 ms` is one entry: its median."""
    out: dict = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):  # a comment, as in what a metrics endpoint prints
            continue
        if RANGE_ROW.match(line) or re.match(r"\s*(?:\S*/)?(?:ba|z|da)?sh: ", line):  # `bash: line 2: bc: command not found`
            continue
        line = ASIDE.sub("", SPREAD.sub("", MEAN.sub(" mean", line[:LONGEST])))
        line = re.sub(r"(?<![\w.])(\d+)m(\d+(?:\.\d+)?)s\b", lambda x: f"{int(x.group(1)) * 60 + float(x.group(2)):.6g} s", line)  # `real 0m8.121s`, as `time` prints it
        big = not re.search(r"mem|rss|disk|size|cache|buffer|heap", line, re.I)  # `512M` of memory stays as printed
        line = THOUSANDS.sub(lambda x: f"{float(x.group(1)) * {'k': 1e3, 'M': 1e6, 'G': 1e9}[x.group(2).replace('K', 'k')]:.12g}" if big or x.group(2) in "kK" else x.group(), line)
        top = TOP.match(line)
        if top:
            out.setdefault("p" + top.group(1).replace(".", "_"), []).append((float(top.group(2).replace(",", "")), top.group(3) or None, 1))
            continue
        for first, names, values, unit in TOGETHER.findall(line):
            names, values = re.split(r"\s?/\s?", names.lower()), [float(x.replace(",", "")) for x in re.split(r"\s?/\s?", values)]
            for name, v in zip(names, values) if len(names) == len(values) else ():
                out.setdefault(_name(f"{first} {name}"), []).append((v, unit or None, 1))
        line = TOGETHER.sub(" ", line)
        if COLUMNS.match(line):
            continue
        for name, many, unit in LIST.findall(line):
            values = [float(x.replace(",", "")) for x in re.findall(_NUM, many)]
            out.setdefault(_name(name), []).append((statistics.median(values), unit or None, len(values)))
        about = ""
        for name, number, unit in SINGLE.findall(LIST.sub(" ", line)):
            known = unit if unit and any(p.search(unit) for p in KINDS.values()) else None
            name = _name(name)
            head = re.fullmatch(rf"(\w+)_(?:{STAT.pattern})", name)  # `ttft_seconds p50=0.2 p99=0.5`: the second one belongs to ttft_seconds as well
            name, about = (f"{about}_{name}", about) if about and STAT.fullmatch(name) else (name, head.group(1) if head else "")
            out.setdefault(name, []).append((float(number.replace(",", "")), known, 1))
        for number, name in COUNT.findall(line):
            if _name(name) not in out:
                out[_name(name)] = [(float(number.replace(",", "")), None, 1)]
    return out


MEAN, SPREAD = re.compile(r"\s*\(mean\s*±\s*(?:σ|sd|std\w*)\)", re.I), re.compile(rf"\s*(?:±|\+/-)\s*{_NUM}\s?(?:{_UNIT})?(?:\s*\[User:[^\]]*\])?")  # `Time (mean ± σ):  1.234 s ± 0.015 s  [User: 1.1 s, System: 0.1 s]`, as hyperfine prints it
RANGE_ROW = re.compile(r"\s*Range\s*\(min\s*(?:…|\.\.+)\s*max\)", re.I)
_WORDS = re.compile(r"[A-Za-z\d][\w.,%$/'-]*")
RUN = 5  # words in a row that make a quotation


def unquoted(text: str, goal: str) -> str:
    """The text without what it repeats of the user's own words: "it is about 400 ms" in the task is no measurement, wherever it is printed again."""
    plain = lambda w: w.lower().strip(".,'-/")  # noqa: E731
    said = [plain(w) for w in _WORDS.findall(goal)]
    runs = {tuple(said[i:i + RUN]) for i in range(len(said) - RUN + 1)}
    if not runs:
        return text
    text = text.replace("\\n", "  ")  # inside JSON
    found = list(_WORDS.finditer(text))
    words, gone = [plain(x.group()) for x in found], set()
    for i in range(len(words) - RUN + 1):
        if tuple(words[i:i + RUN]) in runs:
            gone.update(range(i, i + RUN))
    stretch, some = [], set()
    for i in [*sorted(gone), None]:  # only a quotation with a number in it: the name alone may stand beside a real one
        if stretch and i != stretch[-1] + 1:
            some |= set(stretch) if any(re.search(r"\d", words[k]) for k in stretch) else set()
            stretch = []
        stretch += [i]
    gone = some
    out, at = [], 0
    for i in sorted(gone):
        out += [text[at:found[i].start()], "" if i - 1 in gone else " ... "]
        at = found[i].end()
    return "".join([*out, text[at:]])


OPTION = re.compile(r"(?<![^\s\[(,|])--?[A-Za-z][\w-]*(?:[ =]+(?:\[?<?[A-Z][A-Z_]*>?\]?|-?\d[\w.,]*))?|\(default:?[^()]*\)|\[default:?[^\[\]]*\]", re.I)


def without_options(text: str) -> str:
    """The text without options and their example values: `--trials 5` in a help text or in an echoed command is a setting."""
    return "\n".join(OPTION.sub(" ", x) if "-" in x and not x.lstrip().startswith(("{", "[", '"')) else x for x in text.splitlines() if not re.match(r"\s*usage:", x, re.I))


LONGEST = 1500  # characters of a line of words: these patterns take far too long on a page in one line


PAIR = re.compile(rf"([A-Za-z][\w./%() -]{{0,60}}?)\s*[:=]?\s+(?:(?:went|fell|dropped|rose|improved|changed|moved|goes)\s+)?(?:from\s+)?({_NUM})\s?({_UNIT})?\s*(?:-+>|=>|→|\bto\b)\s*({_NUM})\s?({_UNIT})?(?![\w/]|\.\d)")
WAS, IS = re.compile(r"(?<![a-z])(?:before|old|previous)(?![a-z])", re.I), ("after", "new", "current")


def pairs(text: str) -> dict:
    """{name: {before, after, unit}} where a command that changed something says itself what a number was and is: "p99 latency 812 ms -> 640 ms", or `{"before": {"p99_ms": 812}, "after": ...}`."""
    out: dict = {}
    flat = _flat(whole_json(text) or {})
    for k, v in flat.items():
        for word in IS if WAS.search(k) else ():
            other = WAS.sub(word, k)
            if other in flat:
                out.setdefault(re.sub(r"[._ ]{2,}", "_", WAS.sub("", k)).strip("._ "), {"before": v, "after": flat[other], "unit": None})
    for name, a, u, b, w in PAIR.findall("\n".join(x[:LONGEST] for x in text.replace("\\u2192", "→").splitlines())):
        name = re.split(r"[.!?;]\s+", name)[-1]  # "Applied x. Step time 9 ms -> 8 ms": the sentence before is not part of the name
        known = next((x for x in (w, u) if x and any(p.search(x) for p in KINDS.values())), None)
        if _name(name) and (u == w or not u or not w or kind("", u) == kind("", w) == "time"):
            was, now = float(a.replace(",", "")), float(b.replace(",", ""))
            if u and w and u != w:  # 40 minutes -> 40 s
                was = in_unit(was, "", u, "", w)
            out.setdefault(_name(name), {"before": was, "after": now, "unit": known})
    return {k: v for k, v in out.items() if not PLANNED.search(k)}  # "p95 target 100 ms -> 50 ms" is a plan


SETTING = re.compile(r"(?:^|_)(?:timeouts?|ttl|keep_?alive|interval|grace|back_?off|delay|window|lease|cool_?down|period|deadline|retry\w*|expir\w*|linger|poll\w*|heartbeat)(?:_|$)", re.I)


def settings(cmd: str, name: str, goal: str = "") -> bool:
    """Is this pair what the change set, and no measurement? `set timeout 200ms` prints "timeout 500 ms -> 200 ms"."""
    words = set(tokens(name.replace(".", "_"))) - EMPTY
    if words & (set(tokens(goal)) - EMPTY):
        return False
    return bool(SETTING.search(_name(name))) or bool(words) and words <= set(tokens(re.sub(r"[^A-Za-z\d]+", " ", cmd)))


ESTIMATE = re.compile(r"[\"']?\b(?:estimated?|dry[_ -]?run|predicted|prediction|projected|simulated|simulation|forecast)\b[\"']?(?!\s*[:=]\s*(?:false|no|0)\b)", re.I)  # what a change would do


OWN_TIME = {"elapsed", "total", "wall", "took", "real", "user", "sys", "uptime", "apply", "restart", "deploy", "wait"}  # how long the change itself took
ONE_OF = ({"ttft", "tpot", "itl", "e2e"}, {"p50", "p90", "p95", "p99", "mean", "max", "min"})
PLANNED = re.compile(r"(?:^|_)(?:target|goal|limit|budget|slo|expected|threshold|planned|desired)(?:_|$)", re.I)


def _another(want: set, have: set) -> bool:
    """Do the words of the two names say that they are different numbers?"""
    return bool(OWN_TIME & have - want) or any(group & want and group & have and not group & want & have for group in ONE_OF)


def same_number(name: str, unit: str | None, found: dict) -> str | None:
    """The one of `found` ({name: {unit}}) that is about the same quantity as this field: the same words, or the only one of its kind."""
    want = set(tokens(name.replace(".", "_"))) - EMPTY
    alike = [k for k in found if set(tokens(k)) - EMPTY & want and want <= set(tokens(k)) and kind(k, found[k].get("unit")) in (kind(name, unit), None)]
    of = [k for k in found if kind(name, unit) and kind(k, found[k].get("unit")) == kind(name, unit) and not _another(want, set(tokens(k)))]
    return alike[0] if len(alike) == 1 else of[0] if len(of) == 1 else None


def in_unit(value: float, name: str, unit: str | None, to_name: str, to_unit: str | None) -> float:
    """A time in the unit of another field, where both say theirs."""
    (of, have), (to, one) = _size(value, name, unit), _size(1.0, to_name, to_unit)
    return have / one if of == to == "time" else value


def whole_json(text: str) -> dict | None:
    """The output as one JSON object, also when it is written over several lines."""
    begin = text.find("{")
    if begin < 0:
        return None
    try:
        doc, _ = json.JSONDecoder().raw_decode(text[begin:])
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


CONFIG = re.compile(r"\b(?:config\w*|settings?|args|arguments|options?|param\w*|namespace|flags)\b[^{\n]*$", re.I)


def without_config(text: str) -> str:
    """The text without a JSON object that only lists settings, before the results: `Config: {"timeout_ms": 5000}`."""
    begin = text.find("{")
    if begin < 0:
        return text
    try:
        doc, size = json.JSONDecoder().raw_decode(text[begin:])
    except ValueError:
        return text
    rest, before = text[begin + size:], text[:begin].rsplit("\n", 1)[-1]
    names = _flat(doc) if isinstance(doc, dict) else {}
    only = names and all(SETTING.search(_name(k)) or PLANNED.search(_name(k)) for k in names)
    return text[:begin] + rest if re.search(r"\d", rest) and (CONFIG.search(before) or only) else text


def read(text: str, several: bool = False) -> dict:
    """{name: {value, unit}} of what the command printed: from JSON lines (the median over them), one JSON object, or sentences. A name that stands in several sentences
    is left out, because it may be about different things, unless the command ran `several` times in one line."""
    found: dict = {}
    rows: dict = {}
    says: set = set()
    text = without_config(text)
    for line in text.splitlines():
        if line.lstrip().startswith("{"):
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            for k, v in (_flat(doc) if isinstance(doc, dict) else {}).items():
                rows.setdefault(k, []).append(v)
            says.add(doc.get("unit") if isinstance(doc, dict) and isinstance(doc.get("unit"), str) else None)
    found = {k: statistics.median(v) for k, v in rows.items()}
    if not found:
        whole = whole_json(text) or {}
        found = _flat(whole)
        says.add(whole.get("unit") if isinstance(whole.get("unit"), str) else None)
    if found:
        unit = next(iter(says)) if len(says) == 1 else None  # `{"ttft_p99": 298, "unit": "ms", "completed": 200}`: the unit belongs to the fields of its kind that do not say their own
        own = lambda k: unit and kind(unit=unit) and kind(k) == kind(unit=unit) and not set(tokens(k.replace(".", "_"))) & set(LONG)  # noqa: E731
        return {k: {"value": v, "unit": unit if own(k) else None} for k, v in found.items()}
    return {k: {"value": statistics.median(x[0] for x in v), "unit": v[0][1]} for k, v in in_words(text).items() if k and (len(v) == 1 or several and len({x[1] for x in v}) == 1)}


LONG = {"min": 60.0, "s": 1.0, "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "ns": 1e-9}


def _size(number: float, name: str, unit: str | None) -> tuple[str | None, float]:
    """(kind, value) with times in seconds, so that 12 minutes and 720 s are the same. No kind for a time that does not say its unit: `p95_latency` may be in ms."""
    of = kind(name, unit)
    if of != "time":
        return of, number
    word = next((w for w in tokens(unit or name.replace(".", "_")) if w in LONG and (unit or w != "min") or w.startswith("minute")), None)  # `min_latency` is the smallest one
    return (of, number * LONG["min" if word.startswith("min") else word]) if word else (None, number)


def _stated(goal: str, wanted: str | None) -> list:
    """The numbers with a unit that the user gives for how it is now: "it takes about 12 minutes"."""
    rest = goal.replace(wanted, " ") if wanted else goal
    return [s for n, u in re.findall(rf"(?<![\w.])({_NUM})\s?({_UNIT})(?![\w/])", rest) if (s := _size(float(n.replace(",", "")), "", u))[0] in ("time", "rate") and s[1] > 0]


A_FILE = re.compile(r"[\w./~-]+\.(?:py|sh|js|ts|rb|pl|R|jl|c|cc|cpp|rs|go|java|ipynb|jar)\b")


def pick(goal: str, wanted: str | None, found: dict, leave: list) -> tuple[str | None, list]:
    """(the field that the user means, others that would fit as well). `leave`: fields that say whether the work is still done.

    The unit of the wanted number rules fields out: "under 300 ms" is about no field in items/s. None when the words say nothing about any field."""
    unit = re.search(rf"\d\s?({_UNIT})", wanted or "")
    aim = kind(unit=unit.group(1)) if unit else None
    words, points = set(tokens(A_FILE.sub(" ", goal))), {}  # "generate.py is slow" is about the program, not about a part of it that is called `generate`
    percentile = lambda ws: {w for w in ws if re.fullmatch(r"p\d\d", w)}  # noqa: E731
    asked = percentile(words)
    can = [k for k in found if k not in leave and not PAST.search(k) and (not aim or kind(k, found[k]["unit"]) in (aim, None))]
    if any(percentile(tokens(k)) & asked for k in can):  # the 99th percentile is wanted and printed: no other one is meant
        can = [k for k in can if percentile(tokens(k)) & asked]
    elif asked:
        can = [k for k in can if not {"mean", "max", "min", "std"} & set(tokens(k))]
    now = _stated(goal, wanted)
    apart = lambda k: min((max(s[1] / v, v / s[1]) for s in now if s[0] == of), default=None) if (of := _size(0, k, found[k]["unit"])[0]) and (v := _size(found[k]["value"], k, found[k]["unit"])[1]) > 0 else None  # noqa: E731
    for k in can:
        mine, off = set(tokens(k)), apart(k)
        points[k] = len((mine & words) - EMPTY) - 0.5 * len({w for w in mine if re.fullmatch(r"p\d\d", w)} - asked if asked else ())
        bare = not mine - EMPTY - ANY_NAME  # `benchmark: 298 ms` is the user's step time; a CPU time or another latency is not, only because it is a time too
        if (points[k] > 0 or bare) and (kind(k, found[k]["unit"]) == "rate" and {"throughput"} & words or aim and kind(k, found[k]["unit"]) == aim):
            points[k] += 0.5
        if aim and kind(k, found[k]["unit"]) is None and not (aim == "share" and re.search(r"(?:^|_)(?:rate|ratio)(?:_|$)", k)):
            points[k] -= 1  # one word in common is too little for a number that does not say what it is
        if off is not None:  # the user said how large the number is now
            points[k] = points[k] + 1 if off < 1.2 else 0 if bare and off > 3 else points[k]
    if not points or max(points.values()) <= 0:
        named = any(set(tokens(k)) & words - EMPTY for k in leave)
        fast = re.search(r"\b(?:fast\w*|slow\w*|speed\w*|quick\w*|latenc\w*|time|throughput)\b", goal, re.I)
        only = can[0] if len(can) == 1 and kind(can[0], found[can[0]]["unit"]) in ("time", "rate") and (apart(can[0]) or 1) <= 3 else None
        return (only if only and (fast or not named) else None), []
    top = [k for k in can if points[k] == max(points.values())]
    return top[0], top[1:]


def target(wanted: str | None, name: str, unit: str | None, higher: bool) -> list[str]:
    """`--target N` or `--ratio N` for the user's own number, when its unit is the field's; nothing when that would be a guess."""
    if not wanted:
        return []
    factor = re.search(r"(\d+(?:\.\d+)?)\s?(?:x|times)\b", wanted, re.I)
    if factor and float(factor.group(1)) > 0:
        n = float(factor.group(1))
        return ["--ratio", f"{n if higher else 1 / n:.4g}"]
    got = re.search(rf"({_NUM})\s?({_UNIT})", wanted)
    if not got:
        return []
    if kind(unit=got.group(2)) == kind(name, unit) == "time":  # the field may be in seconds where the user says milliseconds
        (of, value), (known, one) = _size(float(got.group(1).replace(",", "")), "", got.group(2)), _size(1.0, name, unit)
        return ["--target", f"{value / one:.10g}"] if of and known else []
    if kind(unit=got.group(2)) == "share":  # "at least 20% less" is about the number of now, not a share
        return ["--target", got.group(1).replace(",", "")] if kind(name, unit) == "share" and not re.search(r"(?:%|percent)\s*[a-z]|\bby\b", wanted, re.I) else []
    says, have = set(tokens(got.group(2))) - {"per"}, set(tokens(unit or "")) | set(tokens(name))
    same = says and says <= have and (kind(unit=got.group(2)) == kind(name, unit))
    return ["--target", got.group(1).replace(",", "")] if same else []


def guards(found: dict, metric: str, rise: re.Pattern, fall: re.Pattern) -> list[str]:
    """What shows that the work is still done: errors and completed work first; otherwise a throughput beside a time, which may not fall by more than 5%."""
    out = [f"{k}=max:{v['value']:g}" for k, v in found.items() if k != metric and rise.search(k)] + [f"{k}=min:{v['value']:g}" for k, v in found.items() if k != metric and fall.search(k)]
    if not out and kind(metric, found[metric]["unit"]) == "time":
        out = [f"{k}=min:{v['value'] * 0.95:g}" for k, v in found.items() if k != metric and kind(k, v["unit"]) == "rate"][:1]
    return out[:4]
