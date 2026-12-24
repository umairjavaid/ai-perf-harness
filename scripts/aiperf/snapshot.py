"""Before and after copies of the project's files for each contract, so a rejected change is undone by the engine.

`.perf/snapshots/objects/<sha256>` holds file contents once each; `NNN-before.json` and `NNN-after.json` list path, hash
and mode. The before copy is taken when a contract is accepted (or at the first edit after it), the after copy when the
after run starts. A reject puts back only the paths that differ between the two and still look as the after copy left
them; anything edited since is reported, not overwritten, and new files are moved aside, never deleted.

Files only. Kernel settings, containers, drivers and services are undone with the contract's `rollback` text.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

from .state import Mission, now_iso, read_json, write_json

MAX_FILE = 10 * 2**20     # larger files are listed but not stored
MAX_FILES = 20000
MAX_TOTAL = 500 * 2**20
SKIP_DIRS = {".git", ".hg", ".perf", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache"}
BUILT_FROM = {".c", ".cc", ".cpp", ".cxx", ".cu", ".cuh", ".h", ".hpp", ".rs", ".go", ".java", ".pyx"}


class Incomplete(Exception):
    pass


def project(m: Mission) -> Path:
    return m.root.resolve().parent


def store(m: Mission) -> Path:
    d = m.root / "snapshots"
    if not d.exists():
        (d / "objects").mkdir(parents=True)
        d.chmod(0o700)
        for name in ("snapshots/", "outputs/"):  # missions made before these folders existed
            gi = m.root / ".gitignore"
            text = gi.read_text() if gi.exists() else ""
            if name not in text.splitlines():
                gi.write_text(text + ("" if not text or text.endswith("\n") else "\n") + name + "\n")
    return d


def manifest(m: Mission, n: int, phase: str) -> dict | None:
    return read_json(m.root / "snapshots" / f"{n:03d}-{phase}.json")


def _listing(root: Path, extra: list[str]) -> list[str]:
    found: set[str] = set()
    try:
        r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=root, capture_output=True, timeout=30)
        git = r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        git = False
    if git:
        found = {f for f in r.stdout.decode(errors="surrogateescape").split("\0") if f}
    else:
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            found |= {os.path.relpath(os.path.join(d, f), root) for f in files}
            if len(found) > MAX_FILES:
                break
    for f in extra:  # a contract may name a file git ignores, such as .env
        p = (root / f).resolve()
        if p.is_file() and root in p.parents:
            found.add(p.relative_to(root).as_posix())
    return sorted(f for f in found if not SKIP_DIRS & set(Path(f).parts[:-1]))


def scan(m: Mission, n: int, keep: bool = True, deadline_s: float | None = None) -> dict:
    """{path: {sha, size, mode, stamp}} for the project now; with keep, contents go into the store."""
    root, objects = project(m), store(m) / "objects"
    c = read_json(m.contract_path(n)) or {}
    extra = [f for f in (c.get("change") or {}).get("files") or [] if isinstance(f, str)]
    names = _listing(root, extra)
    if len(names) > MAX_FILES:
        raise Incomplete(f"the project holds more than {MAX_FILES} files")
    known = {}
    for phase in ("before", "after"):
        known.update((manifest(m, n, phase) or {}).get("files") or {})
    files, total, t0 = {}, 0, time.time()
    for f in names:
        p = root / f
        if p.is_symlink() or not p.is_file():
            continue
        st = p.stat()
        stamp = [st.st_size, st.st_mtime_ns, st.st_ctime_ns]
        row = {"size": st.st_size, "mode": st.st_mode & 0o777, "stamp": stamp}
        old = known.get(f)
        if st.st_size > MAX_FILE:
            row["sha"] = f"unstored:{st.st_size}:{st.st_mtime_ns}"
        elif old and old["stamp"] == stamp and (objects / old["sha"]).exists():
            row["sha"] = old["sha"]
        else:
            data = p.read_bytes()
            row["sha"] = hashlib.sha256(data).hexdigest()
            if keep and not (objects / row["sha"]).exists():
                tmp = objects / f".{os.getpid()}.tmp"
                tmp.write_bytes(data)
                tmp.replace(objects / row["sha"])
        if st.st_size <= MAX_FILE:
            total += st.st_size
        if total > MAX_TOTAL:
            raise Incomplete(f"the project's files add up to more than {MAX_TOTAL // 2**20} MB")
        if deadline_s and time.time() - t0 > deadline_s:
            raise Incomplete("reading the project took too long")
        files[f] = row
    return files


def take(m: Mission, n: int, phase: str, deadline_s: float | None = None) -> dict:
    files = scan(m, n, deadline_s=deadline_s)
    doc = {"iteration": n, "phase": phase, "at": now_iso(), "project": str(project(m)), "files": files}
    old = manifest(m, n, phase) or {}
    if old.get("generated"):
        doc["generated"] = old["generated"]
    write_json(store(m) / f"{n:03d}-{phase}.json", doc)
    return doc


def ensure_before(m: Mission, n: int | None = None, deadline_s: float | None = None) -> str | None:
    """Take the before copy of every open contract (or of n) that has none yet. Returns a warning, never raises."""
    for i in [n] if n is not None else m.open_contracts():
        if (m.root / "snapshots" / f"{i:03d}-before.json").exists():
            continue
        try:
            take(m, i, "before", deadline_s)
        except (Incomplete, OSError) as e:
            return f"no snapshot for iteration {i}: {e}. A reject will not be undone automatically, so keep your own copy (a git commit)"
    return None


def note_generated(m: Mission, n: int, start: dict) -> None:
    """Files that appeared or changed while a benchmark ran are its output, not part of the change."""
    doc = manifest(m, n, "before")
    if not doc:
        return
    now = scan(m, n, keep=False)
    made = {f for f in set(now) | set(start) if (now.get(f) or {}).get("sha") != (start.get(f) or {}).get("sha")}
    if made:
        doc["generated"] = sorted(made | set(doc.get("generated") or []))
        write_json(store(m) / f"{n:03d}-before.json", doc)


def changed(m: Mission, n: int, new: dict | None = None) -> dict:
    """{path: added|removed|modified} between the before copy and the after copy (or `new`)."""
    b, a = manifest(m, n, "before"), {"files": new} if new is not None else manifest(m, n, "after")
    if not b or not a:
        return {}
    skip, out = set(b.get("generated") or []), {}
    for f in sorted(set(b["files"]) | set(a["files"])):
        x, y = b["files"].get(f), a["files"].get(f)
        if f in skip or (x and y and (x["sha"], x["mode"]) == (y["sha"], y["mode"])):
            continue
        out[f] = "added" if not x else "removed" if not y else "modified"
    return out


def _current(p: Path) -> str | None:
    if p.is_symlink() or not p.is_file():
        return None
    st = p.stat()
    return f"unstored:{st.st_size}:{st.st_mtime_ns}" if st.st_size > MAX_FILE else hashlib.sha256(p.read_bytes()).hexdigest()


def _put(m: Mission, p: Path, row: dict) -> None:
    data = (m.root / "snapshots" / "objects" / row["sha"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != row["sha"]:
        raise OSError("the stored copy is damaged")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.aiperf")
    tmp.write_bytes(data)
    tmp.chmod(row["mode"])
    tmp.replace(p)


def _forget_bytecode(p: Path) -> None:
    if p.suffix == ".py":  # Python compares whole seconds and size, so a quick swap could run the old bytecode
        for pyc in (p.parent / "__pycache__").glob(f"{p.stem}.*.pyc"):
            pyc.unlink(missing_ok=True)


def restore(m: Mission, n: int, to: str = "before", force: bool = False) -> dict:
    """Put the change's files into the `to` state. Without force, a file edited since the other state is left alone."""
    b, a = manifest(m, n, "before"), manifest(m, n, "after")
    res: dict = {"restored": [], "moved_aside": [], "left_alone": []}
    if not b or not a:
        return dict(res, note=f"iteration {n} has no {'before' if not b else 'after'} snapshot")
    root = project(m)
    if b.get("project") != str(root):
        return dict(res, note=f"the snapshot was taken in {b.get('project')}, not here")
    target, other = (b, a) if to == "before" else (a, b)
    for f in changed(m, n):
        p, want, had = root / f, target["files"].get(f), other["files"].get(f)
        if root not in p.parent.resolve().parents and p.parent.resolve() != root:
            res["left_alone"].append({"file": f, "why": "its folder now points outside the project"})
            continue
        now = _current(p)
        if now == (want or {}).get("sha") and (not want or p.stat().st_mode & 0o777 == want["mode"]):
            continue
        if not force and now not in ((had or {}).get("sha"), (want or {}).get("sha")):
            res["left_alone"].append({"file": f, "why": "it was edited after the snapshot"})
            continue
        if want and want["sha"].startswith("unstored:"):
            res["left_alone"].append({"file": f, "why": f"larger than {MAX_FILE // 2**20} MB, so no copy was kept"})
            continue
        try:
            if want:
                _put(m, p, want)
                res["restored"].append(f)
            else:
                aside = store(m) / f"{n:03d}-removed" / f
                aside.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(aside))
                res["moved_aside"].append(f)
            _forget_bytecode(p)
        except OSError as e:
            res["left_alone"].append({"file": f, "why": str(e)})
    if any(Path(f).suffix in BUILT_FROM for f in res["restored"] + res["moved_aside"]):
        res["rebuild"] = "source of a compiled program was put back: rebuild it before the next run"
    return res


# A pair capture swaps the files back and forth. The marker says a run died while the before files were in place.

def swap_marker(m: Mission) -> Path:
    return m.root / "snapshots" / "swapped.json"


def swapped(m: Mission) -> int | None:
    return (read_json(swap_marker(m)) or {}).get("iteration")


def swap(m: Mission, n: int, to: str) -> dict:
    if to == "before":
        write_json(swap_marker(m), {"iteration": n, "at": now_iso()})
    res = restore(m, n, to, force=True)
    if not res["left_alone"] and to == "after":
        swap_marker(m).unlink(missing_ok=True)
    return res


def render(m: Mission, n: int | None = None) -> list[dict]:
    rows = []
    for p in sorted((m.root / "snapshots").glob("[0-9]*-before.json")):
        i = int(p.name.split("-")[0])
        if n in (None, i):
            rows.append({"iteration": i, "taken": (read_json(p) or {}).get("at"), "files": len((read_json(p) or {}).get("files") or {}),
                         "after": bool(manifest(m, i, "after")), "changed": changed(m, i)})
    return rows
