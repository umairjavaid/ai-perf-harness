"""After /perf, a hook writes down every command that perfctl does not see, and says what the record still lacks. It reminds and never refuses.

Real sessions read /perf and then worked with the system's own commands from start to end, without a mission and so without a record. Text
that is read once does not change that; the exact next command beside a result may."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from . import fields, flags, light, livecheck, liveload, outputs, shellwrite
from .redact import likely
from .state import Mission, append_jsonl, keep_out_of_git, now_iso, read_json, read_jsonl, write_json

PERFCTL = Path(__file__).resolve().parents[1] / "perfctl.py"
AT = (1, 2, 4, 8)  # after which of the commands in a row that perfctl did not see
IN_FULL, SHORT_UNTIL = (1, 4, 8), 10  # without a mission: the whole command after these, one line after the others
LOG, MOST_ROWS = "commands.md", 500
READINGS = "readings.jsonl"  # the numbers that a measuring command printed, with no mission or before its first measurement
DECLINED = "declined"        # the user wants no record of this work
HEAD = ("# Commands outside perfctl\n\nWritten by a hook after /perf was called, so that nothing goes without a trace. perfctl did not measure, compare or judge any of "
        "these; a number here is what the command said itself.\n\n")
CALLED = re.compile(r"^/(aiperf:)?perf(?![\w-])")


def _store(session: str) -> Path:
    base = Path(os.environ.get("AIPERF_MEMORY_DIR") or Path.home() / ".aiperf")
    return base / "pending" / f"perf-{hashlib.sha256(session.encode()).hexdigest()[:16]}.json"


def watched(session: str | None) -> dict | None:
    """What is known about this session since /perf was called in it; None when it was not."""
    f = _store(session or "")
    return read_json(f) if session and f.is_file() else None


def called(prompt: str) -> bool:
    return bool(CALLED.match(prompt.lstrip()))


_GAP = r"(?:(?!\b(?:is|are|was|were|now|today|currently)\b)(?:\bp\d\d\b|[^\d.,;\n])){0,40}"  # "under real traffic p95 is 900 ms" names no target
_NUMBER = r"(?<![A-Za-z\d])\d[\d.,]*(?![\d>]|\s?-?(?:x\b|GPUs?\b|TPUs?\b|CPUs?\b|cores?\b|nodes?\b|hosts?\b|racks?\b))\s?[\w%/]{0,12}"
TARGET = re.compile(rf"(?:\b(?:under|below|within|at (?:most|least)|(?:less|more|better) than|faster than(?=\s\d[\d.,]*\s?[a-z%])|no more than|above|over|down to|up to)\b|[<>]=?){_GAP}{_NUMBER}"
                    rf"|\b(?:target\w*|reach\w*)\b(?:\bp\d\d\b|[^\d.;\n]){{0,40}}{_NUMBER}"
                    rf"|\bfrom\s[^.;\n]{{0,20}}?\d[^;\n]{{0,16}}?\s(?:down\s|up\s)?to\s+{_NUMBER}"
                    # "3x faster" is a factor. "8x H200" is hardware, and "3x slower" says how it is now.
                    r"|(?:\b(?:at least|up to|by)\s+)?\b\d+(?:\.\d+)?\s?(?:x|times)(?=\s*(?:[.,;!?)]|$)|\s+(?:as|the|more|less|fewer|faster|quicker|higher|lower|better|cheaper|smaller|shorter|speed-?ups?|improvements?|gains?|throughput)\b)[^.;\n]{0,20}", re.I)


WANTS = re.compile(r"\b(?:needs?|want\w*|must|should|target\w*|goal|make|get|bring|reach\w*|aim|cut|reduce|lower|improve|speed)\b", re.I)


WENT = re.compile(r"\b(?:went|gone|rose|risen|grew|grown|increased|dropped|fell|fallen|jumped|climbed|degraded|regressed|changed|moved|slowed)\b", re.I)  # "it went from 300 to 900 ms" is what happened


# Digits that are no target: in a path or an address, and in the version of a language or a library.
NO_TARGET = re.compile(r"\bhttps?://\S+|(?<!\w)(?:~|\.{1,2})?/[\w.@%+-][\w.@%+/-]*|\b(?:python|pypy|versions?|cuda|rocm|gcc|clang|cmake|pytorch|torch|numpy|node|java|jdk|golang|rust|ubuntu|debian|release)[\s-]*(?:[<>=~]=?\s*)?\d[\d.]*|\bc\+\+\s?\d+", re.I)


def wanted(prompt: str) -> str | None:
    """The user's own words around a number that may be the target, such as "under 200 ms"."""
    prompt = NO_TARGET.sub(lambda t: re.sub(r"\d", "x", t.group()), prompt)
    all_ = list(TARGET.finditer(prompt))
    before = lambda t: prompt[max(prompt.rfind(c, 0, t.start()) for c in ".;!?\n") + 1:t.end()]  # noqa: E731
    went = lambda t: t.group().lower().startswith("from")  # noqa: E731
    all_ = [t for t in all_ if not went(t) or WANTS.search(before(t)) and not WENT.search(before(t))]
    found = next(iter([t for t in all_ if WANTS.search(before(t))] or all_), None)  # "2.3x faster than one GPU" may only say how it is now
    if not found:
        return None
    words = re.sub(r"^from\b.*\b(?=to\s)", "", found.group(), flags=re.I | re.S) if went(found) else found.group()
    than_now = re.match(r"\s*(?:less|fewer|more|lower|higher|faster|slower|better|cheaper|smaller|shorter|reduction|improvement)\b", prompt[found.end():], re.I) if re.search(r"%|percent", words) else None
    return " ".join((words + (than_now.group() if than_now else "")).split()).rstrip(".,")


NO_RECORD = re.compile(r"\b(?:do\s+not|don['’]?t|no\s+need\s+to)\s+(?:keep|write|make|open|want|need|start)\s+(?:an?|any|the|your)?\s*(?:aiperf\s+|perfctl\s+)?(?:records?|reports?)\b|\b(?:want|with|need)\s+no\s+(?:aiperf\s+)?records?\b"
                       r"|\bwithout\s+(?:an?\s+|any\s+|the\s+)?(?:aiperf\s+)?records?\b(?!\s+of)|\b(?:perfctl(?:\.py)?\s+decline|stop\s+(?:the\s+)?recording)\b", re.I)


def wants_no_record(prompt: str) -> bool:
    """Only the user's own words switch the record off. Claude once read a line that explained how, and did it four times."""
    return bool(NO_RECORD.search(prompt))


def watch(session: str | None, prompt: str = "") -> None:
    """/perf was called in this session."""
    if session:
        try:
            _store(session).parent.mkdir(parents=True, exist_ok=True)
            goal = " ".join(re.sub(CALLED, "", prompt.lstrip(), count=1).split())
            live = liveload.says_live(prompt)
            write_json(_store(session), {"alone": 0, "goal": likely(goal)[:1200], **({"live": likely(live)} if live else {}), **({"wanted": likely(w)} if (w := wanted(prompt)) else {})})
        except OSError:
            pass


def more(session: str | None, prompt: str) -> None:
    """What the user writes after /perf belongs to it as well: whether the system is live, the goal when /perf stood alone, and a number that was missing."""
    see(session, prompt)
    seen = watched(session)
    if seen is None or seen.get("had_one") or prompt.startswith("/"):
        return
    goal, number = " ".join(prompt.split()), wanted(prompt)
    new = {**({"goal": likely(goal)[:1200]} if len((seen.get("goal") or "").split()) < 4 <= len(goal.split()) else {}), **({"wanted": likely(number)} if number and not seen.get("wanted") else {})}
    if new:
        write_json(_store(session), dict(seen, **new))


def see(session: str | None, result, cmd: str | None = None) -> None:
    """Does this output say that the system serves live users? Then load on it needs the user's yes."""
    seen = watched(session)
    if seen is not None and not seen.get("live"):
        quote = liveload.says_live(said(result)[:20000]) if cmd is None else liveload.shows_live(cmd, said(result)[:20000])
        if quote:
            write_json(_store(session), dict(seen, live=likely(quote)))


def after(m: Mission, session: str | None, cmd: str, result=None) -> str | None:
    """What to say beside the result of this command, or None."""
    f = _store(session or "")
    seen = read_json(f) if session and f.is_file() else None
    if seen is None or livecheck.only_reads(cmd):
        return None
    if m.tracing():
        return None  # aiperf/trace.py keeps this one
    mi = m.mission() if m.exists() else {}
    opened = mi.get("status") not in (None, "done", "stopped")
    if "perfctl" in cmd:
        if opened:  # reading a guide opens nothing
            write_json(f, dict(seen, alone=0, had_one=True))
            if seen.get("wanted") and (mi.get("slo") or {}).get("nobody_named_a_number") and not m.baseline():
                return (f"aiperf: the mission has no target, and the user wrote \"{seen['wanted']}\". If that is about the number you measure, run the same `start` again with `--target <that number, in the unit of the "
                        "metric>` (a factor: `--ratio`, 0.5 for half the time) before the user confirms; it replaces this mission")
        return None
    if not opened and seen.get("had_one"):
        return None  # this session closed its mission: the next /perf asks for the next one
    n = seen["alone"] + 1
    run, names = _measures(cmd, result)
    seen = dict(seen, alone=n, **({"run": run, "fields": names, "now": _found(result, cmd)} if run else {}))
    write_json(f, seen)
    if not opened:
        mine = open_record(m, session, seen)
        if mine:
            return mine
        goal = f", and the user wants \"{seen['wanted']}\"" if seen.get("wanted") else ""
        return opening(m, seen) if n in IN_FULL else (f"aiperf: still no mission open, so this is not measured or compared{goal}. Open it now: `python3 {PERFCTL} start ...`, as said before"
                                                      if n <= SHORT_UNTIL or n % 5 == 0 else None)
    if not light.on(m):
        return None
    if not m.baseline():
        return f"aiperf: the mission is open and nothing is measured yet. {light.advise(m)['why']}" if n in AT else None
    if not light.in_system(m):
        parts = [k for k in light.read_times(said(result), float("inf"))]
        if len(parts) >= 2 and not light.timings(m):
            return (f"aiperf: that printed times ({', '.join(parts[:4])}), and the record has none, so it cannot say which part is the largest. Run the same command once more as "
                    f"`python3 {PERFCTL} time -- <command>` before you change the program, in a container if the measured command runs in one: lines `<part>=<seconds>`, and the program's own answer as well")
        return None
    named = mi.get("changes_with")
    if named and same_start(cmd, named) or not named and n in AT:
        part = (light.next_open(m) or {}).get("name") or "<part>"
        return (f"aiperf: {'that changed the system' if named else 'if that changed the system'}, and no version is on record for it. Before anything else: `python3 {PERFCTL} check "
                f"\"<what you changed and why it helps>\" --part \"{part}\" --less none`. A before and after that the system prints itself is not in the record")
    return None


MUST_NOT_RISE = re.compile(r"error|fail|drop|timeout|reject|violation", re.I)
MUST_NOT_FALL = re.compile(r"complet|success|accura|quality|recall|correct|served|samples|processed", re.I)


def _found(result, cmd: str = "") -> dict:
    """{field: {value, unit}} of the numbers that the command printed; perfctl reads them in the same place."""
    return fields.read(str(result.get("stdout") or "") if isinstance(result, dict) else str(result or ""), several=bool(LOOP.search(cmd)))


def _numbers(result, cmd: str = "") -> dict:
    return {k: v["value"] for k, v in _found(result, cmd).items()}


def _metric(goal: str, found: dict, wanted: str | None = None) -> tuple[str | None, list]:
    """(the field that the user's words name, others that would fit as well); no field when it would be a guess."""
    leave = [k for k in found if MUST_NOT_RISE.search(k) or MUST_NOT_FALL.search(k)]
    return fields.pick(goal, wanted, found, leave)


def open_record(m: Mission, session: str | None, seen: dict) -> str | None:
    """Open the record for a system by itself, from the first command that measures it, when the user's words name one of its numbers. A number that shows whether the work
    is still done may be missing: the record says so and asks for it before the first change. perfctl runs nothing here. The user still confirms the goal, and `perfctl decline` ends it."""
    run, now, goal = seen.get("run"), seen.get("now") or {}, seen.get("goal") or ""
    if not flags.on("open_record") or not run or not goal or seen.get("tried_to_open") == run or not _no_program(m):
        return None
    metric, others = _metric(goal, now, seen.get("wanted"))
    if not metric:
        return None
    unit, higher = now[metric]["unit"], bool(light.RATE.search(metric)) or fields.kind(metric, now[metric]["unit"]) == "rate"
    guards = fields.guards(now, metric, MUST_NOT_RISE, MUST_NOT_FALL)
    write_json(_store(session or ""), dict(seen, tried_to_open=run))
    argv = [sys.executable, str(PERFCTL), "--perf-dir", str(m.root), "--json", "start", goal[:200], "--system", "--run", run, "--metric", metric, "--better", "higher" if higher else "lower",
            "--keep", f"what the goal asks to keep: {goal[:200]}", *(["--unit", unit] if unit else []), *fields.target(seen.get("wanted"), metric, unit, higher)]
    for g in guards:
        argv += ["--guard", g]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=8, cwd=m.root.parent)
        doc = json.loads(done.stdout) if done.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        doc = {}
    if not doc:
        return None  # the reminder with the command to fill in comes instead
    write_json(_store(session or ""), dict(seen, tried_to_open=run, had_one=True, alone=0))
    number = f" The user wrote \"{seen['wanted']}\": if that is about {metric}, add it with `--target` as said below." if seen.get("wanted") and not {"--target", "--ratio"} & set(argv) else f" The user's \"{seen['wanted']}\" is its target." if {"--target", "--ratio"} & set(argv) else ""
    guide = "\n".join(doc.get("guide") or [])
    also = (f"{', '.join(others[:3])} would fit the user's words as well: if one of them is meant, say so with the last line below. " if others else "") + (doc["before_the_first_change"] + ". " if doc.get("before_the_first_change") else "")
    return (f"aiperf: a record is open for this work. It measures `{metric}` ({'more' if higher else 'less'} is better) with the command you just ran, `{run}`, and checks {', '.join(guards) or 'nothing else yet'}. {also}perfctl runs that same command and "
            f"nothing else, so it stays within \"only through this command\".{number}\n"
            f"Next: tell the user the goal in one sentence with this line, which only they can run: {doc.get('for_the_user_only') or 'confirm-slo'}. Do not wait for it: your next command is `python3 {PERFCTL} measure`, and after each change `python3 {PERFCTL} check \"<what and why>\" "
            f"--part \"<part>\" --less none`.\nWrong field or limit: `python3 {PERFCTL} start \"<goal>\" --system --run {shlex.quote(run)} --metric <field> --target <number> --guard <field>=min:<limit> --changes-with \"<first words of the "
            f"command that changes the system>\" --keep \"<work that must stay>\"` replaces it. The user wants no record: `python3 {PERFCTL} decline`.\nFirst {light.WIDE_LOOK}.\n{guide}")


def readings(m: Mission) -> str | None:
    """What the system itself printed, first and last, for the command that was run most often: a trace when nothing was measured by perfctl."""
    by: dict = {}
    for r in read_jsonl(m.root / READINGS):
        by.setdefault(r["run"], []).append(r["values"])
    run = max(by, key=lambda k: len(by[k]), default=None)
    if not run or len(by[run]) < 2:
        return None
    a, b = by[run][0], by[run][-1]
    moved = [f"{k} {a[k]:g} to {b[k]:g}" for k in a if k in b and a[k] != b[k]][:4]
    return f"`{run[:100]}` printed {', '.join(moved)} over {len(by[run])} runs, single readings that perfctl did not compare" if moved else None


def said(result) -> str:
    return "\n".join(str(result.get(k) or "") for k in ("stdout", "stderr")) if isinstance(result, dict) else str(result or "")


def note(m: Mission, session: str | None, cmd: str, result) -> None:
    """One line for each command after /perf that perfctl does not see: when, what, and the end of what it said."""
    if not session or not _store(session).is_file() or "perfctl" in cmd or livecheck.only_reads(cmd):
        return
    log = m.root / LOG
    if not log.exists():
        m.root.mkdir(parents=True, exist_ok=True)
        keep_out_of_git(m.root, LOG, READINGS)
        log.write_text(HEAD)
    if len(rows(m)) >= MOST_ROWS:
        return
    run, _ = _measures(cmd, result)
    if run and not (m.exists() and m.baseline()):
        append_jsonl(m.root / READINGS, {"at": now_iso(), "run": likely(run), "values": _numbers(result, cmd)})
    line = lambda text, most: " ".join(likely(text).replace("`", "'").split())[-most:]  # noqa: E731
    with log.open("a", encoding="utf-8") as f:
        f.write(f"- {now_iso()} `{' '.join(likely(cmd).replace('`', chr(39)).split())[:300]}`: {line(said(result), 300) or 'no output'}\n")


def rows(m: Mission) -> list[str]:
    log = m.root / LOG
    return [x for x in log.read_text(encoding="utf-8").splitlines() if x.startswith("- ")] if log.is_file() else []


def before_the_guide(m: Mission) -> str:
    """Printed above a guide while no mission is open: Claude reads the guide, and the guide is about measuring."""
    if m.exists() and m.status() not in ("done", "stopped"):
        return ""
    return ("Step 1, your next command, if something is to get faster, leaner or cheaper: open the mission. It measures and records what the guide below asks for.\n"
            + _ways() + "\n\nIn a system reached only through commands, " + light.WIDE_LOOK + ".\n\nStep 2, the guide:\n")


def same_start(cmd: str, named: str) -> bool:
    """Does one of the commands in this line begin with the words of the named one?"""
    want = shlex.split(named)
    return any(s["tokens"][:len(want)] == want for s in livecheck.segments(cmd))


PROGRAMS = {".py", ".sh", ".c", ".cc", ".cpp", ".cu", ".cuh", ".h", ".rs", ".go", ".js", ".ts", ".java", ".jl", ".rb", ".cs", ".swift", ".kt", ".scala", ".r", ".ipynb"}


def _no_program(m: Mission) -> bool:
    """Does the project folder hold no source file near the top? Then what is to get faster is somewhere else."""
    root = m.root.parent
    try:
        near = [*root.iterdir(), *(x for d in root.iterdir() if d.is_dir() and not d.name.startswith(".") for x in d.iterdir())]
    except OSError:
        return False
    return not any(p.suffix.lower() in PROGRAMS or p.name in ("Makefile", "Dockerfile", "CMakeLists.txt") for p in near if p.is_file())


def opening(m: Mission, seen: dict) -> str:
    far = ("There is no program in this folder, and none is needed: a mission is just as much for a system that you reach through commands, and perfctl measures it by running that same command and nothing else, so \"only through this command\" does not rule it out. "
           if _no_program(m) else "")
    return ("aiperf: no mission is open, so nothing of this work is measured, compared or on record. If the user wants something faster, leaner or cheaper, open it with your next "
            "command, also when you already see the cause; it prints the guide that fits. " + far + "One of:\n" + _ways(seen))


def _guides(root: Path) -> Path:
    base = Path(os.environ.get("AIPERF_MEMORY_DIR") or Path.home() / ".aiperf")
    return base / "pending" / f"guide-{hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]}.json"


def guide_opened(m: Mission, key: str) -> None:
    """A guide read before there is a mission to note it in."""
    p = _guides(m.root.parent)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        write_json(p, {"guide": key, "at": time.time()})
    except OSError:
        pass


def guide_before(m: Mission) -> str | None:
    """The guide that was opened here in the last hour, once."""
    p = _guides(m.root.parent)
    doc = read_json(p) or {}
    with contextlib.suppress(OSError):  # Codex lets a command write in the project only
        p.unlink(missing_ok=True)
    return doc.get("guide") if time.time() - float(doc.get("at") or 0) < 3600 else None


CHANGES = re.compile(r"^(?:set|unset|apply|scale|update|patch|edit|create|delete|remove|add|enable|disable|restart|start|stop|deploy|rollout|rollback|tune|configure|change|move|resize|undo|reset|revert|assign|pin|cordon|drain)(?:$|[-_])", re.I)


# Programs that change files, packages, processes or settings, whatever their words are.
PROFILERS = {"ncu", "nv-nsight-cu-cli", "nsys", "rocprof", "rocprofv3", "omniperf", "py-spy", "valgrind"}  # they measure the command after them
CHANGERS = {"rm", "rmdir", "mv", "cp", "ln", "dd", "tee", "touch", "mkdir", "truncate", "chmod", "chown", "patch", "rsync", "scp", "kill", "pkill", "killall", "systemctl", "service", "sysctl", "tc", "ip",
            "iptables", "mount", "umount", "modprobe", "renice", "cpupower", "swapoff", "swapon", "pip", "pip3", "conda", "apt", "apt-get", "yum", "dnf", "npm", "helm", "terraform", "git"}
RUN_OTHERS = livecheck.RUNNERS | liveload.LAUNCHERS  # docker exec, ssh, bash -c: what they run stands somewhere behind them


def _changes(cmd: str) -> bool:
    """Does this one command change something? Seen through `timeout 10`, `env`, `docker exec` and `ssh`; behind the last two every word counts, because
    only the program itself knows where its options end. Wrong in that direction only leaves the record closed."""
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return True
    i = livecheck.program(toks)
    if i is None:
        return False
    name, rest = toks[i].rsplit("/", 1)[-1], toks[i + 1:]
    if name in RUN_OTHERS:
        rest = [w for t in rest for w in re.split(r"[\s;&|()]+", t) if w]
        words, run = [t for t in rest if not t.startswith("-")], {t.rsplit("/", 1)[-1] for t in rest}
    else:
        words, run = [t for t in rest if not t.startswith("-")][:2], {name}
    if name in PROFILERS and not shellwrite.targets(cmd, "."):
        return False  # `ncu --set full ./app` chooses what to measure; the program under it runs as it is
    if name in RUN_OTHERS and (k := next((k for k, x in enumerate(rest) if x.rsplit("/", 1)[-1] in PROFILERS), None)) is not None:
        return _changes(shlex.join(rest[k:]))  # `perfctl guard ... -- ncu --set full ./app`
    return bool(any(CHANGES.match(w) for w in words) or any(t == "--set" or t.startswith("--set=") for t in rest) or run & CHANGERS
                or run & {"sed", "perl", "ruby"} and any(re.match(r"-\w*i|--in-place", t) for t in rest) or shellwrite.targets(cmd, "."))


def _only_tells_or_changes(cmd: str) -> bool:
    """Help, a version or printed text measures nothing, and a command that changes something is no measurement to repeat."""
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return True
    i = livecheck.program(toks)
    if i is None or _changes(cmd):
        return True
    name, rest = toks[i].rsplit("/", 1)[-1], toks[i + 1:]
    words = [t for t in rest if not t.startswith("-")][:2]
    return bool({"--help", "--version", "--usage"} & set(rest) or rest == ["-h"] or len(rest) == 2 and rest[1] == "-h" or "help" in words[:1]
                or re.match(r"(python|pypy|node|perl|ruby)[\d.]*$", name) and {"-c", "-e"} & set(rest))


READER = re.compile(r"(?:\s+2>&1|\s+2>\s*/dev/null)?(?:\s*\|&?\s*(?:head|tail|cat|tee\s+(?:-a\s+)?[\w./-]+|jq(?:\s+-[a-zA-Z]+)*\s+(?:'\.'|\"\.\"|\.(?=\s|$))|e?grep\s+(?:'[^']*'|\"[^\"]*\"|[\w.|-]+))(?:\s+-[\w]+|\s+\d+)*)?\s*$")
LOOP = re.compile(r"(?:^|[;&\n])\s*(?:for|while|until)\s")


def _without_reader(cmd: str) -> str:
    """`time ./x bench 2>&1 | tail -20` measures with `./x bench`; the rest only says how much of it to show."""
    cmd = re.sub(r"^\s*time\s+(?:-p\s+)?(?=[^\s-])", "", cmd)
    for _ in range(3):
        cmd = READER.sub("", cmd, count=1)
    return cmd


def _pieces(cmd: str) -> list[str]:
    """The simple commands of a line as they were typed: `for i in 1 2; do ./x bench; done; ./x info` has `./x bench` and `./x info`."""
    out, cur, quote, i = [], "", "", 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'":
            cur, i = cur + cmd[i:i + 2], i + 2
            continue
        if c in "'\"":
            quote = "" if quote == c else quote or c
        if not quote and (c in ";\n" or cmd[i:i + 2] in ("&&", "||")):
            out, cur, i = [*out, cur], "", i + (2 if c in "&|" else 1)
            continue
        cur, i = cur + c, i + 1
    return [p for x in [*out, cur] if (p := re.sub(r"^\s*(?:do|then|else)\s+", "", x).strip()) and not re.match(r"(?:for|while|until|if|done|fi|do|then|else)\b", p)]


BENCH = re.compile(r"\b(?:bench\w*|measure\w*|perf|load[-_]?test|time|timing|latency|throughput|eval\w*|serve)\b", re.I)


SNIPPET = re.compile(r"""(?:^|[\s/;&|(])(?:python[\d.]*|perl|ruby|node|bash|sh)\s+(?:-\w+\s+)*(?:-\s*)?(?:<<|-[ce]\s*["'$])""")
_INLINE = re.compile(r"""(\s-[ce]\s*)(?:"(?:\\.|[^"\\])*"|'[^']*')""", re.S)
_HERE = re.compile(r"(<<-?\s*[\"']?(\w+)[\"']?[^\n]*)\n.*?(?:\n[ \t]*\2[ \t]*(?=\n|$)|\Z)", re.S)


def programs(cmd: str) -> str:
    """The programs that a line calls, without the text of a snippet or here-document in it: `import time` in code that Claude typed makes no benchmark."""
    return _INLINE.sub(r"\1 ", _HERE.sub(r"\1", cmd))


def _the_one(cmd: str) -> str:
    """Of several commands in one line, the one that measures: the only one that could, or the only one that names a benchmark. "" when that would be a guess, or when the
    line changes something first or goes to another folder: then the command alone would not measure the same."""
    typed = _pieces(cmd)
    pieces = [_without_reader(p) for p in typed]
    if len(pieces) > 1 and ("<<" in cmd or any(p.startswith(("(", "{")) for p in pieces)):
        return ""
    if len(pieces) < 2:
        return _without_reader(cmd) if not pieces or not LOOP.search(cmd) else pieces[0]
    can = []
    for p, whole in dict(zip(pieces, typed)).items():
        if re.match(r"(?:cd|pushd|export|source|\.|set|unset|alias)\s", p) or livecheck.ASSIGN.match(p):
            return ""
        toks = p.split()
        if outputs.only_says(toks) or livecheck.only_reads(p):
            if shellwrite.targets(whole, "."):  # `echo 8 > /proc/...`, `echo 8 | tee ...`
                return ""
            continue
        if _changes(p):
            return ""
        can.append(p)
    named = [p for p in can if BENCH.search(programs(p))]
    return can[0] if len(can) == 1 else named[0] if len(named) == 1 else ""


def _measures(cmd: str, result) -> tuple[str, list]:
    """The command that just ran and the numbers it printed, when it is one plain command: then it may be the one to measure with."""
    names = [k for k in _found(result, cmd) if k not in ("real", "user", "sys")]  # what `time` adds
    whole, cmd = cmd, _the_one(cmd)
    if len(cmd) > 500 or livecheck.classify(whole)["hits"] or _only_tells_or_changes(cmd) or not cmd.strip() or livecheck.classify(cmd)["hits"]:
        return "", []  # what perfctl would refuse to run
    if any(re.search(r"\.(?:py|sh|js|ts|rb|pl|R|jl)$", t) and not t.startswith("/") for t in cmd.split()):
        return "", []  # a program of this folder: both ways are open
    plain = len(livecheck.segments(cmd)) == 1 and not re.search(r"[|<>;&$`\n]", cmd) and likely(cmd) == cmd and not outputs.only_says(cmd.split()) and not livecheck.ASSIGN.match(cmd)
    return (cmd.strip(), names[:8]) if names and plain else ("", [])


def _ways(seen: dict | None = None) -> str:
    seen = seen or {}
    number, run, names = seen.get("wanted"), seen.get("run"), seen.get("fields") or []
    p = f"python3 {PERFCTL} start"
    factor = number and re.search(r"\d\s?(?:x|times)\b", number, re.I)
    goal = (f" --ratio <the new value over today's, for the user's \"{number}\": 0.33 for a third of the time, 3 for three times the rate>" if factor else
            f" --target <the number in the user's \"{number}\">") if number else " --target <the user's number, if they named one>"
    if run:
        return (f"- `{run}` printed numbers ({', '.join(names)}). If it measures what the user cares about: `{p} \"<goal>\" --system --run {shlex.quote(run)} --metric <one of them>{goal} "
                "--guard <another one>=min:<limit> --changes-with \"<first words of the command that changes the system>\" --keep \"<work that must stay>\"`\n"
                "- otherwise the same with the command that does, in its JSON form if it has one. If what you change is a program in this folder: without --system and --changes-with, and with --output <result file> in place of --guard")
    return (f"- the program is in this folder: `{p} \"<goal>\" --run \"<command>\" --output <result file, or - for what it prints>{goal} --keep \"<work that must stay>\"`\n"
            f"- a system reached only through commands: `{p} \"<goal>\" --system --run \"<command that prints the number>\" --metric <its field>{goal} --guard <another field>=min:<limit> "
            "--changes-with \"<first words of the command that changes the system>\" --keep \"<work that must stay>\"` (run that command once first if you do not know its fields)")
