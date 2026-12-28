"""One measurement at a time: two timings that run together make each other slower, and neither says so.

Locks are files outside any project, so missions of different projects, sessions and users see each other:
  a CPU measurement      takes the whole machine
  a GPU or TPU one       shares the machine with other device measurements, and takes its own devices (all of them, unless CUDA_VISIBLE_DEVICES names them)
  a remote or cluster one takes its target only
  a build by perfctl     takes the whole machine: it uses every processor
Editing, checking and `perfctl guard` (servers, downloads) take no lock. The system drops a lock when its process ends, also after a kill,
so there is no stale lock to clean up. This is an agreement between perfctl commands, not a limit on other programs: their load is measured and noted.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import sys
import tempfile
import time
from pathlib import Path

from .state import now_iso

LONGEST_WAIT_S = 120  # a command has to end within one Bash call, and the run itself still has to fit


class Busy(SystemExit):
    """No exclusive window. As a SystemExit it ends the command with its message, unless a caller has something to keep."""


def folder() -> Path:
    """Where the locks are: one folder for all users and sessions of this machine. A sandbox that shares it sees the same locks."""
    if os.environ.get("AIPERF_LOCK_DIR"):
        d = Path(os.environ["AIPERF_LOCK_DIR"])
        d.mkdir(parents=True, exist_ok=True)  # without the folder nothing would keep two timings apart
        return d
    top = Path("/tmp") if os.name == "posix" and os.path.isdir("/tmp") else Path(tempfile.gettempdir())  # not TMPDIR: sessions may differ in it
    d = top / "aiperf-locks"
    try:
        d.mkdir()
        d.chmod(0o1777)  # like /tmp: everyone may add a lock, nobody may remove another user's
    except FileExistsError:
        if d.is_symlink() or not d.is_dir():
            raise OSError(f"{d} is not a folder") from None
    return d


def needs(device: str | None, platform: str | None, env: dict, target: str = "") -> list[tuple[str, bool]]:
    """The locks a measurement takes, as (name, exclusive)."""
    if platform in ("cluster", "edge-remote"):
        return [(f"{platform}-{hashlib.sha256(target.encode()).hexdigest()[:12]}", True)]
    if device not in ("gpu", "tpu"):
        return [("machine", True)]
    ids = [x.strip() for x in str(env.get("CUDA_VISIBLE_DEVICES") or "").split(",")] if device == "gpu" else []
    if ids and all(x.isdigit() for x in ids):
        return [("machine", False), ("gpus", False)] + [(f"gpu-{int(x)}", True) for x in sorted(set(ids), key=int)]
    return [("machine", False), (f"{device}s", True)]


def _open(path: Path) -> int:
    """Read and write if the file is ours, read only (enough for a lock) if another user made it. Never through a link."""
    keep_off = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    for flags in (os.O_RDWR, os.O_RDONLY, os.O_RDWR | os.O_CREAT | os.O_EXCL, os.O_RDONLY):  # the last one: someone made it just now
        try:
            return os.open(path, flags | keep_off, 0o644)
        except (FileNotFoundError, FileExistsError, PermissionError) as e:
            last = e
    raise last


def _try(names: list[tuple[str, bool]], who: str) -> tuple[list[int], str | None]:
    """All locks or none, so two commands cannot wait for each other. Returns the open files, or who is in the way."""
    import fcntl
    held: list[int] = []
    try:
        where = folder()
        for name, mine in names:
            fd = _open(where / f"{name}.lock")
            held.append(fd)
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX if mine else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            except BlockingIOError:
                text = os.pread(fd, 300, 0).decode("utf-8", "replace").strip()
                _close(held)
                return [], text or "a measurement of another user"
            with contextlib.suppress(OSError):  # another user's file cannot be written
                os.ftruncate(fd, 0)
                os.pwrite(fd, who.encode(), 0)
    except OSError:
        _close(held)
        raise
    return held, None


def _close(fds: list[int]) -> None:
    for fd in fds:
        os.close(fd)


@contextlib.contextmanager
def alone(names: list[tuple[str, bool]], what: str, wait_s: float):
    """Hold the machine or the devices for one measurement. Yields what the run records about it."""
    who = f"{what} (process {os.getpid()}, since {now_iso()})"
    note = {"exclusive": True, "locks": [n for n, _ in names]}
    fds: list[int] = []
    try:
        import fcntl  # noqa: F401
        t0, told = time.monotonic(), False
        while True:
            fds, other = _try(names, who)
            if other is None:
                break
            waited = time.monotonic() - t0
            if waited >= wait_s:
                raise Busy(f"perfctl: not measured: {other} is measuring on the same {'machine' if names[0] == ('machine', True) else 'hardware'}, and two "
                           f"measurements at once would slow each other down. Waited {waited:.0f} s. Do work that needs no timing, then run the same "
                           "command again. Never stop a process that you did not start")
            if not told and waited > 1:
                told = True
                print(f"perfctl: waiting for {other} to finish measuring", file=sys.stderr, flush=True)
            time.sleep(0.2)
        if told:
            note["waited_s"] = round(time.monotonic() - t0, 1)
    except (ImportError, OSError) as e:  # Windows, or no usable folder: measure, and say that nothing kept others out
        note = {"exclusive": False, "why": f"no lock was possible: {e}"}
        print(f"perfctl: warning: {note['why']}. Make sure that nothing else is measured at the same time", file=sys.stderr)
    try:
        yield note
    finally:
        _close(fds)


def _busy_s() -> float | None:
    """Seconds of work by all CPUs of this machine since it started."""
    try:
        f = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:]]
        return (f[0] + f[1] + f[2] + f[5] + f[6]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def _own_s() -> float:
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


def load() -> tuple:
    return time.monotonic(), _busy_s(), _own_s()


def others(since: tuple) -> float | None:
    """CPUs that were kept busy by programs that this command did not start, on average since then. None where it cannot be told."""
    now = load()
    took = now[0] - since[0]
    if since[1] is None or now[1] is None or took < 0.5:  # too short for the system's counters
        return None
    return round(max(0.0, (now[1] - since[1]) - (now[2] - since[2])) / took, 2)


def disturbed(runs: dict) -> list[str]:
    """What may have slowed a run down, by the name of the run: no lock was possible, or other programs were busy."""
    out = []
    for name, run in runs.items():
        note = run.get("machine") or {}
        if note.get("exclusive") is False:
            out.append(f"{name} run: another measurement may have run at the same time ({note.get('why', 'no lock was possible')})")
        busy = crowded(note)
        if busy:
            out.append(f"{name} run: {busy}")
    return out


def crowded(note: dict | None) -> str | None:
    """Why a run may be slower than the program is, or None."""
    n = (note or {}).get("other_cpus")
    if n is None or n < max(1.0, 0.1 * (os.cpu_count() or 1)):
        return None
    return (f"other programs kept {n:g} CPUs busy during the run (containers and servers that it talks to count here too). If they are not part of "
            "what is measured, the times are too long and uneven")
