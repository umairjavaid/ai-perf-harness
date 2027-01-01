"""Does the changed program still give the same answer? A recipe names its result file; before and after are compared.

Recipe: "outputs": {"file": "out/preds.jsonl", "compare": "exact" | "text" | "json", "rtol": 1e-3, "atol": 0, "min_match": 1.0}
  exact  the same bytes
  text   min_match is the share of lines that must be equal (1.0 = all); with rtol/atol > 0, numbers inside matching line templates are compared within tolerance
  json   JSON or JSON lines: numbers within rtol/atol, everything else equal; min_match is the share of values that agree
  leave_out  fields of a printed JSON line that are not compared: the number that the mission measures differs from run to run
  leave_times  true: no time or rate that the command prints is compared. Set by `perfctl finish` when the original printed other times on each run
The rule is part of the recipe, so it is fixed by the recipe hash before the change runs.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import tempfile
from collections.abc import Iterator
from itertools import zip_longest
from pathlib import Path

from .contract import GUARD_KINDS

KINDS = ("exact", "text", "json")
PRINTED = "-"  # as `file`: the answer is what the command prints
MAX_COMPARE = 200 * 2**20


def problems(cfg) -> list[str]:
    if not isinstance(cfg, dict) or not isinstance(cfg.get("file"), str) or not cfg["file"]:
        return ["outputs needs file: the result file the command writes"]
    errs = []
    if cfg.get("compare", "exact") not in KINDS:
        errs.append(f"outputs.compare must be one of {', '.join(KINDS)}")
    for k in ("rtol", "atol", "min_match"):
        v = cfg.get(k, 0)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or not math.isfinite(v):
            errs.append(f"outputs.{k} must be a number, zero or more")
    if not errs and not 0 < cfg.get("min_match", 1) <= 1:
        errs.append("outputs.min_match must be above 0 and at most 1")
    if not isinstance(cfg.get("leave_out", []), list) or not all(isinstance(k, str) and k for k in cfg.get("leave_out", [])):
        errs.append("outputs.leave_out must be a list of field names")
    elif cfg.get("leave_out") and cfg["file"] != PRINTED:
        errs.append("outputs.leave_out is for what the command prints (file \"-\")")
    if not isinstance(cfg.get("leave_times", False), bool) or cfg.get("leave_times") and cfg["file"] != PRINTED:
        errs.append("outputs.leave_times must be true or false, and is for what the command prints (file \"-\")")
    unknown = set(cfg) - {"file", "compare", "rtol", "atol", "min_match", "leave_out", "leave_times"}
    if unknown:
        errs.append(f"outputs has unknown keys: {', '.join(sorted(unknown))}")
    return errs


NO_CHECK = ("nothing would show that the program still gives the same answer, so no change could be accepted. Either give the recipe `outputs` (the "
            "result file, or \"-\" for what the program prints; this changes the recipe hash, so set a new baseline), or mark the mission guard that "
            "measures the answer, such as accuracy, with \"checks_answer\": true and have the user confirm the goal again. Only the user can go "
            "without: `perfctl confirm-slo --by <name> --no-answer-check \"<reason>\"`")


def checked_by(m, compared: bool) -> dict | None:
    """What shows that the answer of this mission's program is still right: compared outputs, a guard the user confirmed as the check of the
    answer, or a person's decision to go without. None: nothing does, so nothing may be accepted."""
    if compared:
        return {"by": "outputs"}
    doc = m.mission()
    named = [g["name"] for g in doc.get("guards") or [] if g.get("checks_answer") is True and g.get("name") and g.get("kind") in GUARD_KINDS
             and isinstance(g.get("limit"), (int, float)) and not isinstance(g["limit"], bool)]
    if named:
        return {"by": "guards", "guards": named}
    who = m.switches().get("slo_confirmed") or {}
    if doc.get("confirmed_by_user") and who.get("no_answer_check"):
        return {"by": "nobody", "waived_by": who.get("by"), "reason": who["no_answer_check"]}
    return None


def path_of(cfg: dict, cwd: Path) -> Path:
    p = Path(cfg["file"])
    return p if p.is_absolute() else cwd / p


def stamp(p: Path) -> tuple | None:
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_ctime_ns, st.st_ino
    except FileNotFoundError:
        return None


def keep(root: Path, cfg: dict, cwd: Path, was: tuple | None, name: str, printed: Path | None = None) -> dict:
    """Copy the result file this run wrote into .perf/outputs/. Raises ValueError when the run did not write it."""
    p = printed or path_of(cfg, cwd)
    if not p.is_file():
        raise ValueError(f"outputs.file {p} was not written by the command")
    if stamp(p) == was:
        raise ValueError(f"outputs.file {p} was not written by this run: it is left over from an earlier one")
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    dest = root / "outputs" / f"{name}-{sha[:12]}{p.suffix}"
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    same = next((x for x in sorted(dest.parent.glob(f"*-{sha[:12]}{p.suffix}")) if hashlib.sha256(x.read_bytes()).hexdigest() == sha), None)
    if same:  # an identical result is stored once
        dest = same
    else:
        shutil.copyfile(p, dest)
    return {"sha256": sha, "copy": f"outputs/{dest.name}", "bytes": p.stat().st_size, "rule": cfg}


def _is_time(name: str) -> bool:
    from . import fields
    return fields.kind(name) in ("time", "rate") or bool(re.search(r"(?:^|[_.\s-])(?:elapsed|took|wall|real|user|sys|run_?time|walltime|speedup)$", name, re.I))


def _no_times(x):
    if isinstance(x, dict):
        return {k: _no_times(v) for k, v in x.items() if not (_is_time(str(k)) and _only_numbers(v))}
    return [_no_times(v) for v in x] if isinstance(x, list) else x


def _only_numbers(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) or isinstance(v, list) and bool(v) and all(map(_only_numbers, v)) or isinstance(v, dict) and bool(v) and all(map(_only_numbers, v.values()))


def timeless(text: str) -> str:
    """What was printed without its times and rates. Empty when nothing else was printed that could be compared."""
    from . import fields
    out, left = [], False
    for line in text.splitlines():
        try:
            doc = json.loads(line) if line.lstrip().startswith(("{", "[")) else None
        except ValueError:
            doc = None
        if isinstance(doc, (dict, list)):
            new = _no_times(doc)
            left = left or bool(new)
            line = json.dumps(new)
        else:
            new = re.sub(r"\b\d+m\d+(?:\.\d+)?s\b", "<time>", line)
            new = re.sub(rf"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?:e[-+]?\d+)?\s?(?:{fields._UNIT})(?![\w])", lambda m: "<time>" if fields.kind(unit=re.sub(r"^[-+\d.,e\s]+", "", m.group())) in ("time", "rate") else m.group(), new)
            new = re.sub(r"([A-Za-z][\w./-]*)(\s*[:=]\s*)[-+]?\d[\d,]*(?:\.\d+)?(?:e[-+]?\d+)?(?![\w.])", lambda m: f"{m.group(1)}{m.group(2)}<time>" if _is_time(m.group(1)) else m.group(), new)
            left = left or bool(new.strip()) and new == line
            line = new
        out.append(line)
    return "\n".join(out) + "\n" if left else ""


def without(text: str, rule: dict) -> str:
    """What was printed, without the fields that the rule leaves out. Lines that are no JSON objects stay as they are."""
    if rule.get("leave_times"):
        text = timeless(text)
    if not rule.get("leave_out"):
        return text
    out = []
    for line in text.splitlines():
        try:
            doc = json.loads(line) if line.lstrip().startswith("{") else None
        except ValueError:
            doc = None
        if isinstance(doc, dict):
            for path in rule["leave_out"]:
                *way, last = path.split(".")
                at = doc
                for k in way:
                    at = at.get(k) if isinstance(at, dict) else None
                if isinstance(at, dict):
                    at.pop(last, None)
            line = json.dumps(doc)
        out.append(line)
    return "\n".join(out) + "\n"


def _values(text: str) -> list:
    try:
        return [json.loads(text)]
    except json.JSONDecodeError:
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        if not rows:
            raise
        return rows


def _leaves(x, at: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(x, dict):
        yield at + "{}", len(x)
        for k in sorted(x):
            # A literal key like "val.loss" or "x[0]" is not a nested path.
            part = f".{k}" if k.isidentifier() else f"[{json.dumps(k)}]"
            yield from _leaves(x[k], at + part)
    elif isinstance(x, list):
        yield at + "[]", len(x)
        for i, v in enumerate(x):
            yield from _leaves(v, f"{at}[{i}]")
    else:
        if isinstance(x, float) and not math.isfinite(x):
            raise ValueError(f"non-finite number at {at}")
        yield at, x


def _same(x, y, rtol: float, atol: float) -> bool:
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    if num(x) and num(y):
        if isinstance(x, float) and not math.isfinite(x) or isinstance(y, float) and not math.isfinite(y):
            return False
        if x == y or not (rtol or atol):
            return x == y
        return abs(x - y) <= max(rtol * max(abs(x), abs(y)), atol)
    return type(x) is type(y) and x == y


_NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])([-+]?(?:(?:\d+\.\d*|\.\d+|\d+)(?:e[-+]?\d+)?|nan|inf(?:inity)?))(?![A-Za-z0-9_.])", re.I)


def _same_line(x: str | None, y: str | None, rtol: float, atol: float) -> bool:
    if rtol == 0 and atol == 0:
        return x == y
    if x is None or y is None:
        return False
    left, right = _NUM_RE.split(x), _NUM_RE.split(y)
    if left[::2] != right[::2]:
        return False
    return all(_same(float(a), float(b), rtol, atol) for a, b in zip(left[1::2], right[1::2]))


def compare(rule: dict, before: Path, after: Path) -> tuple[bool, float, str]:
    """(holds, share that agrees, what was seen)."""
    kind, need = rule.get("compare", "exact"), float(rule.get("min_match", 1.0))
    a, b = before.read_bytes(), after.read_bytes()
    if kind == "exact":
        return a == b, float(a == b), ("identical bytes" if a == b else "the bytes differ") + (", apart from the times it prints" if rule.get("leave_times") else "")
    if max(len(a), len(b)) > MAX_COMPARE:
        return False, 0.0, f"larger than {MAX_COMPARE // 2**20} MB: use compare exact or write a summary file"
    ta, tb = a.decode(errors="replace"), b.decode(errors="replace")
    if kind == "text":
        pairs = zip_longest(ta.splitlines(), tb.splitlines())
        rtol, atol = float(rule.get("rtol", 0)), float(rule.get("atol", 0))
        same = {i: _same_line(x, y, rtol, atol) for i, (x, y) in enumerate(pairs, 1)}
        label = "line"
    else:
        try:
            x, y = dict(_leaves(_values(ta))), dict(_leaves(_values(tb)))
            gone = object()
            same = {k: _same(x.get(k, gone), y.get(k, gone), float(rule.get("rtol", 0)), float(rule.get("atol", 0))) for k in {**x, **y}}
        except (ValueError, OverflowError, RecursionError) as e:
            return False, 0.0, f"not valid JSON: {e}"
        label = "value"
    if not same:
        return False, 0.0, "both results are empty"
    share = sum(same.values()) / len(same)
    first = next((k for k, ok in same.items() if not ok), None)
    where = "" if first is None else f"; first difference at {label} {first}"
    return share >= need, share, f"{share:.2%} of {len(same)} {label}s agree, {need:.2%} needed{where}"


SHELLS = {"bash", "sh", "dash", "zsh"}
SAYS = {"echo", "printf", "sleep", "true", ":", "date", "cat"}


def only_says(cmd: list) -> bool:
    """Does this command only print and wait? Then the times in it are typed, not measured."""
    cmd = [str(t) for t in cmd]
    if cmd and Path(cmd[0]).name in SHELLS and len(cmd) > 2 and re.fullmatch(r"-\w*c", cmd[-2]):
        first = [s.split()[0] for s in re.split(r"[;&|\n]+", cmd[-1]) if s.split()]
    else:
        first = cmd[:1]
    return all(Path(w).name in SAYS for w in first)


def places(rule: dict, cmd: list, cwd: Path) -> dict:
    """{where a timed copy of the program may write its result file: its stamp now}: the project, and the folders that the command names."""
    if rule.get("file") in (None, PRINTED):
        return {}
    want, dirs = Path(rule["file"]), [cwd]
    for t in re.split(r"[\s'\"`;&|<>()=:,]+", " ".join(map(str, cmd))):
        p = cwd / t if t else None
        try:
            if p and p.exists():
                dirs.append(p if p.is_dir() else p.parent)
        except OSError:
            continue
    found = {path_of(rule, cwd)}
    for d in dict.fromkeys(d.resolve() for d in dirs):
        found |= {d / want.name, *([] if want.is_absolute() else [d / want])}
        if d != cwd.resolve() and len(d.parts) > 2:
            found |= {x / want.name for x in list(d.iterdir())[:200] if x.is_dir()}
    return {p: stamp(p) for p in found}


def _rows(text: str) -> list[dict]:
    """The fields of each JSON line. Every row of an answer counts, and a field belongs to its row."""
    out = []
    for line in text.splitlines():
        try:
            doc = json.loads(line) if line.lstrip().startswith("{") else None
            if isinstance(doc, dict):
                out.append({k: v for k, v in _leaves(doc) if not k.endswith("{}")})  # the number of fields may differ
        except (ValueError, RecursionError):  # no JSON, or nested deeper than Python reads
            continue
    return [r for r in out if r]


SAYS_LITTLE = re.compile(r"(?:^|[._\]])(?:n|num\w*|\w*count|rows|items|size|name|id|version|status|ok|seed|runs?|trials?|threads|mode)$", re.I)


def _result(key, value) -> bool:
    """Is this field worked out by the program, by its looks? A count, a name or a yes is printed by a program that did nothing too."""
    if isinstance(value, bool) or isinstance(value, float) and not math.isfinite(value) or SAYS_LITTLE.search(str(key)):
        return False
    return len(value) >= 8 if isinstance(value, str) else isinstance(value, float) and value != int(value) or isinstance(value, int) and abs(value) >= 10_000


def _agrees(answer: str, printed: str) -> bool:
    """The measured command goes through a script of its own, which may add or leave out fields and rows. Those that both print must agree, be at least half of the
    answer, and one of them must be a result."""
    want, have = _rows(answer), _rows(printed)
    if _rows_agree(want, have, []):
        return True
    keys = {k for w in want for k in w}
    aside = [r for r in have if r.keys() - keys and not any(w.keys() <= r.keys() for w in want)]  # it may be a line of its own, such as a timer that names its row
    return bool(aside) and _rows_agree(want, [r for r in have if not any(r is x for x in aside)], aside)


def _rows_agree(want: list[dict], have: list[dict], aside: list[dict]) -> bool:
    """`aside`: rows that are matched with nothing. A field in one still counts against the answer when nothing else gave that field."""
    seen: list = [set() for _ in want]  # the fields of each row that were printed with the right value: a row may come in pieces
    odd, at = list(aside), 0
    for r in have:
        fits = next((i for i in range(at, len(want)) if (k := r.keys() & want[i].keys()) - seen[i] and all(_same(want[i][x], r[x], 0.0, 0.0) for x in k)), None)
        if fits is None:
            odd.append(r)
        else:
            seen[fits] |= r.keys() & want[fits].keys()
            at = fits
            for k in r.keys() - want[fits].keys():  # a field of another row of the answer has to agree with that one
                rows = [i for i, w in enumerate(want) if k in w]
                same = [i for i in rows if _same(want[i][k], r[k], 0.0, 0.0)]
                if rows and not same:
                    return False
                if same:
                    seen[same[0]].add(k)
    if any((r.keys() & w.keys()) - s for r in odd for w, s in zip(want, seen)):
        return False  # it holds a field that nothing gave with the right value. Beside a complete answer it is a line of its own, such as a timer
    both = [(k, w[k]) for w, s in zip(want, seen) for k in s]
    return 2 * len(both) >= max(1, sum(map(len, want))) and any(_result(k, v) for k, v in both)


def once(text: str) -> tuple[str, int]:
    """What one run of the program printed, and how many runs the text holds: a measuring command may run it several times and print the same each time."""
    lines = [x.rstrip() for x in text.splitlines() if x.strip()]
    for size in range(1, len(lines) // 2 + 1):
        if len(lines) % size == 0 and lines == lines[:size] * (len(lines) // size):
            return "\n".join(lines[:size]) + "\n", len(lines) // size
    return text, 1


DIGEST = re.compile(r"(?<![0-9A-Za-z])(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{16,128}(?![0-9A-Za-z])")


def _digests(text: str, is_timer) -> set:
    """The digests in what a program printed, and those of what it printed: a measuring script often shows only a digest of the answer."""
    lines = [x for x in text.splitlines() if x.strip() and not is_timer(x)]
    whole = "\n".join(lines)
    made = {getattr(hashlib, kind)(x.encode()).hexdigest() for x in {whole, whole + "\n", *lines, *(x + "\n" for x in lines)} for kind in ("sha256", "sha1", "md5")} if lines else set()
    return made | set(DIGEST.findall(text))


def _same_digest(answer: str, printed: str, is_timer) -> bool:
    """At least half of the digests in the answer are digests of what the other command printed, or stand in it. A digest may be cut short."""
    want, have = set(DIGEST.findall(answer)), _digests(printed, is_timer)
    return bool(want) and 2 * sum(any(h.startswith(w) or len(h) >= 16 and w.startswith(h) for h in have) for w in want) >= len(want)


def answer_text(root: Path, original: dict) -> str:
    """The recorded answer, when it is what the program prints."""
    kept = original.get("outputs") or {}
    copy = root / str(kept.get("copy"))
    return copy.read_text(errors="replace") if (kept.get("rule") or {}).get("file") == PRINTED and copy.is_file() else ""


def comparable(root: Path, original: dict, printed: str) -> bool:
    """Does what a command printed share a field with the recorded answer? If not, nobody can say that its answer is another one."""
    kept = original.get("outputs") or {}
    copy = root / str(kept.get("copy"))
    if (kept.get("rule") or {}).get("file") != PRINTED or not copy.is_file():
        return True
    fields = lambda text: {k for r in _rows(text) for k in r}  # noqa: E731
    return bool(fields(copy.read_text(errors="replace")) & fields(printed))


def gave_answer(root: Path, original: dict, cmd: list, printed: str, was: dict, is_timer, scripted: bool = False) -> bool | None:
    """Did the command that timed the parts also give the original program's answer? None: this mission compares no output.

    Without that nobody knows that the times come from the program's own work. What the command prints may hold more lines than the answer;
    `is_timer` tells which lines are times."""
    kept = original.get("outputs")
    copy = root / str((kept or {}).get("copy"))
    if only_says(cmd):
        return False  # typed, the answer too
    if not kept or not copy.is_file():
        return None
    rule = kept["rule"]
    if rule["file"] == PRINTED:
        printed = without(printed, rule)
        lines = lambda text: [x.rstrip() for x in text.splitlines() if x.strip()]  # noqa: E731
        answer = once(copy.read_text(errors="replace"))[0]
        have = iter(lines(printed))
        if all(x in have for x in lines(answer)):  # in this order
            return True
        if _same_digest(answer, printed, is_timer):
            return True
        with tempfile.TemporaryDirectory() as t:
            said = Path(t) / "said"
            said.write_text("".join(x + "\n" for x in printed.splitlines() if not is_timer(x)))
            return compare(rule, copy, said)[0] or scripted and _agrees(answer, printed)
    return any(p.is_file() and stamp(p) != before and compare(rule, copy, p)[0] for p, before in was.items())


def guard(root: Path, before: dict, after: dict) -> tuple[dict | None, str | None]:
    """The output_match guard for a verdict, or a reason the pair cannot be judged."""
    b, a = before.get("outputs"), after.get("outputs")
    if not b and not a:
        return None, None
    if not b or not a or b.get("rule") != a.get("rule"):
        return None, "only one run kept its result file, or the two used different rules: capture both with the same recipe"
    paths = []
    for name, o in (("before", b), ("after", a)):
        p = root / str(o.get("copy"))
        if (root / "outputs").resolve() not in p.resolve().parents or not p.is_file() \
                or hashlib.sha256(p.read_bytes()).hexdigest() != o.get("sha256"):
            return None, f"the {name} run's kept result file is missing or was changed: capture it again"
        paths.append(p)
    ok, share, why = compare(a["rule"], *paths)
    return {"name": "output_match", "value": round(share, 6), "before": None, "limit": a["rule"].get("min_match", 1.0),
            "kind": "min", "held": ok, "check": why}, None
