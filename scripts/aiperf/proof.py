"""The record as the engineer's proof (D-040): what was slow and how much, why this change and why now, what was left, and how to do it all again.

Code takes the sizes from what commands printed, and the reasons from the words that Claude wrote before a change. It never writes a reason: one that is missing is shown as missing."""
from __future__ import annotations

import json
import re
import shlex
import time
from pathlib import Path

from . import fields, snapshot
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


def reason(d: Path, data: dict, state: tuple[int, int], kind: str, what: str, lacking=None) -> str | None:
    """Before a change: note the words that Claude wrote since the change before it. Returns what to send Claude back with, once for a change that has none.
    `lacking`: given all texts so far, the question for steps that should come before the first change."""
    ti, me, past = data.get("tool_input") or {}, str(data.get("tool_use_id") or ""), _whys(d)
    same = kind == "file" and past and past[-1]["kind"] == "file" and past[-1]["at"] == list(state)
    all_ = said(data.get("transcript_path"), me, since=(read_json(d / "begun.json") or {}).get("at")) if me else None
    if all_ is None:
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
                + (". Say in one or two sentences which measured part it goes after and how large that is, why it comes before the others, and what you leave for later. " if silent else "") + "Then make the change; this comes once")
    text = likely("\n".join(texts[-3:]))[-1500:] if texts else None
    if same and not text:
        append_jsonl(d / "why.jsonl", dict(past[-1], what=what, tool=me, text=None, more=True))
        return None
    append_jsonl(d / "why.jsonl", {"at": list(state), "kind": kind, "what": what, "tool": me, "text": text, **({"asked": True} if text and after is not None else {}), **({"more": True} if same else {})})
    return None


# ---- sizes

def parts(text: str, values: dict, metric: str | None) -> list[dict]:
    """The parts that an output gives a size for: rows of a profile, shares, and times beside the whole. Largest first, seconds before shares."""
    out: dict = {}
    for line in text.splitlines()[:4000]:
        if m := CPROFILE.match(line):
            where = re.match(r"(.*?)([^/\\]+):(\d+)\((.+)\)$", m.group(2))
            name = f"{where.group(4)} ({where.group(2)}:{where.group(3)})" if where else m.group(2).strip("{}")
            if float(m.group(1)) > 0:
                out.setdefault(name[:100], {"s": float(m.group(1))})
        elif (m := PERCENT_FIRST.match(line)) or (n := PERCENT_LAST.match(line)):
            name, share = (m.group(2), m.group(1)) if m else (n.group(1), n.group(2))
            if 0 < float(share) <= 100:
                out.setdefault(" ".join(name.split())[:100], {"share": float(share)})
    whole = values.get(metric or "")
    whole = fields._size(whole["value"], metric, whole.get("unit")) if whole else (None, 0)
    for k, v in values.items():
        of, size = fields._size(v["value"], k, v.get("unit"))
        words = set(fields.tokens(k.replace(".", "_")))
        if k == metric or size <= 0 or fields.PAST.search(k) or fields.STAT.search(k.lower()) and fields.kind(k, v.get("unit")) == "time" and not words - fields.EMPTY - fields.ANY_NAME - {w for w in words if fields.STAT.fullmatch(w)}:
            continue
        if of == "time":
            out.setdefault(k, {"s": size, **({"share": 100 * size / whole[1]} if whole[0] == "time" and 0 < size <= whole[1] else {})})
        elif of == "share" and size <= 100:
            out.setdefault(k, {"share": size})
    rows = [{"name": k, **v} for k, v in out.items()]
    return sorted(rows, key=lambda x: (-x.get("s", 0), -x.get("share", 0)))[:15] if len(rows) > 1 else rows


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
            if len(left) == 1 and len(left) == len(r["parts"]) and left[0]["name"] in (r.get("values") or {}):
                left = []
            r = dict({k: v for k, v in r.items() if k != "parts"}, **({"parts": left} if left else {}))
        out.append(r)
    return out


def _sized(rows: list[dict], upto: int, since: int) -> tuple[list[dict], list[str]]:
    """The parts as they were last measured between two rows, and the commands that printed them."""
    seen: dict = {}
    for r in rows[since:upto]:
        if r.get("parts"):
            seen[r["key"]] = r
    got = sorted((p for r in seen.values() for p in r["parts"]), key=lambda x: (-x.get("s", 0), -x.get("share", 0)))
    return got, [r["key"] for r in seen.values()]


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
    whys, out, since = _whys(d), [], 0
    system = [i for i, r in enumerate(rows) if r.get("change")]
    for c, i in enumerate(system):
        out.append({"row": i, "what": rows[i]["cmd"], "kind": "system", "why": [w for w in whys if w["kind"] == "system" and w["at"][1] == c]})
    for p in sorted(d.glob("v[0-9]*.json"))[1:]:
        v, doc = int(p.stem[1:]), read_json(p) or {}
        i = next((k for k, r in enumerate(rows) if r["version"] >= v), len(rows))
        out.append({"row": i, "what": ", ".join(f"{f} ({how})" for f, how in (doc.get("changed") or {}).items()), "kind": "file", "version": v, "why": [w for w in whys if w["kind"] == "file" and w["at"][0] == v - 1]})
    out.sort(key=lambda x: x["row"])
    for x in out:
        x["parts"], x["by"] = _sized(rows, x["row"], since)
        since = x["row"] if x["parts"] else since
        x["text"] = "\n".join(dict.fromkeys(w["text"] for w in x["why"] if w.get("text"))) or None
    return out


def section(d: Path, rows: list[dict]) -> list[str]:
    """Bottlenecks with their sizes, the order, the reason for each change and what was left."""
    todo = changes(d, rows)
    L = ["## What was slow, and why each change was made", "", "The sizes are what the commands printed; parts may overlap. The reasons are Claude's own words from before the change. Code compared them only by name with what was measured.", ""]
    if not todo:
        got, by = _sized(rows, len(rows), 0)
        return L + (_table(got, by) if got else ["No command printed the size of any part.", ""])
    named: list = []
    have: list = []
    for n, x in enumerate(todo, 1):
        if x["parts"]:
            have = x["parts"]
            L += [f"### Measured before change {n}", "", *_table(have, x["by"])]
        L += [f"### Change {n}: {short(x['what'], 400)}", ""]
        if x["text"]:
            L += [f"Reason{', given when it was asked for' if any(w.get('asked') for w in x['why']) else ''}:", "", *_quote(x["text"]), ""]
        else:
            L += ["**Reason: missing.** " + ("Claude's words could not be read." if any(w.get("unread") for w in x["why"]) or not x["why"] else "Claude gave none before the change."), ""]
        hit = [k for k, p in enumerate(have) if x["text"] and _named(p["name"], x["text"])]
        if not have:
            L.append("- Order: no part was measured before it, so nobody can tell whether this was the largest.")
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
    left = sorted((p for p in everything.values() if p["name"] not in named), key=lambda x: (-x.get("s", 0), -x.get("share", 0)))
    if left:
        L += ["### Measured and not named as the reason for any change", "", ", ".join(f"{p['name']} {_size(p)}" for p in left[:10]) + ". Why they were left stands only in Claude's words, if anywhere.", ""]
    return L


def _table(got: list[dict], by: list[str]) -> list[str]:
    return ["| Part, largest first | Size |", "| --- | --- |", *[f"| {_cell(p['name'], 100)} | {_size(p)} |" for p in got[:10]], "", f"Printed by {', '.join(f'`{short(c, 240)}`' for c in by[:4])}.", ""]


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
USEFUL = re.compile(r"goodput|useful|productive|gpu_(?:working|busy|active)", re.I)
SAMPLED = re.compile(r"nvidia-smi|nvtop|dcgmi|gpustat|rocm-smi", re.I)  # utilization in samples: no share of useful work
WAITS = re.compile(r"(?:^|_)(?:wait\w*|idle|stall\w*|blocked|overhead|starv\w*|queue\w*|sync|barrier)(?:_|$)", re.I)
MORE_HARDWARE = re.compile(r"\b(?:add(?:ing)?|more|extra|additional|bigger|larger|buy|scale[ _-]?(?:up|out))[ _-]+(?:\w+[ _-]+){0,2}(?:gpus?|nodes?|machines?|replicas?|instances?|hardware|servers?)\b", re.I)
PRICE = re.compile(r"(?:[$€£]\s?\d[\d,.]*|\d[\d,.]*\s?(?:dollars?|euros?|usd|eur))\s*(?:/|per|an?)\s*(?:\w+[ -])?(?:h|hr|hour|gpu|month|day|token)\w*", re.I)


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
                if "share" in p and p["name"] not in (r.get("values") or {}) and test(p["name"], {"unit": "%"}):
                    got.setdefault(p["name"], []).append((round(p["share"], 3), "%"))
        return got
    of = lambda k, v: f"{v[0]:.4g}{v[1] or ('%' if k.endswith('_pct') else '')}"  # noqa: E731
    tell = lambda got: "; ".join(f"{k} {of(k, x[0])}" + (f" at the first reading, {of(k, x[-1])} at the last" if len(x) > 1 else " (read once)") for k, x in list(got.items())[:4])  # noqa: E731
    useful = course(lambda k, v: USEFUL.search(k))
    waits = course(lambda k, v: WAITS.search(k) and fields.kind(k, v.get("unit")) in ("time", "share"))
    if useful:
        return tell(useful) + (f". Waiting and overhead: {tell(waits)}" if waits else "") + (". That the GPU works is no proof that nothing can be gained" if any(re.search("gpu", k, re.I) for k in useful) else "")
    if waits:
        return "the useful share itself was not measured. Waiting and overhead were: " + tell(waits)
    busy = course(lambda k, v: re.search(r"util", k, re.I))
    return "**not measured**" + (f". Only utilization was ({tell(busy)}), which also counts time without useful work" if busy else ". No command printed the useful share of the time, or the time spent waiting")


def _layers(d: Path, rows: list[dict]) -> str:
    seen: dict = {}
    text = " ".join([r["cmd"] for r in rows] + [k for r in rows for k in (r.get("values") or {})] + [p["name"] for r in rows for p in r.get("parts") or []])
    whys = " ".join(w["text"] for w in _whys(d) if w.get("text"))
    for name, words in LAYERS.items():
        test = re.compile(rf"(?<![a-z])(?:{words})(?![a-z])", re.I)
        seen[name] = "measured" if test.search(text.replace("-", "_")) else "named" if test.search(whys) else None
    says = lambda how: ", ".join(k for k, v in seen.items() if v == how) or "none"  # noqa: E731
    return f"numbers or commands about: {says('measured')}. Only named in a reason: {says('named')}. **Not looked at**: {says(None)}. Found by words, so take it as a hint"


def six(m: Mission, d: Path, rows: list[dict]) -> list[str]:
    """What the record shows of each of the six responsibilities, and openly what it does not."""
    raw, led = m.raw(), m.ledger()
    slo, todo = raw.get("slo") or {}, changes(d, rows)
    goal = raw.get("goal_in_the_users_words") or raw.get("title") or ""
    L = ["## The six responsibilities", "", f"- **Goodput** (useful time against waiting and overhead): {_goodput(rows)}."]
    first = next((x for x in todo), None)
    before = first and _sized(rows, first["row"], 0)[0]
    L.append("- **Profile before the fix**: " + ("nothing was changed." if not todo else f"{len(before)} parts were measured before the first change; the largest was {before[0]['name']}, {_size(before[0])}." if before and len(before) > 1 else f"only one part was measured before the first change ({before[0]['name']}, {_size(before[0])}), so nothing was ranked." if before else "**no part was measured** before the first change."))
    L.append(f"- **All layers**: {_layers(d, rows)}.")
    hard = [str(n) for n, x in enumerate(todo, 1) if MORE_HARDWARE.search(re.sub(r"[_-]", " ", x["what"]))]
    kept = [r for r in led if r["verdict"] == "accept"]
    metric, unit = slo.get("outcome_metric") or "", slo.get("unit")
    times = (kept[-1]["after"] / kept[0]["before"] if slo.get("direction") == "higher" else kept[0]["before"] / kept[-1]["after"]) if kept and kept[0].get("before") and kept[-1].get("after") else None
    per_work = fields.kind(metric, unit) == "rate" or bool(re.search(r"step|epoch|train|batch|job|wall|benchmark|program|total", metric, re.I))
    price = PRICE.search(goal)
    cost = ("" if not times or times <= 1 else f" On the same machine the same work needs {100 / times:.0f}% of the machine time of before." if per_work else " The number is a latency, so it does not say what the work costs.")
    cost += (f" The user named a price of {price.group().strip()}" + (f": what cost 100 of it now costs {100 / times:.0f}, if the machine stays busy." if times and times > 1 and per_work else ".")) if price else " No price was named, so no amount is given."
    L.append("- **Software before hardware**: " + ("nothing was changed." if not todo else f"change {', '.join(hard)} adds hardware, by its name." if hard else "no change adds hardware, by their names.") + cost)
    small = [r for r in kept if r["gain_pct"] < 10]
    L.append("- **Small gains added up**: " + (f"{len(kept)} change{'' if len(kept) == 1 else 's'} made it better ({', '.join('%+.1f%%' % r['gain_pct'] for r in kept[:12])}), {len(small)} of them by less than 10%" + (f"; together {times:.3g} times." if times else ".") if kept else "no change was shown to make it better."))
    got = read_json(d / "sources.json") or []
    L.append("- **Current sources**: " + (f"{'; '.join(_cell(x['what'], 160) + ' (' + (x['at'] or 'day not known') + ')' for x in got[:8])}." if got else "none was opened, so what was said about versions of hardware or libraries comes from Claude's training."))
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
    L = ["", f"Guides and agents of AIPERF that were opened: {', '.join(got) or 'none'}."]
    for x in read_json(d / "shown.json") or []:
        used = [g for g in x["guides"] if f"scenario {g}" in got] + [a for a in [x.get("agent")] if a and (f"agent {a}" in got or a in asked)]
        L.append(f"Shown by AIPERF {'for the largest part, ' + x['part'] if x['part'] else 'after two changes without a gain'}: {', '.join([*x['guides'], *([x['agent'] + ' (specialist)'] if x.get('agent') else [])])}. Used: {', '.join(used) or 'none of them'}.")
    bad = read_jsonl(d / "trouble.jsonl") if (d / "trouble.jsonl").is_file() else []
    if bad:
        L += ["", "**Not written down whole**, because AIPERF itself failed there:", "", *[f"- {_cell(r['where'], 240)}: {_cell(r['what'], 300)}" for r in bad[-20:]]]
    if no:
        L += ["", "Refused before they ran:", "", *[f"- `{short(r.get('input') if isinstance(r.get('input'), str) else json.dumps(r.get('input')), 300)}`: {_cell(r.get('reason'), 300)}" for r in no[-20:]]]
    return L


def _start(d: Path, metric: str | None) -> tuple[str, int] | None:
    """(the command that measured the start, how often it did before the first change)."""
    from . import trace
    rows = trace.rows(d) if d.is_dir() else []
    first = next((i for i, r in enumerate(rows) if r.get("change") or r["version"]), len(rows))
    had = [r for r in rows[:first] if metric in (r.get("values") or {})]
    if had:
        one = trace._same_command(d, metric)
        same = [r for r in had if r["key"] == one] or had
        return same[0]["key"], sum(r["key"] == same[0]["key"] for r in had)
    if first < len(rows) and (p := trace._pair(rows[first], metric, None)):  # the change printed the number under a name of its own: did a command measure the same one before?
        of, was = fields._size(p[0], p[2], (rows[first]["pairs"][p[2]]).get("unit"))
        near = lambda r: any(k_ in (of, None) and abs(x - was) <= 0.05 * abs(was) or abs(v["value"] - p[0]) <= 0.05 * abs(p[0]) and k_ in (of, None) for k, v in (r.get("values") or {}).items() for k_, x in [fields._size(v["value"], k, v.get("unit"))])  # noqa: E731
        same = [r for r in rows[:first] if near(r)]
        if same:
            return same[-1]["key"], sum(r["key"] == same[-1]["key"] for r in same)
        return rows[first]["cmd"], 1
    return None


def started_by(d: Path, metric: str | None) -> str:
    got = _start(d, metric)
    return f" The start was measured with `{re.sub(r'[$][{]?[A-Za-z_0-9]+[}]?', '...', short(got[0], 300))}`{', %d times' % got[1] if got[1] > 1 else ', once'}." if got else " No command printed the start before the first change."


def trust(m: Mission, d: Path, rows: list[dict]) -> list[str]:
    """How much a measurement differs from one run to the next, and whether the results stayed the same: known, or openly not."""
    noise, same, start = sure(m, d)
    return ["## How sure the numbers are", "", f"- **The start**: {start}.", f"- **How much it varies**: {noise}.", f"- **Did the results stay the same**: {same}.", ""]


def sure(m: Mission, d: Path) -> tuple[str, str, str]:
    raw = m.raw()
    slo = raw.get("slo") or {}
    found = [read_json(p) or {} for p in sorted((m.root / "verdicts").glob("[0-9]*.json"))]
    num = lambda x: f"{x:.4g}"  # noqa: E731
    if raw.get("mode") != "trace":  # perfctl ran the versions itself
        run = (raw.get("started_with") or {}).get("command")
        start = f"measured by perfctl with `{short(run, 300)}`" if run else "measured by perfctl, see the recipe in the record"
        one = next((v["outcome"]["before"] for v in found if v.get("outcome")), None)
        noise = f"{one['n']} runs of the original lay between {num(one['min'])} and {num(one['max'])}, the median was {num(one['median'])}" if one else "not known, no pair of versions was timed"
        checks = [g for v in found for g in v.get("guards") or []]
        same = "not checked, no answer was compared" if not checks else "yes, every compared answer was the same" if all(g.get("held") for g in checks) else "not for every version: " + "; ".join(f"version {v.get('iteration')}, {g['name']}" for v in found for g in v.get("guards") or [] if not g.get("held"))
        return noise, same, start
    got = _start(d, slo.get("outcome_metric"))
    start = f"measured with `{short(got[0], 300)}`, {'once' if got[1] == 1 else '%d times' % got[1]}" if got else "**not measured** before the first change"
    from . import trace
    many = [vals for _, vals, _ in trace._readings(d, slo.get("outcome_metric")) if len(vals) > 1]
    noise = ("read more than once without a change between: " + "; ".join(f"{len(v)} readings from {num(min(v))} to {num(max(v))}" for v in many[:4])) if many else "**not known**, no number was read twice without a change between, so a small difference may be chance"
    told = [f"change {v.get('iteration')}: {_cell(v['beside'], 200)}" for v in found if v.get("beside")]
    same = "nothing was changed" if not found else ("by what was printed beside the number: " + "; ".join(told)) if told else "**not known**, no command printed anything that shows it"
    return noise, same, start


def account(d: Path) -> list[str]:
    text = read_json(d / "last-words.json")
    return ["## What Claude told the user at the end", "", "Its own words. Code checked only the numbers in the sections above.", "", *_quote(text), ""] if isinstance(text, str) and text else []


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
    todo = changes(d, rows)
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
            out.append({"change": done, "run": r["cmd"], "cwd": r.get("cwd"), "gave": r.get("pairs") or {}, "undone": r.get("undone")})
        elif r.get("values") or r.get("parts") or "ms" in r and versions_of(d):
            out.append({"run": r["cmd"], "cwd": r.get("cwd"), "gave": r.get("values") or {}, "ms": r.get("ms")})
    if any(x.get("run") and GONE in x["run"] for x in out):
        stop.append("a command held a password or key, which is not stored: put yours in its place")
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


def script(m: Mission, d: Path, steps: list[dict]) -> str:
    """The same steps as a shell script. It asks for a yes, because it makes the changes."""
    root = snapshot.project(m)
    L = ["#!/usr/bin/env bash", "# Written by perfctl reproduce. It runs the measurements and MAKES THE CHANGES below. Read it first, then: bash steps.sh yes [folder with the program]",
         '[ "${1:-}" = yes ] || { echo "read this file first, then run: bash steps.sh yes [folder]"; exit 1; }', 'here="$(cd "$(dirname "$0")" && pwd)"', f'work="${{2:-{"$here/work" if versions_of(d) else root}}}"', ""]
    if versions_of(d):
        L += ['mkdir -p "$work" && cp -R "$here/versions/original/." "$work/"', ""]
    for x in steps:
        if "files" in x:
            gone = [f for f, how in (read_json(d / f"v{x['files']:03d}.json") or {}).get("changed", {}).items() if how in ("deleted", "removed")]
            L += [f"echo {shlex.quote('== change %d: %s' % (x['change'], ' '.join(x['what'].split())[:160]))}", f'cp -R "$here/versions/{x["files"]:03d}/." "$work/"', *[f'rm -f "$work"/{shlex.quote(f)}' for f in gone], ""]
            continue
        head = f"== change {x['change']}" if "change" in x else "== measure"
        gave = _gave(x)
        L += [f"echo {shlex.quote(head + (': printed then: ' + gave if gave else ''))}", f'( cd "$work{"/" + x["cwd"] if x.get("cwd") else ""}" && {x["run"]}', ")", ""]
    return "\n".join(L) + "\n"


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
    for name, n in [("original", 0)] + [(f"{x['files']:03d}", x["files"]) for x in steps if "files" in x] if versions_of(d) else []:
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
    (to / "steps.sh").write_text(script(m, d, steps), encoding="utf-8")
    return sorted(set(left))


def readme(m: Mission, d: Path, steps: list[dict], stop: list[str], perfctl: str, folder: Path | None, left: list[str], n: int | None) -> str:
    env = read_json(d / "environment.json") or {}
    raw = m.raw()
    L = [f"# How to do this work again{f', up to change {n}' if n else ''}", "", f"Goal: {_cell(raw.get('goal_in_the_users_words') or raw.get('title') or 'not named', 600)}", "", "## What it needs", ""]
    L += [f"- {x[0].upper()}{x[1:]}." for x in stop] or ["- Nothing that the record knows of."]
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
