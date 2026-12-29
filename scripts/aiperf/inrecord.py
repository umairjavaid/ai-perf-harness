"""What perfctl's commands do while the record of /perf is open (D-040).

Most commands belong to missions with contracts, recipes and gates. In a session with /perf code keeps the record, so none of them may lead Claude there: a few work on a plain
command (`profile`, `where`, `time`, `measure`), the others say what to do instead."""
from __future__ import annotations

import re
import shlex

WORKS = ("profile", "where", "time", "measure")  # -- <command>
FINISH = "the comparison of the original with your version runs when your turn ends; to see it now: `{me} finish \"<what you changed>\" --run \"<command>\" --output <result file, or - for what it prints>`"
RUN = "run the command as you normally would, or `{me} measure -- <command>` for the median of several runs: the hooks write the numbers down"
OWN = "nothing here asks for one: work as you see fit, code writes down each command, its numbers and every version"
SAYS = {
    "init": "the record of /perf is open and holds this work already, so nothing has to be opened", "start": "the record of /perf is open and holds this work already, so nothing has to be opened",
    "check": FINISH, "try": FINISH, "verdict": FINISH, "capture-pair": FINISH, "mechanism": FINISH, "regressed": FINISH, "mode": OWN, "contract": OWN, "recipe": OWN, "escalate": OWN,
    "capture": RUN, "confirm": RUN, "regress": RUN, "sweep": RUN, "search": RUN, "preflight": "`{me} guard --memory-gb N --device gpu|cpu -- <command>` checks and limits a heavy job in one step",
    "breakdown": "`{me} profile -- <command>` or any profiler's own output is enough: the sizes of the parts are read from what it prints", "rank": "`{me} --json steps` has the measured parts in order, under `candidates`",
    "left": "`{me} --json steps` has the measured parts in order, under `candidates`", "stuck": "`{me} scenario` lists the guides, and each names the specialist that knows the field",
    "use": "take your last change back in the files yourself; `{me} reproduce --to <new folder>` writes every version, the original too. A version that is not better is taken out by the comparison at the end of the turn",
    "close": "the record closes by itself when your turn ends", "confirm-slo": "nothing has to be confirmed", "snapshot": "every version is kept; `{me} reproduce --to <new folder>` writes them",
}
REPLACE = "--replace-record"


def instead(argv: list[str], me: str) -> str | None:
    """What to print for a command that does not work inside the record, or None."""
    name = next((x for x in argv if not x.startswith("-")), None)
    if name not in SAYS or REPLACE in argv or name == "recipe" and "init" not in argv:
        return None
    more = f". Only if the user asked for the full team or for a mission of that kind: the same command with {REPLACE}, which ends this record" if name in ("init", "start") else ""
    return f"not needed here: {SAYS[name].format(me=me)}{more}"


def the_command(argv: list[str]) -> tuple[list[str], dict]:
    """(the command after --, the options before it) of `profile --device cpu -- python3 app.py`."""
    i = argv.index("--") if "--" in argv else len(argv)
    options = dict(re.findall(r"--(device|memory-gb|vram-gb|runs|timeout)[ =](\S+)", " ".join(argv[:i])))
    cmd = argv[i + 1:]
    return (shlex.split(cmd[0]) if len(cmd) == 1 and " " in cmd[0] else cmd), options


def profiled(cmd: list[str]) -> list[str] | None:
    """The same Python program under cProfile, which needs nothing installed. None for another kind of program."""
    if not cmd or not re.fullmatch(r"(?:pypy|python)[\d.]*", cmd[0].rsplit("/", 1)[-1]):
        return None
    i = 1
    while i < len(cmd) and cmd[i].startswith("-") and cmd[i] not in ("-m", "-c"):
        i += 2 if cmd[i] in ("-X", "-W") else 1
    return None if i >= len(cmd) or cmd[i] == "-c" else [*cmd[:i], "-m", "cProfile", "-s", "tottime", *cmd[i:]]


def elsewhere(shown: str) -> bool:
    """The profiled process spends most of its time waiting for another one, so its functions say nothing."""
    total = re.search(r"in ([\d.]+) seconds", shown)
    waits = sum(float(x) for x in re.findall(r"^\s*[\d/]+\s+([\d.]+)\s.*(?:waitpid|wait4|select\.(?:poll|select|epoll)|'poll' of|_thread\.lock|\.lock' objects)", shown, re.M))
    return bool(total) and waits > 0.5 * float(total.group(1)) > 0


def table(text: str, most: int = 25) -> str | None:
    """The largest rows of what cProfile printed."""
    lines = text.splitlines()
    at = next((i for i, x in enumerate(lines) if re.match(r"\s*ncalls\s+tottime", x)), None)
    if at is None:
        return None
    total = next((x.strip() for x in reversed(lines[:at]) if "function calls" in x), "")
    return "\n".join([total, lines[at], *[x for x in lines[at + 1:] if x.strip()][:most]])
