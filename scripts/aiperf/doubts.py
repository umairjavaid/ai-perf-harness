"""Reasons to doubt a gain that the timings alone would accept: work that moved, was stored or was dropped where the comparison does not look.

None of them proves anything, so none rejects a version. `perfctl check` judges such a version only with `--because "<why>"`, and the record, the
report and the user get to see the doubt together with that reason."""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

from . import snapshot, stats
from .state import read_json

SLOW_START = 1.5      # a first run this much longer than the later ones, when the original's was not
EVEN_START = 1.25
STORED_PART = 0.25    # of the saving that the first run must lack: less than that is a cold start, not a stored result
HALF = 0.5            # of a claimed saving that has to show in the whole run
SEEN = 0.05           # a claimed saving below this share of the whole run cannot be seen in it
LONGER = 1.1          # whole runs this much longer, while the printed metric says faster
LONGER_S = 0.1        # and at least this many seconds: the start-up time of a program varies by less
MOST_FILES, MOST_BYTES = 200_000, 200 * 2**20
STORED = {".arrow", ".bin", ".db", ".feather", ".joblib", ".npy", ".npz", ".parquet", ".pickle", ".pkl", ".pt", ".sqlite"}
AWAY = re.compile(r"/tmp\b|/var/|/dev/shm|~/|\.cache\b|expanduser|Path\.home\(|gettempdir|TMPDIR|XDG_|shelve|diskcache|joblib\.Memory")
CLOCK = re.compile(r"perf_counter|monotonic|time\.time\(|time_ns\(|clock_gettime|steady_clock|high_resolution_clock|\bdefault_timer\b|\btimeit\b|\.elapsed\(|Instant::now")
UNITS = {"s": 1.0, "sec": 1.0, "seconds": 1.0, "ms": 1e-3, "milliseconds": 1e-3, "us": 1e-6}


def written_since(root: Path, t: float, skip: set) -> dict:
    """{file: what is in it} of the project's files that were written after t, the recipe's own result file and Python's bytecode left out."""
    out: dict = {}
    seen = 0
    for top, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in snapshot.SKIP_DIRS]
        for f in files:
            seen += 1
            p = Path(top) / f
            try:
                st = p.lstat()
                if p.is_symlink() or p.suffix == ".pyc" or st.st_mtime < t or p in skip:
                    continue
                out[p.relative_to(root).as_posix()] = f"{st.st_size} bytes" if st.st_size > MOST_BYTES else hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                continue
        if seen > MOST_FILES:
            break
    return out


def stamps(root: Path, files) -> dict:
    """{file: when it was last written}, for those that are there."""
    return {f: (root / f).lstat().st_mtime_ns for f in files if os.path.lexists(root / f)}


def start_of(t: float | None = None) -> float:
    """File times come from a clock that may lag a little."""
    return (time.time() if t is None else t) - 0.05


def same_twice(first: dict, last: dict) -> dict:
    """What the original writes beside its result: `same` in each run, so a version can be compared by it, `differs`, which nobody compares, and `new_names`,
    the names without their numbers of files that every run calls something else, such as by the time of day."""
    return {"same": {f: x for f, x in last.items() if first.get(f) == x}, "differs": sorted(f for f, x in last.items() if f in first and first[f] != x),
            "new_names": sorted({unnumbered(f) for f in first if f not in last} & {unnumbered(f) for f in last if f not in first})}


def unnumbered(f: str) -> str:
    return re.sub(r"[0-9a-f]{8,}|[0-9]+", "#", f)


def earlier_files(root: Path) -> list[str]:
    """What the runs of versions so far wrote into the project."""
    out: set[str] = set()
    for p in (root / "runs").glob("*-after.json"):
        run = read_json(p) or {}
        out |= {*((run.get("wrote") or {}).get("same") or {}), *(run.get("left_by_earlier_runs") or [])}
    return sorted(out)


def lines_changed(m, n: int, files: dict) -> tuple[str, str]:
    """(lines added, lines removed) in the version's text files."""
    b, a = snapshot.manifest(m, n, "before"), snapshot.manifest(m, n, "after")
    added, removed = [], []
    for f in files:
        if snapshot.data_files({f: "added"}):
            continue
        old, new = (_text(m, (x["files"].get(f) or {}).get("sha")) if x else [] for x in (b, a))
        added += [x for x in new if x not in set(old)]
        removed += [x for x in old if x not in set(new)]
    return "\n".join(added), "\n".join(removed)


def _text(m, sha: str | None) -> list[str]:
    p = m.root / "snapshots" / "objects" / str(sha)
    return p.read_text(errors="replace").splitlines() if sha and p.is_file() else []


def _starts(run: dict) -> int:
    """`starts` of a run pooled from rounds is that of one round, and its seconds are those of all."""
    return (run.get("starts") or 0) * max(1, len(run.get("rounds") or []))


def per_start(run: dict) -> float | None:
    return run["wall_seconds"] / _starts(run) if run.get("wall_seconds") and _starts(run) else None


def find(original: dict, best: dict, after: dict, lower: bool = True, added: str = "", removed: str = "", new_data=(),
         asked: bool = False, whole: bool = False) -> list[str]:
    """The first three are run captures; `new_data` names data files that came with the version. `asked`: the command only asks another system
    for its number, so how long the command takes says nothing about the work. What was already so in the best version, and
    accepted with a reason, is not asked again."""
    says = []
    b, a = original["outcome"]["values"], after["outcome"]["values"]
    printed = after["outcome"].get("metric") != "wall_seconds"
    rest = lambda xs: stats.median(xs[1:])  # noqa: E731
    slow = lambda xs, k: len(xs) >= 3 and xs[0] >= k * rest(xs)  # noqa: E731
    lacks = lambda: a[0] - rest(a) >= STORED_PART * (stats.median(best["outcome"]["values"]) - rest(a))  # noqa: E731
    if lower and slow(a, SLOW_START) and lacks() and not slow(b, EVEN_START) and not slow(best["outcome"]["values"], EVEN_START):
        says.append(f"its first run took {a[0]:.3g} and the later ones {rest(a):.3g}: the later runs may take something that an earlier one stored")
    was, held, now = ((x.get("wrote") or {}).get("same") or {} for x in (original, best, after))
    was = {f: x for f, x in was.items() if held.get(f) == x} if best.get("wrote") else was
    gone = sorted(f for f in was if f not in now)
    other = sorted(f for f in was if f in now and now[f] != was[f])
    if gone:
        says.append(f"it no longer writes {', '.join(gone[:5])}, which every run of the original wrote")
    if other:
        says.append(f"{', '.join(other[:5])} came out differently, and the original wrote the same each time")
    known = {*was, *held, *((original.get("wrote") or {}).get("same") or {}), *((original.get("wrote") or {}).get("differs") or [])}
    left = sorted({f for f in now if f not in known} | {f for f in after.get("left_by_earlier_runs") or [] if f not in known and Path(f).name in added})
    usual = set((original.get("wrote") or {}).get("new_names") or [])  # the original leaves such files too
    left = [f for f in left if unnumbered(f) not in usual]
    if left and original.get("wrote"):
        says.append(f"its runs left new files behind ({', '.join(left[:5])}), and a later run may read them instead of doing the work")
    stored = sorted(f for f in new_data if Path(f).suffix.lower() in STORED and f not in left)
    if stored:
        says.append(f"it comes with new stored data ({', '.join(stored[:5])}), which may be a result worked out beforehand")
    away = sorted({x.group(0) for x in AWAY.finditer(added)} - {x.group(0) for x in AWAY.finditer(removed)})
    if away:
        says.append(f"the new code uses a place outside the project or a store ({', '.join(away[:3])}), where a result can stay from run to run")
    if printed:
        says += moved(best, after, lower, asked)
        x, y, wx, wy = *(stats.median(k["outcome"]["values"]) for k in (best, after)), per_start(best), per_start(after)
        shown = whole and lower and min(x, y) > 0 and wx and wy and wx / wy - 1 >= 0.5 * (x / y - 1)  # `whole`, a record that code kept: the whole run became faster as well
        if not shown and (CLOCK.search(added) or CLOCK.search(removed)):
            says.append("it changes the lines that take the time, so the two versions may not measure the same work")
    return says


def moved(best: dict, after: dict, lower: bool = True, asked: bool = False) -> list[str]:
    """The program prints its own time. Does the saving show in the time of the whole run? Also asked of runs in turn, which can show a gain that
    the separate runs did not."""
    if asked or after["outcome"].get("metric") == "wall_seconds":
        return []
    b, a = (stats.median(x["outcome"]["values"]) for x in (best, after))
    wb, wa = per_start(best), per_start(after)
    if not wb or not wa:
        return []
    unit = UNITS.get(str(after["outcome"].get("unit") or "").lower())
    name = after["outcome"].get("metric")
    per = len(after["outcome"]["values"]) / _starts(after)
    if unit and lower:
        claimed = (b - a) * unit * per
        if claimed >= SEEN * wb and wb - wa < HALF * claimed:
            return [f"{name} went down by {claimed:.3g} s a run, but the whole run only by {max(0.0, wb - wa):.3g} s ({wb:.3g} to {wa:.3g}): the work may have moved out of the "
                    "timed part"]
    elif wa > max(LONGER * wb, wb + LONGER_S):
        return [f"{name} improved, but the whole run got longer ({wb:.3g} to {wa:.3g} s): the work may have moved out of the timed part"]
    return []
