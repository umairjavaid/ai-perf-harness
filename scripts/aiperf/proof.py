"""The record as the engineer's proof (D-040): what was slow and how much, why this change and why now, what was left, and how to do it all again.

Code takes the sizes from what commands printed, and the reasons from the words that Claude wrote before a change. It never writes a reason: one that is missing is shown as missing."""
from __future__ import annotations

import json
import re
import shlex
import statistics
import subprocess
import time
from pathlib import Path

from . import fields, figures, flags, nudge, shellwrite, snapshot
from .redact import GONE, likely
from .state import Mission, append_jsonl, read_json, read_jsonl, write_json

WHOLE = 20_000  # characters of Claude's last message
WAIT_S = 1.5  # Claude Code writes its transcript a moment after it calls the hook
TAIL = 3_000_000
MOST_ASKED = 6  # for one request
BECAUSE = re.compile(r"\b(?:because|since|as|so|due\s+to|caus\w+|reason|bottleneck\w*|dominat\w*|largest|biggest|highest|slowest|most\s+of|main|root|wast\w+|wait\w*|limit\w*|"
                     r"saturat\w*|starv\w*|idle|instead\s+of|rather\s+than|(?:should|will|to|would)\s+(?:\w+\s+)?(?:reduce|cut|lower|remove|avoid|raise|increase|improve|free|stop|speed|halve|fix|eliminate|shorten|save))\b|\d\s?(?:%|ms|s|x|us|GB|MB)\b", re.I)
UNDOES = re.compile(r"(?:^|[\s_-])(?:undo|revert|rollback|roll-back|restore|reset|unset|unapply)(?:[\s_-]|$)", re.I)
CHOICE = re.compile(r"\b(?:first|before|largest|biggest|highest|slowest|dominat\w*|most|main|rather\s+than|instead\s+of|smaller|later|next|then|left|not\s+worth|priorit\w*|only)\b", re.I)
CPROFILE = re.compile(r"^\s*\d+(?:/\d+)?\s+(\d+\.\d+)\s+\d+\.\d+\s+\d+\.\d+\s+\d+\.\d+\s+(\S.*)$")
PERCENT_FIRST = re.compile(r"^\s*(\d{1,3}(?:\.\d+)?)\s?%\s+(?:\S+\s+\S+\s+\[[.k]\]\s+)?([A-Za-z_][^|]{1,80}?)\s*$")
PERCENT_LAST = re.compile(r"^[\s|*-]*([A-Za-z_][\w ./:()<>-]{1,60}?)[\s|:=]+(?:[\d.,]+\s*(?:[a-zA-Zµ]+)?[\s|(]+){0,3}(\d{1,3}(?:\.\d+)?)\s?%[\s|)]*$")


# ---- words

def said(path: str | None, upto: str | None, wait: float = WAIT_S, since: str | None = None) -> list[tuple[str, str]] | None:
    """[(kind, text or tool id)] of the main conversation up to this tool call, in order. None when the transcript cannot be read or does not hold the call yet."""
    if not path:
        return None
    end = time.time() + wait
    while True:
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - TAIL))
                raw = f.read().decode("utf-8", "replace")
        except OSError:
            raw = ""
        if not upto and raw or upto and f'"{upto}"' in raw:
            break
        if time.time() > end:
            return None
        time.sleep(0.03)
    out: list = []
    for line in raw.splitlines():
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if not isinstance(doc, dict) or doc.get("isSidechain") or doc.get("type") != "assistant" or since and str(doc.get("timestamp") or "9")[:19] < since[:19]:
            continue
        for b in (doc.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").strip():
                out.append(("text", str(b["text"]).strip()))
            elif isinstance(b, dict) and b.get("type") == "tool_use":
                out.append(("tool", str(b.get("id"))))
                if upto and b.get("id") == upto:
                    return out
    return None if upto else out


def is_reason(text: str) -> bool:
    return len(re.findall(r"[A-Za-z]{2,}", text)) >= 6 and bool(BECAUSE.search(text))


def _whys(d: Path) -> list[dict]:
    return read_jsonl(d / "why.jsonl") if (d / "why.jsonl").is_file() else []


def _figures(d: Path, text: str | None) -> dict:
    """Which figures in these words a command printed before, and which none did."""
    found = figures.check(d, text, str((read_json(d / "begun.json") or {}).get("goal") or ""))
    return {"figures": found} if found else {}


def _together(whys: list[dict]) -> dict:
    out = {"printed": {k: v for w in whys for k, v in ((w.get("figures") or {}).get("printed") or {}).items()},
           "not_measured": list(dict.fromkeys(x for w in whys for x in (w.get("figures") or {}).get("not_measured") or []))}
    return {k: v for k, v in out.items() if v}


NOTHING_RAN = f"Nothing in this command ran, a backup or a measurement in it neither; the original files are stored (`python3 {nudge.PERFCTL} reproduce --to <new folder>` writes them). Then send it again; this comes once"


def reason(d: Path, data: dict, state: tuple[int, int], kind: str, what: str, lacking=None) -> str | None:
    """Before a change: note the words that Claude wrote since the change before it. Returns what to send Claude back with, once for a change that has none.
    `lacking`: given all texts so far, the question for steps that should come before the first change."""
    ti, me, past = data.get("tool_input") or {}, str(data.get("tool_use_id") or ""), _whys(d)
    same = kind == "file" and past and past[-1]["kind"] == "file" and past[-1]["at"] == list(state)
    all_ = said(data.get("transcript_path"), me, since=(read_json(d / "begun.json") or {}).get("at")) if me else None
    if all_ is None:
        try:
            open(data.get("transcript_path") or "", "rb").close()
        except OSError:  # Claude's words cannot be had at all, what was measured is known without them
            first = lacking([]) if lacking and not past and not UNDOES.search(what) and not (d / "why-asked.json").exists() else None
            if first:
                write_json(d / "why-asked.json", [me])
                return f"aiperf: before this change, the record still lacks: {first}. Measure it now if a command can, since after the change it is too late. {NOTHING_RAN}"
        if not same:
            append_jsonl(d / "why.jsonl", {"at": list(state), "kind": kind, "what": what, "tool": me, "text": None, "unread": True})
        return None
    last = max((i for i, (k, v) in enumerate(all_) if k == "tool" and v in {w["tool"] for w in past}), default=-1)
    new = all_[last + 1:]
    asked = read_json(d / "why-asked.json") or []
    after = max((i for i, (k, v) in enumerate(new) if k == "tool" and v in asked), default=None)
    texts = [t for i, (k, t) in enumerate(new) if k == "text" and (is_reason(t) or after is not None and i > after and len(t.split()) >= 5)]
    if not texts and is_reason(str(ti.get("description") or "")):
        texts = [str(ti["description"])]
    first = lacking([t for k, t in all_ if k == "text"]) if lacking and not past and after is None and not UNDOES.search(what) else None
    silent = not texts and not same and after is None and not UNDOES.search(what)
    if (silent or first) and len(asked) < MOST_ASKED:
        write_json(d / "why-asked.json", [*asked, me])
        return ("aiperf: before this change, " + (f"the record still lacks: {first}. Measure it now if a command can, since after the change it is too late, and otherwise write such a line with the reason why it could not be measured or does not apply. " if first else "")
                + ("No reason for the change is on record either, and one that is written after the result proves nothing" if first else "the record lacks the reason, and one that is written after the result proves nothing") * silent
                + (". Say in one or two sentences which measured part it goes after and how large that is, " + "what limits it (computing, memory, data, network, waiting or overhead), " * flags.on("practices") + "why it comes before the others, and what you leave for later. " if silent else "") + NOTHING_RAN)
    text = likely("\n".join(texts[-3:]))[-1500:] if texts else None
    words = next((likely(t)[-600:] for k, t in reversed(new) if k == "text" and len(t.split()) >= 8), None) if not text else None
    if same and not text:
        append_jsonl(d / "why.jsonl", dict(past[-1], what=what, tool=me, text=None, more=True))
        return None
    append_jsonl(d / "why.jsonl", {"at": list(state), "kind": kind, "what": what, "tool": me, "text": text, **_figures(d, text or words), **({"words": words} if words else {}), **({"asked": True} if text and after is not None else {}), **({"more": True} if same else {})})
    return None


def late(d: Path, data: dict, state: tuple[int, int], what: str) -> None:
    """After a command that changed the program: its reason, when it could not be read before it ran or the text did not show that the command writes to the program.
    Only words from before the command count."""
    me, past = str(data.get("tool_use_id") or ""), _whys(d)
    own = [w for w in past if w["tool"] == me]
    if not me or any(w.get("text") or not w.get("unread") for w in own) or any(w["kind"] == "file" and w["at"][0] == state[0] and w.get("text") for w in past):
        return
    all_ = said(data.get("transcript_path"), me, wait=0, since=(read_json(d / "begun.json") or {}).get("at"))
    if all_ is None:
        return
    last = max((i for i, (k, v) in enumerate(all_) if k == "tool" and v in {w["tool"] for w in past if w["tool"] != me}), default=-1)
    texts = [t for k, t in all_[last + 1:] if k == "text" and is_reason(t)]
    if texts:
        append_jsonl(d / "why.jsonl", {"at": list(state), "kind": "file", "what": what, "tool": me, "text": likely("\n".join(texts[-3:]))[-1500:], **_figures(d, "\n".join(texts[-3:]))})


# ---- sizes

NO_PART = re.compile(r"(?:^|_)(?:ttft|tpot|itl|e2e|p\d\d\w*|max|min|std\w*|mdev|stdev|variance|largest|longest|smallest|worst|best|peak|any|time_to\w*|time_per\w*|warm_?up\w*|start_?up\w*|boot|cold_start|hits?|miss\w*|rate|ratio|util\w*|usage|used|accura\w*|"
                     r"errors?|fail\w*|loss|efficien\w*|score|match|speed_?up|duration|elapsed|total|wall|took|real|uptime|trials?|interval|timeout|deadline|target|limit|gain\w*|vs|faster|slower|change[sd]?|confidence|free|available|progress|done|more|within|than|the|is|are|was|about|under|below|above|over|must|should|until|ready|at_most|at_least|up_to|(?:step|iteration|epoch|total|run)_time)(?:_|$)", re.I)  # no part of one whole
MEMORY = re.compile(r"(?:^|_)(?:mem|memory|ram|vram|rss|disk|swap|cache|cpu|gpu|sm)$", re.I)  # a share of these is mostly how full or busy they are
A_WHOLE = {"step", "iteration", "iter", "epoch", "request", "batch", "job", "query", "call", "user", "sy", "sys", "id", "wa", "st", "ni", "hi", "si", "us"}  # alone: the whole itself, or a column of top and vmstat
CODE = re.compile(r"\.so\b|::|\.py\b|\w\(|\[[.k]\]")  # names of functions, which any word may be part of
WHOSE = re.compile(r"^(?:local_|global_|world_)?(?:rank|gpu|node|worker|host|device|replica|pod|step|iter|iteration|epoch|batch|request|run|shard|core|thread|process|pid)s?(?:_?id)?$", re.I)  # a row is one of these, so its columns are the parts
A_PART = re.compile(r"^(?:part|stage|phase|name|component|function|op|operator|operation|kernel|section|span|symbol|layer|module|region|category|area|where|what|activity|event)s?$", re.I)
CELL = re.compile(r"^[~<]?(-?\d[\d,]*(?:\.\d+)?)\s?(ns|us|\u00b5s|ms|s|%)?$")
IN_ALL = re.compile(r"[(\[](?:in\s+)?(ns|us|\u00b5s|ms|s|sec|seconds|milliseconds|%)[)\]]|\bin\s+(ms|seconds|milliseconds|us|ns)\b")


def _is_part(name: str, share_only: bool) -> bool:
    """Can this be a part of one whole? A percentile, a hit rate, the time to start or the benchmark's own running time is none."""
    n = re.sub(r"[^A-Za-z\d]+", "_", name).strip("_")
    n = re.sub(r"_(?:ns|us|ms|s|sec|seconds|pct|percent|share)$", "", n)
    words = set(fields.tokens(n))
    left = {w for w in words - fields.EMPTY - fields.ANY_NAME - A_WHOLE if not w.isdigit()}
    return bool(left) and not NO_PART.search(n) and not (share_only and MEMORY.search(n))


def order(rows: list[dict], whole: float | None = None) -> list[dict]:
    """Largest first, like with like. `whole`: the time that is split, in seconds. What is within it is ranked by its time; a longer one, such as a profile of many steps, by its own share.
    A time that has no share and does not fit into the whole comes last: nobody knows what it is a part of."""
    shares = any("share" in p for p in rows)

    def place(p: dict) -> tuple:
        s, share = p.get("s"), p.get("share")
        if whole and s is not None and s <= 1.05 * whole:
            return (1, 100 * s / whole, s)
        return (1, share, s or 0) if share is not None else (0 if whole or shares else 1, s or 0, 0)
    return sorted(rows, key=place, reverse=True)


QUANTITY = re.compile(rf"(?<![\w.])({fields._NUM})\s?({fields._UNIT})(?![\w])")
NAMED = re.compile(rf"(?<![A-Za-z\d])([A-Za-z][\w.]*_(?:ns|us|ms|s|sec|seconds|per_s|per_sec|per_second))[\"']?\s*[:=]\s*\[?\s*({fields._NUM}(?:\s*,\s+{fields._NUM})*)")
BARE = re.compile(r"(?<![\w.])\d[\d,]*\.\d+(?![\w.%])")


def quantities(text: str, values: dict | None = None) -> dict:
    """{time or rate: the sizes that were printed}, wherever they stand: also in tables and lists that are not read as fields."""
    out: dict = {}
    put = lambda got: got[0] in ("time", "rate") and got[1] and out.setdefault(got[0], {}).setdefault(float(f"{got[1]:.5g}"))  # noqa: E731
    number, unit = lambda n: float(n.replace(",", "")), None  # noqa: E731
    for k, v in (values or {}).items():
        put(fields._size(v["value"], k, v.get("unit")))
    for line in text.splitlines()[:2000]:
        line, had = line[:1000], unit
        for n, u in QUANTITY.findall(line):
            put(fields._size(number(n), "", u))
        for name, many in NAMED.findall(line):
            for n in re.findall(fields._NUM, many):
                put(fields._size(number(n), name, None))
        head = IN_ALL.search(line)
        unit = next((u for u in head.groups() if u), None) if head else had if re.search(r"\d", line) else None  # a unit in the head holds for the rows below it
        for n in BARE.findall(line) if unit and unit != "%" else ():
            put(fields._size(number(n), "", unit))
    return {k: list(v)[:120] for k, v in out.items()}


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.count("|") > 1:
        return [c.strip(" *`") for c in line.strip("|").split("|")]
    return [c.strip() for c in re.split(r"\s{2,}|\t+", line) if c.strip()]


def _columns(head: str, n: int) -> tuple[list[str], str | None]:
    """The names over n cells, and the unit that the line gives for all of them. Prose before a colon is no name."""
    unit = IN_ALL.search(head) if ":" in head else None
    for text in dict.fromkeys((head, head.rsplit(":", 1)[-1])):
        text = re.sub(r"\s*\([^()]*\d[^()]*\)\s*$", "", text)
        for got in (_cells(text), text.split()):
            if len(got) == n:
                return got, next((u for u in unit.groups() if u), None) if unit else None
    return [], None


def table_parts(text: str) -> list[dict]:
    """The parts in a table: its columns where a row is one rank, GPU or step (their median), its rows where a row is one part. A table that does not say its unit is left alone."""
    out, lines, i = [], [re.sub(r"\s+\[\w+\]\s*$", "", x) for x in text.splitlines()[:4000] if x.strip() and not re.fullmatch(r"[\s|:+=-]+", x)], 0

    def row(line: str, name_last: bool) -> list[str] | None:
        """The cells of a row, its name first."""
        for cells in (line.split(), _cells(line)) if line.count("|") < 2 else (_cells(line),):
            cells = [cells[-1], *cells[:-1]] if name_last and cells else cells
            if len(cells) > 1 and all(CELL.match(c) for c in cells[1:]):
                return cells
        return None
    while i < len(lines):
        head, body, names, unit = _cells(lines[i]), [], [], None
        a_part = lambda c: bool(A_PART.match(re.sub(r"\s*\(.*$", "", c)))  # noqa: E731
        named, last = bool(head) and a_part(head[0]), len(head) > 2 and a_part(head[-1]) and not a_part(head[0])
        j = i + 1 + (named and i + 2 < len(lines) and not row(lines[i + 1], last))  # a remark may stand under the head
        while j < len(lines) and (cells := row(lines[j], last)) and (not body or len(cells) == len(body[0])):
            body.append(cells)
            j += 1
        if body and not row(lines[i], last):
            names, unit = _columns(lines[i], len(body[0]))
            names = names if len(body) > 1 or names and WHOSE.match(re.sub(r"\W+", "_", names[0]).strip("_")) else []  # one row alone is a table only for one rank or GPU
            names = [names[-1], *names[:-1]] if last and names else names
        if not names:
            i = max(j, i + 1) if body else i + 1  # none of those rows is the head of another table
            continue
        i = j

        def column(k):
            """(values in seconds or percent, is it a share)"""
            u = re.search(r"(%)|(?:^|[\s_(\[])(ns|us|\u00b5s|ms|s|sec|seconds)[)\]]?$", names[k], re.I)
            got = [CELL.match(b[k]) for b in body]
            units = [(g.group(2) if g else None) or (("%" if u.group(1) else u.group(2).lower()) if u else unit) for g in got]
            if not all(got) or not all(units):
                return None
            share = units[0] == "%"
            vals = [float(g.group(1).replace(",", "")) for g in got]
            return ([v if share else v * fields.LONG.get(fields.WORD.get(x, x), 1.0) for v, x in zip(vals, units)], share)
        cols = {k: c for k in range(1, len(names)) if (c := column(k))}
        first = re.sub(r"\W+", "_", names[0]).strip("_")
        if WHOSE.match(first):
            whole = next((statistics.median(c[0]) for k, c in cols.items() if not c[1] and re.search(r"total|wall|step|e2e|elapsed", names[k], re.I)), 0)
            for k, (vals, share) in cols.items():
                v, name = statistics.median(vals), re.sub(r"\W+", "_", re.sub(r"\s*[(\[].*$", "", names[k])).strip("_").lower()
                if v > 0 and _is_part(name, share) and not re.search(r"^(?:step|iter|epoch|request|batch)(?:_(?:time|ms|s))?$", name):
                    out.append({"name": name, **({"share": v} if share else {"s": v, **({"share": 100 * v / whole} if 0 < v <= whole else {})})})
        elif last or A_PART.match(first):
            rank = lambda k: next((n for n, w in enumerate((r"self|own|exclusive", r"total|sum|^(?:time|ms|s|seconds|duration)\b|time", r"")) if re.search(w, names[k], re.I)), 9)  # noqa: E731
            use = [k for k in cols if not re.search(r"\b(?:avg|average|mean|min|max|med|p\d\d|call|std)", names[k], re.I)]
            time_, share = min((k for k in use if not cols[k][1]), key=rank, default=None), min((k for k in use if cols[k][1]), key=rank, default=None)
            for n, b in enumerate(body):
                got = {**({"s": cols[time_][0][n]} if time_ else {}), **({"share": cols[share][0][n]} if share else {})}
                if got and max(got.values()) > 0 and not re.match(r"(?:total|sum|all|whole|step|overall)\b", b[0], re.I) and (CODE.search(b[0]) or _is_part(b[0], "s" not in got)):
                    out.append({"name": b[0][:100], **got})
    return out

CALLGRIND = re.compile(r"^\s*[\d,]+(?:\s+\(\s*([\d.]+)%\))?(?:\s+[\d,.]+(?:\s+\(\s*[\d.]+%\))?)*\s+([^\s:]*[^:\s]):([A-Za-z_~<(][^\[]*?)(?:\s+\[[^\]]*\])?\s*$")
GPROF = re.compile(r"^\s*(\d+\.\d+)\s+\d+\.\d+\s+(\d+\.\d+)\s+(?:\d+\s+(?:[\d.]+\s+[\d.]+\s+)?)?([A-Za-z_~<].*?)\s*$")
PPROF = re.compile(r"^\s*(\d[\d.]*)\s?([a-zA-Z\u00b5]*)\s+(\d[\d.]*)%\s+[\d.]+%\s+\d[\d.]*\s?[a-zA-Z\u00b5]*\s+[\d.]+%\s+(\S.*?)\s*$")
LINES = re.compile(r"^\s*(\d+)\s+\d+\s+[\d.]+\s+[\d.]+\s+(\d+(?:\.\d+)?)\s{2,}(\S.*?)\s*$")


FRAME = re.compile(r"(?:\(below main\)|_?_?(?:libc_)?start(?:_main|_call_main|_thread)?\S*|_start|clone3?|main|<module>|run_forever|_run_once|run_until_complete|exec|runpy\S*|_run_code|_run_module_code)(?=\s|$|\()")  # around the program: no part of it


def profiler_parts(text: str) -> list[dict]:
    """The rows of callgrind_annotate, gprof, pprof (Go and gperftools) and line_profiler. Their heads are known, so no name has to be judged."""
    kind, out, total, of, scale, where = None, [], None, None, 1.0, ""
    for line in text.splitlines():
        if re.match(r"\s*Ir\b.*\bfile:function", line):
            kind = "callgrind"
        elif re.match(r"\s*%\s+cumulative\s+self\b", line):
            kind = "gprof"
        elif re.match(r"\s*flat\s+flat%\s+sum%", line) or re.match(r"\s*\d+\s+[\d.]+%\s+[\d.]+%\s+\d+\s+[\d.]+%\s+\S", line) and not kind:
            kind = "pprof"
        elif re.match(r"\s*Line #\s+Hits\s+Time", line):
            kind = "lines"
        elif re.match(r"--\s+(?:Auto|User)-annotated source|\s*Call graph\b|\s*granularity:", line):
            kind = None
        if got := re.search(r"([\d,]+)(?:\s+\([\d. ]+%\))?.*\bPROGRAM TOTALS", line):
            total = float(got.group(1).replace(",", ""))
        if got := re.match(r"\s*Total time:\s*([\d.e-]+)\s*s\b", line):
            of = float(got.group(1))
        if got := re.match(r"\s*Function:\s*(\S+)", line):
            where = got.group(1)
        got = CALLGRIND.match(line)
        if got and (kind == "callgrind" or got.group(1)) and "PROGRAM TOTALS" not in line:
            n = float(re.match(r"\s*([\d,]+)", line).group(1).replace(",", ""))
            share = float(got.group(1)) if got.group(1) else 100 * n / total if total else None
            if share and share <= 100:
                out.append({"name": f"{got.group(3).strip()} ({got.group(2).rsplit('/', 1)[-1]})", "share": share})
        elif kind == "gprof" and (got := GPROF.match(line)):
            out.append({"name": got.group(3), "s": float(got.group(2)), "share": float(got.group(1))})
        elif kind == "pprof" and (got := PPROF.match(line)):
            unit = {"": None, "mins": 60.0, "min": 60.0}.get(got.group(2), fields.LONG.get(fields.WORD.get(got.group(2), got.group(2))))
            out.append({"name": got.group(4), **({"s": float(got.group(1)) * unit} if unit else {}), "share": float(got.group(3))})
        elif kind == "lines" and (got := LINES.match(line)):
            out.append({"name": f"line {got.group(1)}{' of ' + where if where else ''}: {got.group(3)}", **({"s": of * float(got.group(2)) / 100} if of else {}), "share": float(got.group(2))})
    seen: dict = {}
    for p in out:
        if p["share"] > 0:
            seen.setdefault(p["name"][:100], dict(p, name=p["name"][:100]))
    if len({n.split(":")[0].rsplit(" of ", 1)[-1] for n in seen if n.startswith("line ")}) > 1:  # several functions, each with its own whole
        seen = {k: {x: y for x, y in v.items() if x != "share" or "s" not in v} for k, v in seen.items()}
    if sum(p.get("share", 0) for p in seen.values()) > 110:  # each row holds what it calls: go down to the first frames that split the time
        rows = sorted((p for p in seen.values() if not FRAME.match(p["name"])), key=lambda p: -p.get("share", 0))
        while len(rows) > 2 and rows[0].get("share", 0) >= 95:
            rows = rows[1:]
        seen = {p["name"]: p for p in rows}
    return once(list(seen.values())) if len(seen) > 1 or seen and kind else []


def once(rows: list[dict]) -> list[dict]:
    """A function that a profile names on several lines, or that was printed again cut to another width, each time with the same size, is one part."""
    out: list = []
    plain = lambda p: re.sub(r"\s*\(\S*\)$|\s*\[[^\]]*\]", "", p["name"]).strip()  # noqa: E731  without the file
    core = lambda p: max(re.sub(r"[(<].*|\.(?:constprop|part|isra|cold)[.\d]*|@.*", " ", plain(p)).split() or [""], key=len).rsplit("::", 1)[-1]  # noqa: E731
    for p in rows:
        size = (p.get("share"), p.get("s"))
        a, one = plain(p), next((q for q in out if (q.get("share"), q.get("s")) == size and (plain(q)[:16] == plain(p)[:16] and len(plain(p)) > 16 or core(q) == core(p) and core(p))), None)
        if one is None:
            out.append(p)
        elif len(a) > len(plain(one)):
            out[out.index(one)] = p
    return out


def _no_load_generator(lines: list) -> list:
    """Without the lines of `wrk` and its like that say how long the test ran and how much its samples spread: they are no parts of the time."""
    out, table = [], False
    for x in lines:
        if re.search(r"\bStdev\b", x) and not re.search(r"\d", x):
            table = True
            continue
        table = table and bool(re.match(r"\s+(?:Latency|Req/Sec)\b", x))
        if not table and not re.match(r"\s*(?:Running \S+ test\b|\d+ requests in\b)", x):
            out.append(x)
    return out


def parts(text: str, values: dict, metric: str | None) -> list[dict]:
    """The parts that an output gives a size for: rows of a profile, shares, and times beside the whole. Largest first, seconds before shares."""
    text = "\n".join(x[:1000] for x in _no_load_generator(text.splitlines()[:4000]))
    if known := profiler_parts(text):
        return order(known)[:15]
    out = {p["name"]: {k: v for k, v in p.items() if k != "name"} for p in table_parts(text)}
    tabled = [set(fields.tokens(re.sub(r"\W+", "_", k))) for k in out]
    again_ = lambda k: any(set(fields.tokens(re.sub(r"\W+", "_", k))) <= x for x in tabled)  # noqa: E731  the same row, read a second time
    whole_table = 0.0
    for line in text.splitlines():
        if m := re.search(r"function calls.* in ([\d.]+) (?:CPU )?seconds", line):
            whole_table = float(m.group(1))
        if m := CPROFILE.match(line):
            where = re.match(r"(.*?)([^/\\]+):(\d+)\((.+)\)$", m.group(2))
            name = f"{where.group(4)} ({where.group(2)}:{where.group(3)})" if where else m.group(2).strip("{}")
            if float(m.group(1)) > 0:
                out.setdefault(name[:100], {"s": float(m.group(1)), **({"share": 100 * float(m.group(1)) / whole_table} if float(m.group(1)) <= whole_table else {}), "profiled": True})
        elif (m := PERCENT_FIRST.match(line)) or (n := PERCENT_LAST.match(line)):
            name, share = (m.group(2), m.group(1)) if m else (n.group(1), n.group(2))
            if 0 < float(share) <= 100 and (CODE.search(line) or _is_part(name, True)) and not again_(name):
                out.setdefault(" ".join(name.split())[:100], {"share": float(share)})
    whole = values.get(metric or "")
    whole = fields._size(whole["value"], metric, whole.get("unit")) if whole else (None, 0)
    tabled += [set(fields.tokens(re.sub(r"\W+", "_", k))) for k in out]
    often = {k: v for k, v in fields.in_words(text[:100000]).items() if len(v) > 1 and k not in values and all(fields.kind(k, x[1]) == "time" for x in v) and len({x[1] for x in v}) == 1 and _is_part(k, False)}
    if len(often) > 1:  # one line for each step
        values = dict(values, **{k: {"value": statistics.median(x[0] for x in v), "unit": v[0][1]} for k, v in often.items()})
    for k, v in values.items():
        of, size = fields._size(v["value"], k, v.get("unit"))
        if k == metric or k in ("requests_in", "running") or k.startswith("function_calls") or size <= 0 or fields.PAST.search(k) or not _is_part(k, of == "share") or again_(k):
            continue
        if of == "time":
            out.setdefault(k, {"s": size, **({"share": 100 * size / whole[1]} if whole[0] == "time" and 0 < size <= whole[1] else {})})
        elif of == "share" and size < 100:
            out.setdefault(k, {"share": size})
    rows = [{"name": k, **v} for k, v in out.items()]
    shares = [x["share"] for x in rows if "share" in x and "s" not in x and x["name"] in values]
    if sum(shares) > 110:  # more than one whole: how busy or full several things are
        rows = [x for x in rows if "s" in x or x["name"] not in values]
    rows = once(rows)
    rows = without_the_sum(rows)
    return order(rows, whole[1] if whole[0] == "time" else None)[:15] if len(rows) > 1 else rows


NO_WHOLE = re.compile(r"(?:^|_)(?:total|wall|elapsed|working)(?:_|$)", re.I)  # the name of a whole, not of a part
WHOLE_NAME = re.compile(r"(?:^|_)(?:step|iter(?:ation)?|epoch|batch|request|latency|e2e|end_to_end|total|wall)(?:_(?:time|total))?(?:_(?:ns|us|ms|s|sec|seconds))?$", re.I)


def without_the_sum(rows: list[dict]) -> list[dict]:
    """Without `step_ms`, when the other times printed beside it add up to it: it is the whole, and would always be the largest part."""
    big = max((x for x in rows if "s" in x), key=lambda x: x["s"], default=None)
    rest = [x["s"] for x in rows if "s" in x and x is not big]
    whole = len(rest) > 1 and WHOLE_NAME.search(re.sub(r"\W+", "_", big["name"])) and abs(sum(rest) - big["s"]) <= 0.05 * big["s"]
    return [x for x in rows if x is not big] if whole else rows


def _named(name: str, text: str) -> bool:
    bare = re.sub(r"\s*\(.*$", "", name)
    words = set(fields.tokens(bare.replace(".", "_"))) - fields.EMPTY - fields.ANY_NAME
    return bool(words) and words <= set(fields.tokens(text))


def _size(p: dict) -> str:
    s = p.get("s")
    t = "" if s is None else f"{s:.3g} s" if s >= 1 else f"{s * 1000:.3g} ms" if s >= 1e-3 else f"{s * 1e6:.3g} us"
    return t + (f" ({p['share']:.0f}%)" if t and "share" in p else f"{p['share']:.3g}%" if "share" in p else "")


def without_the_whole(m: Mission, d: Path, rows: list[dict]) -> list[dict]:
    """The rows with parts only: the user's own number is the whole, under each name that it was printed with, and one number alone is no part of anything. When a command first ran, its whole was often not known yet."""
    from . import trace
    slo = m.raw().get("slo") or {}
    metric, words = slo.get("outcome_metric"), lambda k: frozenset(fields.tokens(k.replace(".", "_")))
    names = {x for x in (metric, slo.get("also")) if x} | {p[2] for r in rows if (p := trace._pair(r, metric, slo.get("unit")))}
    whole, out = {words(k) for k in names}, []
    for r in rows:
        if r.get("parts"):
            left = [p for p in r["parts"] if words(p["name"]) not in whole]
            if len(left) == 1 and len(left) == len(r["parts"]) and left[0]["name"] in (r.get("values") or {}) and "gpu_working_share_pct" not in (r.get("values") or {}):  # one kernel of a GPU profile is a part of the GPU's time
                left = []
            r = dict({k: v for k, v in r.items() if k != "parts"}, **({"parts": left} if left else {}))
        out.append(r)
    return out


def _whole(rows: list[dict], upto: int) -> float | None:
    """The time that the parts are parts of, in seconds: the user's number as it was printed last, or else the total of a table with a share for each part."""
    got = [r["whole"] for r in rows[:upto] if r.get("whole")]
    of = [100 * p["s"] / p["share"] for r in rows[:upto] for p in r.get("parts") or [] if p.get("s") and p.get("share", 0) >= 1 and not p.get("profiled")]  # under a profiler a run takes longer
    return got[-1] if got else statistics.median(of) if of else None


def _sized(rows: list[dict], upto: int, since: int) -> tuple[list[dict], list[str]]:
    """The parts as they were last measured between two rows, in order, and the commands that printed them."""
    seen: dict = {}
    for r in rows[since:upto]:
        if r.get("parts") and not _too_little(r["parts"], _whole(rows, upto)):
            seen[r["key"]] = r
    got = order(once([p for r in seen.values() for p in r["parts"]]), _whole(rows, upto))
    return ([], []) if _too_little(got, _whole(rows, upto)) else (got, [r["key"] for r in seen.values()])


def _too_little(got: list[dict], whole: float | None) -> bool:
    """Do these rows cover only a small share of the whole? Then the large part is somewhere else, and the first of them is not the largest."""
    shares = [p["share"] if "share" in p else 100 * p["s"] / whole if whole and p.get("s") is not None else None for p in got]
    return bool(got) and None not in shares and max(shares) < 30 and sum(shares) < 50


SHARE = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b)", re.I)


def says_larger(got: list[dict], words: str | None) -> bool:
    """Does Claude's own split name a part several times as large as the largest one that code recognised? Then code did not recognise the split."""
    said = [float(x) for x in SHARE.findall(re.sub(r"\d+(?:\.\d+)?\s?% (?:faster|better|less|slower|improvement|gain|speed\w*)", "", words or ""))]
    return bool(got) and got[0].get("share") is not None and any(3 * got[0]["share"] < x <= 100 for x in said)


def _cell(text: str, most: int = 160) -> str:
    return " ".join(str(text).split()).replace("|", "\\|").replace("`", "'")[:most]


def short(cmd: str, most: int = 200) -> str:
    """A command for a table. A long one keeps its start and its end, where the name of the measurement often stands."""
    whole = _cell(cmd, 10 ** 6)
    return whole if len(whole) <= most else f"{whole[:most // 2]} [...] {whole[-(most // 2):]}"


def _quote(text: str) -> list[str]:
    return ["> " + line.strip() for line in str(text).splitlines() if line.strip()]


def changes(d: Path, rows: list[dict]) -> list[dict]:
    """Every change in order, with the words that belong to it and the parts that were measured before it."""
    from . import trace
    whys, out, since = _whys(d), [], 0
    system = [i for i, r in enumerate(rows) if r.get("change")]
    for c, i in enumerate(system):
        out.append({"row": i, "what": rows[i]["cmd"], "kind": "system", "why": [w for w in whys if w["kind"] == "system" and w["at"][1] == c]})
    for p in sorted(d.glob("v[0-9]*.json"))[1:]:
        v, doc = int(p.stem[1:]), read_json(p) or {}
        if trace.only_built(d, v):
            continue  # what a compiler wrote is no change
        i = next((k for k, r in enumerate(rows) if r["version"] >= v), len(rows))
        out.append({"row": i, "what": ", ".join(f"{f} ({how})" for f, how in (doc.get("changed") or {}).items()), "kind": "file", "version": v, "files": list(doc.get("changed") or {}), "new": all(how == "added" for how in (doc.get("changed") or {}).values()), "why": [w for w in whys if w["kind"] == "file" and w["at"][0] == v - 1]})
    out.sort(key=lambda x: x["row"])
    for x in out:
        x["parts"], x["by"] = _sized(rows, x["row"], since)
        since = x["row"] if x["parts"] else since
        x["text"] = "\n".join(dict.fromkeys(w["text"] for w in x["why"] if w.get("text"))) or None
        if says_larger(x["parts"], x["text"]):
            x["parts"], x["by"] = [], []
    for n, x in enumerate(out):  # a plan for several changes stands before the first of them
        stems = {Path(f).stem.lower() for f in x.get("files") or []}
        early = next((k for k in range(n - 1, -1, -1) if out[k]["text"] and "before" not in out[k] and any(len(s) > 2 and re.search(rf"\b{re.escape(s)}\b", out[k]["text"].lower()) for s in stems)), None) if not x["text"] else None
        if early is not None:
            x.update(text=out[early]["text"], before=early + 1)
    return out


def section(d: Path, rows: list[dict]) -> list[str]:
    """Bottlenecks with their sizes, the order, the reason for each change and what was left."""
    todo = changes(d, rows)
    L = ["## What was slow, and why each change was made", "", "The sizes are what the commands printed; parts may overlap. The reasons are the agent's own words from before the change. Code compares them by name with what was measured, and says below each which of its figures a command had printed. No figure from them is used for a size, a gain or a verdict.", ""]
    if not todo:
        got, by = _sized(rows, len(rows), 0)
        return L + (_table(got, by, d) if got else ["AIPERF recognised no sizes of parts in what was printed.", ""])
    named: list = []
    have: list = []
    for n, x in enumerate(todo, 1):
        if x["parts"]:
            have = x["parts"]
            L += [f"### Measured before change {n}", "", *_table(have, x["by"], d)]
        L += [f"### Change {n}: {short(x['what'], 400)}", ""]
        if x["text"]:
            when = ", given when it was asked for" if any(w.get("asked") for w in x["why"]) else f", given before change {x['before']}, where it names this file" if x.get("before") else ""
            L += [f"Reason{when}:", "", *_quote(x["text"]), "", *figures.note(_together(todo[x["before"] - 1]["why"] if x.get("before") else x["why"]))]
        elif words := next((w["words"] for w in x["why"] if w.get("words")), None):
            L += ["**Reason: missing.** The agent wrote this before it, which names no cause and no size:", "", *_quote(words), "", *figures.note(_together(x["why"]))]
        elif x.get("new"):
            L += ["It only adds files, so no reason was asked for.", ""]
        else:
            L += ["**Reason: missing.** " + ("The agent's words could not be read." if any(w.get("unread") for w in x["why"]) or not x["why"] else "The agent gave none before the change."), ""]
        hit = [k for k, p in enumerate(have) if x["text"] and _named(p["name"], x["text"])]
        if not have:
            L.append("- Order: AIPERF recognised no size of a part in what was printed before it, so the record cannot show whether this was the largest.")
        elif not hit:
            L.append(f"- Order: {'its words name none of the measured parts' if x['text'] else 'not explained'}. The largest one was {have[0]['name']}, {_size(have[0])}.")
        else:
            k, larger = hit[0], [p["name"] for p in have[:hit[0]] if p["name"] not in named]
            L.append(f"- Order: it names {have[k]['name']}, {_size(have[k])}, number {k + 1} of {len(have)} by size." + (f" Larger, and not named for a change before: {', '.join(larger[:4])}." if larger else ""))
            named += [have[j]["name"] for j in hit]
        if x["text"] and not CHOICE.search(x["text"]):
            L.append("- Why it came before others: **missing**.")
        L.append("")
    everything = {p["name"]: p for r in rows for p in r.get("parts") or []}
    left = order([p for p in everything.values() if p["name"] not in named], _whole(rows, len(rows)))
    if left:
        L += ["### Measured and not named as the reason for any change", "", ", ".join(f"{p['name']} {_size(p)}" for p in left[:10]) + ". Why they were left stands only in the agent's words, if anywhere.", ""]
    return L


def _table(got: list[dict], by: list[str], d: Path) -> list[str]:
    mine = list(dict.fromkeys(x for c in by if (x := written_here(d, c))))
    care = f" Written during the job: {', '.join(mine[:4])}. Sizes that such code prints itself are only as good as that code." if mine else ""
    return ["| Part, largest first | Size |", "| --- | --- |", *[f"| {_cell(p['name'], 100)} | {_size(p)} |" for p in got[:10]], "", f"Printed by {', '.join(f'`{short(c, 240)}`' for c in by[:4])}.{care}", ""]


# ---- the six responsibilities

LAYERS = {  # by the words of commands, of printed names and of reasons
    "GPU compute": r"gpu|cuda|kernel|sm|flops|tensor|compute|forward|backward|matmul|nsight|nvidia",
    "GPU memory": r"vram|kv|oom|hbm|fragmentation|offload|cache_hit|gpu_mem\w*|memory_bandwidth",
    "CPU": r"cpu|numa|thread\w*|governor|core|cores|python|gil|affinity|pin\w*|tokeni[sz]\w*",
    "host memory": r"ram|rss|hugepage\w*|swap|page|malloc|shm|dram",
    "storage and data": r"disk|io|iops|nvme|s3|dataset|dataloader|data|loader|load|checkpoint\w*|read|shard\w*|decode",
    "network": r"network|nic|nccl|rccl|allreduce|collective\w*|rdma|infiniband|ib|fabric|link|bandwidth|all_gather|comm\w*|pcie|nvlink",
    "framework and libraries": r"torch|pytorch|compile\w*|vllm|sglang|tensorrt|jit|driver|numpy|library|version|cudnn",
    "algorithm and model": r"algorithm|precision|quanti\w*|fp8|bf16|speculative|attention|batch\w*|model|sequence|complexity|loop",
    "serving and scheduling": r"queue\w*|schedul\w*|concurrency|replica\w*|prefill|decoding|router|batching|admission|autoscal\w*",
}
USEFUL = re.compile(r"goodput|useful|productive|(?:gpu|tpu|sm|compute)_(?:\w+_)?(?:working|busy|active)|duty_cycle", re.I)
SAMPLED = re.compile(r"nvidia-smi|nvtop|dcgmi|gpustat|rocm-smi", re.I)  # utilization in samples: no share of useful work
WAITS = re.compile(r"(?:^|_)(?:wait\w*|idle|stall\w*|blocked|overhead|starv\w*|queue\w*|sync|barrier)(?:_|$)", re.I)
MORE_HARDWARE = re.compile(r"\b(?:add(?:ing)?|more|extra|additional|bigger|larger|buy|scale[ _-]?(?:up|out))[ _-]+(?:\w+[ _-]+){0,2}(?:gpus?|nodes?|machines?|replicas?|instances?|hardware|servers?)\b", re.I)
PRICE = re.compile(r"(?:[$€£]\s?\d[\d,.]*|\d[\d,.]*\s?(?:dollars?|euros?|usd|eur))\s*(?:/|per|an?)\s*(?:\w+[ -])?(?:h|hr|hour|gpu|month|day|token)\w*", re.I)


CLAIM = re.compile(r"\b(?:v(?:ersion)?\s?\d|\d+\.\d+(?:\.\d+)?\b(?!\s?(?:%|x\b|ms|us|s\b|sec|times|[GMKT]i?B)))", re.I)
OF_NOW = re.compile(r"\b(?:supports?|supported|since|introduced|new in|added in|fixed in|deprecat\w*|recommend\w*|by default|known (?:bug|issue|problem|regression)|regress\w*|latest|newest|current release|changelog|release notes)\b", re.I)


def needs_a_source(d: Path, words: str) -> str | None:
    """A sentence of Claude that says what a version does or needs. That changes from month to month, and what a command printed does not show it."""
    for part in re.split(r"\n|(?<=[.!?])\s+", "\n".join([w["text"] for w in _whys(d) if w.get("text")] + [words])):
        if CLAIM.search(part) and OF_NOW.search(part):
            return _cell(part, 200)
    return None


LEFT = re.compile(r"\b(?:left|remain\w*|next step|next would|still (?:to|open|the|takes)|further (?:gain|step|work|improve\w*)|not worth|beyond that|follow[- ]up|stop(?:ped|ping)? here|what is next|later step|could also|would be the next)\b", re.I)


def what_is_left(words: str) -> str | None:
    """The sentence in Claude's answer that says what is left or why the work stops."""
    return next((_cell(p, 400) for p in re.split(r"\n|(?<=[.!?])\s+", words) if LEFT.search(p) and len(re.findall(r"[A-Za-z]{2,}", p)) >= 6), None)


def sources(path: str | None, since: str | None) -> list[dict]:
    """Pages and searches that Claude opened in this work, with the day."""
    out: list = []
    try:
        with open(path or "", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"WebFetch"' not in line and '"WebSearch"' not in line:
                    continue
                doc = json.loads(line)
                if since and str(doc.get("timestamp") or "9")[:19] < since[:19]:
                    continue
                for b in (doc.get("message") or {}).get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("WebFetch", "WebSearch"):
                        what = str((b.get("input") or {}).get("url") or (b.get("input") or {}).get("query") or "")
                        out.append({"what": likely(what)[:200], "at": str(doc.get("timestamp") or "")[:10]})
    except (OSError, ValueError):
        pass
    return list({x["what"]: x for x in out}.values())[:20]


def _goodput(rows: list[dict]) -> str:
    """Useful time at the start and at the end, from numbers whose names say so."""
    def course(test) -> dict:
        got: dict = {}
        for r in rows:
            for k, v in (r.get("values") or {}).items():
                if test(k, v) and not SAMPLED.search(r["cmd"]):
                    got.setdefault(k, []).append((v["value"], v.get("unit") or ""))
            for p in r.get("parts") or []:
                if p["name"] not in (r.get("values") or {}) and test(p["name"].replace(" ", "_"), {"unit": "%" if "share" in p else "s"}):
                    got.setdefault(p["name"], []).append((round(p["share"], 3), "%") if "share" in p else (float(f"{p['s'] * 1000:.4g}"), " ms"))
        return got
    of = lambda k, v: f"{v[0]:.4g}{v[1] or ('%' if k.endswith('_pct') else '')}"  # noqa: E731
    tell = lambda got: "; ".join(f"{k} {of(k, x[0])}" + (f" at the first reading, {of(k, x[-1])} at the last" if len(x) > 1 else " (read once)") for k, x in list(got.items())[:4])  # noqa: E731
    useful = course(lambda k, v: USEFUL.search(k))
    waits = course(lambda k, v: WAITS.search(k) and fields.kind(k, v.get("unit")) in ("time", "share"))
    if useful:
        return tell(useful) + (f". Waiting and overhead: {tell(waits)}" if waits else "") + (". That the GPU works is no proof that nothing can be gained" if any(re.search("gpu", k, re.I) for k in useful) else "")
    if waits:
        return "AIPERF recognised what waits, and no figure for the useful share itself: " + tell(waits)
    busy = course(lambda k, v: re.search(r"util", k, re.I))
    return "**not measured**" + (f". Only utilization was ({tell(busy)}), which also counts time without useful work" if busy else ". AIPERF recognised no useful share of the time, and no time spent waiting, in what was printed")


def _layers(d: Path, rows: list[dict]) -> str:
    seen: dict = {}
    text = " ".join([r["cmd"] for r in rows] + [k for r in rows for k in (r.get("values") or {})] + [p["name"] for r in rows for p in r.get("parts") or []])
    whys = " ".join(w["text"] for w in _whys(d) if w.get("text"))
    for name, words in LAYERS.items():
        test = re.compile(rf"(?<![a-z])(?:{words})(?![a-z])", re.I)
        seen[name] = "measured" if test.search(text.replace("-", "_")) else "named" if test.search(whys) else None
    from . import practices
    if not practices.accelerated(d):  # no GPU in this job: its layers are not missing
        seen = {k: v for k, v in seen.items() if v or not k.startswith("GPU")}
    says = lambda how: ", ".join(k for k, v in seen.items() if v == how) or "none"  # noqa: E731
    return f"numbers or commands about: {says('measured')}. Only named in a reason: {says('named')}. **Nothing recognised about**: {says(None)}. Found by words, so take it as a hint"


def trace_gain(m: Mission) -> float | None:
    from . import trace
    return trace.gain(m)


def six(m: Mission, d: Path, rows: list[dict]) -> list[str]:
    """What the record shows of each of the six responsibilities, and openly what it does not."""
    raw, led = m.raw(), m.ledger()
    slo, todo = raw.get("slo") or {}, changes(d, rows)
    goal = raw.get("goal_in_the_users_words") or raw.get("title") or ""
    L = ["## The six responsibilities", "", f"- **Goodput** (useful time against waiting and overhead): {_goodput(rows)}."]
    first = next((x for x in todo), None)
    before = first and _sized(rows, first["row"], 0)[0]
    L.append("- **Profile before the fix**: " + ("nothing was changed." if not todo else f"{len(before)} parts were measured before the first change; the largest was {before[0]['name']}, {_size(before[0])}." if before and len(before) > 1 else f"only one part was measured before the first change ({before[0]['name']}, {_size(before[0])}), so nothing was ranked." if before else "AIPERF recognised **no sizes of parts** in what was printed before the first change."))
    L.append(f"- **All layers**: {_layers(d, rows)}.")
    hard = [str(n) for n, x in enumerate(todo, 1) if MORE_HARDWARE.search(re.sub(r"[_-]", " ", x["what"]))]
    kept = [r for r in led if r["verdict"] == "accept"]
    metric, unit = slo.get("outcome_metric") or "", slo.get("unit")
    times = (m.raw().get("final_check") or {}).get("times_better") or (kept[-1]["after"] / kept[0]["before"] if slo.get("direction") == "higher" else kept[0]["before"] / kept[-1]["after"]) if kept and kept[0].get("before") and kept[-1].get("after") else None
    now = trace_gain(m) if not raw.get("final_check") else None
    worse = bool(times and now and now < times * 0.95)  # a change that did not help is still in place
    times = now if worse else times
    per_work = fields.kind(metric, unit) == "rate" or bool(re.search(r"step|epoch|train|batch|job|wall|benchmark|program|total", metric, re.I))
    price = PRICE.search(goal)
    cost = ("" if not times or times <= 1 else f" On the same machine the same work needs {100 / times:.0f}% of the machine time of before." if per_work else " The number is a latency, so it does not say what the work costs.")
    cost += (f" The user named a price of {price.group().strip()}" + (f": what cost 100 of it now costs {100 / times:.0f}, if the machine stays busy." if times and times > 1 and per_work else ".")) if price else " No price was named, so no amount is given."
    L.append("- **Software before hardware**: " + ("nothing was changed." if not todo else f"change {', '.join(hard)} adds hardware, by its name." if hard else "no change adds hardware, by their names.") + cost)
    small = [r for r in kept if r["gain_pct"] < 10]
    L.append("- **Small gains added up**: " + (f"{len(kept)} change{'' if len(kept) == 1 else 's'} made it better ({', '.join('%+.1f%%' % r['gain_pct'] for r in kept[:12])}), {len(small)} of them by less than 10%" + (f"; but the last number is {times:.3g} times as good as the first, because a change that did not help was still in place." if worse else f"; together {times:.3g} times." if times else ".") if kept else "no change was shown to make it better."))
    got = read_json(d / "sources.json") or []
    L.append("- **Current sources**: " + (f"{'; '.join(_cell(x['what'], 160) + ' (' + (x['at'] or 'day not known') + ')' for x in got[:8])}." if got else "no page was opened, so anything that was said about what a version of hardware or a library does comes from the agent's training."))
    return L + [""]


def at_the_end(m: Mission, d: Path, path: str | None, last_words: str) -> None:
    """When the turn ends: words that came too late for a hook, the sources, the machine and Claude's own account."""
    whys = _whys(d)
    late = [w for w in whys if w.get("unread")]
    for w in late:
        all_ = said(path, w["tool"], 0.3, (read_json(d / "begun.json") or {}).get("at"))
        if all_:
            tools = {x["tool"] for x in whys} - {w["tool"]}
            begin = max((i for i, (k, v) in enumerate(all_) if k == "tool" and v in tools), default=-1)
            text = [t for k, t in all_[begin + 1:] if k == "text" and is_reason(t)]
            w.pop("unread")
            w["text"] = likely("\n".join(text[-3:]))[-1500:] or None
            w.update(_figures(d, w["text"]))
    if late:
        (d / "why.jsonl").write_text("".join(json.dumps(w, ensure_ascii=False) + "\n" for w in whys), encoding="utf-8")
    write_json(d / "opened.json", opened(path, (read_json(d / "begun.json") or {}).get("at")))
    write_json(d / "sources.json", sources(path, (read_json(d / "begun.json") or {}).get("at")))
    if not (d / "environment.json").exists():
        write_json(d / "environment.json", environment(m))
    if last_words.strip():
        write_json(d / "last-words.json", likely(last_words.strip())[:WHOLE])


def opened(path: str | None, since: str | None) -> list[str]:
    """Guides, skills and agents of AIPERF that Claude opened in this work."""
    out: list = []
    try:
        with open(path or "", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"tool_use"' not in line:
                    continue
                doc = json.loads(line)
                if since and str(doc.get("timestamp") or "9")[:19] < since[:19]:
                    continue
                for b in (doc.get("message") or {}).get("content") or []:
                    ti = (b.get("input") or {}) if isinstance(b, dict) and b.get("type") == "tool_use" else {}
                    if b.get("name") == "Bash" if ti else False:
                        out += [f"{kind} {x}" for kind, x in re.findall(r"perfctl(?:\.py)?[\"']?\s+(scenario|skill|agent)\s+([A-Za-z][\w:-]*)", str(ti.get("command") or ""))]
                    elif ti and b.get("name") in ("Agent", "Task"):
                        out.append(f"agent {(str(ti.get('prompt') or '').split(':')[0] if 'specialist' in str(ti.get('subagent_type')) else str(ti.get('subagent_type')))[:60]}")
                    elif ti and b.get("name") == "Skill":
                        out.append(f"skill {str(ti.get('skill'))[:60]}")
    except (OSError, ValueError):
        pass
    return [likely(x) for x in dict.fromkeys(out)][:30]


def beside(m: Mission, d: Path) -> list[str]:
    """What was opened and what was refused: neither is a measurement, and both belong to the steps."""
    got, since = read_json(d / "opened.json") or [], str((read_json(d / "begun.json") or {}).get("at") or "")
    until = str((read_json(d / "closed.json") or {}).get("at") or "9")
    no = [r for r in read_jsonl(m.root / "audit.jsonl") if since[:19] <= str(r.get("at"))[:19] <= until[:19] and str(r.get("hook")).startswith("pre_") and not str(r.get("reason")).startswith("aiperf: before this change")] if (m.root / "audit.jsonl").is_file() else []
    asked = {str(r.get("agent_type") or r.get("subagent_type") or "").split(":")[-1] for r in m.delegations()}
    L = ["", f"Guides and agents of AIPERF that were opened beside /perf itself: {', '.join(got) or 'none'}."]
    for x in read_json(d / "shown.json") or []:
        used = [g for g in x["guides"] if f"scenario {g}" in got] + [a for a in [x.get("agent")] if a and (f"agent {a}" in got or a in asked)]
        L.append(f"Shown by AIPERF {'for the largest part, ' + x['part'] if x['part'] else 'after two changes without a gain'}: {', '.join([*x['guides'], *([x['agent'] + ' (specialist)'] if x.get('agent') else [])])}. Used: {', '.join(used) or 'none of them'}.")
    bad = read_jsonl(d / "trouble.jsonl") if (d / "trouble.jsonl").is_file() else []
    if bad:
        L += ["", "**Not written down whole**, because AIPERF itself failed there:", "", *[f"- {_cell(r['where'], 240)}: {_cell(r['what'], 300)}" for r in bad[-20:]]]
    if no:
        L += ["", "Refused before they ran:", "", *[f"- `{short(r.get('input') if isinstance(r.get('input'), str) else json.dumps(r.get('input')), 300)}`: {_cell(r.get('reason'), 300)}" for r in no[-20:]]]
    return L


def _start(d: Path, metric: str | None) -> tuple[str, int, str | None, float | None] | None:
    """(the command that measured the start, how often it did before the first change, whose value it is near if it is known by its value only, that value in seconds or as a rate)."""
    from . import trace
    rows = trace.rows(d) if d.is_dir() else []
    first = next((i for i, r in enumerate(rows) if r.get("change") or r["version"]), len(rows))
    had = [r for r in rows[:first] if metric in (r.get("values") or {}) or metric == trace.WALL and "ms" in r and r["key"] == trace.command(d)[0]]
    if had:
        one = trace._same_command(d, metric)
        same = [r for r in had if r["key"] == one] or had
        return same[0]["key"], sum(r["key"] == same[0]["key"] for r in had), None, None
    if first < len(rows) and (p := trace._pair(rows[first], metric, None)):  # the change printed the number under a name of its own: did a command measure the same one before?
        of, was = fields._size(p[0], p[2], (rows[first]["pairs"][p[2]]).get("unit"))
        near = lambda r: any(k_ in (of, None) and abs(x - was) <= 0.05 * abs(was) or abs(v["value"] - p[0]) <= 0.05 * abs(p[0]) and k_ in (of, None) for k, v in (r.get("values") or {}).items() for k_, x in [fields._size(v["value"], k, v.get("unit"))])  # noqa: E731
        typed = lambda r: any(abs(x - was) <= 0.05 * abs(was) for x in (r.get("quantities") or {}).get(of, []))  # noqa: E731  in a table or a sentence that is not read as fields
        same = [r for r in rows[:first] if near(r)] or [r for r in rows[:first] if typed(r)]
        if same:
            return same[-1]["key"], sum(r["key"] == same[-1]["key"] for r in same), "change", None
        return rows[first]["cmd"], 1, None, None
    doc = read_json(d / "begun.json") or {}
    if not any(r.get("pairs") for r in rows):  # the user said where it stands: did a command print about that?
        aim = {x for v in quantities(str(doc.get("wanted") or "")).values() for x in v}
        for of, stated in quantities(str(doc.get("goal") or "")).items():
            for was in stated if of == "time" or fields.kind(metric or "", None) == "rate" else ():
                same = [r for r in rows[:first] if was not in aim and any(abs(x - was) <= 0.05 * was for x in (r.get("quantities") or {}).get(of, []))]
                if same:
                    return same[-1]["key"], sum(r["key"] == same[-1]["key"] for r in same), "user", min(same[-1]["quantities"][of], key=lambda x: abs(x - was))
    return None


def started_by(d: Path, metric: str | None) -> str:
    got = _start(d, metric)
    return f" {'A value within 5% of the start was printed before the change by' if got[2] == 'change' else 'A value within 5% of the start that the user named was printed by' if got[2] else 'The start was measured with'} `{re.sub(r'[$][{]?[A-Za-z_0-9]+[}]?', '...', short(got[0], 300))}`{', %d times' % got[1] if got[1] > 1 else ', once'}." if got else " AIPERF recognised no measurement of the start in what was printed before the first change."


def trust(m: Mission, d: Path, rows: list[dict]) -> list[str]:
    """How much a measurement differs from one run to the next, and whether the results stayed the same: known, or openly not."""
    noise, same, start = sure(m, d)
    return ["## How sure the numbers are", "", f"- **The start**: {start}.", f"- **How much it varies**: {noise}.", f"- **Did the results stay the same**: {same}.", ""]


SPREAD = re.compile(r"(?:\b(?:std(?:\s?dev|ev)?|stdev|mdev|standard deviation)\b[\s:=(]*|\u00b1\s*|\+/-\s*)\d[\d.,]*\s?(?:%|[a-zA-Z\u00b5]{1,3}\b)?", re.I)
RESULT = re.compile(r"(?<!packet )(?<!packet_)\b((?:\w+_)?(?:loss|accuracy|perplexity|bleu|f1|exact[_ ]match|checksum|sha\d*|sha256sum|md5|digest|hash|crc\d*)(?:_\w+)?)[\s\"'|:=]{1,5}((?=[\da-f]*\d)[\da-f]{8,128}\b|-?\d+(?:\.\d+)?(?:e-?\d+)?)", re.I)


FLAG = re.compile(r"\b((?:\w+_)?(?:match(?:es|ed)?|identical|same(?:_\w+)?|correct|verified|valid|equal))[\"']?\s*[:=]\s*[\"']?(true|false|yes|no|ok|failed|passed)\b", re.I)
READINGS = re.compile(rf"[\"']?\b((?:\w+[_ ])?(?:trials?|runs?|samples?|times?|timings?|readings?|repeats?|values|seconds|laps?|all)(?:_(?:ms|s|us|ns|sec|seconds))?)\b[\"']?\s*(?:\((\w+)\))?\s*[:=]\s*\[?\s*({fields._NUM}(?:\s*[,;]\s*{fields._NUM}){{2,}})", re.I)


def results_in(text: str) -> dict:
    """{name: value} of what tells whether the results are the same: a loss, an accuracy, a checksum, a flag."""
    return dict([(k.lower(), v.lower()) for k, v in [*RESULT.findall(text), *FLAG.findall(text)]][-12:])


def spread_in(text: str) -> str | None:
    """How much a benchmark says that its own runs differ."""
    one = SPREAD.search(text)
    if one:
        return _cell(one.group(), 60)
    for name, unit, many in READINGS.findall(text):
        got = [float(x.replace(",", "")) for x in re.findall(r"-?\d+(?:\.\d+)?", many)] if not re.search(r"\d,\d{3}(?!\d)", many) else [float(x.replace(",", "")) for x in re.findall(fields._NUM, many)]
        if min(got) > 0 and max(got) <= 10 * min(got):
            return f"{len(got)} readings from {min(got):.4g} to {max(got):.4g}{' ' + unit if unit else ''} ({name})"
    return None


def _results(rows: list[dict]) -> str | None:
    """Loss, accuracy or a checksum as it was printed last before the first change and last after the last one."""
    at = [i for i, r in enumerate(rows) if r.get("change")]
    first = min(at + [i for i, r in enumerate(rows) if r["version"]], default=None)
    if first is None:
        return None
    until = max(at + [i for i in range(1, len(rows)) if rows[i]["version"] != rows[i - 1]["version"]] + [first])
    take = lambda part: {k.lower(): v for r in part if not r.get("change") for k, v in (r.get("results") or {}).items()}  # noqa: E731
    a, b = take(rows[:first]), take(rows[until:])
    return "; ".join(f"{k} {a[k][:16]} before and {b[k][:16]} after" for k in a if k in b) or "; ".join(f"{k} {v[:16]} after, not printed before" for k, v in b.items()) or None


def written_here(d: Path, cmd: str | None) -> str | None:
    """The code in this command that was written during the job: a script that the original did not have, or lines typed into the command. What it prints is only as good as it is."""
    old, wrote = {Path(f).name for f in (read_json(d / "v000.json") or {}).get("files") or {}}, set(read_json(d / "written.json") or [])
    top_ = (d.parent.parent.parent).resolve()
    for t in re.findall(r"[^\s'\"=;&|<>()]+\.(?:py|sh|js|rb|pl)\b", cmd or ""):
        p = Path(t)
        if p.name not in old and (not p.is_absolute() or str(p.resolve()) in wrote or top_ in p.resolve().parents or Path("/tmp") in p.parents):
            return f"`{_cell(p.name, 80)}`"
    return "code typed into the command" if re.search(r"\bpython[\d.]*\s+(?:-\w\s+)*-c\b|\bpython[\d.]*[^|;&\n]*<<", cmd or "") else None


def _its_own_times(d: Path, run: str | None) -> str:
    """The recorded time is that of the whole command. What it printed about single runs stands beside it."""
    from . import trace
    mine = [r for r in trace.rows(d) if run and r["key"] == trace.key(run)]
    a, b = (next((r["values"] for r in x if r.get("values")), {}) for x in ([r for r in mine if not r["version"]], [r for r in reversed(mine) if r["version"]]))
    both = [k for k in a if k in b and k not in ("real", "user", "sys", "wall_seconds", "median_wall_s") and fields.kind(k, a[k].get("unit")) == "time"][:3]
    return (". That is the time of the whole command. It printed times of its own: " + ", ".join(f"{k} {a[k]['value']:.4g} at the start and {b[k]['value']:.4g} at the end" for k in both)) if both else ""


def _by_a_script_of_claude(d: Path, cmd: str | None, metric: str | None) -> str:
    """For the start number. AIPERF's own timing does not depend on a script."""
    mine = written_here(d, cmd) if (d / "v000.json").exists() and metric and metric != "wall_seconds" else None
    return f". The number is printed by {mine}, which was not there at the start: it is only as good as that code" if mine else ""


def sure(m: Mission, d: Path) -> tuple[str, str, str]:
    raw = m.raw()
    slo = raw.get("slo") or {}
    found = [read_json(p) or {} for p in sorted((m.root / "verdicts").glob("[0-9]*.json"))]
    num = lambda x: f"{x:.4g}"  # noqa: E731
    if raw.get("mode") != "trace":  # perfctl ran the versions itself
        run = (raw.get("started_with") or {}).get("command")
        start = f"measured by perfctl with `{short(run, 300)}`" if run else "measured by perfctl, see the recipe in the record"
        start += _by_a_script_of_claude(d, run, slo.get("outcome_metric"))
        start += _its_own_times(d, run) if slo.get("outcome_metric") == "wall_seconds" else ""
        if doubt := read_json(d / "start-doubt.json"):
            start += f". **Doubt**: {doubt}"
        if ended := read_json(d / "end-run.json"):
            start += f". The agent ran its last version as `{short(ended, 300)}`: what only that sets (another interpreter, a variable, an environment) is not in this number"
        one = next((v["outcome"]["before"] for v in found if v.get("outcome")), None)
        noise = f"{one['n']} runs of the original lay between {num(one['min'])} and {num(one['max'])}, the median was {num(one['median'])}" if one else "not known, no pair of versions was timed"
        checks = [g for v in found for g in v.get("guards") or []]
        same = "not checked, no answer was compared" if not checks else "yes, every compared answer was the same" if all(g.get("held") for g in checks) else ("yes for the version that was kept; " if (kept_ := [v for v in found if v.get("verdict") == "accept"]) and all(g.get("held") for g in kept_[-1].get("guards") or []) and kept_[-1].get("guards") else "") + "not for " + "; ".join(f"version {v.get('iteration')}, {g['name']}" for v in found for g in v.get("guards") or [] if not g.get("held"))
        return noise, same, start
    got = _start(d, slo.get("outcome_metric"))
    start = f"{'a value within 5% of what the user named was printed by' if got[2] == 'user' else 'a value within 5% of it was printed by' if got[2] else 'measured with'} `{short(got[0], 300)}`, {'once' if got[1] == 1 else '%d times' % got[1]}" if got else "AIPERF recognised **no measurement** of it before the first change"
    start += _by_a_script_of_claude(d, got[0] if got else None, slo.get("outcome_metric"))
    from . import trace
    many = [vals for _, vals, _ in trace._readings(d, slo.get("outcome_metric")) if len(vals) > 1]
    rows = trace.rows(d) if d.is_dir() else []
    own = next(((r, r["spread"]) for r in rows if not r.get("change") and r.get("spread") and (slo.get("outcome_metric") in (r.get("values") or {}) or got and r["key"] == got[0])), None) or next(((r, r["spread"]) for r in rows if r.get("spread")), None)
    noise = ("read more than once without a change between: " + "; ".join(f"{len(v)} readings from {num(min(v))} to {num(max(v))}" for v in many[:4])) if many else f"the benchmark printed a spread itself: {_cell(own[1], 60)} (`{short(own[0]['key'], 120)}`)" if own else "**not known**, AIPERF recognised no second reading and no printed spread of the user's number, so a small difference may be chance"
    told = [f"change {v.get('iteration')}: {_cell(v['beside'], 200)}" for v in found if v.get("beside")]
    result = _results(rows)
    told += [result] if result else []
    same = "nothing was changed" if not found and not told else ("by what was printed beside the number: " + "; ".join(told)) if told else "**not known**, AIPERF recognised nothing in what was printed that shows it"
    return noise, same, start


def account(d: Path) -> list[str]:
    text = read_json(d / "last-words.json")
    return ["## What the agent told the user at the end", "", "Its own words. The numbers of the record are in the sections above.", "", *_quote(text), "", *figures.note(_figures(d, text).get("figures"))] if isinstance(text, str) and text else []


# ---- once more

def environment(m: Mission) -> dict:
    """What the work ran on, taken when the record is closed."""
    from . import hwprobe, provenance
    root = snapshot.project(m)
    try:
        host, cpu = hwprobe.host_info(), hwprobe.cpu_info()
        return {"host": host, "cpu": cpu, "software": hwprobe.software_info(), "project": provenance._commit(root)}
    except Exception as e:  # noqa: BLE001  the record is worth more than its environment
        return {"not_known": str(e)[:200]}


def again(m: Mission, d: Path, rows: list[dict], n: int | None = None) -> tuple[list[dict], list[str]]:
    """(the steps that do the work again, what stands in the way). `n`: up to the n-th change and what was measured after it."""
    out, stop, done = [], [], 0
    from . import trace
    todo, best = changes(d, rows), trace.command(d)[0]
    files = {x["row"]: x for x in todo if x["kind"] == "file"}
    order = {id(x): i for i, x in enumerate(todo, 1)}
    system = {x["row"]: x for x in todo if x["kind"] == "system"}
    for i in range(len(rows) + 1):
        for x in ([files[i]] if i in files else []):
            done = order[id(x)]
            if n is None or done <= n:
                out.append({"change": done, "files": x["version"], "what": x["what"]})
        if i == len(rows) or n is not None and done > n:
            break
        r = rows[i]
        if r.get("change"):
            done = order[id(system[i])]
            if n is not None and done > n:
                break
            out.append({"change": done, "run": r["cmd"], "cwd": r.get("cwd"), "gave": r.get("pairs") or {}, "undone": r.get("undone"), "failed_then": bool(r.get("failed")), "outside": r.get("outside"), "outside_not_kept": r.get("outside_not_kept")})
        elif not trace.ACTS.search(r["cmd"]) and (r.get("values") or r.get("parts") or r.get("quantities")) or ("ms" in r or "line_ms" in r) and versions_of(d) and r["key"] == best:
            out.append({"run": r.get("again") or r["cmd"], "cwd": r.get("cwd"), "gave": r.get("values") or {}, "ms": r.get("ms"), "of_best": r["key"] == best, "failed_then": bool(r.get("failed")), "outside": r.get("outside"), "outside_not_kept": r.get("outside_not_kept")})
    ran = [i for i, x in enumerate(out) if x.get("of_best")]
    if n is None and ran and any("files" in x for x in out[ran[-1]:]):  # a change that was taken back came last: end with the time of the final version
        out.append(dict(out[ran[-1]], gave={}, ms=None, last=True))
    if any(x.get("run") and GONE in x["run"] for x in out):
        stop.append("a command held a password or key, which is not stored: put yours in its place")
    if gone := list(dict.fromkeys(f for x in out for f in x.get("outside_not_kept") or [])):
        stop.append(f"files outside the project that are not stored, because they are folders, too large or private: {', '.join(gone[:10])}")
    if any(len(x.get("run") or "") >= 3990 for x in out):
        stop.append("a command was too long to keep whole")
    if any("run" in x and "change" in x for x in out):
        stop.append("changes were made in a system that perfctl has no copy of: bring it back to the state it had at the start first, or the numbers before will not come back")
    if (read_json(d / "begun.json") or {}).get("no_copy"):
        stop.append("the project was too large to copy, so the versions of its files are not stored")
    return out, stop


def versions_of(d: Path) -> int:
    return len(list(d.glob("v[0-9]*.json"))) - 1


def _gave(x: dict) -> str:
    got = [f"{k} {v['before']:.4g} to {v['after']:.4g} {v.get('unit') or ''}".strip() if "before" in v else f"{k} {v['value']:.4g} {v.get('unit') or ''}".strip() for k, v in list(x["gave"].items())[:6]]
    return ", ".join(got) or (f"took {x['ms'] / 1000:.3g} s" if x.get("ms") else "")


def _spots(m: Mission, steps: list[dict]) -> list[tuple[str, str]]:
    """[(a folder of then, its mark in the script)], the longest first: the project, and the folders outside it that held a timer or a saved answer."""
    dirs = sorted({str(Path(f).parent) for x in steps for f in x.get("outside") or {}} - {str(snapshot.project(m))})
    return sorted([(str(snapshot.project(m)), "@WORK@"), *((x, f"@OUTSIDE{i}@") for i, x in enumerate(dirs, 1))], key=lambda x: -len(x[0])) if dirs else []


def _marked(text: str, spots: list) -> str:
    for folder, mark in spots:
        text = re.sub(re.escape(folder) + r"(?=/|$|[\s'\"])", mark, text)
    return text


def _is_code(f: str) -> bool:
    return Path(f).suffix in shellwrite.CODE_SUFFIXES | {".py", ".sh"}


def script(m: Mission, d: Path, steps: list[dict]) -> str:
    """The same steps as a shell script. It asks for a yes, because it makes the changes."""
    root, k = snapshot.project(m), 0
    L = ["#!/usr/bin/env bash", "# Written by perfctl reproduce. It runs the measurements and MAKES THE CHANGES below. Read it first, then: bash steps.sh yes [folder with the program]",
         '[ "${1:-}" = yes ] || { echo "read this file first, then run: bash steps.sh yes [folder]"; exit 1; }', 'here="$(cd "$(dirname "$0")" && pwd)"', f'work="${{2:-{"$here/work" if versions_of(d) else root}}}"', ""]
    if versions_of(d):
        L += ['mkdir -p "$work" && cp -R "$here/versions/original/." "$work/"', ""]
    L.append('failed=""')
    spots = _spots(m, steps)
    if spots:  # what lay outside the project, in /tmp for example, comes along in a folder beside this script
        marks = [k_ for _, k_ in spots]
        to = lambda k_: '$work' if k_ == "@WORK@" else f'$here/outside/{k_.strip("@OUTSIDE")}'  # noqa: E731
        L += ["now() { local t; t=\"$(cat; echo .)\"; t=\"${t%.}\"; " + " ".join(f't="${{t//{k_}/"{to(k_)}"}}";' for k_ in marks) + ' printf %s "$t"; }  # the folders of then are replaced by those of now',
              'put() { mkdir -p "$(dirname "$2")"; if [ "$3" = code ]; then now < "$here/from-outside/$1" > "$2"; elif [ ! -e "$2" ]; then cp "$here/from-outside/$1" "$2"; fi; }',
              *[f'mkdir -p "{to(k_)}"' for k_ in marks if k_ != "@WORK@"], ""]
    for x in steps:
        if "files" in x:
            gone = [f for f, how in (read_json(d / f"v{x['files']:03d}.json") or {}).get("changed", {}).items() if how in ("deleted", "removed")]
            L += [f"echo {shlex.quote('== change %d: %s' % (x['change'], ' '.join(x['what'].split())[:160]))}", f'cp -R "$here/versions/{x["files"]:03d}/." "$work/"', *[f'rm -f "$work"/{shlex.quote(f)}' for f in gone], ""]
            continue
        k += 1
        head = f"== step {k}, change {x['change']}" if "change" in x else f"== step {k}, measure" + (", the final version" if x.get("last") else "")
        gave = _gave(x)
        L.append(f"echo {shlex.quote(head + (': printed then: ' + gave if gave else ''))}")
        at = f'cd "$work{"/" + x["cwd"] if x.get("cwd") else ""}"'
        ends = ' || echo "   ended with code $?, and with an error then too"' if x.get("failed_then") else f' || {{ echo "   ended with code $?"; failed="$failed, {k}"; }}'
        if not _whole_command(x["run"]):
            L += ["echo '   left out: the record does not hold this command whole'", *["# " + t for t in x["run"].splitlines()], ""]
        elif spots and _marked(x["run"], spots) != x["run"]:
            for f, sha in (x.get("outside") or {}).items():
                L.append(f'put {sha} "$(printf %s {shlex.quote(_marked(f, spots))} | now)" {"code" if _is_code(f) else "data"}')
            L += [f'( {at} && bash -c "$(printf %s {shlex.quote(_marked(x["run"], spots))} | now)" ){ends}', ""]
        elif str(root) in x["run"]:
            L += [f'( {at} && from={shlex.quote(str(root))} && run={shlex.quote(x["run"])} && bash -c "${{run//"$from"/"$work"}}" ){ends}  # the folder of then is replaced by the one of now', ""]
        else:
            L += [f'( {at} && bash -c {shlex.quote(x["run"])} ){ends}', ""]
    return "\n".join([*L, '[ -z "$failed" ] || echo "These steps ended with an error, see above: ${failed#, }"', "exit 0"]) + "\n"


def _whole_command(cmd: str) -> bool:
    """Can a shell read it? A command that was cut or cleaned for the record may have lost a quote or the end of a here-document."""
    try:
        r = subprocess.run(["bash", "-n", "-c", cmd], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return r.returncode == 0 and "here-document" not in r.stderr


def copy(m: Mission, d: Path, steps: list[dict], to: Path) -> list[str]:
    """Every version of the project's files that the steps need. Returns the names that are not stored."""
    from . import provenance
    root, left = snapshot.project(m), []
    to = to.resolve()
    if to == root or root in to.parents:
        raise ValueError("choose a folder outside the project, or the copies become part of it")
    if to.exists() and any(to.iterdir()):
        raise ValueError(f"{to} is not empty")
    to.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, n in [("original", 0)] + [(f"{x['files']:03d}", x["files"]) for x in steps if "files" in x]:
        doc = read_json(d / f"v{n:03d}.json") or {}
        for f, row in doc.get("files", {}).items():
            if n and f not in (doc.get("changed") or {}):
                continue
            if provenance._private(f) or row["sha"].startswith("unstored:"):
                left.append(f)
            elif row["sha"].startswith("link:"):
                snapshot._put_link(to / "versions" / name / f, row["sha"])
            else:
                p = to / "versions" / name / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes((d / "objects" / row["sha"]).read_bytes())
                p.chmod(row["mode"])
    spots = _spots(m, steps)
    for f, sha in {(f, sha) for x in steps for f, sha in (x.get("outside") or {}).items()}:
        data = (d / "objects" / sha).read_bytes()
        (to / "from-outside").mkdir(exist_ok=True)
        (to / "from-outside" / sha).write_bytes(_marked(data.decode("utf-8", "surrogateescape"), spots).encode("utf-8", "surrogateescape") if _is_code(f) else data)
    (to / "steps.sh").write_text(script(m, d, steps), encoding="utf-8")
    return sorted(set(left))


def readme(m: Mission, d: Path, steps: list[dict], stop: list[str], perfctl: str, folder: Path | None, left: list[str], n: int | None) -> str:
    env = read_json(d / "environment.json") or {}
    raw = m.raw()
    L = [f"# How to do this work again{f', up to change {n}' if n else ''}", "", f"Goal: {_cell(raw.get('goal_in_the_users_words') or raw.get('title') or 'not named', 600)}", "", "## What it needs", ""]
    away = list(dict.fromkeys(f for x in steps for f in x.get("outside") or {}))
    L += [f"- {x[0].upper()}{x[1:]}." for x in stop] or ([] if away else ["- Nothing that the record knows of."])
    L += [f"- Files that lay outside the project: {', '.join(away[:20])}. " + ("They are in `from-outside`, and the script puts them into a folder of its own." if folder else "`--to <new folder>` writes them beside the script.")] if away else []
    L += [f"- Not in the copies, because they are too large or may hold a secret: {', '.join(left[:20])}."] if left else []
    if env.get("host"):
        flat = lambda x: ", ".join(f"{k} {v}" for k, v in (x or {}).items() if isinstance(v, (str, int, float)) and not isinstance(v, bool) and v != "")  # noqa: E731
        L += [f"- It ran on: {_cell(flat(env['host']), 300)}; CPU: {_cell(flat(env.get('cpu')), 300)}.", f"- Software: {_cell(flat(env.get('software')), 400) or 'not known'}. Project commit: {(env.get('project') or {}).get('commit') or 'none'}."]
    else:
        L.append("- The machine and its software are not in the record.")
    L += ["- The numbers were printed by single runs, so expect them to differ a little. On other hardware compare the gain, not the values.", "", "## The steps", "", "| | Step | Printed then |", "| --- | --- | --- |"]
    for i, x in enumerate(steps, 1):
        L.append(f"| {i} | " + (f"change {x['change']}: files {_cell(x['what'], 200)}" if "files" in x else f"{'change %d: ' % x['change'] if 'change' in x else 'measure: '}`{_cell(x['run'], 400)}`" + (" (the system took it back itself)" if x.get("undone") else "")) + f" | {_cell(_gave(x)) if 'run' in x else ''} |")
    which = f"reproduce {n} " if n else "reproduce "
    L += ["", f"`bash {folder / 'steps.sh'} yes [folder]` runs them. It makes the changes, so read it first." if folder else f"`{perfctl} {which}--to <new folder>` writes the versions of the files and these steps as a script.", ""]
    return "\n".join(L)
