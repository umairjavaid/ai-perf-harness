"""The record that code keeps while Claude works as it likes (D-038).

/perf opens a mission in mode "trace" before the first command. From then on the hooks write down each command, how long it took and the numbers it printed, and
keep a copy of the program whenever it changed, so that no step depends on Claude remembering one. When Claude ends its turn, code closes the record: for a program,
`perfctl finish` runs the original and the changed versions in turn, compares their answers and leaves a normal light mission; a system reached only through commands
cannot be put back, so there every change gets a verdict from what the system printed before and after it, and the record says that perfctl did not repeat it.

What to measure, the cause and the fix are not decided here. Flags: `trace`, `trace_loop` (the comparison at the end of a turn), `trace_guide` (names of guides), `checker`.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import ending, fields, figures, flags, heavycheck, journal, light, livecheck, liveload, nudge, outputs, proof, scenarios, shellwrite, snapshot, stats
from .redact import likely
from .state import Mission, append_jsonl, keep_out_of_git, now_iso, read_json, read_jsonl, write_json

DEADLINE_S = 4      # for one look at the project's files in a hook
MOST_ROWS = 2000
MOST_JUDGED = 4     # versions that `finish` runs, the last one always among them
LONG_RUN_MS = 30000  # from here only the last version is run again
SAME = 0.05         # a number that moved less is called the same in a remark
CHECKER = "verification"
MODE = "trace"
GAINED = 0.05       # a system's number has to move this much, and out of the spread of its own runs, to count as a gain
MOST_ROUNDS = 3     # comparisons that the end of a turn starts by itself for one request
STOP_S = 540        # hooks/hooks.json gives the Stop hook 600 seconds
FAST_ENOUGH_S = 300  # an estimate above this is left to Claude, with a long timeout


def top(m: Mission) -> Path:
    return m.root / "trace"


def folder(m: Mission) -> Path | None:
    """The record that is open, or None."""
    d = max((p for p in top(m).glob("[0-9]*") if (p / "begun.json").is_file()), default=None) if top(m).is_dir() else None
    return d if d and not (d / "closed.json").exists() else None


def where(m: Mission, named: bool = False, session: str | None = None) -> Mission:
    """The mission for a command: the open record of this Claude session goes before what lies above the current folder, so that work in another folder opens no second one."""
    if named or os.environ.get("PERF_DIR") or m.exists() and m.status() in ("draft", "active"):
        return m
    root = (nudge.watched(session or os.environ.get("CLAUDE_CODE_SESSION_ID")) or {}).get("record")
    mine = Mission(Path(root)) if root and Path(root).is_dir() else None
    return mine if mine and mine.tracing() and folder(mine) else m


def on(m: Mission, session: str | None = None) -> bool:
    """Is this work being written down now? A mission that somebody opened with `start` or `init` has its own record."""
    return (flags.on("trace") and m.tracing() and folder(m) is not None and not (m.root / nudge.DECLINED).exists()
            and (session is None or nudge.watched(session) is not None and (read_json(folder(m) / "begun.json") or {}).get("session") in (session, None)))


def _files(m: Mission, d: Path, known: dict | None = None) -> dict:
    """The project's files without what a build tool made in its own folder: that comes back with the next build, and is no change of the program."""
    got = snapshot.scan(m, 0, deadline_s=DEADLINE_S, known=known or {}, objects=d / "objects")
    made = snapshot.by_build_tool(got)
    return {f: row for f, row in got.items() if f not in made} if made else got


def _number_in(words: str | None) -> float | None:
    """The user's target as they wrote it, for as long as the measured field is not known. A factor or a share says nothing without the first measurement."""
    if not words or re.search(r"\d\s?(?:x|times|%|percent)(?![a-z])", words, re.I):
        return None
    got = re.search(r"(?<![A-Za-z\d])\d[\d,]*(?:\.\d+)?", words)
    return float(got.group().replace(",", "")) if got else None


def _open(m: Mission, d: Path, goal: str, words: str | None) -> None:
    """The mission file that belongs to the record. Its mark lies with the human-only switches, so that no edit of mission.json can turn a mission's gates off."""
    m.archive()
    m.init(" ".join(goal.split())[:200] or "goal not named yet")
    raw = read_json(m.mission_path)
    raw.update(mode=MODE, trace=d.name, goal_in_the_users_words=goal, budget={}, slo=dict(raw["slo"], target=_number_in(words), **({"user_wrote": words} if words else {"nobody_named_a_number": True})))
    write_json(m.switches_path, dict(m.switches(), trace={"folder": d.name, "at": now_iso()}))
    m.set_status(raw, "active")


def give_way(m: Mission, why: str) -> None:
    """A mission of another kind takes over: this one ends and moves to the history. Its list of commands stays where it is."""
    if m.tracing():
        m.set_status(dict(read_json(m.mission_path) or {}, stopped_because=why), "stopped")
        m.archive(same_work=True)


def replaced(m: Mission) -> None:
    """Somebody opens a mission with `start` or `init` while code keeps the record: from here that mission is the record."""
    d = folder(m)
    if m.tracing() and d:
        write_json(d / "closed.json", {"at": now_iso(), "replaced": True})
        give_way(m, "a mission opened with perfctl took over")


def look(m: Mission, d: Path) -> None:
    _look(m, d, None)


def changed_up_to(d: Path, n: int) -> list[str]:
    return sorted({f for k in range(1, n + 1) for f in version(d, k)["changed"]})[:12]


def start_with(d: Path, run: str) -> str | None:
    """The command that measured the original, when `finish` was given one that never ran on it."""
    best, k = command(d)[0], key(run)
    on = {r["key"] for r in rows(d) if not r["version"] and not r.get("change")}
    if not best or best == k or k in on or best not in on:
        return None
    return best


def end_with(d: Path, run: str) -> str | None:
    """How Claude measured its last version, when that is the same program as in `run` with something more around it (another Python, a variable, an activated environment) and `run` itself never ran on that version."""
    k, last = key(run), versions(d)
    mine = [r for r in rows(d) if last and r["version"] == last and not r.get("change") and (r.get("ms") or r.get("line_ms") or r.get("values"))]
    names = {Path(t).name for t in re.findall(r"[^\s'\"&;|]+", k) if re.search(r"\.\w+$|/", t) and not t.startswith("-") and not re.match(r"python[\d.]*$", Path(t).name)}
    if not names or any(r["key"] == k for r in mine):
        return None
    same = [r["key"] for r in mine if names <= {Path(t).name for t in re.findall(r"[^\s'\"&;|]+", r["key"])} and not COMPILES.match(r["key"])]
    return same[-1] if same else None


def off_start(d: Path, cmd: str, seconds: float) -> str | None:
    """Doubt a start that is much better than what the same command took on the original: something of the original was not put back."""
    took = [r["ms"] / 1000 for r in rows(d) if r["key"] == key(cmd) and not r["version"] and not r["changes"] and r.get("ms")]
    if not took or min(took) - seconds < 0.5 or min(took) < (1.5 if min(took) - seconds >= 1 else 2) * seconds:
        return None
    return (f"the original took {seconds:.3g} s in this comparison, but {min(took):.3g} s when the agent first ran it. So the gain since the first run may be larger than the one stated here: a part of the change may lie outside the project's files "
            "(an installed package, a cache, a setting of the machine), where perfctl cannot put the original back")


def only_new(d: Path, cmd: str) -> set[str]:
    """Files that the measuring command names and the original did not have, such as a benchmark script: they stay in place for every version."""
    new = {f for f in _ours(d) if f not in version(d, 0)["files"]}
    return {f for f in new for t in shlex.split(cmd) if os.path.normpath(t) == f}


def reopen(m: Mission, d: Path) -> None:
    """Give the record its mission back after another one took its place and failed."""
    doc = read_json(d / "begun.json") or {}
    (d / "closed.json").unlink(missing_ok=True)
    _open(m, d, doc.get("goal") or "", doc.get("wanted"))


GO_ON = re.compile(r"\s*(?:please\s+)?(?:continue|resume|go\s+on|carry\s+on)(?:\s+(?:with\s+)?(?:the\s+|this\s+|that\s+)?(?:work|job|record|mission))?\s*[.!]?\s*$", re.I)


def begin(m: Mission, session: str | None, goal: str = "", after: Path | None = None, files: dict | None = None) -> bool:
    """Called with /perf, before anything ran. `after`: the closed record that this one goes on from, so that the original stays the original."""
    if not flags.on("trace") or m.exists() and m.status() not in ("done", "stopped") and not m.tracing() or m.switches().get("paused"):
        return False
    d = folder(m) if m.tracing() else None
    if d and (rows(d) or versions(d)):
        doc = read_json(d / "begun.json") or {}
        if GO_ON.match(goal):  # `/perf continue`, also from another session: the goal stays, the word is no goal
            if doc.get("session") != session:
                write_json(d / "begun.json", dict(doc, session=session, resumed=[*(doc.get("resumed") or []), now_iso()]))
                for f in d.glob("running-*.json"):
                    f.unlink(missing_ok=True)
            seen = nudge.watched(session)
            if seen is not None:
                write_json(nudge._store(session), dict({k: v for k, v in seen.items() if k != "wanted"}, had_one=True, goal=doc.get("goal") or "", **({"wanted": doc["wanted"]} if doc.get("wanted") else {})))
            return True
        if doc.get("session") == session:
            ours, new_ = doc.get("goal") or "", likely(goal)[:1200]
            if not ours or not new_.strip() or " ".join(new_.split()) == " ".join(ours.split()):
                return True  # the same work goes on
            if _program(d):  # its versions are still to be compared, so this record keeps its goal; the new request is added to it
                seen = nudge.watched(session)
                if seen is not None:
                    write_json(nudge._store(session), dict({k: v for k, v in seen.items() if k != "wanted"}, goal=ours, **({"wanted": doc["wanted"]} if doc.get("wanted") else {})))
                write_json(d / "begun.json", dict(doc, asked_later=[*(doc.get("asked_later") or []), new_]))
                return True
            settle(m, None, "the user asked for something else")  # its numbers belong to the goal that it was opened with
            d = None
    if d:  # nothing happened in it, or the session that kept it is gone
        if rows(d) or versions(d):
            settle(m, None, "the session ended before the work did")
        else:
            (d / "closed.json").write_text("{}\n")
            give_way(m, "nothing was done")
    m.root.mkdir(parents=True, exist_ok=True)
    keep_out_of_git(m.root, "trace/")
    d = top(m) / f"{max((int(p.name) for p in top(m).glob('[0-9]*') if p.name.isdigit()), default=0) + 1:03d}"
    (d / "objects").mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    old, words = read_json(after / "begun.json") or {} if after else {}, nudge.wanted(goal)
    goal, words = (old.get("goal") or "", old.get("wanted")) if after else (likely(goal)[:1200], likely(words) if words else None)
    doc = {"goal": goal, "at": now_iso(), "session": session, "round": old.get("round", 0) + 1 if after else 1, **({"wanted": words} if words else {})}
    if after and (had := m.raw().get("final_check") or old.get("proven")) and had.get("times_better"):
        doc["proven"] = had if "metric" in had else {**{k: had.get(k) for k in ("original", "best", "times_better")}, "metric": (m.raw().get("slo") or {}).get("outcome_metric"), "unit": (m.raw().get("slo") or {}).get("unit") or ""}
    try:
        files = files or _files(m, d)
        if after and versions(after):
            for f in (after / "objects").iterdir():
                if not (d / "objects" / f.name).exists():
                    os.link(f, d / "objects" / f.name)
            write_json(d / "v000.json", version(after, 0))
            changed = _diff(version(after, 0)["files"], files)
            ours = _ours(after)
            write_json(d / "v001.json", {"files": files, "changed": {f: how for f, how in changed.items() if f in ours}, "at": now_iso(), "from": "the best version of the comparison before"})
        else:
            write_json(d / "v000.json", {"files": files, "changed": {}, "at": now_iso()})
        write_json(d / "seen.json", files)
    except (snapshot.Incomplete, OSError) as e:
        doc["no_copy"] = str(e)
    write_json(d / "begun.json", doc)
    _open(m, d, goal, words)
    seen = nudge.watched(session)
    if seen is not None:
        write_json(nudge._store(session), dict(seen, had_one=True, record=str(m.root.resolve())))
    return True


def wake(m: Mission, session: str | None, changes: bool, path: Path | None = None) -> None:
    """Claude goes on after its record was closed. One that says "nothing was changed", or a system's, is opened again; after a comparison the next one starts from the same original."""
    if not flags.on("trace") or nudge.watched(session) is None or (m.root / nudge.DECLINED).exists() or not m.exists() or m.status() not in ("done", "stopped"):
        return
    raw = m.raw()
    d = top(m) / str(raw.get("trace") or "none")
    if (read_json(d / "begun.json") or {}).get("session") != session or raw.get("mode") != MODE and not changes:
        return
    if raw.get("mode") == MODE:
        (d / "closed.json").unlink(missing_ok=True)
        m.set_status({k: v for k, v in raw.items() if k != "stopped_because"}, "active")
    elif path is not None:
        rel = shellwrite.rel_to(path, snapshot.project(m))
        if rel is not None and _is_known_program(d, rel.as_posix()):
            begin(m, session, after=d)
    else:  # writing a result file or showing the report is no new work: whether the program changed shows after the command
        write_json(d / "after-close.json", {"files": _files(m, d, read_json(d / "seen.json"))})


def _is_known_program(d: Path, f: str) -> bool:
    return f in changed_here(d) or f in version(d, 0)["files"] and Path(f).suffix.lower() not in snapshot.DATA and not _is_answer(f, (read_json(d / "begun.json") or {}).get("goal") or "")


def woke(m: Mission, session: str | None) -> None:
    """After a command that came when the comparison was closed: a new record opens only if the command changed the program. Otherwise the closed one and its report stay as they are."""
    if not flags.on("trace") or not m.exists() or m.status() not in ("done", "stopped") or m.tracing():
        return
    d = top(m) / str(m.raw().get("trace") or "none")
    was = read_json(d / "after-close.json")
    if not was or (read_json(d / "begun.json") or {}).get("session") != session:
        return
    (d / "after-close.json").unlink(missing_ok=True)
    if any(_is_known_program(d, f) for f in _diff(was["files"], _files(m, d, was["files"]))):
        begin(m, session, after=d, files=was["files"])


def rows(d: Path) -> list[dict]:
    return read_jsonl(d / "log.jsonl")


def versions(d: Path) -> int:
    """The number of the last version; the original is 0."""
    return max((int(p.stem[1:]) for p in d.glob("v[0-9]*.json")), default=0)


def version(d: Path, n: int) -> dict:
    return read_json(d / f"v{n:03d}.json") or {"files": {}, "changed": {}}


def _ours(d: Path) -> set[str]:
    """Files that the work changed, without what a run of the program wrote."""
    return {f for n in range(1, versions(d) + 1) for f in version(d, n)["changed"]}


def _diff(old: dict, new: dict) -> dict:
    """{file: added, removed or modified}, without files too large to keep a copy of."""
    sha = lambda x, f: (x.get(f) or {}).get("sha")  # noqa: E731
    runs = lambda x, f: bool(((x.get(f) or {}).get("mode") or 0) & 0o111)  # noqa: E731
    return {f: "added" if f not in old else "removed" if f not in new else "modified" for f in sorted(set(old) | set(new))
            if (sha(old, f) != sha(new, f) or runs(old, f) != runs(new, f)) and not any(str(sha(x, f)).startswith("unstored:") for x in (old, new))}


def _is_answer(f: str, goal: str) -> bool:
    """Is this new file what the user asked to be told, or a note? Then it is no change of the program."""
    p = Path(f)
    return p.suffix.lower() in snapshot.DATA and not any(p.match(x) for x in snapshot.SETTINGS) and (p.name in goal or p.suffix.lower() in (".md", ".txt", ".log") or bool(re.search(r"(?:^|[_.-])(?:answers?|results?|reports?|notes?|summary|findings|outputs?|solution)(?:[_.-]|$)", p.name, re.I)))


OUTPUT = re.compile(r"(?:^|[_.-])(?:answers?|results?|reports?|outputs?|out|logs?|bench\w*|metrics?|timings?|times?|stats?|state|cache|history|scores?|predictions?|profiles?|traces?|summary|dump|notes?|findings|readme)(?:[_.-]|$)", re.I)


def _settings(f: str, original: dict) -> bool:
    """Does this file set how the program is built or runs, although it ends like data (CMakeLists.txt, config.json)? One that was there from the start counts, unless its name says that a run writes it."""
    p = Path(f)
    return any(p.match(x) for x in snapshot.SETTINGS) or f in original and p.suffix.lower() in (".json", ".txt") and not OUTPUT.search(p.stem)


def _look(m: Mission, d: Path, during: str | None, at: str | os.PathLike | None = None) -> dict:
    """Has the program changed since the last look? What a command wrote (`during`, typed in the folder `at`) is its result, unless the command is one that writes that file; code and settings always count."""
    if (read_json(d / "begun.json") or {}).get("no_copy"):
        return {}
    old = read_json(d / "seen.json") or {}
    new, original = _files(m, d, old), version(d, 0)["files"]
    found = _diff(old, new)
    if new != old:
        write_json(d / "seen.json", new)
    first = [f for f, how in found.items() if how == "added" and Path(f).name == "CMakeCache.txt"]
    if first:  # the program was set up for its first build: with these options the original runs
        write_json(d / "v000.json", dict(version(d, 0), files={**original, **{f: new[f] for f in first}}))
        found = {f: how for f, how in found.items() if f not in first}
    if during is not None and found:
        root = snapshot.project(m)
        meant = {shellwrite.rel_to(p, root) for p in shellwrite.targets(during, at or root)}
        data = [f for f in found if Path(f).suffix.lower() in snapshot.DATA and Path(f) not in meant and not _settings(f, original)]
        write_json(d / "results.json", dict(read_json(d / "results.json") or {}, **{k: data for k in {key(during), key((_run_beside_copies(during) or (during, 0))[0])}}))
        found = {f: how for f, how in found.items() if f not in data}
    elif found:  # between two commands only an edit that a hook saw is Claude's; the rest is somebody else's work and stays as it is
        mine = set(read_json(d / "mine.json") or [])
        others = {f: how for f, how in found.items() if f not in mine}
        if others:
            write_json(d / "others.json", sorted({*(read_json(d / "others.json") or []), *others}))
        found = {f: how for f, how in found.items() if f in mine}
    asked = (read_json(d / "begun.json") or {}).get("goal") or ""
    found = {f: how for f, how in found.items() if f in original or not _is_answer(f, asked)}
    if not found:
        return {}
    n = versions(d)
    write_json(d / f"v{n + 1:03d}.json", {"files": new, "changed": found, "at": now_iso()})
    return found


def note_mine(m: Mission, paths: list, words: bool = False) -> None:
    """Claude is about to write these files. `words`: with its own text, by the Edit or Write tool, and not with what a command prints."""
    d = folder(m) if m.tracing() else None
    if d:
        root, had = snapshot.project(m), read_json(d / "mine.json") or []
        if words:
            write_json(d / "written.json", [*(read_json(d / "written.json") or []), *(str(Path(p).resolve()) for p in paths)][-500:])
        new = [r.as_posix() for p in paths if (r := shellwrite.rel_to(p, root)) is not None and r.as_posix() not in had]
        if new:
            write_json(d / "mine.json", had + new)


def _state(d: Path) -> tuple[int, int]:
    """(version of the files, changes made in the system) as they are now."""
    return versions(d), sum(1 for r in rows(d) if r.get("change"))


def before(m: Mission, data: dict) -> str | None:
    """Before a command: the program as it will run, and the time. Returns why it is sent back: a change without a reason, once."""
    d, cmd = folder(m), without_perfctl(_spelled_out(str((data.get("tool_input") or {}).get("command") or "")))
    if d is None or not cmd.strip() or livecheck.only_reads(cmd):
        return None
    mended(m)
    _look_or_say(m, d, None)
    if flags.on("proof") and not data.get("agent_id"):
        system = not outputs.only_says(cmd.split()) and changes_system(cmd)
        at = data.get("cwd") or "."
        files = [] if system else [p for p in dict.fromkeys([*shellwrite.targets(cmd, at), *_patched(cmd, at), *_new_options(cmd, at)]) if _is_program(m, p)]
        why = _gpu_first(m, d, data) if files and not system else None
        why = why or proof.reason(d, data, _state(d), "system" if system else "file", cmd[:300] if system else ", ".join(p.name for p in files), _first_steps(m, d, data)) if system or files else None
        if why:
            return why
    note_mine(m, shellwrite.targets(cmd, data.get("cwd") or "."))  # one that runs in the background writes later
    write_json(_running(d, data), {"id": data.get("tool_use_id"), "t": time.time(), "state": _state(d)})


def _new_options(cmd: str, cwd: str) -> list[Path]:
    """The cache of a build that `cmake -D...` in this line sets up anew."""
    here, out = Path(cwd), []
    for p in nudge._pieces(cmd) if "cmake" in cmd else ():
        if go := re.match(r"\(?\s*(?:cd|pushd)\s+[\"']?([^\"'$`\s]+)", p):
            here = here / os.path.expanduser(go.group(1))
        elif re.match(r"cmake\s(?:.*\s)?-D", p):
            to = re.search(r"\s-B\s*(\S+)", p)
            out.append(Path(os.path.normpath(here / (to.group(1) if to else "."))) / "CMakeCache.txt")
    return out


def _patched(cmd: str, cwd: str) -> list[Path]:
    """The files that `git apply x.diff` or `patch < x.diff` in this line would change, as the patch names them."""
    if not re.search(r"\b(?:patch|git\s+(?:-C\s+\S+\s+)?apply)\b", cmd) or re.search(r"\s--(?:check|stat|numstat|summary|dry-run)\b", cmd):
        return []
    bare, bodies = shellwrite._split_heredocs(cmd)
    here, texts = Path(cwd), [body for _, body in bodies]
    if go := re.match(r"\s*cd\s+([^\s;&|]+)", bare):
        here = here / os.path.expanduser(go.group(1).strip("'\""))
    for t in re.findall(r"[^\s<>;&|\"']+\.(?:diff|patch)\b", bare):
        with contextlib.suppress(OSError):
            texts.append((here / t).read_text(errors="replace")[:1_000_000])
    names = [n for x in texts for n in re.findall(r"^\+\+\+ ([^\t\n]+)", x, re.M)]
    return [p for n in names for q in (n, n.partition("/")[2]) if q and (p := Path(os.path.normpath(here / q))).is_file()]


def _is_program(m: Mission, p: Path) -> bool:
    """A file of the program that is there already: a new one is most often a benchmark or a note, and a binary is what a compiler writes."""
    if not p.is_file() or not shellwrite.is_project_code(p, m):
        return False
    if p.suffix in MADE:
        with contextlib.suppress(OSError), p.open("rb") as f:
            if b"\0" in f.read(4096):
                return False
    if p.suffix.lower() not in snapshot.DATA | {".md", ".txt", ".log"}:
        return True
    d, rel = folder(m), shellwrite.rel_to(p, snapshot.project(m))
    return bool(d and rel) and _settings(rel.as_posix(), version(d, 0)["files"])


def before_edit(m: Mission, data: dict, p: Path) -> str | None:
    """The same for an edit."""
    d = folder(m)
    if d is None or not flags.on("proof") or data.get("agent_id") or not _is_program(m, p):
        return None
    return _gpu_first(m, d, data) or proof.reason(d, data, _state(d), "file", p.name, _first_steps(m, d, data))


def _gpu_first(m: Mission, d: Path, data: dict) -> str | None:
    """A program that uses the GPU gets one real profile before its first change."""
    from . import gpuprofile
    if _state(d) != (0, 0) or (nudge.watched(data.get("session_id")) or {}).get("live"):
        return None
    try:
        cmd = command(d)[0]
        return gpuprofile.before_the_first_change(snapshot.project(m), d, rows(d), cmd, ran_in(m, d, cmd) if cmd else ".", nudge.PERFCTL)
    except (OSError, ValueError, KeyError) as e:  # it must not disturb the work
        trouble(m, "asking for a profile of the GPU", e)
        return None


def _first_steps(m: Mission, d: Path, data: dict):
    """What to ask before the first change: the steps that cannot be done afterwards."""
    from . import steps

    def lacking(texts: list) -> str | None:
        steps.note_lines(d, texts)
        names = steps.lacking(m, steps.FIRST, data.get("session_id"))
        if not re.search(r"\b(?:gpus?|cuda|nvidia\w*|vram|torch|vllm|tpus?|rocm\w*)\b", " ".join([str((read_json(d / "begun.json") or {}).get("goal")), *(r["cmd"] for r in rows(d))]), re.I):
            names = [k for k in names if k != "goodput"]  # without an accelerator there is no trace to take now: the line at the end is enough
        if names and flags.on("practices") and "limit" not in steps.lines(texts):
            names.append("limit")
        return steps.request(names) if names else None
    return lacking


def trouble(m: Mission, where: str, e: BaseException) -> None:
    """The record could not be written whole. That stands in the record, or nobody would know that something is missing."""
    try:
        d = folder(m) if m.tracing() else None
        if d and not isinstance(e, SystemExit):
            append_jsonl(d / "trouble.jsonl", {"at": now_iso(), "where": where, "what": likely(f"{type(e).__name__}: {e}")[:400]})
    except Exception:  # noqa: BLE001  it must not disturb the work
        pass


def _look_or_say(m: Mission, d: Path, during: str | None, at: str | None = None) -> None:
    """A look that fails, because a file vanished or the disk is slow, costs the version and not the command and its numbers."""
    try:
        _look(m, d, during, at)
    except (snapshot.Incomplete, OSError, subprocess.SubprocessError) as e:
        trouble(m, "copying the program's files", e)


def _running(d: Path, data: dict) -> Path:
    """One file for each command: several may run at once."""
    return d / f"running-{re.sub(r'[^A-Za-z0-9_-]', '', str(data.get('tool_use_id')))[-60:]}.json"


def key(cmd: str) -> str:
    """The same measurement typed with another reader, `time` or folder in front is one command."""
    cmd = " ".join(nudge._without_reader(re.sub(r"^\s*cd\s+[^;&|]+&&\s*", "", cmd)).split())
    if inner := re.fullmatch(r"(?:ba|z|da)?sh -l?c (['\"])([^'\"|&;<>$`\n]+)\1", cmd):
        cmd = inner.group(2).strip()
    return re.sub(r"^((?:docker|podman) exec)(?: -(?:it|ti|i|t))+(?= )", r"\1", cmd)


ANYWHERE = re.compile(r"(?:\S*/)?(?:curl|wrk2?|hey|ab|oha|k6|kubectl|docker|podman|ssh|redis-cli|redis-benchmark|psql|mysql|iperf3?|netperf|nvidia-smi|aws|gcloud|systemctl)\s")  # their answer does not depend on the folder


def place(m: Mission, cmd: str, cwd: str | None) -> str:
    """The folder that the line went to before it measured, "" for the project's own: `cd full && python3 bench.py` and `cd small && python3 bench.py` are two measurements."""
    top_ = Path(os.path.normpath(snapshot.project(m)))
    here = Path(os.path.normpath(top_ / (cwd or ".")))
    if ANYWHERE.match(key(cmd)):
        return ""
    for p in nudge._pieces(cmd):
        if not (go := re.fullmatch(r"\(?\s*(?:cd|pushd)\s+[\"']?([^\"'$`]+?)[\"']?\s*", p)):
            break
        to = Path(os.path.normpath(here / os.path.expanduser(go.group(1))))
        if not to.is_dir() and here.as_posix().endswith("/" + os.path.normpath(go.group(1))):
            to = here  # the shell is there already
        here = to
    return "" if here == top_ else here.relative_to(top_).as_posix() if top_ in here.parents else here.as_posix()


def one(r: dict) -> tuple[str, str]:
    """What has to be equal before two runs are compared: the command and its folder."""
    return r["key"], r.get("place") or ""


SETS = re.compile(r"(?:source|\.|export)\s|(?:conda|mamba|micromamba)\s+activate\s")


def _in_its_setting(cmd: str) -> str:
    """`source venv/bin/activate && python3 bench.py` as one command that runs in the same setting: without it, another Python would be measured. "" when nothing is set or several commands ran."""
    if "<<" in cmd or "$" in cmd or "`" in cmd:
        return ""
    pieces = nudge._pieces(re.sub(r"^\s*cd\s+[^;&|]+&&\s*", "", cmd))
    sets = [p for p in pieces if SETS.match(p) or livecheck.ASSIGN.fullmatch(p.split()[0]) and len(p.split()) == 1]
    runs = [nudge._without_reader(p) for p in pieces if p not in sets and not livecheck.only_reads(p) and not outputs.only_says(p.split())]
    if not sets or len(set(runs)) != 1 or nudge._changes(runs[0]) or re.match(r"(?:cd|pushd)\s", runs[0]) or re.search(r"[|<>;&\n]", runs[0]):
        return ""
    return "bash -c " + shlex.quote(" && ".join([*sets, runs[0]]))


PREPARES = re.compile(r"(?:cd|pushd|popd|set|unset|alias|mkdir|git|cmake|ctest|meson|(?:\S*/)?configure|autoreconf|(?:python[\d.]*\s+-m\s+)?pip3?|uv|npm|yarn|apt(?:-get)?|conda|true|false|exit|sleep|wait|rm|cp|mv|ln|touch|chmod|kill|pkill|diff|cmp|md5sum|sha\d+sum)(?=\s|$)")  # beside a run, not the run
STDIN = re.compile(r"(?:\S*/)?(?:python[\d.]*|bash|sh|zsh)(?:\s+-)?\s*$")


def _ran_after(cmd: str, changed: list, cwd: str, root: Path) -> tuple[str, bool, str] | None:
    """(the last command of a line that ran after the line had changed these files, was it the only one that ran, the line without its changes). None when the change came last, or when one command did both."""
    pieces, edits, runs = nudge._pieces(shellwrite._split_heredocs(cmd)[0]), [], []
    paths = [(root / f).resolve() for f in changed]
    for i, p in enumerate(pieces):
        to = [t.resolve() for t in shellwrite.targets(p, cwd)]
        if STDIN.match(p) or re.match(r"(?:patch|git\s+apply)\b", p) or any(f.name == t.name or t in f.parents for f in paths for t in to):
            edits.append(i)
        elif COMPILES.match(p):
            edits.append(i)  # what runs after it is what it built
        elif not (PREPARES.match(p) or SETS.match(p) or livecheck.only_reads(p) or outputs.only_says(p.split())):
            runs.append(i)
    if not runs or edits and runs[-1] < edits[-1] or not edits and len(runs) < 2:  # a run and nothing else: it may have changed the files itself
        return None
    last = nudge._without_reader(pieces[runs[-1]])
    sets = [p for p in pieces[:runs[-1]] if SETS.match(p)]
    whole = "bash -c " + shlex.quote(" && ".join([*sets, last])) if sets and not re.search(r"[$`]", " ".join([*sets, last])) else last
    kept = [p for i, p in enumerate(pieces) if i not in edits or COMPILES.match(p)]
    again = whole if nudge.LOOP.search(cmd) or not all(p.count("(") == p.count(")") for p in kept) else " && ".join(kept)
    return whole, len(runs) == 1 and not nudge.LOOP.search(cmd) and not any(COMPILES.match(p) for p in pieces), again


CHEAP = re.compile(r"(?:cp|cmp|diff|mkdir|rm|touch|md5sum|sha\d+sum|true|cd)(?=\s|$)")


def _run_beside_copies(cmd: str) -> tuple[str, bool] | None:
    """(the run in `python3 app.py && cp out.json /tmp/first.json` or `python3 app.py; cmp out.json /tmp/first.json && echo same`, does the line's time count for it?). None when several commands ran, or in a loop."""
    pieces = nudge._pieces(cmd)
    if len(pieces) < 2 or "<<" in cmd or nudge.LOOP.search(cmd) or any(p.startswith(("(", "{")) for p in pieces):
        return None
    beside = [p for p in pieces if PREPARES.match(p) or livecheck.only_reads(p) or outputs.only_says(p.split())]
    runs = [p for p in pieces if p not in beside]
    if len(runs) != 1 or COMPILES.match(runs[0]) or SETS.match(runs[0]) or livecheck.ASSIGN.fullmatch(runs[0]):
        return None
    return nudge._without_reader(runs[0]), all(CHEAP.match(p) or not PREPARES.match(p) for p in beside)


SHOWS = re.compile(r"(?:sed\s+-n\s+(?:-e\s+)?[\"']?[\d,$; p+~]+[\"']?|nl|less|more|bat|tree|file|stat|od|xxd|hexdump|strings|column|cut|sort|uniq|tr|head|tail|cat|grep|rg|ls|wc|pwd|cd)(?=\s|$)")
FAILED = re.compile(r"\bcommand not found\b|(?:^|[\s:])(?:fatal )?error:|\bNo such file or directory\b|^make(?:\[\d+\])?: \*\*\*|\bbuild stopped\b|^collect2:", re.M | re.I)


CRASH = re.compile(r"\bcrash(?:ed|es|ing)?\b|segmentation fault|core dumped|^\s*(?:\S+:\s*)?(?:line \d+:\s*)?(?:\d+\s+)?(?:killed|aborted|terminated)\b|\bpanic(?:ked)?\b|out of memory|\bOOM\b|timed out|exit(?:ed)?(?: with)?(?: code| status)?:? (?:1(?:2[5-9]|[3-9]\d)|2[0-5]\d)\b", re.I | re.M)
AN_ERROR = re.compile(r"^\s*(?:[\w.]+\.)?\w*(?:Error|Exception|Fatal)\b\s*:.*$|^Traceback \(most recent", re.I | re.M)
MISSED = re.compile(r"AssertionError|\b(?:goal|target|slo|threshold|budget|above|below|exceed\w*|too slow|missed|regress\w*)\b", re.I)


HIDDEN = re.compile(r"^Traceback \(most recent call last\):|\bsegmentation fault\b|\(core dumped\)|^\s*(?:\S+:\s*)?(?:line \d+:\s*)?(?:\d+\s+)?(?:Killed|Aborted)\b|^panic: ", re.I | re.M)  # in a line that ended well, because of `| tail`, `|| true` or a command after it


def _broke(text: str) -> bool:
    """A command that ended with an error: did it break, so that its numbers measure nothing? A benchmark that only says that the goal was missed has measured."""
    errors = [x.group() for x in AN_ERROR.finditer(text)]
    return bool(CRASH.search(text)) or any(not MISSED.search(x) for x in errors if not x.lstrip().startswith("Traceback")) or bool(errors) and all(x.lstrip().startswith("Traceback") for x in errors)


REFUSED = re.compile(r"\bECONN(?:REFUSED|RESET|ABORTED)\b|\bconnection (?:refused|reset|aborted)\b|\bNon-2xx or 3xx responses:\s*[1-9]\d*|\b(?:out of memory|OutOfMemoryError)\b|^[^\n]*\b50[0234] (?:Internal Server Error|Bad Gateway|Service Unavailable|Gateway Time-?out)\b", re.I | re.M)
NOT_REAL = re.compile(r"[\"']?\b(?:simulated|simulation|dry[_ -]?run|estimated|mocked)[\"']?\s*[:=]\s*(?:true|yes)\b", re.I)


def signs_of_failure(text: str) -> dict:
    """{kind: the words} where a run that ended well says that something in it failed, or that nothing real ran."""
    errors = [x.group().strip() for x in AN_ERROR.finditer(text) if not x.group().lstrip().startswith("Traceback") and re.search(r":\s*[A-Za-z]", x.group()) and not MISSED.search(x.group()) and not re.search(r":\s*(?:none|no|null|false)\b", x.group(), re.I)]
    failed = [x.group().strip() for x in REFUSED.finditer(text)] + errors
    return {**({"failed": failed[0][:120]} if failed else {}), **({"not real": x.group()[:120]} if (x := NOT_REAL.search(text)) else {})}


WORK = {"req", "request", "prompt", "item", "image", "img", "sample", "row", "record", "user", "tok", "file", "document", "doc", "message", "event", "transaction", "op", "operation"}
OF_WORK = {"total", "num", "n", "number", "count", "of", "sent", "made", "issued", "in", "input", "out", "output", "generated"}


def _less_work(first: dict, r: dict, metric: str | None) -> str | None:
    """Did this run of the command do clearly less than its first run, by the counts that it prints itself? More is no reason: a faster system serves more in the same time."""
    for k, v in (first.get("values") or {}).items():
        words = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in fields.tokens(k.replace(".", "_"))}
        now = (r.get("values") or {}).get(k)
        if k != metric and now and words and (words & WORK or words == {"n"}) and words <= WORK | OF_WORK and not fields.kind(k, v.get("unit")) and v["value"] > 0 and now["value"] < 0.8 * v["value"]:
            return f"{k} went from {v['value']:.6g} to {now['value']:.6g}"
    return None


def not_the_same(d: Path, metric: str | None = None) -> list[tuple[dict, str]]:
    """[(row, why)] for runs whose numbers cannot be set against the first run of the same command: less work was done, or something failed that did not fail then."""
    first: dict = {}
    out = []
    for r in rows(d):
        if r.get("change") or r.get("broke") or not r.get("values"):
            continue
        a = first.setdefault(one(r), r)
        new = [v for k, v in (r.get("trouble") or {}).items() if k not in (a.get("trouble") or {})]
        why = _less_work(a, r, metric) or (f"it printed `{new[0]}`, and the start did not" if new else None)
        if why:
            out.append((r, why))
    return out


def _only_shows(cmd: str) -> bool:
    """`cat a.json && sed -n 1,400p bench.py` prints files. The numbers in them were not measured now, whatever names stand in the line."""
    parts = [q.strip() for p in nudge._pieces(cmd) for q in re.split(r"(?<!\|)\|(?!\|)", p)]
    return bool(parts) and not re.search(r"[<>`]|\$\(", re.sub(r"\d?>&\d|\d?>\s*/dev/null", "", cmd)) and all(SHOWS.match(q) or outputs.only_says(q.split()) for q in parts) and any(not outputs.only_says(p.split()) for p in nudge._pieces(cmd))


def _compared(cmd: str, told: str, failed: bool) -> dict:
    """What `cmp out.json first.json` or `diff` in this line said about the answer. Silence means the same only when the line shows that it went well."""
    pieces = nudge._pieces(cmd)
    for i, p in enumerate(pieces):
        if not re.match(r"(?:cmp|diff)\s", p):
            continue
        names = [t for t in p.split()[1:] if not t.startswith("-") and not re.match(r"\d?>", t)]
        if len(names) != 2:
            continue
        differs = re.search(r"^(?:cmp: .*|.*\bdiffer(?:s|: .*)?|\d+(?:,\d+)?[acd]\d+(?:,\d+)?|@@ .*)$", told, re.M)
        word = " ".join(pieces[i + 1].split()[1:]).strip("'\"") if i + 1 < len(pieces) and pieces[i + 1].startswith("echo ") and re.search(re.escape(p) + r"\s*&&\s*echo", cmd) else None
        if differs or failed and i + 1 == len(pieces):
            return {f"compared with {Path(names[1]).name}": "different"}
        if word and re.search(rf"^{re.escape(word)}$", told, re.M) or i + 1 == len(pieces) and not failed:
            return {f"compared with {Path(names[1]).name}": "identical"}
    return {}


STARTS = re.compile(r"(?:start|warm|boot)[\s_-]?(?:up)?(?:$|[\s_-])", re.I)  # beside the other parts of a run that they add up with, the start is a part too


def _measured_only(d: Path, typed: str, cmd: str, result, cwd: str | None, counts: bool = True):
    """The output without what Claude typed itself: a line that stands word for word in the command or in the script that it runs was not measured. The rest is noted, so that a figure in Claude's words can be traced."""
    if re.search(r"<<|\b(?:echo|printf|tee)\b", typed) and not re.search(r">\s*\S+\.md\b", typed):
        figures.typed(d, typed)
    code = [typed]
    shown = [t for p in nudge._pieces(cmd) if SHOWS.match(p) for t in p.split()[1:]]  # `cat notes.json && ./bench`: what stood in a file before the job was not measured now
    begun = datetime.fromisoformat((read_json(d / "begun.json") or {})["at"]).timestamp() if shown else 0
    for name in list(dict.fromkeys([*re.findall(r"[^\s'\"=;&|<>()]+\.(?:py|sh)\b", cmd), *shown]))[:12]:
        with contextlib.suppress(OSError):
            p = Path(cwd or ".") / os.path.expanduser(name.strip("'\""))
            if (go := re.match(r"\s*cd\s+[\"']?([^\"'$`;&|]+?)[\"']?\s*(?:&&|;)", cmd)) and not p.is_file():
                p = Path(cwd or ".") / os.path.expanduser(go.group(1)) / name.strip("'\"")
            if p.is_file() and p.stat().st_size < 300_000 and (p.suffix in (".py", ".sh") or p.suffix in shellwrite.CODE_SUFFIXES or p.stat().st_mtime < begun):
                code.append(p.read_text(errors="replace"))
    clean = lambda x: figures.as_typed(str(x), code)  # noqa: E731
    result = {**result, **{k: clean(result[k]) for k in ("stdout", "stderr") if result.get(k)}} if isinstance(result, dict) else clean(result or "")
    if counts:
        text = "\n".join(code)
        for f in read_json(d / "written.json") or []:  # `python3 show.py` prints what stands in results.json, and Claude wrote that
            with contextlib.suppress(OSError):
                if Path(f).name in text and Path(f).suffix != ".md" and Path(f).stat().st_size < 300_000:
                    code.append(Path(f).read_text(errors="replace"))
        figures.printed(d, nudge.said(result), likely(cmd), code)
    return result


TEMPS = ("/tmp/", "/var/tmp/", "/private/tmp/", "/dev/shm/")
SYSTEM = ("/usr/", "/etc/", "/bin/", "/sbin/", "/lib", "/opt/", "/proc/", "/sys/", "/dev/")


def outside(m: Mission, d: Path, cmd: str) -> dict:
    """Timers and saved answers often lie in /tmp, where a restart deletes them. {"outside": {path: content stored}, "outside_not_kept": [path]} for the files outside the project that this line names."""
    from . import provenance
    top_, begun = snapshot.project(m), datetime.fromisoformat((read_json(d / "begun.json") or {})["at"]).timestamp()
    kept, left = {}, []
    named = lambda text: list(dict.fromkeys(x.rstrip(",:") for x in re.findall(r"(?<![\w.$}~/*:])/[^\s'\"=;&|<>()$`*{}]+", text)))  # noqa: E731
    todo = named(cmd)
    for t in todo:  # it grows: a timer names files too
        with contextlib.suppress(OSError):
            p = Path(t)
            if not p.exists() or top_ in p.parents or p == top_ or nudge.PERFCTL.parents[1] in p.resolve().parents or not t.startswith(TEMPS) and (t.startswith(SYSTEM) or p.stat().st_mtime < begun or os.access(p, os.X_OK)):
                continue
            if not p.is_file() or p.stat().st_size > 1_000_000 or provenance._private(t):
                left += [] if p.is_dir() and (p in top_.parents or t.rstrip("/") + "/" in TEMPS) else [t]
                continue
            data = p.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            if not (d / "objects" / sha).exists():
                (d / "objects" / sha).write_bytes(data)
            kept[t] = sha
            if (p.suffix in shellwrite.CODE_SUFFIXES or p.suffix in (".py", ".sh")) and len(todo) < 60:
                text = data.decode("utf-8", "replace")
                todo += [x for x in [*named(text)[:20], *(str(q) for q in sorted(p.parent.iterdir())[:200] if q.is_file() and re.search(rf"[\"'/]{re.escape(q.name)}[\"']", text))] if x not in todo]
    return {**({"outside": dict(list(kept.items())[:20])} if kept else {}), **({"outside_not_kept": left[:20]} if left else {})}


def after(m: Mission, data: dict) -> str | None:
    """Write the command down. A remark comes only when there is something to compare."""
    d, typed = folder(m), _spelled_out(str((data.get("tool_input") or {}).get("command") or ""))
    cmd = without_perfctl(typed)
    if d is None or not cmd.strip() or len(rows(d)) >= MOST_ROWS:
        return None
    if livecheck.only_reads(cmd) or _only_shows(cmd):
        if flags.on("proof"):
            mine = {Path(p).name for p in read_json(d / "written.json") or []}
            if not any(t.name in mine or t.suffix in shellwrite.CODE_SUFFIXES | {".md"} for t in map(Path, re.findall(r"[^\s'\"=;&|<>()]+", cmd))):  # code and Claude's own notes measure nothing
                _measured_only(d, typed, cmd, without_own_lines(data.get("tool_response")), data.get("cwd"))
        return _read_a_profile(m, d, data, cmd) if flags.on("proof") else None
    began = read_json(_running(d, data)) or {}
    _running(d, data).unlink(missing_ok=True)
    mine = began.get("id") == data.get("tool_use_id")
    state = tuple(began["state"]) if mine and began.get("state") else _state(d)
    result = without_own_lines(not_ours(m, typed, data.get("tool_response")))
    asks = lambda p: ONLY_ASKS.search(p) or LISTS.match(p)  # noqa: E731
    only_asks = any(asks(p) for p in nudge._pieces(cmd)) and all(asks(p) or livecheck.only_reads(p) for p in nudge._pieces(cmd))
    broke = _broke(nudge.said(result)) if data.get("hook_event_name") == "PostToolUseFailure" else bool(re.search(r"[|;]", nudge.programs(cmd)) and HIDDEN.search(nudge.said(result)))
    if flags.on("proof"):
        result = _measured_only(d, typed, cmd, result, data.get("cwd"), not only_asks and not broke)
    told, change_ = nudge.said(result), changes_system(cmd)  # what a change says of itself is no quotation
    goal = str((nudge.watched(data.get("session_id")) or {}).get("goal") or (read_json(d / "begun.json") or {}).get("goal") or "")
    alone = not change_ and all(asks(p) or livecheck.only_reads(p) for p in nudge._pieces(cmd))  # a help text or a list alone holds no measurement
    if alone and any(asks(p) for p in nudge._pieces(cmd)):
        result = {"stdout": "", "stderr": ""}
    elif not change_:
        result = {**result, **{k: fields.without_options(fields.unquoted(str(result[k]), goal)) for k in ("stdout", "stderr") if result.get(k)}} if isinstance(result, dict) else fields.without_options(fields.unquoted(str(result or ""), goal))
    _look_or_say(m, d, cmd, data.get("cwd"))
    if versions(d) > state[0] and flags.on("proof") and not data.get("agent_id"):
        proof.late(d, data, (versions(d) - 1, state[1]), ", ".join(list(version(d, versions(d))["changed"])[:8]))
    inner, alone_ = nudge._the_one(cmd) or _in_its_setting(cmd) or cmd, True
    if inner == cmd and (one := _run_beside_copies(cmd)):
        inner, alone_ = one
    alone_ = alone_ and not nudge.LOOP.search(cmd)  # `for i in 1 2 3; do ./x; done` takes three times as long as ./x
    again = None
    if _still_original(d, versions(d)):
        state = (0, state[1])
    elif versions(d) > state[0] and (ran := _ran_after(cmd, list(version(d, versions(d))["changed"]), data.get("cwd") or ".", snapshot.project(m))):
        (inner, alone_, again), state = ran, (versions(d), state[1])  # the line changed the program and then ran it: its numbers are those of the changed one
    if inner == cmd and any(COMPILES.match(p) for p in nudge._pieces(cmd)) and (ran := _ran_after(cmd, [], data.get("cwd") or ".", snapshot.project(m))):
        inner, alone_, _ = ran  # it built the program and ran it
    change = not outputs.only_says(cmd.split()) and changes_system(cmd)
    plain = nudge._measures(cmd, result)[0]
    found = {} if change else nudge._found(result, cmd)
    if change and ((fields.whole_json(nudge.said(result)) or {}).get("error") or NOTHING_DONE.match(nudge.said(result))):
        change = False  # the system refused it, so nothing was changed
    own = {k: v for k, v in fields.pairs(nudge.said(result)[:20000]).items() if not fields.settings(cmd, k, goal)} if change and not broke and not fields.ESTIMATE.search(nudge.said(result)[:20000]) else {}  # some systems measure around a change themselves
    if broke:
        found = {}
    row = {"at": now_iso(), "cmd": likely(cmd)[:4000], "key": likely(key(plain or inner))[:4000], "version": state[0], "changes": state[1],
           **({"ms" if alone_ else "line_ms": round((time.time() - began["t"]) * 1000)} if mine and not (data.get("tool_input") or {}).get("run_in_background") else {}),
           **({"again": likely(again)[:4000]} if again else {}), **({"change": True} if change else {}), **({"values": dict(list(found.items())[:40])} if found else {}), **({"pairs": dict(list(own.items())[:20])} if own else {}), **({"failed": True} if data.get("hook_event_name") == "PostToolUseFailure" or FAILED.search(nudge.said(result)) and any(COMPILES.match(p) for p in nudge._pieces(cmd)) else {}), **({"undone": True} if change and says_undone(nudge.said(result)) else {}), "said": _short(likely(told))}
    ran = _OUR_RUN.search(typed)
    if ran and ran.group(1) in ("profile", "where", "measure"):  # the profiler slows the program down, and `measure` runs it several times
        row.pop("ms", None)
        row.pop("line_ms", None)
        if ran.group(1) == "measure" and found.get("median_wall_s"):
            row["ms"] = round(found["median_wall_s"]["value"] * 1000)
    if not change and found and (bad := signs_of_failure(nudge.said(result)[:200000])):
        row["trouble"] = {k: likely(v) for k, v in bad.items()}
    if broke:  # its time says nothing about the program
        row["broke"] = True
        row.pop("ms", None)
        row.pop("line_ms", None)
    if flags.on("proof"):
        row.update(outside(m, d, typed))
    if folder_ := place(m, cmd, data.get("cwd")):
        row["place"] = folder_
    sizes = [] if broke else proof.parts(nudge.said(result)[:200000], found, (m.raw().get("slo") or {}).get("outcome_metric")) if not change and flags.on("proof") and not outputs.only_says(cmd.split()) else []
    if any("s" not in x for x in sizes) and _scratch(d, typed):  # shares that Claude's own snippet adds up are its words, unless they name something of the program
        sizes = [x for x in sizes if "s" in x or proof.CODE.search(x["name"]) or _in_the_program(d, x["name"])]
    where = shellwrite.rel_to(Path(data.get("cwd") or "."), snapshot.project(m))
    sizes_of = proof.quantities(nudge.said(result)[:200000], found) if flags.on("proof") and not change and not broke and not outputs.only_says(cmd.split()) else {}
    whole = found.get((m.raw().get("slo") or {}).get("outcome_metric") or "")
    of = fields._size(whole["value"], m.raw()["slo"]["outcome_metric"], whole.get("unit")) if whole else (None, 0)
    shown = nudge.said(result)[:200000] if flags.on("proof") and not outputs.only_says(cmd.split()) else ""
    spread, same = None if change else proof.spread_in(shown), {} if change else {**proof.results_in(shown), **_compared(typed, shown, data.get("hook_event_name") == "PostToolUseFailure")}
    if row.get("ms") and not change:  # `load=0.03` without a unit: seconds, when the lines add up to about the time that the command took
        timed = light.read_times(shown, row["ms"] / 1000)
        if len(timed) > max(1, len(sizes)) and 0.3 * row["ms"] <= 1000 * sum(timed.values()) <= 1.05 * row["ms"] and not any(proof.NO_PART.search(re.sub(r"[^A-Za-z\d]+", "_", k)) and not STARTS.match(k) for k in timed):
            sizes = proof.order(proof.without_the_sum([{"name": k, "s": v} for k, v in timed.items() if v > 0]))[:15]
    row.update(**({"parts": sizes} if sizes else {}), **({"spread": spread} if spread else {}), **({"results": same} if same else {}), **({"quantities": sizes_of} if sizes_of else {}), **({"whole": of[1]} if of[0] == "time" and of[1] > 0 else {}), **({"cwd": where.as_posix()} if where is not None and where.as_posix() != "." else {}))
    past = rows(d)
    here = _beside(cmd, result) if change and not own else None
    if here:  # one line that measures and changes: two rows, in the order in which they ran
        first, one, numbers = here
        told = dict({k: v for k, v in row.items() if k not in ("change", "ms", "undone")}, key=likely(one)[:4000], values=dict(list(numbers.items())[:40]), changes=state[1] + (0 if first else 1))
        for r in (told, row) if first else (row, told):
            append_jsonl(d / "log.jsonl", r)
        _name_the_number(m, d, data.get("session_id"), told)
        return None
    slow = None
    if flags.on("proof") and flags.on("practices") and not change:
        from . import practices
        slow = practices.notice(d, row, told)
    append_jsonl(d / "log.jsonl", row)
    _name_the_number(m, d, data.get("session_id"), row)
    remark = _remark(d, data.get("session_id"), past, row)
    checks = None
    if flags.on("proof") and flags.on("practices") and not change and not broke and not data.get("agent_id"):
        from . import settings
        checks = settings.show(m, d, row, next((p["name"] for p in row.get("parts") or [] if not proof.NO_WHOLE.search(p["name"])), None) if len(row.get("parts") or []) > 1 else None, nudge.said(result)[:200000])
    more = remark if not flags.on("quiet") else None if data.get("agent_id") or not flags.on("proof") else _from_the_book(m, d, row, "gained nothing" in (remark or ""))
    return "\n".join(x for x in (slow if not data.get("agent_id") else None, more, checks) if x) or None


def _read_a_profile(m: Mission, d: Path, data: dict, cmd: str) -> None:
    """A profile that a command of this job wrote to a file is measured when Claude reads it: its parts and shares go on record, and nothing else does. A file that Claude wrote itself, or that was there before, is none."""
    here, top_ = Path(data.get("cwd") or "."), snapshot.project(m)
    began, mine, old = datetime.fromisoformat((read_json(d / "begun.json") or {})["at"]).timestamp(), set(read_json(d / "written.json") or []), version(d, 0)["files"]

    def new(t: str) -> bool:
        p = here / Path(t).expanduser()
        rel = shellwrite.rel_to(p, top_)
        name = rel.as_posix() if rel is not None else None
        return p.is_file() and p.stat().st_mtime > began and p.suffix.lower() not in (".md", ".py", ".sh") and str(p.resolve()) not in mine and name not in old and not re.search(r"answer|notes?\b|summary|findings|solution", p.name, re.I)
    try:
        if not any(new(t) for p, _ in _pieces_at(m, {"cmd": cmd, "cwd": "."}) for t in shlex.split(p)[1:] if not t.startswith("-")):
            return None
    except (ValueError, OSError):
        return None
    text = nudge.said(data.get("tool_response"))[:200000]
    found = nudge._found(data.get("tool_response"), cmd)
    sizes = proof.parts(text, {k: v for k, v in found.items() if fields.kind(k, v.get("unit")) in ("time", "share")}, (m.raw().get("slo") or {}).get("outcome_metric"))
    said_ = {k: v for k, v in found.items() if proof.USEFUL.search(k) or proof.WAITS.search(k) and fields.kind(k, v.get("unit")) in ("time", "share")}
    if len(sizes) > 1 or said_:
        state = _state(d)
        append_jsonl(d / "log.jsonl", {"at": now_iso(), "cmd": likely(cmd)[:4000], "key": likely(cmd)[:4000], "version": state[0], "changes": state[1], "read": True, **({"values": said_} if said_ else {}), **({"parts": sizes} if len(sizes) > 1 else {}), "said": _short(likely(text))})
    return None


def _kind_of_job(m: Mission, d: Path) -> tuple[bool, bool, bool]:
    """(does the job name a GPU or an AI library, does it run on several GPUs or machines, does it answer requests), by the same words that decide which settings and practices apply (D-041, D-042)."""
    from . import practices, settings
    goal, cmds = (read_json(d / "begun.json") or {}).get("goal") or "", " ".join(r["cmd"] for r in rows(d))
    system = nudge._no_program(m)  # its program is not here, so what the words do not say excludes nothing
    code = settings._source(d) if not system else ""
    about = f"{goal} {cmds}"
    one = re.search(r"\b(?:one|a single|single|1)\s?(?:x\s?)?(?:[\w-]+ )?gpu\b", about, re.I)
    return (bool(settings.AI.search(f"{about} {code}")) or system, bool(practices.MANY.search(about)) or system and not one,
            bool(practices.SERVES.search(about) or practices.LOAD.search(cmds)) or system)


def _from_the_book(m: Mission, d: Path, row: dict, stuck: bool) -> str | None:
    """Bring up what the book knows at the moment it can be used: guides near the largest measured part once the time is split, and the specialist after two changes without a gain. Once each, and on record."""
    shown = read_json(d / "shown.json") or []
    if stuck and not any(x["why"] == "no gain" for x in shown):
        guide = next((g for x in reversed(shown) for g in x["guides"]), None)
        agent = (scenarios.stuck_agent(guide) if guide else None) or "profiling-triage"
        write_json(d / "shown.json", [*shown, {"why": "no gain", "part": None, "guides": [], "agent": agent, "at": now_iso()}])
        return (f"aiperf: two changes in a row gained nothing. For a second look from its own context, call the Agent tool with subagent_type \"aiperf:specialist\" and prompt \"{agent}: <what you measured, what you tried, your question>\""
                " (another one if the field is another). Its advice is a guess until you measure it.")
    parts = [p for p in row.get("parts") or [] if not proof.NO_WHOLE.search(p["name"])]
    if len(parts) < 2 or any(x["why"] == "split" for x in shown):
        return None
    if any(re.search(r"\(\S+:\d+\)$", p["name"]) for p in parts):  # functions of a program: their names say nothing about a field
        near = [s for s in scenarios.load()["scenarios"] if s["id"] == "ordinary-program"]
        name = parts[0]["name"]
    else:
        name = parts[0]["name"]
        near = scenarios.candidates(re.sub(r"_(?:ns|us|ms|s|pct)$", "", name).replace("_", " "), (read_json(d / "begun.json") or {}).get("goal") or "", 2, *_kind_of_job(m, d))
    if not near:
        return None
    write_json(d / "shown.json", [*shown, {"why": "split", "part": name, "guides": [s["id"] for s in near], "agent": near[0]["stuck"], "at": now_iso()}])
    return (f"aiperf: the largest measured part is {name}, {proof._size(parts[0])}. Guides near it by name: " + "; ".join(f"`{s['id']}` ({s['title']}, specialist {s['stuck']})" for s in near)
            + f". Read one only if it fits what you measured: `python3 {nudge.PERFCTL} scenario <id>`.")


def _beside(cmd: str, result) -> tuple[bool, str, dict] | None:
    """(did it measure first, the measuring command, its numbers) for a line that measures on one side of its changes only. On both sides nobody knows which number is which."""
    pieces = nudge._pieces(cmd)
    at = [i for i, p in enumerate(pieces) if changes_system(p)]
    if not at:
        return None
    before_, after_ = nudge._the_one("; ".join(pieces[:at[0]])) if at[0] else "", nudge._the_one("; ".join(pieces[at[-1] + 1:])) if at[-1] + 1 < len(pieces) else ""
    one = before_ or after_
    numbers = nudge._found(result, one) if one and not (before_ and after_) else {}
    return (bool(before_), key(one), numbers) if numbers else None


def _short(text: str, most: int = 1500) -> str:
    """The start and the end of an output, with what is left out between them."""
    return text if len(text) <= most else f"{text[:most // 3]}\n[... {len(text) - most} characters left out ...]\n{text[-(most - most // 3):]}"


def _scratch(d: Path, cmd: str) -> bool:
    """Is this code that Claude typed into the line, or a file that it wrote during the job?"""
    if nudge.SNIPPET.search(cmd):
        return True
    wrote, old = {Path(f).name for f in read_json(d / "written.json") or []}, {Path(f).name for f in version(d, 0)["files"]} if (d / "v000.json").exists() else set()
    return any(Path(t).name in wrote - old for t in re.findall(r"[^\s'\"=;&|<>()]+\.(?:py|sh|js|rb|pl)\b", nudge.programs(cmd)))


def _in_the_program(d: Path, name: str) -> bool:
    """Is this the name of a file or a function of the original program?"""
    files, word = version(d, 0)["files"], re.escape(name.strip())
    if any(name.strip() in (f, Path(f).name, Path(f).stem) for f in files):
        return True
    for f, row in files.items():
        p = d / "objects" / str(row.get("sha"))
        with contextlib.suppress(OSError):
            if Path(f).suffix in shellwrite.CODE_SUFFIXES | {".py"} and p.stat().st_size < 1_000_000 and re.search(rf"\b{word}\s*\(", p.read_text(errors="replace")):
                return True
    return False


def _name_the_number(m: Mission, d: Path, session: str | None, row: dict) -> None:
    """Fill in what /perf could not know: a goal that came later, and the printed field that the user's words mean."""
    raw, seen = m.raw(), nudge.watched(session) or {}
    slo, new = raw.get("slo") or {}, {}
    doc = read_json(d / "begun.json") or {}
    if seen.get("goal") and seen["goal"] != doc.get("goal") or seen.get("wanted") and not doc.get("wanted"):
        doc.update(goal=seen.get("goal") or doc.get("goal"), **({"wanted": seen["wanted"]} if seen.get("wanted") else {}))
        write_json(d / "begun.json", doc)
        new.update(title=doc["goal"][:200], goal_in_the_users_words=doc["goal"])
        if doc.get("wanted") and slo.get("target") is None:
            slo = dict({k: v for k, v in slo.items() if k != "nobody_named_a_number"}, target=_number_in(doc["wanted"]), user_wrote=doc["wanted"])
    # a number that only shares its kind, or a word, with what the changes print is another number: the size of a part beside the whole, for example
    other = _is_another(d, slo.get("outcome_metric"), slo.get("unit"), row)
    replaced = bool(other) or bool(row.get("pairs") and slo.get("outcome_metric") and not (slo.get("from_a_benchmark") and fields.kind(slo["outcome_metric"], slo.get("unit"))) and not fields.same_number(slo["outcome_metric"], slo.get("unit"), row["pairs"]))
    if row.get("pairs") and (replaced or not slo.get("outcome_metric")):  # a change that prints what it did to a number knows it better than a monitor's list
        row = dict(row, values={k: {"value": v["after"], "unit": v["unit"]} for k, v in row["pairs"].items()})
    if new:
        raw = dict(raw, **new, slo=slo)
        write_json(m.mission_path, raw)
        new = {}
    scratch = _scratch(d, row["cmd"])
    if slo.get("outcome_metric") and scratch and any(slo["outcome_metric"] in (r.get("values") or {}) and not _scratch(d, r["cmd"]) for r in rows(d) if not r["version"] and not r["changes"]):
        return  # the user's own command measured the start: no number of a snippet or timer that Claude wrote takes its place
    bench = bool(nudge.BENCH.search(nudge.programs(row["cmd"])))
    speed = re.search(r"\b(?:fast\w*|slow\w*|speed\w*|quick\w*|latenc\w*|time|throughput)\b", doc.get("goal") or "", re.I)
    if speed and slo.get("outcome_metric") and not slo.get("user_wrote") and fields.kind(slo["outcome_metric"], slo.get("unit")) not in ("time", "rate"):  # a count or a size stood in until a time was printed
        real = _number(d, session, dict(row, values={k: v for k, v in (row.get("values") or {}).items() if fields.kind(k, v.get("unit")) in ("time", "rate")}))
        replaced, row = replaced or bool(real), dict(row, values={real: row["values"][real]}) if real else row
    first = replaced or not slo.get("outcome_metric") or bench and not slo.get("from_a_benchmark") and not row["changes"] and not row["version"]  # what a benchmark prints goes before a monitor's number
    if first and (name := _number(d, session, row) or other or (next(iter(row["pairs"])) if len(row.get("pairs") or {}) == 1 and not replaced else None)):
        unit = row["values"][name].get("unit")
        lower = _lower(name, unit, doc.get("goal") or "")
        flag = fields.target(doc.get("wanted"), name, unit, not lower)
        was = {"also": slo["outcome_metric"]} if replaced and _meets(d, slo.get("outcome_metric"), row, name) else {}  # goes on after changes that print nothing, never as the start
        slo = dict(slo, **was, outcome_metric=name, unit=unit, from_a_benchmark=bench, direction="lower" if lower else "higher",
                   **({"target": float(flag[1])} if flag[:1] == ["--target"] else {"target_ratio_to_baseline": float(flag[1]), "target": None} if flag else {}))
        if not flag and doc.get("wanted") and slo.get("target") is not None and re.search(r"\d\s?[A-Za-z%\u00b5]", doc["wanted"]):  # "200 ms" beside a field that does not say its unit
            slo = dict(slo, target=None, target_not_compared=f"{name} does not say its unit")
        if scratch and not set(fields.tokens(name.replace(".", "_"))) - fields.EMPTY & set(fields.tokens(doc.get("goal") or "")):
            slo = raw.get("slo") or {}  # `vB 1.98 s` from a snippet of Claude's: the goal does not name it
    if new or slo != raw.get("slo"):
        write_json(m.mission_path, dict(raw, **new, slo=slo))


def _far(a: float, b: float) -> bool:
    """Too far apart to be two readings of one number in one state."""
    return max(abs(a), abs(b)) > 1.5 * min(abs(a), abs(b)) or a * b < 0


def _meets(d: Path, metric: str | None, row: dict, name: str) -> bool:
    """Is the last reading of this number about as large as what the change says of its own number before it? Then they are two names of one."""
    seen, p = [r["values"][metric]["value"] for r in rows(d) if not r.get("change") and metric in (r.get("values") or {})], (row.get("pairs") or {}).get(name)
    return bool(seen and p) and not _far(seen[-1], p["before"])


def _is_another(d: Path, metric: str | None, unit: str | None, row: dict) -> str | None:
    """The name of the number that a change prints for itself, when it is not the one that was taken for the user's: its name leaves out a word of that one, or their values do not meet.
    The first number that changes printed stays the one."""
    p, past = _pair(row, metric, unit), rows(d)
    if not p or p[2] == metric or any(metric in (r.get("pairs") or {}) for r in past):
        return None
    seen = [r["values"][metric]["value"] for r in past if not r.get("change") and metric in (r.get("values") or {})]
    alike = set(fields.tokens(metric.replace(".", "_"))) - fields.EMPTY <= set(fields.tokens(p[2]))
    return p[2] if not alike or seen and _far(seen[-1], p[0]) else None


BARE_START = re.compile(r"[\s(]*(?:(?:python[\d.]*|bash|sh)\s+)?[^\s;|&]+\s+start(?:\s+\d?>&?\s?\S+)*[\s)]*$")  # `./tool start`: it sets the work up and names nothing that it alters


# `systemctl status`, `ip addr show`, `sysctl -n vm.swappiness`: programs that can change a machine, asked what it is like
ASKS = re.compile(r"""(?:kubectl\b.*?\srollout\s+(?:status|history)\b|systemctl\s+(?:-\S+\s+)*(?:status|show|cat|list-\S+|is-\S+)\b|service\s+\S+\s+status\b|service\s+--status-all|kill\s+-(?:0|l)\b
                      |(?:ip|tc)\b(?!.*\s(?:set|add|del|delete|change|replace|append|flush|link\s+\S+\s+(?:up|down))\b)|sysctl\b(?!.*(?:=|\s-[a-z]*[wp]\b|\s--(?:write|load|system)))|helm\s+(?:get|status|history|list|show|template|search|env|version)\b
                      |cpupower\s+(?:-\S+\s+\S+\s+)?(?:frequency-info|idle-info|info|monitor)\b|ip6?tables\b(?=.*\s-(?:[a-zA-Z]*L|S)\b)|swapon\s+(?:-s|--show|--summary)\b|mount\s*(?:-l)?\s*$)""", re.X)
BEHIND = re.compile(r"""^\s*(?:sudo\s+(?:-n\s+)?|timeout\s+\S+\s+|ssh\s+(?:-\S+\s+)*\S+\s+["']?|(?:docker|podman)\s+exec\s+(?:-\S+\s+)*\S+\s+|kubectl\s+exec\s+.*?\s--\s+)""")
READ_FIRST = re.compile(r"\s(?:get|show|list|describe|status|info|print|inspect|view|explain|history|logs?|stats)\s")  # `tool get limits`, not `tool limits set`
A_NOUN = re.compile(r"(?:^|\s)(?:start|restart|change|update|patch|move|deploy|edit)[-_](?:times?|logs?|info|status|history|counts?|stats|list|report)(?:\s|$)", re.I)


def _asks(p: str) -> bool:
    """Is this one command only a question, although its words or its program are those of a change?"""
    while (got := BEHIND.match(p)) and got.end():
        p = p[got.end():]
    p = p.strip().rstrip("\"'")
    if re.search(r"[;&]|\$\(", p):
        return False
    first = p.split("|")[0].strip()
    return bool(ASKS.match(first)) or bool(A_NOUN.search(first)) or bool(re.match(r"\S+" + READ_FIRST.pattern, first + " ")) and first.split()[0].rsplit("/", 1)[-1] not in nudge.CHANGERS


_OUR_RUN = re.compile(r"perfctl(?:\.py)?[\"']?\s(?:.*?\s)?(guard|profile|where|time|measure)\s")  # they run a command of the user's
PRINTS = {"scenario", "skill", "agent", "how", "roster", "routes", "takeaways", "checklist", "flags", "status", "next", "steps", "commands"}  # these only tell something, so what they said can be had again


def without_comments(cmd: str) -> str:
    """The line without what a shell ignores (`# run it again`), which would hide the one command that measures. Quotes and here-documents stay as they are."""
    if "#" not in cmd:
        return cmd
    out, quote, i, waits = [], "", 0, []
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'":
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if c in "'\"" and quote in ("", c):
            quote = "" if quote else c
        elif not quote and c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|("):
            i = end if (end := cmd.find("\n", i)) >= 0 else len(cmd)
            continue
        elif not quote and (doc := shellwrite.HEREDOC.match(cmd, i)):
            waits.append(doc.group(2))
            out.append(doc.group())
            i = doc.end()
            continue
        out.append(c)
        i += 1
        if c == "\n" and not quote:
            for word in waits:
                end = re.compile(rf"^[ \t]*{re.escape(word)}[ \t]*$", re.M).search(cmd, i)
                stop = end.end() if end else len(cmd)
                out.append(cmd[i:stop])
                i = stop
            waits = []
    return "".join(out).strip()


def _spelled_out(cmd: str) -> str:
    """`P=/x/perfctl.py; python3 $P scenario y` with the path in its place, and without comments."""
    cmd = without_comments(cmd)
    for name, *values in re.findall(r"(?:^|[;&\n]|\bexport)\s*([A-Za-z_]\w*)=(?:\"([^\"]*)\"|'([^']*)'|([^\s;&\"']+))", cmd):
        value = "".join(values)
        if "perfctl" in value or "aiperf" in value:
            cmd = re.sub(rf"[\"']?\$(?:{name}\b|{{{name}}})[\"']?", lambda _, v=value: v, cmd)
    return cmd


OWN_LINES = re.compile(r"^\s*(?:perfctl(?: [\w-]+)?: |.*\bGB free: model downloads and caches may fill it\b).*(?:\n|$)", re.M)


def without_own_lines(result):
    """The output without the messages of perfctl itself, whatever command they came through: `perfctl: preflight warning: ... 16 GB free` is no measurement."""
    if isinstance(result, dict):
        return {**result, **{k: OWN_LINES.sub("", str(result[k])) for k in ("stdout", "stderr") if result.get(k)}}
    return OWN_LINES.sub("", result) if isinstance(result, str) else result


def not_ours(m: Mission, cmd: str, result):
    """The result without the lines that AIPERF itself printed there: an example in a guide is no measurement. None when nobody can tell which lines those are."""
    if "perfctl" not in cmd or without_perfctl(cmd) == cmd:
        return result
    ours: set = set()
    for p in nudge._pieces(cmd):
        if "perfctl" not in p or p in nudge._pieces(without_perfctl(cmd)) or livecheck.ASSIGN.match(p):
            continue
        got = re.search(r"perfctl(?:\.py)?[\"']?\s+(.*)$", nudge._without_reader(p), re.S)
        try:
            args = shlex.split(re.sub(r"\s*\d?>&?\s*\S+", "", got.group(1).split("|")[0])) if got else []
        except ValueError:
            return None
        word = next((a for a in args if not a.startswith("-")), None)
        if word in ("guard", "profile", "where", "time", "measure") and "--" in args:
            continue
        if word not in PRINTS or any("$" in a for a in args):
            return None
        try:
            r = subprocess.run([sys.executable, str(nudge.PERFCTL), *(["--perf-dir", str(m.root)] if "--perf-dir" not in args else []), *args], cwd=m.root.parent, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        ours |= {x.strip() for x in (r.stdout + "\n" + r.stderr).splitlines() if x.strip()}
    clean = lambda t: "\n".join(x for x in str(t).splitlines() if x.strip() not in ours)  # noqa: E731
    return {**result, **{k: clean(result[k]) for k in ("stdout", "stderr") if result.get(k)}} if isinstance(result, dict) else clean(result or "")


def without_perfctl(cmd: str) -> str:
    """The line without its own calls of perfctl, and with the command that the guard runs in place of the guard: that one is the user's."""
    if "perfctl" not in cmd:
        return cmd
    out = []
    for p in nudge._pieces(cmd):
        if "perfctl" not in p or re.search(r"perfctl(?:\.py)?[\"']?\s(?:.*\s)?goodput\s", p):  # it reads a profile, so what it prints is a measurement
            out.append(p)
        elif _OUR_RUN.search(p) and " -- " in p:
            out.append(p.split(" -- ", 1)[1].strip())
    return "; ".join(out)


BARE_VERB = re.compile(r"[\s(]*(?:(?:python[\d.]*|bash|sh)\s+)?[^\s;|&]+\s+(?:apply|set|unset|scale|edit|assign|change|resize)(?:\s+\d?>&?\s?\S+)*[\s)]*$")  # nothing is named that it should change, so it prints how it is used
ONLY_ASKS = re.compile(r"\s[\"']?(?:--?help|-h|-\?|help|--usage|--list(?:-\w+)*|--version)(?=[\s)\"'<>]|$)|\s(?:list|ls|show|describe|options)[\s)]*$|^[\s(]*(?:(?:python[\d.]*|bash|sh)\s+)?[^\s;|&]+\s+(?:vocab(?:ulary)?|words|actions|options|choices|menu|glossary|commands|names|knobs|catalog(?:ue)?)(?=[\s)]|$)", re.I)  # `tool apply --help` changes nothing, nor does `tool vocab apply`
LISTS = re.compile(r"^[\s(]*(?:sudo\s+)?(?:(?:docker|podman|nerdctl)\s+(?:images?|ps|container\s+ls|system\s+df|version|info|inspect|volume|network|history)|pip3?\s+(?:list|show|freeze)|python[\d.]*\s+-m\s+pip\s+(?:list|show|freeze)|(?:conda|npm|yarn|cargo|brew)\s+(?:list|ls|tree)|dpkg|rpm|apt(?:-cache)?\s+(?:list|show|policy)|"
                   r"kubectl\s+(?:get|describe)|git\s+(?:log|diff|status|show|branch|ls-files)|tree|stat|file|which|uname|lscpu|lsblk|df|du|wc|sha\w*sum|md5sum)(?=\s|$)", re.I)  # what there is: no measurement of a program
NOTHING_DONE = re.compile(r"(?:[^\n]*\n){0,2}\s*usage:|\s*(?:usage|error|unknown (?:action|option|command)|invalid)\b", re.I)


def _stages(p: str) -> list[str]:
    """The programs of one pipe: `./tool start | head` is `./tool start` and `head`."""
    out, cur, quote = [], "", ""
    for i, c in enumerate(p):
        quote = "" if quote == c else quote or c if c in "'\"" else quote
        if c == "|" and not quote and p[i - 1:i] != "\\":
            out, cur = [*out, cur], ""
        else:
            cur += c
    return [x for y in [*out, cur] if (x := re.sub(r"^&", "", y).strip())]


def changes_system(cmd: str) -> bool:
    """Did this line change something that is not a file here? Files are seen by their content."""
    for first, p in [(not i, s) for x in nudge._pieces(cmd) for i, s in enumerate(_stages(x))]:
        if first and BARE_VERB.match(p) and p.split()[0].rsplit("/", 1)[-1] not in nudge.CHANGERS or livecheck.only_reads(p) or re.match(r"tee\b", p) or outputs.only_says(p.split()) or _asks(p) or BARE_START.match(p) or ONLY_ASKS.search(p) or livecheck.DRY_RUN.search(p):
            continue
        if livecheck.classify(p)["hits"] or nudge._changes(p) and not shellwrite.targets(p, ".") and not re.match(r"\s*(?:mkdir|git|touch|chmod|rm|cp|mv|ln|pip3?|python[\d.]*|bash|sh)\b", p):
            return True
    return False


COUNTS = re.compile(r"(?:^|_)(?:trials?|repeats?|runs|iterations?|iters?|warm_?ups?|seed|threads|workers|batch_size|size|n|num_\w+|count|"
                    r"\w*versions?(?:_\w+)?|requires\w*|\w*python|cmake|revision|release|port|pid|year|(?:\w+_)?(?:match(?:es|ed)?|identical|ok|valid|verified|correct|equal|same))$", re.I)  # settings of a benchmark, versions, and flags that say yes or no


DEFINES = re.compile(r"^[ \t]*(?:async\s+)?(?:def|fn|pub\s+fn|func)\s+(?:\([^)]*\)\s*)?(\w+)|^[\w:<>*& ]{1,120}?[ *&](\w+) ?\([^;{}()]{0,400}\)\s{0,80}(?:const\s{0,9})?\{", re.M)


def _a_function(d: Path, name: str, goal: str) -> bool:
    """Is this printed name one of the original program's own functions, with its time beside it? Then it is the size of a part, unless the user named it."""
    bare = re.sub(r"(?:[_.](?:ns|us|ms|s|sec|secs|seconds|time|pct))+$", "", name.split(".")[-1] if not re.search(r"\.(?:ns|us|ms|s|sec|seconds)$", name) else name).lower()
    if len(bare) < 3 or bare in goal or set(fields.tokens(bare)) <= fields.ANY_NAME | fields.EMPTY or fields.kind(bare, None):
        return False
    have = read_json(d / "functions.json")
    if have is None:
        found: set = set()
        for f, row in list(version(d, 0)["files"].items())[:2000]:
            if Path(f).suffix in snapshot.BUILT_FROM | {".py"} and re.fullmatch(r"[0-9a-f]+", str((row or {}).get("sha"))):
                with contextlib.suppress(OSError):
                    found |= {(a or b).lower() for a, b in DEFINES.findall((d / "objects" / row["sha"]).read_text(errors="replace")[:300000])}
        have = sorted(found)[:5000]
        write_json(d / "functions.json", have)
    return bare in have


def _number(d: Path, session: str | None, row: dict) -> str | None:
    """The printed number that the user's words mean. None when that would be a guess."""
    seen = nudge.watched(session) or {}
    said = str(seen.get("goal") or (read_json(d / "begun.json") or {}).get("goal") or "").lower()
    got = {k: v for k, v in (row.get("values") or {}).items() if (not COUNTS.search(k) or fields.kind(k, v.get("unit"))) and not _a_function(d, k, said)}
    name, others = nudge._metric(seen.get("goal") or (read_json(d / "begun.json") or {}).get("goal") or "", got, seen.get("wanted"))
    sure = name and (fields.kind(name, got[name].get("unit")) or nudge.BENCH.search(nudge.programs(row.get("cmd") or "")))  # a list of what there is prints numbers too
    return name if sure and not others else None


MORE = re.compile(r"\b(?:rais\w*|increas\w*|higher|more|improv\w*|maximi[sz]e|above|over|at\s+least|exceed\w*|better)\b", re.I)
LESS = re.compile(r"\b(?:lower\w*|reduc\w*|decreas\w*|less|fewer|minimi[sz]e|below|under|at\s+most|cut|shorten)\b", re.I)
GOOD_HIGH = re.compile(r"(?:^|[_.])(?:hits?|hit_?rate|accura\w*|efficien\w*|goodput|throughput|util\w*|score|recall|precision|speedup|acceptance|occupancy)(?:[_.]|$)", re.I)


def _lower(name: str, unit: str | None, goal: str = "") -> bool:
    """Is less better? By the kind of the number, then its name, then the user's words."""
    of = fields.kind(name, unit)
    if of in ("rate", "time"):
        return of == "time"
    if nudge.MUST_NOT_RISE.search(name) or re.search(r"miss", name, re.I):
        return True
    return not (GOOD_HIGH.search(name) or nudge.MUST_NOT_FALL.search(name) or MORE.search(goal) and not LESS.search(goal))


def _reading(d: Path, session: str | None, row: dict) -> tuple[str, float, str, bool] | None:
    """(name, value, unit, less is better) of this row: the user's number, or the time of a run of the program here."""
    name = _number(d, session, row)
    if name:
        v = row["values"][name]
        return name, v["value"], v.get("unit") or "", _lower(name, v.get("unit"), (read_json(d / "begun.json") or {}).get("goal") or "")
    return ("the whole command", row["ms"] / 1000, "s", True) if row.get("ms") and versions(d) else None


def _remark(d: Path, session: str | None, past: list, row: dict) -> str | None:
    """One line when the same command ran before the last change too; a hint after two changes that gained nothing."""
    if row.get("change") and not row.get("pairs") and not any(r.get("values") or r.get("change") for r in past):
        return ("aiperf wrote down: a change, and no number was measured before it, so nothing can show what it gained. If it can be taken back and measuring is allowed, take it back, measure, "
                "and make it again. Otherwise tell the user that the gain is not known.")
    same = [r for r in past if one(r) == one(row) and not r.get("change")]
    here = (row["version"], row["changes"])
    if row.get("change") or not same or (same[-1]["version"], same[-1]["changes"]) == here:
        return None
    now, was, first = (_reading(d, session, r) for r in (row, same[-1], same[0]))
    if not now or not was or not first or not was[1] or now[0] != was[0]:
        return None
    better = (was[1] - now[1] if now[3] else now[1] - was[1]) / abs(was[1])
    text = f"aiperf wrote down: {now[0]} {was[1]:.4g} -> {now[1]:.4g} {now[2]}".rstrip() + (f" ({first[1]:.4g} at the start)" if first[1] != was[1] else "") + ", one run each, not compared yet."
    flat = int(read_json(d / "flat.json", 0) or 0) if better < SAME else 0
    write_json(d / "flat.json", flat + 1 if better < SAME else 0)
    if better < SAME and flat + 1 == 2:
        text += " Two changes in a row gained nothing: measure where the time goes before the next one, or " + ask_for_help()
    return text


def ask_for_help() -> str:
    return "get a second look: `perfctl scenario` lists a guide for each kind of problem, and each guide names the agent that knows it"


def changed_here(d: Path) -> dict:
    """{file: how} between the original and the last version."""
    ours = _ours(d)
    return {f: how for f, how in _diff(version(d, 0)["files"], version(d, versions(d))["files"]).items() if f in ours} if versions(d) else {}


def in_system(d: Path) -> bool:
    """Were the changes made in a system, and none here?"""
    return not changed_here(d) and any(r.get("change") for r in rows(d))


def _no_run(k: str) -> bool:
    """Does this command only show what there is? `docker images` takes a time too, and it says nothing about the program."""
    with contextlib.suppress(ValueError):
        return bool(LISTS.match(k) or ONLY_ASKS.search(k) or ASKS.match(k) or livecheck.only_reads(k) or outputs.only_says(shlex.split(k)))
    return True


def command(d: Path) -> tuple[str | None, list]:
    """(the command that measures the program, others that could): one that ran on the original and on a later version, then the one that ran on most versions, then most often.
    Never one whose words only the shell understands, and never a list, a reading or a line that only prints."""
    count: dict = {}
    for r in rows(d):
        if r.get("change") or r.get("broke") or _no_run(r["key"]) or COMPILES.match(r["key"]) or re.search(r"[|<>$`\n]" if r["key"].startswith("bash -c ") else r"[|<>;&$`\n]", r["key"]) or re.match(r"(?:git|pip3?|ls|find|sed|awk|python[\d.]*\s+-c|which|make)\b", r["key"]):
            continue
        c = count.setdefault(r["key"], [set(), 0])
        c[0].add(r["version"])
        c[1] += 1
    best = sorted(count, key=lambda k: (0 in count[k][0] and len(count[k][0]) > 1, not _scratch(d, k), len(count[k][0]), 0 in count[k][0], count[k][1]), reverse=True)
    return (best[0] if best else None), best[1:4]


ACTS = re.compile(r"deploy|migrat|publish|push|release|delete|remove|clean|install|upload|send|apply|restart|rollout|reset|drop|purge|sync", re.I)


PER_RUN = [{"p50"}, {"mean"}, set(), {"time"}, {"run"}, {"run", "time"}, {"total"}, {"elapsed"}, {"wall"}, {"total", "time"}, {"wall", "time"}, {"elapsed", "time"}, {"run", "p50"}, {"run", "mean"}, {"latency"}, {"best"}, {"min"}]


def per_run(m: Mission, d: Path, cmd: str | None) -> tuple[str, str | None, bool] | None:
    """(name, unit, is more better) of the number that this command printed for the original and for the last version it ran on: the one that the goal names, or else the time that the benchmark gives for one run.
    The time of the whole call also holds the start and the repeats, so it hides a part of the gain."""
    mine = [r for r in rows(d) if not r.get("change") and not r.get("broke") and r["key"] == key(cmd or "")]
    last = max((r["version"] for r in mine), default=0)
    ends = [r for r in mine if r["version"] in (0, last)]
    if not last or not any(not r["version"] for r in mine):
        return None
    has = lambda r, k: (r.get("values") or {}).get(k, {}).get("value", 0) > 0  # noqa: E731
    both = {}
    for r in ends:
        for k, v in (r.get("values") or {}).items():  # a run that did not print it, such as one that was refused, says nothing about the others
            if k not in both and k not in ("real", "user", "sys", "median_wall_s") and not fields.PAST.search(k) and {x["version"] for x in ends if has(x, k)} == {0, last}:
                both[k] = v
    timed = {}
    for k, v in both.items():
        of, s = fields._size(v["value"], k, v.get("unit"))
        if of == "time" and all((x := fields._size(r["values"][k]["value"], k, v.get("unit"))[1]) <= 1.05 * (r.get("ms") or r.get("line_ms") or 1e12) / 1000 for r in ends if has(r, k)):
            timed[k] = v
    named = _number(d, None, dict(ends[0], values=both))
    words = set(fields.tokens(fields.A_FILE.sub(" ", (read_json(d / "begun.json") or {}).get("goal") or "")))
    if named and set(fields.tokens(named)) - fields.EMPTY & words and (named in timed or fields.kind(named, both[named].get("unit")) == "rate"):
        return named, both[named].get("unit"), fields.kind(named, both[named].get("unit")) == "rate"
    plain = lambda k: {w for w in fields.tokens(re.sub(r"[.]", "_", k)) if w not in fields.LONG or w == "min"}  # noqa: E731
    name = next((k for of in PER_RUN for k in timed if plain(k) == of), None)
    unit = lambda k: (u if (u := timed[k].get("unit")) and u in fields.LONG else next((w for w in fields.tokens(u or k.replace(".", "_")) if w in fields.LONG and w != "min"), u))  # noqa: E731
    return (name, unit(name), False) if name else None


def repeatable(d: Path, cmd: str) -> bool:
    """May code run this again without asking? Only when it runs a changed program itself, or when Claude ran it on several versions already; never when its words say that it acts on something."""
    toks = shlex.split(cmd)
    if toks[:2] == ["bash", "-c"] and len(toks) == 3:
        toks = shlex.split(nudge._pieces(toks[2])[-1])
    ours = {os.path.normpath(f) for f in changed_here(d)}
    named = any(os.path.normpath(t) in ours or re.fullmatch(r"[\w.]+", t) and t.replace(".", "/") + ".py" in ours for t in toks)
    return not ACTS.search(cmd) and (named and not re.match(r"(?:ba|z|da)?sh$", toks[0].rsplit("/", 1)[-1]) or len({r["version"] for r in rows(d) if r["key"] == cmd}) > 1)


def prints_other_times(d: Path, cmd: str) -> bool:
    """Did this command print different times on the same version? Then they are no part of its answer."""
    by: dict = {}
    for r in rows(d):
        if r["key"] == key(cmd):
            for k, v in (r.get("values") or {}).items():
                if fields.kind(k, v.get("unit")) in ("time", "rate") and k not in ("real", "user", "sys"):
                    by.setdefault((r["version"], k), set()).add(v["value"])
    return any(len(x) > 1 for x in by.values())


def result_file(d: Path, cmd: str) -> str | None:
    """The one file that this command writes its result to, as far as the hooks saw."""
    got = (read_json(d / "results.json") or {}).get(key(cmd)) or []
    return got[0] if len(got) == 1 else None


MADE = {"", ".o", ".so", ".a", ".d", ".exe", ".class", ".pyd"}  # what a compiler writes: a version with nothing else is the original


def only_built(d: Path, n: int) -> bool:
    """Did only a compiler's output appear in version n?"""
    first, changed = version(d, 0)["files"], version(d, n)["changed"]
    return bool(changed) and all(Path(f).suffix in MADE and f not in first for f in changed)


def _still_original(d: Path, n: int) -> bool:
    """Has nothing else appeared up to version n? Then the original was built, and what runs is the original."""
    return all(only_built(d, k) for k in range(1, n + 1))


def disagrees(m: Mission, d: Path, times: float | None, cmd: str | None) -> str | None:
    """Claude's own first and last run of the measuring command against the comparison in turn. More than a third apart, one of the two is about something else."""
    mine = [r for r in rows(d) if r["key"] == key(cmd or "") and not r.get("change") and not r.get("broke")] or [r for r in rows(d) if r["key"] == command(d)[0] and not r.get("change") and not r.get("broke")]
    first, last = [r for r in mine if not r["version"]], [r for r in mine if r["version"] == versions(d)]
    if not times or not first or not last or first[0] is last[-1] or one(first[0]) != one(last[-1]):
        return None
    a, b = first[0], last[-1]
    metric = (m.raw().get("slo") or {}).get("outcome_metric")
    names = [k for k, v in (a.get("values") or {}).items() if k in (b.get("values") or {}) and fields.kind(k, v.get("unit")) in ("time", "rate")]
    timed = min(a.get("ms") or 0, b.get("ms") or 0) >= 500
    if metric == WALL and not timed and len(names) == 1 and min(x["values"][names[0]]["value"] for x in (a, b)) < 0.5:
        return None  # short times without the start of the program: no fair match for the whole command
    if (metric != WALL or not timed) and (metric in (a.get("values") or {}) and metric in (b.get("values") or {}) or len(names) == 1):  # the whole command was compared: a time that it prints for a part of itself is another number
        k = metric if metric in (a.get("values") or {}) and metric in (b.get("values") or {}) else names[0]
        x, y, what = a["values"][k]["value"], b["values"][k]["value"], k
        rate = fields.kind(k, a["values"][k].get("unit")) == "rate"
    elif timed:
        x, y, what, rate = a["ms"] / 1000, b["ms"] / 1000, "seconds", False
    else:
        return None
    if x <= 0 or y <= 0:
        return None
    own = y / x if rate else x / y
    kind_, size = fields._size(max(x, y), what, ((a.get("values") or {}).get(what) or {}).get("unit"))
    if max(own, times) <= (2 if kind_ == "time" and size < 0.5 else 4 / 3) * min(own, times):  # single runs of a fraction of a second vary more
        return None
    return f"The agent's own runs of `{proof.short(a['key'], 160)}` went from {x:.4g} to {y:.4g} ({what}), {own:.3g} times, and the comparison in turn found {times:.3g} times. They differ by more than a third" + (": the program varies or its own runs had other conditions. The comparison in turn is the better evidence, and the size of the gain is less sure" if min(own, times) > 1.05 else ", so do not take either as proven")


def judged(d: Path, cmd: str | None) -> list[int]:
    """The versions that `finish` runs: those on which the command ran, a few of them, and the last one."""
    last, mine = versions(d), [r for r in rows(d) if r["key"] == cmd]
    if len({r["version"] for r in mine}) < 2:  # `finish` was given another wording of the command: what measured the program on each version counts
        other = command(d)[0]
        mine = [r for r in rows(d) if r["key"] == other] or mine
    slow = max((r.get("ms") or r.get("line_ms") or 0 for r in mine), default=0) > LONG_RUN_MS
    ran = sorted({r["version"] for r in mine if 0 < r["version"] < last and any(Path(f).suffix not in MADE or f in version(d, 0)["files"] for f in changed_up_to(d, r["version"]))} | ({1} if last > 1 and version(d, 1).get("from") else set()))
    return ([] if slow else ran[-(MOST_JUDGED - 1):]) + [last]


def put(m: Mission, d: Path, n: int, leave: set = frozenset()) -> list[str]:
    """Give the files that any version changed the content they have in version n, except `leave`. Nothing else in the project is touched."""
    root, want = snapshot.project(m), version(d, n)["files"]
    done = []
    for f in sorted(_ours(d) - set(leave)):
        p, row = root / f, want.get(f)
        if snapshot._current(p, root) == (row or {}).get("sha") and (not row or p.is_symlink() or bool(p.stat().st_mode & 0o111) == bool(row["mode"] & 0o111)):
            continue
        if root not in p.parent.resolve().parents and p.parent.resolve() != root or str((row or {}).get("sha")).startswith(("link:", "unstored:")) or p.is_symlink() or p.is_dir():
            raise OSError(f"{f} is a link, a folder or too large to copy, so the versions cannot be put in place in turn")
        if row:
            data = (d / "objects" / row["sha"]).read_bytes()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{p.name}.{os.getpid()}.aiperf")
            tmp.write_bytes(data)
            tmp.chmod(row["mode"])
            tmp.replace(p)
        else:
            p.unlink(missing_ok=True)
        snapshot._forget_bytecode(p)
        done.append(f)
    return done


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def mended(m: Mission) -> str | None:
    """A `finish` that was cut off had an older version in place: give Claude's files back first."""
    d = folder(m)
    lent = d and read_json(d / "lent.json")
    if not lent or _alive(lent.get("pid")):
        return None
    put(m, d, lent["back_to"])
    (d / "lent.json").unlink()
    write_json(d / "seen.json", _files(m, d, read_json(d / "seen.json") or {}))
    return f"an earlier `finish` was cut off; the files of version {lent['back_to']} are back in place"


def recover(m: Mission) -> None:
    """After a `finish` that was killed: the files, and the record that it had given away, are back before anything else runs."""
    d = folder(m)
    if d and (d / "lent.json").exists() and mended(m) and not m.tracing():
        if m.exists() and m.status() not in ("done", "stopped"):
            m.set_status(dict(read_json(m.mission_path), stopped_because="the comparison was cut off"), "stopped")
        reopen(m, d)


def _vals(r: dict, metric: str | None) -> dict:
    """What a row printed, with the time that the hooks took of a run of the program where that is the number."""
    got = r.get("values") or {}
    return got if metric != WALL or "ms" not in r or metric in got else {**got, metric: {"value": r["ms"] / 1000, "unit": "s"}}


def _counting(d: Path, metric: str | None = None) -> list[dict]:
    """The rows whose numbers count: without a run that ended with an error where the same command also ended well in the same state, and without one that did less work than the start or failed in part."""
    off = [r for r, _ in not_the_same(d, metric)]
    all_, at = rows(d), lambda r: (one(r), r["version"], r["changes"])
    well = {at(r) for r in all_ if not r.get("failed") and r.get("values")}
    return [r for r in all_ if (not r.get("failed") or r.get("change") or at(r) not in well and metric != WALL) and r not in off]  # how long a failed run took says nothing


def _same_command(d: Path, metric: str | None) -> str | None:
    """The command that showed the metric on most states: numbers of another one are not compared with its."""
    return (_same_run(d, metric) or (None,))[0]


def _same_run(d: Path, metric: str | None) -> tuple[str, str] | None:
    """The command and its folder."""
    by: dict = {}
    of = command(d)[0] if metric == WALL else None  # every command takes time, a compiler too
    if of and not any(r["key"] == of and metric in _vals(r, metric) for r in rows(d)):
        of = None
    for r in rows(d):
        if metric and metric in _vals(r, metric) and not r.get("change") and (not of or r["key"] == of):
            by.setdefault(one(r), []).append((r["version"], r["changes"]))
    end = max((at for v in by.values() for at in v), default=None)
    return max(by, key=lambda k: ((0, 0) in by[k], end in by[k], len(set(by[k])), len(by[k])), default=None)  # one that never measured the original cannot say what was gained


def _readings(d: Path, metric: str | None) -> list[tuple[tuple, list[float], list[dict]]]:
    """[(state, the metric's values, all fields)] in order, from the command that showed the metric on most states."""
    by: dict = {}
    for r in _counting(d, metric):
        if metric and metric in _vals(r, metric) and not r.get("change"):
            by.setdefault(one(r), {}).setdefault((r["version"], r["changes"]), []).append(_vals(r, metric))
    best = by.get(_same_run(d, metric)) or {}
    return [(k, [v[metric]["value"] for v in best[k]], best[k]) for k in sorted(best)]


def _did(d: Path, a: tuple, b: tuple, but: set = frozenset()) -> list[str]:
    """What was changed between two states: commands in a system (without the numbers in `but`), and files here."""
    changes = [r["cmd"] for r in rows(d) if r.get("change")]
    return [c for i, c in enumerate(changes) if a[1] <= i < b[1] and i not in but] + list(dict.fromkeys(f"{f} ({how})" for n in range(a[0] + 1, b[0] + 1) for f, how in version(d, n)["changed"].items()))


def _worse(a: list[dict], b: list[dict], metric: str) -> list[str]:
    """Numbers beside the metric that show lost work: errors that rose, or finished work that fell."""
    med = lambda xs, k: statistics.median(x[k]["value"] for x in xs if k in x)  # noqa: E731
    out = []
    for k in {k for x in a for k in x} & {k for x in b for k in x} - {metric}:
        x, y = med(a, k), med(b, k)
        rate = fields.kind(k, next((r[k].get("unit") for r in a if k in r), None)) == "rate" and fields.kind(metric) != "rate"
        if rate and y < x * 0.95 - 1e-12 or nudge.MUST_NOT_RISE.search(k) and y > x * 1.05 + 1e-12 or nudge.MUST_NOT_FALL.search(k) and y < x * 0.95 - 1e-12:
            out.append(f"{k} went from {x:.4g} to {y:.4g}")
    return sorted(out)


def _kept(a: list[dict], b: list[dict], metric: str) -> str:
    """What was printed beside the number that tells whether the work stayed the same."""
    both = sorted({k for x in a for k in x} & {k for x in b for k in x} - {metric})
    med = lambda xs, k: statistics.median(x[k]["value"] for x in xs if k in x)  # noqa: E731
    show = [f"{k} {med(a, k):.4g} and then {med(b, k):.4g}" for k in both if nudge.MUST_NOT_RISE.search(k) or nudge.MUST_NOT_FALL.search(k)]
    return "; ".join(show[:4])


def _metric_of(m: Mission, d: Path, session: str | None) -> str | None:
    slo = m.raw().get("slo") or {}
    return slo.get("outcome_metric") or next((n for r in reversed(rows(d)) if (n := _number(d, session, r))), None)


def _pair(row: dict, metric: str | None, unit: str | None) -> tuple[float, float, str] | None:
    """The metric before and after a change, and the name that it has there, where the output of the change itself says so."""
    got = row.get("pairs") or {}
    k = fields.same_number(metric, unit, got) if metric and got else None
    return tuple(fields.in_unit(got[k][x], k, got[k].get("unit"), metric, unit) for x in ("before", "after")) + (k,) if k else None


def _own(d: Path, metric: str | None, unit: str | None) -> dict:
    """{number of the change: (before, after, name)} where a change printed the metric itself. A number of another name counts only when it goes on from where the metric stood."""
    out: dict = {}
    now, fresh, i = None, False, -1
    for r in rows(d):
        if not r.get("change"):
            if metric in (r.get("values") or {}):
                now, fresh = r["values"][metric]["value"], True
            continue
        i += 1
        p = _pair(r, metric, unit)
        if p and (p[2] == metric or now is None or not fresh or not _far(now, p[0])):
            out[i], now, fresh = p, p[1], True
        else:
            fresh = False
    timed = {at[1] for at, _, _ in _readings(d, metric)} if out else set()  # a command measured right before and right after the change: that decides, not what the change says of itself
    for i, p in list(out.items()):  # what another command shows after it, before the next change, may say otherwise
        after = [r["values"][metric]["value"] for r in rows(d) if not r.get("change") and r["changes"] == i + 1 and metric in (r.get("values") or {}) and r["values"][metric].get("unit") in (None, unit)]
        if after and p[2] == metric and abs(statistics.median(after) - p[0]) < 0.5 * abs(p[1] - p[0]) or after and p[2] == metric and (statistics.median(after) - p[0]) * (p[1] - p[0]) < 0:
            del out[i]
    return {i: p for i, p in out.items() if not (i in timed and i + 1 in timed)}


UNDONE = re.compile(r"\b(?:revert\w*|roll(?:ed|ing)?[ -]?back|undone|restored)\b", re.I)


BUT_NOT = re.compile(r"(?:\b(?:not|never|no|none|cannot|can|could|may|might|will|would|should|must|if|how|without|fail\w*|unable|to(?:\s+be)?)|n't)\b(?:\s+[\w-]+){0,2}\s*[\"']?\s*$", re.I)


def says_undone(text: str) -> bool:
    """"reverted, no gain" says it; "not reverted", "could not be rolled back" and `"reverted": false` do not."""
    for x in UNDONE.finditer(text):
        before_ = re.split(r"[.,;:\n{}]", text[max(0, x.start() - 60):x.start()])[-1]
        if not BUT_NOT.search(before_) and not re.search(r"/[\w.-]+\s+$", text[max(0, x.start() - 60):x.start()]) and not re.match(r"[\"']?\s*[:=]\s*[\"']?(?:false|no|0|null|none)\b", text[x.end():], re.I):
            return True
    return False


def _taken_back(r: dict, p: tuple, lower: bool) -> bool:
    """Did the system itself undo this change, by its own words, because it gained nothing?"""
    return bool(r.get("undone")) and bool(p[0]) and (p[0] - p[1] if lower else p[1] - p[0]) / abs(p[0]) < GAINED


def _course(d: Path, metric: str | None, unit: str | None, lower: bool, also: str | None = None) -> dict:
    """{state: the metric}, in order: what a change said of itself, as its verdict has it, and where no change said anything what a measuring command printed."""
    out: dict = {}
    said: set = set()
    run, own, i = _same_run(d, metric), _own(d, metric, unit), -1
    back: dict = {}
    for r in _counting(d, metric):
        i += bool(r.get("change"))
        if r.get("change") and (p := own.get(i)):
            here, then = (r["version"], r["changes"]), (r["version"], r["changes"] + 1)
            if here not in said:
                out[here] = [p[0]]
            out[then] = [p[0] if _taken_back(r, p, lower) else p[1]]
            back[then] = _taken_back(r, p, lower)
            said |= {here, then}
        elif not r.get("change") and one(r) == run and metric in _vals(r, metric):
            at = (r["version"], r["changes"])
            if back.pop(at, False) and _far(_vals(r, metric)[metric]["value"], out[at][0]):  # measured afterwards, it is not back
                out[at] = [_vals(r, metric)[metric]["value"]]
            if at not in said:
                out.setdefault(at, []).append(_vals(r, metric)[metric]["value"])
    for at, v, _ in _readings(d, also) if out and also and not run else []:
        if at not in said and at > min(out):
            out[at] = v
    return {k: statistics.median(out[k]) for k in sorted(out)}


def course(m: Mission, session: str | None = None) -> list[float]:
    return list(_states(m, session).values())


def from_the_start(m: Mission) -> bool:
    """Does the course begin with the original, before the first change? Only then may a total be named. A comparison in turn that measured the original before must say the same."""
    states, d = _states(m), folder_of(m)
    if (0, 0) not in states or _program(d) and not (d / "as-printed.json").exists():  # versions of a program that nothing compared have no total
        return False
    base, was = next(iter(read_jsonl(m.baselines_history_path)), None), states[(0, 0)]
    slo, first = m.raw().get("slo") or {}, (m.raw().get("final_check") or {}).get("original") or 0
    said = [x for x in (base["median"] if base and base.get("metric") == slo.get("outcome_metric") else 0, first if base and base.get("metric") == slo.get("outcome_metric") else 0) if x]
    return all(was and max(x, was) <= 1.5 * min(x, was) for x in said)


def _states(m: Mission, session: str | None = None) -> dict:
    raw = m.raw()
    d, slo = top(m) / str(raw.get("trace") or "none"), raw.get("slo") or {}
    return _course(d, _metric_of(m, d, session), slo.get("unit"), slo.get("direction") != "higher", slo.get("also")) if d.is_dir() else {}


def gain(m: Mission) -> float | None:
    """How many times better the user's number is now than at the start, by what the system printed."""
    got = course(m)
    if _unsure(m, folder_of(m)) or not from_the_start(m):
        return None
    return light.times(got[0], got[-1], (m.raw().get("slo") or {}).get("direction") or "lower") if len(got) > 1 else None


def folder_of(m: Mission) -> Path:
    return top(m) / str(m.raw().get("trace") or "none")


def _unsure(m: Mission, d: Path) -> bool:
    """Neither the number's name and unit nor the user's words say whether less or more is better."""
    slo = m.raw().get("slo") or {}
    name, goal = slo.get("outcome_metric") or "", (read_json(d / "begun.json") or {}).get("goal") or ""
    return bool(name) and not (fields.kind(name, slo.get("unit")) or slo.get("target") is not None or slo.get("target_ratio_to_baseline") or LESS.search(goal) or MORE.search(goal) or GOOD_HIGH.search(name) or nudge.MUST_NOT_RISE.search(name)
                               or nudge.MUST_NOT_FALL.search(name) or re.search(r"miss|cost|loss|wait|stall|idle|size|memory|rss|bytes|count|calls|cycles|instructions|depth|queue|lag", name, re.I))


def _judge(a: tuple, b: tuple, metric: str, lower: bool, how: str = "") -> dict:
    x, y = stats.summarize(a[1]), stats.summarize(b[1])
    d = "lower" if lower else "higher"
    g = stats.gain_pct(x["median"], y["median"], d) if x["median"] else 0.0
    apart = max(b[1]) < min(a[1]) if lower else min(b[1]) > max(a[1])
    lost = _worse(a[2], b[2], metric)
    if g < GAINED * 100:
        v, why = "reject", "the number did not get better by 5% or more"
    elif lost:
        v, why = "reject", f"the number got better, but {'; '.join(lost)}"
    elif not apart:
        v, why = "reject", "the gain is inside the spread of the runs"
    else:
        v, why = "accept", "the number got better"
    return {"verdict": v, "reason": f"{why}. Read from what {how or f'the system printed ({len(a[1])} run(s) before, {len(b[1])} after)'}; perfctl did not repeat it",
            "outcome": {"metric": metric, "before": x, "after": y, "gain_pct": g}, "beside": _kept(a[2], b[2], metric)}


def enter(m: Mission, session: str | None) -> list[dict]:
    """Give every change that has no verdict yet one, in the files that the other modes use."""
    d = folder(m)
    metric, slo = _metric_of(m, d, session), dict(m.raw().get("slo") or {})
    known = read_json(d / "entered.json") or []
    alone = read_json(d / "as-printed.json") if _program(d) else None  # Claude's own runs before and after count, because no comparison was possible
    got = [] if _program(d) and not alone else _readings(d, metric)
    lower, changes = slo.get("direction") != "higher", [r for r in rows(d) if r.get("change")]
    own = {} if _program(d) else _own(d, metric, slo.get("unit"))
    if own and not got and slo.get("also"):
        got = [g for g in _readings(d, slo["also"]) if g[0][1] > min(own)]
    new = []
    if (got or own) and (not m.baseline() or m.baseline().get("metric") != metric):  # a later change may show that another number is the user's
        first = got[0][1] if got and (not own or got[0][0][1] <= min(own)) else [own[min(own)][0]]
        s = stats.summarize(first)
        base = {"metric": metric, "direction": slo.get("direction") or "lower", "unit": slo.get("unit"), "values": first, "median": s["median"], "noise_pct": s["noise_pct"], "source_run": None,
                "iteration": 0, "set_at": now_iso(), "reason": "the first number that the system printed", "read_from": "the system's own output"}
        journal.commit(m.root, "noting the first number", [(m.baseline_path, base, False), (m.baselines_history_path, base, True)])
        if slo.get("target_ratio_to_baseline") is not None and slo.get("target") is None:
            raw = m.raw()
            raw["slo"]["target"] = round(s["median"] * slo["target_ratio_to_baseline"], 6)
            write_json(m.mission_path, raw)
    run_ = _same_run(d, metric)
    apart = lambda lo, hi: next((f"measured only with another command there (`{proof.short(r['key'], 120)}`), so not compared" for r in rows(d) if not r.get("change") and metric in (r.get("values") or {}) and one(r) != run_ and lo <= (r["version"], r["changes"]) <= hi), None)  # noqa: E731
    off = not_the_same(d, metric)
    other = lambda lo, hi: next((f"not the same work as at the start: {why}" for r, why in off if metric in r["values"] and lo <= (r["version"], r["changes"]) <= hi), None) or apart(lo, hi)  # noqa: E731
    todo = []
    for i, p in own.items():
        beside = [[{k: {"value": v[x], "unit": v.get("unit")} for k, v in changes[i]["pairs"].items()}] for x in ("before", "after")]
        res = _judge((None, [p[0]], beside[0]), (None, [p[1]], beside[1]), metric, lower, "the change itself printed")
        if _taken_back(changes[i], p, lower):
            res.update(taken_back=True, reason=f"{res['reason']}. The system took the change back itself")
        todo.append(((0, i), (0, i + 1), res, [changes[i]["cmd"]]))
    ran = f"the agent's own runs of `{proof.short(_same_command(d, metric) or '', 200)}` printed" + f". The versions were not run in turn{': ' + alone['why'] if alone.get('why') else ''}, and their answers were not compared" if alone else ""
    for a, b in zip(got, got[1:]):
        between = [i for i in own if a[0][1] <= i < b[0][1]]
        if between and _did(d, a[0], b[0], set(own)):  # one of these changes measured itself: the rest of the way cannot be set against the command's own numbers
            res = {"verdict": "void", "reason": f"another change in between was measured only by its own output ({own[between[-1]][1]:.4g} after it), so what this one did alone is not known"}
        else:
            res = _judge(a, b, metric, lower, ran)
        todo.append((a[0], b[0], res, None))
    if _unsure(m, d):
        todo = [(a, b, res if res["verdict"] == "void" else {"verdict": "void", "reason": f"nothing says whether more or less {metric} is better: {res['outcome']['before']['median']:.4g} before, {res['outcome']['after']['median']:.4g} after"}, did) for a, b, res, did in todo]
    end, start = _state(d), (0, 0)
    if got and got[0][0] != start:
        todo.append((start, got[0][0], {"verdict": "void", "reason": apart(start, start) or "nothing was measured before it"}, None))
    last = got[-1][0] if got else start
    if last != end:
        why = other((last[0], last[1] + 1), end) if got and not _program(d) and other((last[0], last[1] + 1), end) else "the versions were not run in turn and their answers were not compared" if _program(d) else "nothing was measured after it" if got else "no number that the user's words name was printed before and after it"
        todo.append((last, end, {"verdict": "void", "reason": why}, None))
    for a, b, res, did in sorted(todo, key=lambda x: (x[1], x[0])):
        did, mark = did or _did(d, a, b, set(own)), f"{list(a)}-{list(b)}-{res['verdict'] == 'void'}"
        if not did or mark in known:
            continue
        n = m.next_iteration()
        res = dict(res, traced=True, trace=d.name, iteration=n, change="; ".join(did)[:600], changes_at_once=len(did), outside=not _program(d), **{"from": list(a), "to": list(b)}, judged_at=now_iso())
        writes: list = [(m.verdict_path(n), res, False)]
        if res["verdict"] == "void":
            writes.append((m.voids_path, {"iteration": n, "reason": res["reason"], "at": now_iso(), "gpu_hours": 0}, True))
        else:
            writes.append((m.tried_path, {"iteration": n, "change_key": re.sub(r"[^a-z0-9]+", "-", did[0].lower()).strip("-")[:60] or f"change-{n}", "bottleneck": "not named", "verdict": res["verdict"], "flags": ["read_from_output"]}, True))
            o, base = res["outcome"], m.baseline()
            if res["verdict"] == "accept":
                base = dict(base, values=[], median=o["after"]["median"], noise_pct=o["after"]["noise_pct"], iteration=n, set_at=now_iso(), reason="the number got better")
                writes += [(m.baseline_path, base, False), (m.baselines_history_path, base, True)]
            left = None if slo.get("target") is None or not base["median"] else round(stats.gain_pct(base["median"], slo["target"], base["direction"]), 3)
            writes.append((m.ledger_path, {"iteration": n, "bottleneck": "not named", "regime": None, "share": None, "change": res["change"], "change_key": re.sub(r"[^a-z0-9]+", "-", did[0].lower()).strip("-")[:60] or f"change-{n}",
                                           "owner_agent": "main", "before": o["before"]["median"], "after": o["after"]["median"], "gain_pct": round(o["gain_pct"], 3), "verdict": res["verdict"],
                                           "flags": ["read_from_output", *(["several_changes_at_once"] if len(did) > 1 else [])], "predicted_mid_pct": None, "baseline_after": base["median"], "remaining_gap_pct": left, "gpu_hours": 0,
                                           "at": now_iso()}, True))
        journal.commit(m.root, f"the verdict on change {n}", writes)
        known.append(mark)
        new.append(res)
    write_json(d / "entered.json", known)
    return new


def _short_error(why: str) -> str:
    """What stopped the comparison, from its start: the end of a long message is advice."""
    said = [x for x in why.strip().splitlines() if x.startswith("perfctl:") and "warning:" not in x]
    text = " ".join((said[-1] if said else why).removeprefix("perfctl:").split())
    return text if len(text) <= 300 else text[:300].rsplit(" ", 1)[0] + " ..."


def note_the_gpu(d: Path, refusal: str) -> None:
    """The comparison was refused because this may be a GPU program without its GPU (D-044): then the numbers of Claude's own runs are in doubt too."""
    if got := re.search(r"(?:this run does not count: |the FAIL lines and their fixes\. )(.*?)\. So this may be a GPU program", refusal, re.S):
        write_json(d / "no-gpu.json", got.group(1))


def perhaps_a_gpu_program(d: Path) -> str | None:
    found = read_json(d / "no-gpu.json")
    return f"this may be a GPU program that ran on the CPU ({found}), so the times here may say nothing about its speed on the GPU, and perfctl did not compare the versions" if found else None


def as_printed(m: Mission, d: Path, session: str | None, why: str) -> bool:
    """Close with what Claude's own runs printed, when one command gave the same number for the original and for the last version. The report says that nobody repeated them."""
    if perhaps_a_gpu_program(d):
        return False
    slo, by, last = m.raw().get("slo") or {}, {}, versions(d)
    while last > 1 and only_built(d, last):  # what a compiler wrote is no version of its own
        last -= 1
    for r in rows(d):
        if not r.get("change") and not r.get("broke") and not r.get("failed") and not ACTS.search(r["key"]):
            by.setdefault(one(r), {}).setdefault(min(r["version"], last), []).append(r)
    both = [k for k, v in by.items() if 0 in v and last in v]
    name = lambda k, n: all(any(n in _vals(r, n) for r in by[k][v]) for v in (0, last))  # noqa: E731
    own_ = next((x for k in sorted(both, key=lambda k: k[0] != command(d)[0]) if (x := per_run(m, d, k[0])) and name(k, x[0])), None)
    metric = own_[0] if own_ else slo.get("outcome_metric") if any(name(k, slo.get("outcome_metric")) for k in both) else None
    if own_ and own_[0] != slo.get("outcome_metric"):
        write_json(m.mission_path, dict(m.raw(), slo=dict(slo, outcome_metric=own_[0], unit=own_[1], direction="higher" if own_[2] else "lower")))
    if not metric and slo.get("outcome_metric") not in (None, WALL):
        return False  # the time of a call is another number than the one that the benchmark prints
    if not metric:
        cmd = next((k for k in both if k[0] == command(d)[0]), None)
        if cmd and any(fields.kind(k, v.get("unit")) == "time" and not fields.PAST.search(k) and k not in ("real", "user", "sys") for r in by[cmd][0] for k, v in (r.get("values") or {}).items()) and not per_run(m, d, cmd[0]):
            return False  # it printed a time of its own for the original and none now: the time of the call is no stand-in for it
        alone = cmd in both and all(r.get("ms") for r in by[cmd][0] + by[cmd][last])  # a line that also compiles has no time of its own
        if not alone or not name(cmd, WALL):
            return False
        raw = m.raw()
        write_json(m.mission_path, dict(raw, slo=dict(slo, outcome_metric=WALL, unit="s", direction="lower")))
    write_json(d / "as-printed.json", {"why": _short_error(why)})
    return True


WALL = "wall_seconds"
COMPILES = re.compile(r"^(?:\S*/)?(?:gcc|g\+\+|cc|c\+\+|clang(?:\+\+)?|nvcc|rustc|cargo\s+build|go\s+build|make|cmake\s+--build|ninja|javac|cythonize|python[\d.]*\s+setup\.py\s+build\w*)(?=\s|$)")


def _pieces_at(m: Mission, r: dict) -> list[tuple[str, str]]:
    """[(a command of the line, the folder in the project where it ran)]"""
    top_, here, out = snapshot.project(m).resolve(), Path(r.get("cwd") or "."), []
    for p in nudge._pieces(r["cmd"]):
        if go := re.fullmatch(r"\(?\s*cd\s+[\"']?([^\"'$`]+?)[\"']?\s*", p):
            to = Path(os.path.normpath(top_ / here / go.group(1)))
            here = to.relative_to(top_) if to == top_ or top_ in to.parents else here
        else:
            out.append((p, here.as_posix()))
    return out


def built_by(m: Mission, d: Path) -> tuple[str, str] | None:
    """(the command that compiled the program last, its folder), as Claude ran it."""
    for r in reversed(rows(d)):
        if r.get("failed"):
            continue
        got = [(re.sub(r"\s*(?:\d?>&?\s*\S+)", "", _stages(p)[0]).strip(), at) for p, at in _pieces_at(m, r)]
        got = [(p, at) for p, at in got if COMPILES.match(p) and not ACTS.search(p) and not re.search(r"[$`<>|;&(){}*?]", p)]
        if got and len({at for _, at in got}) == 1:
            return got[0][0] if len(got) == 1 else " && ".join(p for p, _ in got), got[0][1]
    return None


def ran_in(m: Mission, d: Path, cmd: str) -> str:
    """The folder in the project where this command ran last; without one the current folder, if the command names a file there and none in the project's own."""
    for r in reversed(rows(d)):
        for p, at in reversed(_pieces_at(m, r)):
            if r["key"] == key(cmd) and (cmd.startswith("bash -c ") or key(_stages(p)[0]).startswith(key(cmd))) or key(p) == key(cmd):
                return at
    top_, here = snapshot.project(m).resolve(), Path.cwd().resolve()
    named = lambda f: any((f / t).is_file() for t in cmd.split() if not t.startswith("-"))  # noqa: E731
    return here.relative_to(top_).as_posix() if top_ in here.parents and named(here) and not named(top_) else "."


def _program(d: Path) -> bool:
    return bool(changed_here(d))


def settle(m: Mission, session: str | None, words: str) -> Path:
    """Close the record: every change has a verdict, and the reason why the work ended is Claude's own last word."""
    d = folder(m)
    enter(m, session)
    raw, slo = m.raw(), m.raw().get("slo") or {}
    base, changed = m.baseline(), any((m.root / "verdicts").glob("[0-9]*.json"))
    now = course(m, session)
    last = now[-1] if now else base and base["median"]  # where it stands at the end, not the best number on the way
    met = bool(base and last is not None and slo.get("target") is not None and not _program(d) and (last <= slo["target"] if base["direction"] == "lower" else last >= slo["target"]))
    said = " ".join(likely(words).split())[:600]
    raw["stopped_because"] = ("the target is met" if met and changed else "the work ended" if changed else "nothing was changed") + (f". The agent's last words{' (the start; all of them are below)' if len(words) > 600 and flags.on('proof') else ''}: {said}" if said else "")
    write_json(d / "closed.json", {"at": now_iso()})
    m.set_status(raw, "done" if met and changed else "stopped")
    if flags.on("proof"):
        from . import steps
        steps.write(m, session)
    path = m.root / "reports" / "report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report(m), encoding="utf-8")
    return path


def _cell(text: str, most: int = 160) -> str:
    return " ".join(str(text).split()).replace("|", "\\|").replace("`", "'")[:most]


def _num(v: float, unit: str) -> str:
    return (f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.4g}") + (f" {unit}" if unit else "")


def report(m: Mission) -> str:
    """The report of a record that no comparison replaced: every number in it was printed by a command, and none was written by Claude."""
    raw = m.raw()
    slo, unit = raw.get("slo") or {}, (raw.get("slo") or {}).get("unit") or ""
    d = top(m) / str(raw.get("trace") or "none")
    hist, now = read_jsonl(m.baselines_history_path), course(m)
    L = [f"# {raw.get('title') or 'Performance record'}", "", "## Result", "", f"- **Goal, in the user's words**: {_cell(raw.get('goal_in_the_users_words') or 'not named', 1200)}. Nobody confirmed it."]
    unit = unit or (u.group(1) if (u := re.search(r"(?<!per)_(ns|us|ms|s)$", slo.get("outcome_metric") or "")) else "")
    name = slo.get("outcome_metric") or _metric_of(m, d, None) or ""
    unit = unit or next((u for r in reversed(rows(d)) if (u := ((r.get("values") or {}).get(name) or {}).get("unit"))), "") if now else unit
    by = _same_command(d, name) if name.replace(".", "_") in fields.ANY_NAME and d.is_dir() else None  # `benchmark: 298 ms`: the word says nothing about what was measured
    name += f" (as `{_cell(re.sub(r'[$][{]?[A-Za-z_0-9]+[}]?', '...', by), 80)}` printed it)" if by else ""
    if len(now) > 1 and not from_the_start(m):
        L.append(f"- **{name}**: {_num(now[-1], unit)} at the end. No total gain is named, because the original was not measured in the same way in this part of the work, or the two could not be compared. What is known about each change is below.")
    elif len(now) > 1:
        L.append(f"- **{name}**: {_num(now[0], unit)} at the start, {_num(now[-1], unit)} at the end.{proof.started_by(d, slo.get('outcome_metric'))}")
    elif hist:
        L.append(f"- **{name}**: {_num(hist[0]['median'], unit)}.{proof.started_by(d, slo.get('outcome_metric'))}")
    else:
        L.append("- No number that the goal names was printed, so there is no before and after.")
    was = (read_json(d / "begun.json") or {}).get("proven")
    if was and was.get("original") and was.get("best"):
        L.append(f"- **Compared in turn earlier in this job**: {was['metric']} {_num(was['original'], was['unit'])} before, {_num(was['best'], was['unit'])} after, {was['times_better']:.3g} times better. The changes below came after that and are not in this number.")
    if slo.get("target") is not None:
        L.append(f"- **Target**: {slo['target']:g} {unit}".rstrip() + (f" (the user wrote \"{slo['user_wrote']}\")." if slo.get("user_wrote") else "."))
    elif slo.get("target_not_compared"):
        L.append(f"- **Target**: the user wrote \"{slo.get('user_wrote')}\". It was not compared, because {slo['target_not_compared']}.")
    if doubt := perhaps_a_gpu_program(d):
        L.append(f"- **Not measured on a GPU**: {doubt}.")
    other = read_json(d / "others.json") or []
    if other:
        L.append(f"- **Changed by somebody else meanwhile**, and left as it is: {', '.join(other[:8])}.")
    L += [f"- **Status**: {m.status()}. {raw.get('stopped_because') or 'Not closed yet'}", "- **How far to trust it**: code wrote this from what the commands printed. perfctl did not repeat the runs, so a small difference may be chance.", ""]
    found = [read_json(p) or {} for p in sorted((m.root / "verdicts").glob("[0-9]*.json"))]
    L += ["## Every change", ""] + ([] if found else ["Nothing was changed.", ""])
    if found:
        L += ["| | Change | Before | After | Verdict |", "| --- | --- | --- | --- | --- |"]
        word = {"accept": "better", "reject": "not better", "void": "not judged"}
        for v in found:
            o = v.get("outcome") or {}
            L.append(f"| {v.get('iteration')} | {_cell(v.get('change'), 300)} | " + (f"{_num(o['before']['median'], unit)} | {_num(o['after']['median'], unit)} ({o['gain_pct']:+.1f}%)" if o else "| ") + f" | {word.get(v.get('verdict'))}: {_cell(v.get('reason'), 300)}. " + (f"Beside it: {_cell(v['beside'])}" if v.get("beside") else "Nothing was printed that shows whether the work stayed the same" if o else "") + " |")
        L += [""] if d.is_dir() and _program(d) else ["", "perfctl cannot take back a change that was made in a system. Where one did not help, look in the list below whether it was undone.", ""]
    return "\n".join(L + trail(m)) + "\n"


def trail(m: Mission) -> list[str]:
    """Every command of the work with its numbers, and what a second look said."""
    d = top(m) / str(m.raw().get("trace") or "none")
    if not d.is_dir():
        return []
    look = d / "second-look.md"
    from . import practices, settings, steps
    split = proof.without_the_whole(m, d, rows(d))
    doc = steps.evaluate(m) if flags.on("proof") else {}
    L = steps.table(doc) + practices.table(doc) + (settings.section(d) if flags.on("practices") else []) + proof.trust(m, d, split) + proof.section(d, split) + proof.six(m, d, split) + proof.account(d) if flags.on("proof") else []
    L += ["## Second look, by an agent that did not do the work", "", look.read_text(encoding="utf-8").strip(), ""] if look.is_file() else []
    all_ = rows(d)
    L += ["## What ran", "", *([f"The last 60 of {len(all_)} commands.", ""] if len(all_) > 60 else []), "| Version | Command | Took | Printed |", "| --- | --- | --- | --- |"]
    for r in all_[-60:]:
        nums = ", ".join(f"{k} {v['value']:.4g} {v.get('unit') or ''}".strip() for k, v in list((r.get("values") or {}).items())[:6]) or ", ".join(f"{k} {v['before']:.4g} to {v['after']:.4g} {v.get('unit') or ''}".strip() for k, v in list((r.get("pairs") or {}).items())[:6])
        took = f"{r['ms'] / 1000:.3g} s" if "ms" in r else ""
        L.append(f"| {r['version']}{'+' + str(r['changes']) if r['changes'] else ''} | `{proof.short(r['cmd'], 600)}`{' (changes the system)' if r.get('change') else ''} | {took} | {_cell(nums)} |")
    L += ["", "Each command in full, with the start and the end of what it printed, is in `" + f"{d / 'log.jsonl'}" + "`. `perfctl reproduce` lists the steps that do this work again, and with `--to <new folder>` writes them as a script."]
    return L + proof.beside(m, d) + [""]


def last_answer(m: Mission, session: str | None, text: str, transcript: str | None) -> None:
    """Claude answered once more after its record was closed: its last message and the steps that it names belong in the record too."""
    d = top(m) / str((m.raw() if m.exists() else {}).get("trace") or "none")
    if not flags.on("proof") or not text.strip() or not (d / "closed.json").exists() or (read_json(d / "begun.json") or {}).get("session") != session or likely(text.strip())[:proof.WHOLE] == read_json(d / "last-words.json"):
        return
    from . import report as whole, steps
    proof.at_the_end(m, d, transcript, text)
    steps.note_lines(d, [text])
    steps.write(m, session)
    (m.root / "reports" / "report.md").write_text(report(m) if m.tracing() else whole.build(m), encoding="utf-8")


def _once(d: Path, about: str) -> bool:
    done = read_json(d / "asked.json") or []
    if about in done:
        return False
    write_json(d / "asked.json", [*done, about])
    return True


def _run_and_stop(argv: list, cwd: Path) -> subprocess.CompletedProcess:
    """Run it with a limit. At the limit it is asked to end, so that it stops the program that it measures as well."""
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd)
    try:
        out, err = p.communicate(timeout=STOP_S)
    except subprocess.TimeoutExpired:
        p.terminate()
        try:
            p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
        raise
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


CALLS_A_COMPILER = re.compile(r"""["'](?:[^"'\s]*/)?(?:gcc|g\+\+|cc|c\+\+|clang(?:\+\+)?|nvcc|rustc|cargo|cmake|make|ninja|javac)(?:["']|\s+[-\w./$\{])""")


def _builds_itself(m: Mission, d: Path, cmd: str) -> bool:
    """Does the measured script compile the program before it runs it?"""
    at = snapshot.project(m) / ran_in(m, d, cmd)
    for t in re.sub(r"[\"']", " ", cmd).split():
        with contextlib.suppress(OSError, ValueError):
            p = at / t
            if p.is_file() and p.stat().st_size < 200_000:
                text = p.read_text()
                if any(COMPILES.match(x) for line in text.splitlines() for x in nudge._pieces(line)) if p.suffix in ("", ".sh", ".bash") else p.suffix in (".py", ".js", ".rb", ".pl") and CALLS_A_COMPILER.search(text):
                    return True
    return False


def _compare(m: Mission, d: Path, session: str | None, text: str) -> tuple[bool, str]:
    """(done, what it said): run the original and the changed versions in turn here and now, when the program is quick and one command measures it. Claude ran that command itself, so it is allowed."""
    cmd, _ = command(d)
    mine = [r.get("ms") or r["line_ms"] for r in rows(d) if r["key"] == cmd and (r.get("ms") or r.get("line_ms"))]
    compiled = any(snapshot.needs_build(f) for f in changed_here(d))
    if not cmd or not mine or not repeatable(d, cmd) or compiled and not built_by(m, d) and not _builds_itself(m, d, cmd) or heavycheck.classify(cmd):
        return False, ""
    if liveload.refusal(m, (nudge.watched(session) or {}).get("live"), cmd) or not livecheck.decide(cmd, m)["allow"]:
        return False, ""
    if (needs := _takes(d, cmd)) > FAST_ENOUGH_S:
        return False, f"it takes about {needs / 60:.0f} minutes, too long for the end of a turn"
    try:
        r = _run_and_stop([sys.executable, str(nudge.PERFCTL), "--perf-dir", str(m.root), "finish", *([said] if 0 < len(said := " ".join(re.split(r"(?<=[.!?])\s|\n", likely(text).strip())[0].split())) <= 200 and not said.startswith("-") else []), "--at-stop", "--run", cmd], m.root.parent)
    except (OSError, subprocess.TimeoutExpired):
        mended(m)
        return False, "it took too long"
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()


def _takes(d: Path, cmd: str) -> float:
    """Seconds that `finish` needs, about: ten runs of the original, and for each version seven of its own and three more of the one before it."""
    by: dict = {}
    for r in rows(d):
        if r["key"] == cmd and (r.get("ms") or r.get("line_ms")):
            by.setdefault(r["version"], []).append((r.get("ms") or r["line_ms"]) / 1000)
    some = statistics.median([x for v in by.values() for x in v])
    first, todo = statistics.median(by.get(0) or [some]), judged(d, cmd)
    each = [statistics.median(by.get(n) or [some]) for n in todo]
    return 10 * first + sum(7 * x + 3 * was for x, was in zip(each, [0, *each[:-1]]))


def only_modes(d: Path) -> list[str]:
    """The files that differ from the original in their permissions only, when nothing else does: the same program can have no gain, whatever two timings say."""
    a, b, mine = version(d, 0)["files"], version(d, versions(d))["files"], changed_here(d)
    return list(mine) if mine and all(f in a and f in b and a[f]["sha"] == b[f]["sha"] for f in mine) else []


def uneven(m: Mission) -> str | None:
    """One kept version, timed in turn twice: when the two gains are far apart, the machine was too uneven for the size."""
    led, times = [r for r in m.ledger() if r["verdict"] == "accept"], (m.raw().get("final_check") or {}).get("times_better")
    if len(led) != 1 or not times or not led[0].get("after") or not led[0].get("before"):
        return None
    of, moved = fields._size(abs(led[0]["after"] - ((m.raw().get("final_check") or {}).get("best") or led[0]["after"])), (m.raw().get("slo") or {}).get("outcome_metric") or "", (m.raw().get("slo") or {}).get("unit"))
    if of == "time" and moved < 0.05:  # that much a process start varies on a busy machine, whatever the ratio
        return None
    one_ = max(led[0]["before"], led[0]["after"]) / min(led[0]["before"], led[0]["after"])
    return f"the comparison of this version found {one_:.3g} times, and the last run in turn {times:.3g} times. The program's times are uneven here, so the size of the gain is not sure" if max(one_, times) > 1.5 * min(one_, times) else None


def _why_asked(d: Path) -> str:
    return read_json(d / "why-finish.json") or ""


def _reason(why: str) -> str:
    """The end of what the comparison said, or all of a refusal for a GPU that cannot be used: it begins with what was found and ends with the way out (D-044)."""
    at = max(why.rfind("this run does not count"), why.rfind("this machine failed the check"))
    return why[at:][:2500] if at >= 0 else why[-700:]


def _ask_to_finish(d: Path, why: str) -> str:
    cmd, _ = command(d)
    write_json(d / "why-finish.json", why)
    slow = bool(re.search(r"too long", why))
    cmd = cmd if cmd and not ACTS.search(cmd) else None
    return (f"aiperf: the program was changed ({', '.join(list(changed_here(d))[:4])}) and the gain is not proven yet." + (f" perfctl did not compare the versions by itself: {_reason(why)}." if slow else f" perfctl tried to compare the versions by itself: {_reason(why)}." if why else "")
            + " One command runs the original and the changed versions in turn, compares their answers and writes the report: "
            f"`python3 {nudge.PERFCTL} finish {shlex.quote('<what you changed and why it helps>')} --run {shlex.quote(cmd or '<the command to make faster>')} --output - --less none` "
            f"({'started in the background, and wait for its end before you answer' if slow else 'a long timeout, 600000 ms'}; `--output -` compares what it prints; name a file there only if this command itself writes its answer to it; --build \"<command>\" if it is compiled). `--less none` says that no work was skipped, shortened, sampled or stored; if some was, tell the user. "
            "If the user has to answer something first, or wants no comparison, say so and stop again; this comes once.")


WORK = {"req", "tok", "item", "image", "img", "sample", "step", "batch", "query", "call", "job", "run", "row", "frame"}  # what is served or done: no name of another number by itself
FROM_TO = re.compile(rf"(?:\bfrom\s+)?[*`~]*{ending.NUMBER}[*`]*\s*([A-Za-z\u00b5%]+(?:/[A-Za-z]+)?)?[*`]*\s*(?:\bdown\s+to\b|\bup\s+to\b|\bto\b|\u2192|-+>|=>)\s*[*`~]*{ending.NUMBER}[*`]*\s*([A-Za-z\u00b5%]+(?:/[A-Za-z]+)?)?")


def _never_printed(m: Mission, d: Path, text: str) -> str | None:
    """A before or after in Claude's message, about the user's number, that no command printed: "p95 went from 1,671 ms to 500 ms" when it is at 1,200."""
    slo = m.raw().get("slo") or {}
    metric, unit, all_ = slo.get("outcome_metric") or "", slo.get("unit"), rows(d)
    words = set(fields.tokens(metric.replace(".", "_"))) - fields.EMPTY - fields.ANY_NAME
    if not metric or not words or _program(d):
        return None  # a program is run again by perfctl, and Claude's own timings of it differ a little each time
    have = [fields._size(v["value"], k, v.get("unit"))[1] for r in all_ for k, v in (r.get("values") or {}).items() if k in (metric, slo.get("also"))]
    have += [fields._size(p[x], metric, unit)[1] for r in all_ if (p := _pair(r, metric, unit)) for x in (0, 1)]
    if not have:
        return None
    of = fields._size(1.0, metric, unit)[0]
    stated = [ending.number(x) for x in re.findall(ending.NUMBER, str(slo.get("user_wrote") or "") + " " + str(m.raw().get("goal_in_the_users_words") or ""))]
    for part in re.split(r"\n|;|(?<=[.!?])\s+|,\s+", text):
        table = [c.strip(" *`") for c in part.strip().strip("|").split("|")] if part.strip().startswith("|") else []
        if not words <= set(fields.tokens(table[0] if table else part)):
            continue
        unit_of = lambda u: u if u and fields.kind("", u) else ""  # noqa: E731  "from 8 to 64 and ..."
        ends = [(x[0], unit_of(x[1]) or unit_of(x[3]), x[2], unit_of(x[3]) or unit_of(x[1])) for x in FROM_TO.findall(part)]
        if table and not ends:
            cells = [c for c in (re.fullmatch(rf"[~]?{ending.NUMBER}\s*([A-Za-z\u00b5%]+(?:/[A-Za-z]+)?)?", t) for t in table[1:3]) if c]
            ends = [(cells[0][1], cells[0][2], cells[1][1], cells[1][2])] if len(cells) == 2 else []
        for a, u, b, w in ends:
            if any(x and fields.kind("", x) not in (of, None) for x in (u, w)) or not (u or w) and of is not None:
                continue  # a share or a rate of something else, or a setting
            for raw, x in ((a, u or w), (b, w or u)):
                size, known = fields._size(ending.number(raw), metric if not x else "", x or unit)[1], [fields._size(s, "", x or unit)[1] for s in stated]
                digits = 0.5 * 10 ** -len(raw.split(".")[1]) if "." in raw else 0.5
                slack = digits * (size / ending.number(raw) if ending.number(raw) else 1)
                if not any(abs(size - y) <= max(0.02 * abs(y), slack) for y in have + known):
                    return f"{raw} {x or ''}".strip()
    return None


def _claims_more(m: Mission, text: str, real: float | None) -> float | None:
    """The gain in Claude's message that is above the recorded one, about the same number. What it says about another number that was printed here is no claim about this one."""
    if not real or not ending.too_high(m, text, real):
        return None
    metric, d = (m.raw().get("slo") or {}).get("outcome_metric") or "", top(m) / str(m.raw().get("trace") or "none")
    words = lambda k: set(fields.tokens(k.replace(".", "_"))) - fields.EMPTY - fields.ANY_NAME  # noqa: E731
    mine, others, values = words(metric), set(), {}
    for r in rows(d) if d.is_dir() else []:
        for k, v in [*(r.get("values") or {}).items(), *(r.get("pairs") or {}).items()]:
            if k != metric and words(k) - mine - WORK and fields.kind(k, v.get("unit")):
                others.add(frozenset(words(k) - mine))
                values.setdefault(k, set()).update(x for x in (v.get("value"), v.get("before"), v.get("after")) if x is not None)

    def another(part: str) -> bool:
        has = set(fields.tokens(part))
        if mine and mine <= has:
            return False
        ends = [(ending.number(a), ending.number(b)) for a, _, b, _ in ending.FROM_TO.findall(part)]
        printed = lambda x, of: any(abs(x - y) <= 0.02 * abs(y) for y in of)  # noqa: E731
        return any(o <= has for o in others) or bool(ends) and all(any(printed(a, v) and printed(b, v) for v in values.values()) for a, b in ends)
    rest = "\n".join(p for p in re.split(r"\n|;|(?<=[.!?])\s+|,\s+", text) if not another(p))
    return ending.too_high(m, rest, real)


def _pass_on(m: Mission, text: str, why: str, missed: bool) -> tuple[str | None, str | None]:
    """After a comparison, with the flag `quiet`: a version that holds is told to the user in one line. Claude is sent back only when it has to know something that it could not see."""
    led, real = m.ledger(), ending.recorded(m)
    kept, high = bool(led) and led[-1]["verdict"] == "accept", _claims_more(m, text, real)
    if kept and not high and not missed and "Doubt" not in why:
        return None, f"AIPERF record: the original and the changed version ran in turn, {real:.3g} times better, the same answer. Report: {m.root / 'reports' / 'report.md'}"
    return ("aiperf ran the original and your versions in turn:\n" + why[:2500] + ("" if kept else "\nThe last version is out of the files again. A result file may still be the one that it wrote: run the program once more if the user needs it.") + ("\nThe user's target is not met." if missed else "")
            + (f"\nYour message says {high:.3g} times." if high else "") + "\nThe user has not seen this. Correct what you told them, or go on working; a new version is compared the same way."), None


def stop(m: Mission, session: str | None, text: str, again: bool, transcript: str | None = None) -> tuple[str | None, str | None]:
    """The end of a turn: (what Claude is sent back with, the line for the user). `again`: Claude was sent back already."""
    d = folder(m)
    mended(m)
    _look_or_say(m, d, None)
    kept = d / "answer-before-the-lines.json"
    if kept.exists():  # this turn only adds the lines that were asked for: the answer is the one before
        text = f"{read_json(kept) or ''}\n\n{text}"
        kept.unlink()
    lines_came = (d / "lines-asked.json").exists()  # this turn answers a question for lines, so the one for `finish` is still open
    (d / "lines-asked.json").unlink(missing_ok=True)
    ask = None
    if flags.on("proof"):
        from . import practices, steps
        proof.at_the_end(m, d, transcript, text)
        steps.note_lines(d, [t for k, t in proof.said(transcript, None, 0.3, (read_json(d / "begun.json") or {}).get("at")) or [] if k == "text"] + [text])
        if not _program(d):
            enter(m, session)
        worked = _program(d) or any(r.get("change") or r.get("values") or r.get("parts") for r in rows(d))
        had = steps.FIRST if (d / "why-asked.json").exists() else ()  # asked before the first change: once is enough
        names = [k for k in steps.lacking(m, steps.LAST, session) if not (k == "keep" and _program(d)) and k not in had] if worked and not again else []
        if worked and not again and flags.on("practices"):
            names += [k for k in practices.lacking(m, session, bool(names)) if not (k == "limit" and had)]
        if names and _once(d, "steps"):
            whole = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")  # a program that called Claude Code gets only the last message
            ask = ("aiperf: the record of this job still lacks steps that only you can tell. Write one line for each, true and specific to this job, also when it does not apply or could not be measured, with the reason: "
                   + steps.request(names, not practices.accelerated(d)) + ". ")
            lines_only = ask + ("Write your whole answer to the user again with these lines at its end." if whole else "The user has your answer already: reply with these lines only.")
            ask += "Put these lines at the end."
            if _program(d):
                write_json(d / "lines-asked.json", True)
                if not whole:
                    write_json(kept, text)
                return lines_only, None
    if modes := only_modes(d):
        put(m, d, 0)
        path = settle(m, session, text)
        return None, f"AIPERF record: only the permissions of {', '.join(modes[:4])} were changed. The program is the same, so nothing was timed, and they are as at the start again. Report: {path}"
    if _program(d):
        why = ""
        if flags.on("trace_loop") and (read_json(d / "begun.json") or {}).get("round", 1) <= MOST_ROUNDS and _once(d, f"compared {versions(d)}"):
            done, why = _compare(m, d, session, text)
            if done:
                slo, base, left = m.raw().get("slo") or {}, m.baseline() or {}, MOST_ROUNDS - (read_json(d / "begun.json") or {}).get("round", 1)
                missed = slo.get("target") is not None and not slo.get("nobody_named_a_number") and base.get("median", 0) > slo["target"]
                if flags.on("quiet"):
                    return _pass_on(m, text, why, missed)
                more = (("The target is not met yet. " if missed else "") + f"If a large part of the time is left that you can still make faster with the same answer, time the parts and take the largest now: the next version is "
                        f"compared the same way ({left} more time{'' if left == 1 else 's'}). Otherwise say what is left and why it stays." if left > 0 else "These were the last automatic comparisons for this request: finish with this result.")
                return ("aiperf ran the original and your versions in turn and closed the record. Tell the user these numbers, not your own:\n" + why[:3500]
                        + "\nNobody has said whether the new code still does all the work of the original. If it skips, shortens, samples or stores some, tell the user. " + more + (f"\n{check_call(m)}" if flags.on("checker") else "")), None
        may = not again or lines_came  # a comparison that code could run but that is too slow for this hook, or failed, is asked for before Claude's own runs have to do
        if may and why and _once(d, f"finish {versions(d)}"):
            return _ask_to_finish(d, why), None
        if not (flags.on("trace_loop") and as_printed(m, d, session, why or _why_asked(d))) and may and _once(d, f"finish {versions(d)}"):
            return _ask_to_finish(d, why), None
    real = gain(m)
    high = _claims_more(m, text, real)
    if high and not again and _once(d, "claim"):
        return (ask + "\n" if ask else "") + (f"aiperf: your message says {high:.3g} times better, and the numbers that the system printed say {real:.3g} times. Write your whole answer to the user again, with what you did and found, and with the recorded number, or name what the higher one is about."), None
    loose = _never_printed(m, d, text)
    now = course(m, session)
    if loose and now and not again and _once(d, "value"):
        name, unit = (m.raw().get("slo") or {}).get("outcome_metric"), (m.raw().get("slo") or {}).get("unit") or ""
        return (ask + "\n" if ask else "") + (f"aiperf: your message gives {loose} for {name}, and no command printed that. By what was printed it was {_num(now[0], unit)} at the start and is {_num(now[-1], unit)} now. "
                "Write your whole answer to the user again, with what you did and found, and with the printed numbers, or say where the other one comes from."), None
    if ask:
        if not whole:
            write_json(kept, text)
        return lines_only, None
    path = settle(m, session, text)
    led = m.ledger()
    if flags.on("checker") and led and _once(d, "checker"):
        return "aiperf: the record is closed. " + check_call(m), None
    judged_, all_ = len(led), len(list((m.root / "verdicts").glob("[0-9]*.json")))
    slo = m.raw().get("slo") or {}
    line = "AIPERF record: " + ("nothing was changed" if not all_ else f"{all_} change{'' if all_ == 1 else 's'}, {sum(r['verdict'] == 'accept' for r in led)} made it better"
                                + (f", {all_ - judged_} not judged" if all_ > judged_ else ""))
    line += (f"; {slo.get('outcome_metric')} is {real:.3g} times better than at the start, as {'its own runs' if (d / 'as-printed.json').exists() else 'the system'} printed it" if abs(real - 1) >= 0.02 else f"; {slo.get('outcome_metric')} is about as it was at the start") if real else ""
    line += f". The agent's message says {high:.3g} times; the recorded number counts" if high else ""
    line += f". The agent's message gives {loose} for it, which no command printed" if loose else ""
    line += f". Attention: {doubt}" if (doubt := perhaps_a_gpu_program(d)) else ""
    return None, line + f". Report: {path}"


def nearest(goal: str) -> str | None:
    """Guides whose words are near the goal. The user names a symptom, so these are only places to look."""
    near = [s["id"] for s in scenarios.candidates(goal)] if goal else []
    return (f"aiperf keeps the record of this work by itself. Guides near these words: {', '.join(near)}. When you have measured, read the one that fits what you saw: "
            f"`python3 {nudge.PERFCTL} scenario <id>` (without an id: the list).") if near else None


def check_call(m: Mission) -> str:
    """The call of an agent that did not do the work (flag `checker`)."""
    return (f"Before you tell the user the result, call the Agent tool once with subagent_type \"aiperf:specialist\" and prompt \"{CHECKER}: run `python3 {nudge.PERFCTL} --perf-dir {m.root.resolve()} review` and answer as it says.\" "
            "It did not do this work and reads only the record. Pass on what it doubts.")


REVIEW = """You did not do this work. Read only the record below: do not run the program, do not change anything, open a file only to settle a doubt.
Answer in at most 150 words. Name a fault only when you can point to the line that shows it; "no fault found" is a good answer. Look for:
1. A gain that the numbers do not show: too few runs, inside the spread, another command or another load before and after.
2. Work that is skipped, shortened, sampled or stored in the changed code, or an answer that was not compared.
3. A cause that the measurements contradict, or a larger one that they show and nobody took.
4. A change that did not help and seems to be still in place.
"""


def review(m: Mission) -> str:
    """What the checker reads: the finished report and the change itself."""
    path = m.root / "reports" / "report.md"
    L = [REVIEW, path.read_text(encoding="utf-8")[:12000] if path.is_file() else "There is no report yet."]
    d = top(m) / str(m.raw().get("trace") or "none")
    if versions(d):
        L += ["## The change", "", diff(d)[:12000]]
    return "\n".join(L)


def diff(d: Path) -> str:
    """The text of the change, original against last version."""
    import difflib
    old, new = version(d, 0)["files"], version(d, versions(d))["files"]

    def text(row):
        try:
            return (d / "objects" / row["sha"]).read_text(encoding="utf-8").splitlines() if row else []
        except (OSError, UnicodeDecodeError):
            return ["(not text)"]
    return likely("\n".join(x for f in changed_here(d) for x in difflib.unified_diff(text(old.get(f)), text(new.get(f)), f"original/{f}", f"changed/{f}", lineterm="", n=2)))


def second_look(m: Mission, answer: str) -> None:
    """Keep what the checker said beside the record, and in its report."""
    d = top(m) / str(m.raw().get("trace") or "none")
    if not d.is_dir() or not answer.strip():
        return
    (d / "second-look.md").write_text(likely(answer.strip())[:4000] + "\n", encoding="utf-8")
    from . import report as whole
    (m.root / "reports" / "report.md").write_text(whole.build(m), encoding="utf-8")
