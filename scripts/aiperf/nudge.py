"""After /perf, a hook watches the commands and says once in a while what the record still lacks. It reminds and never refuses.

Real sessions read /perf and then worked with the system's own commands from start to end, without a mission and so without a record. Text
that is read once does not change that; the exact next command beside a result may."""
from __future__ import annotations

import hashlib
import os
import re
import shlex
from pathlib import Path

from . import light, livecheck
from .state import Mission, read_json, write_json

PERFCTL = Path(__file__).resolve().parents[1] / "perfctl.py"
AT = (1, 2, 4, 8)  # after which of the commands in a row that perfctl did not see
CALLED = re.compile(r"^/(aiperf:)?perf(?![\w-])")


def _store(session: str) -> Path:
    base = Path(os.environ.get("AIPERF_MEMORY_DIR") or Path.home() / ".aiperf")
    return base / "pending" / f"perf-{hashlib.sha256(session.encode()).hexdigest()[:16]}.json"


def called(prompt: str) -> bool:
    return bool(CALLED.match(prompt.lstrip()))


def watch(session: str | None) -> None:
    """/perf was called in this session."""
    if session:
        try:
            _store(session).parent.mkdir(parents=True, exist_ok=True)
            write_json(_store(session), {"alone": 0})
        except OSError:
            pass


def after(m: Mission, session: str | None, cmd: str) -> str | None:
    """What to say beside the result of this command, or None."""
    f = _store(session or "")
    seen = read_json(f) if session and f.is_file() else None
    if seen is None or livecheck.only_reads(cmd):
        return None
    if "perfctl" in cmd:
        write_json(f, {"alone": 0})
        return None
    n = seen["alone"] + 1
    write_json(f, {"alone": n})
    mi = m.mission() if m.exists() else {}
    if mi.get("status") in (None, "done", "stopped"):
        return opening() if n in AT else None
    if not light.on(m):
        return None
    if not m.baseline():
        return f"aiperf: the mission is open and nothing is measured yet. {light.advise(m)['why']}" if n in AT else None
    if not light.in_system(m):
        return None
    named = mi.get("changes_with")
    if named and _same_start(cmd, named) or not named and n in AT:
        part = (light.next_open(m) or {}).get("name") or "<part>"
        return (f"aiperf: {'that changed the system' if named else 'if that changed the system'}, and no version is on record for it. Before anything else: `python3 {PERFCTL} check "
                f"\"<what you changed and why it helps>\" --part \"{part}\" --less none`. A before and after that the system prints itself is not in the record")
    return None


def _same_start(cmd: str, named: str) -> bool:
    """Does one of the commands in this line begin with the words of the named one?"""
    want = shlex.split(named)
    return any(s["tokens"][:len(want)] == want for s in livecheck.segments(cmd))


def opening() -> str:
    p = f"python3 {PERFCTL} start"
    return ("aiperf: no mission is open, so nothing of this work is measured, compared or on record. If the user wants something faster, leaner or cheaper, open it with your next "
            "command, also when you already see the cause; it prints the guide that fits. One of:\n"
            f"- the program is in this folder: `{p} \"<goal>\" --run \"<command>\" --output <result file, or - for what it prints> --keep \"<work that must stay>\"`\n"
            f"- a system reached only through commands: `{p} \"<goal>\" --system --run \"<command that prints the number as JSON lines>\" --metric <its field> --guard <another field>=min:<limit> "
            "--changes-with \"<first words of the command that changes the system>\" --keep \"<work that must stay>\"` (run that command once first if you do not know its fields)")
