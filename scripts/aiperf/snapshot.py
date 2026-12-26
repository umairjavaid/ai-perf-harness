"""Before and after copies of the project's files for each contract, so a rejected change is undone by the engine.

`.perf/snapshots/objects/<sha256>` holds file contents once each; `NNN-before.json` and `NNN-after.json` list path, hash
and mode. The before copy is taken when a contract is accepted (or at the first edit after it), the after copy when the
after run starts. A reject puts back only the paths that differ between the two and still look as the after copy left
them; anything edited since is reported, not overwritten. When the contract names its files (`change.files`), only those
move, and other files that changed meanwhile are listed. Whatever is replaced or removed is kept in `NNN-removed/`.

Files only. Kernel settings, containers, drivers and services are undone with the contract's `rollback` text.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

from .state import Mission, keep_out_of_git, now_iso, read_json, write_json

MAX_FILE = 10 * 2**20     # larger files are listed but not stored
MAX_FILES = 20000
MAX_TOTAL = 500 * 2**20
SKIP_DIRS = {".git", ".hg", ".perf", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache"}
BUILT_FROM = {".c", ".cc", ".cpp", ".cxx", ".cu", ".cuh", ".h", ".hpp", ".rs", ".go", ".java", ".pyx"}


# Results, inputs and notes. A new one may be the user's, so it is never moved away with a version that is not kept.
DATA = {".arrow", ".bin", ".csv", ".db", ".feather", ".gz", ".html", ".jpg", ".json", ".jsonl", ".log", ".md", ".npy", ".npz", ".out", ".parquet", ".pdf",
        ".pickle", ".pkl", ".png", ".prof", ".sqlite", ".svg", ".tsv", ".txt", ".zip"}
SETTINGS = ("requirements*.txt", "constraints*.txt", "CMakeLists.txt", "package*.json", "tsconfig*.json")


class Incomplete(Exception):
    pass


def project(m: Mission) -> Path:
    return m.root.resolve().parent


def store(m: Mission) -> Path:
    d = m.root / "snapshots"
    if not d.exists():
        (d / "objects").mkdir(parents=True)
        d.chmod(0o700)
        keep_out_of_git(m.root, "snapshots/", "outputs/")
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


def runnable(mode: int) -> bool:
    """May the owner run it? As in git, no other permission makes a file a changed one: those follow the umask of whoever wrote it."""
    return bool(mode & 0o100)


def changed(m: Mission, n: int, new: dict | None = None) -> dict:
    """{path: added|removed|modified} between the before copy and the after copy (or `new`)."""
    b, a = manifest(m, n, "before"), {"files": new} if new is not None else manifest(m, n, "after")
    if not b or not a:
        return {}
    skip, out = set(b.get("generated") or []), {}
    for f in sorted(set(b["files"]) | set(a["files"])):
        x, y = b["files"].get(f), a["files"].get(f)
        if f in skip or (x and y and x["sha"] == y["sha"] and runnable(x["mode"]) == runnable(y["mode"])):
            continue
        out[f] = "added" if not x else "removed" if not y else "modified"
    return out


def data_files(diff: dict, hows=("added",)) -> list[str]:
    return [f for f, how in diff.items() if how in hows and Path(f).suffix.lower() in DATA and not any(fnmatch.fnmatch(Path(f).name, s) for s in SETTINGS)]


def named(m: Mission, files: list[str]) -> set[str]:
    """Those of `files` whose name stands in a program file, or in the recipe."""
    todo, found, root = set(files), set(), project(m)
    if not todo:
        return found
    texts = [root / f for f in _listing(root, []) if Path(f).suffix.lower() not in DATA] + [m.root / "recipes" / "main.json"]
    for p in texts:
        try:
            text = p.read_text(errors="replace") if p.is_file() and p.stat().st_size < 2**20 else ""
        except OSError:
            continue
        found |= {f for f in todo - found if Path(f).name in text}
    return found


def strays(m: Mission, diff: dict) -> set[str]:
    """New or changed data files that nothing in the program names: a result of another run, or the user's own file. Alone they are no change to judge."""
    new = data_files(diff, ("added", "modified"))
    return set(new) - named(m, new)


def spare(m: Mission, n: int, files) -> list[str]:
    """Leave these files alone from now on: no comparison, swap or undo touches them."""
    doc = manifest(m, n, "before")
    if doc and files:
        write_json(store(m) / f"{n:03d}-before.json", dict(doc, generated=sorted({*files, *(doc.get("generated") or [])})))
    return sorted(files)


def declared(m: Mission, n: int) -> list[str] | None:
    """The files, folders or patterns the contract says its change edits, relative to the project. None if it does not say."""
    files = ((read_json(m.contract_path(n)) or {}).get("change") or {}).get("files")
    if not isinstance(files, list) or not files:
        return None
    root = project(m)
    return [os.path.relpath(root / f, root) for f in files if isinstance(f, str) and f.strip()]


def ours(m: Mission, n: int) -> tuple[list[str], list[str]]:
    """The changed paths that belong to the contract's change, and those it never named (someone else's work, or a forgotten file)."""
    names, diff = declared(m, n), list(changed(m, n))
    if names is None:
        return diff, []
    mine = [f for f in diff if any(d == "." or f == d or f.startswith(d + "/") or fnmatch.fnmatch(f, d) for d in names)]
    return mine, [f for f in diff if f not in mine]


def edited(m: Mission, n: int, side: str) -> list[str]:
    """Files of the change that no longer look as the `side` copy has them."""
    files = (manifest(m, n, side) or {}).get("files") or {}
    return [f for f in ours(m, n)[0] if _current(project(m) / f) != (files.get(f) or {}).get("sha")]


def _keep(m: Mission, n: int, f: str, p: Path) -> str:
    """Copy a file that is about to be replaced or removed; an earlier, different copy is never overwritten."""
    first = aside = store(m) / f"{n:03d}-removed" / f
    k = 1
    while aside.exists() and (not aside.is_file() or aside.read_bytes() != p.read_bytes()):
        k += 1
        aside = first.with_name(f"{first.name}.{k}")
    if not aside.exists():
        aside.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, aside)
    return os.path.relpath(aside, project(m))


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


def restore(m: Mission, n: int, to: str = "before", force: bool = False, everything: bool = False) -> dict:
    """Put the change's files into the `to` state. A file edited since the other state is left alone, or with force
    replaced after a copy of it is kept (`edits_kept`)."""
    b, a = manifest(m, n, "before"), manifest(m, n, "after")
    res: dict = {"restored": [], "moved_aside": [], "left_alone": [], "edits_kept": {}}
    if not b or not a:
        return dict(res, note=f"iteration {n} has no {'before' if not b else 'after'} snapshot")
    root = project(m)
    if b.get("project") != str(root):
        return dict(res, note=f"the snapshot was taken in {b.get('project')}, not here")
    target, other = (b, a) if to == "before" else (a, b)
    mine, others = ours(m, n)
    if others:
        res["not_declared"] = {"files": others, "why": "these changed while the contract was open, but change.files does not name them, so they "
                               "stay as they are. If one belongs to the change, put it back by hand: `perfctl snapshot restore --iteration "
                               f"{n} --all`"}
    for f in mine + (others if everything else []):
        p, want, had = root / f, target["files"].get(f), other["files"].get(f)
        if root not in p.parent.resolve().parents and p.parent.resolve() != root:
            res["left_alone"].append({"file": f, "why": "its folder now points outside the project"})
            continue
        if p.is_symlink() or p.is_dir():
            res["left_alone"].append({"file": f, "why": "it is now a link or a folder"})
            continue
        now = _current(p)
        if now == (want or {}).get("sha") and (not want or runnable(p.stat().st_mode) == runnable(want["mode"])):
            continue
        edit = now not in ((had or {}).get("sha"), (want or {}).get("sha"))
        if edit and not force:
            res["left_alone"].append({"file": f, "why": "it was edited after the snapshot"})
            continue
        if want and want["sha"].startswith("unstored:"):
            res["left_alone"].append({"file": f, "why": f"larger than {MAX_FILE // 2**20} MB, so no copy was kept"})
            continue
        try:
            if now is not None and (edit or not force or now.startswith("unstored:")):  # a swap may replace a file it stored itself without another copy
                kept = _keep(m, n, f, p)
                if edit:
                    res["edits_kept"][f] = kept
            if want:
                _put(m, p, want)
                res["restored"].append(f)
            else:
                p.unlink()
                res["moved_aside"].append(f)
            _forget_bytecode(p)
        except OSError as e:
            res["left_alone"].append({"file": f, "why": str(e)})
    if everything:
        res.pop("not_declared", None)
    if not res["edits_kept"]:
        del res["edits_kept"]
    if not force and res["restored"] + res["moved_aside"]:
        res["copies"] = os.path.relpath(store(m) / f"{n:03d}-removed", root)
    if any(Path(f).suffix in BUILT_FROM for f in res["restored"] + res["moved_aside"]):
        res["rebuild"] = "source of a compiled program was put back: rebuild it before the next run"
    return res


def versions(m: Mission) -> list[int]:
    """The light mission's judged versions that perfctl has a copy of."""
    return [int(p.stem) for p in sorted((m.root / "verdicts").glob("[0-9]*.json")) if manifest(m, int(p.stem), "before") and manifest(m, int(p.stem), "after")]


def place(m: Mission, target: dict, tag: int) -> dict:
    """Give every file that any version changed the content it has in `target`, a copy of the whole project's files.

    Files that no version changed are the user's own work and stay. Content that no version ever had is kept as a copy first (`edits_kept`)."""
    res: dict = {"restored": [], "moved_aside": [], "left_alone": [], "edits_kept": {}, "stay": []}
    root = project(m)
    if target.get("project") != str(root):
        return dict(res, left_alone=[{"file": "every file", "why": f"the copy was taken in {target.get('project')}, not here"}])
    known: dict[str, set] = {}
    done = versions(m)
    for k in done:
        for f in changed(m, k):
            known.setdefault(f, set())
    for k in done:
        for phase in ("before", "after"):
            files = manifest(m, k, phase)["files"]
            for f in known:
                known[f].add((files.get(f) or {}).get("sha"))
    for f in sorted(known):
        p, want = root / f, target["files"].get(f)
        if root not in p.parent.resolve().parents and p.parent.resolve() != root:
            res["left_alone"].append({"file": f, "why": "its folder now points outside the project"})
            continue
        if p.is_symlink() or p.is_dir():
            res["left_alone"].append({"file": f, "why": "it is now a link or a folder"})
            continue
        now = _current(p)
        if now == (want or {}).get("sha") and (not want or runnable(p.stat().st_mode) == runnable(want["mode"])):
            continue
        if not want and data_files({f: "added"}):
            res["stay"].append(f)
            continue
        if want and want["sha"].startswith("unstored:"):
            res["left_alone"].append({"file": f, "why": f"larger than {MAX_FILE // 2**20} MB, so no copy was kept"})
            continue
        try:
            if now is not None and (now not in known[f] or now.startswith("unstored:")):
                res["edits_kept"][f] = _keep(m, tag, f, p)
            if want:
                _put(m, p, want)
                res["restored"].append(f)
            else:
                p.unlink()
                res["moved_aside"].append(f)
            _forget_bytecode(p)
        except OSError as e:
            res["left_alone"].append({"file": f, "why": str(e)})
    if any(Path(f).suffix in BUILT_FROM for f in res["restored"] + res["moved_aside"]):
        res["rebuild"] = "source of a compiled program was put back: rebuild it before the next run"
    return res


def lost(m: Mission) -> dict:
    """{path: iteration} of accepted changes that are no longer in the project: the file is back to what it was before one.

    A file edited into something else since is not listed, and nothing is while a contract is open: then the files may differ.
    """
    mi = read_json(m.mission_path, {}) or {}
    if m.open_contracts() or mi.get("mode") == "light" and (m.status() not in ("done", "stopped") or mi.get("in_place")):
        return {}  # the files may change freely there, or the user chose a version after the end
    final, older = {}, {}
    for r in m.ledger():
        n = int(r["iteration"])
        b, a = manifest(m, n, "before"), manifest(m, n, "after")
        if r.get("verdict") != "accept" or not b or not a or b.get("project") != str(project(m)):
            continue
        for f in ours(m, n)[0]:
            older.setdefault(f, set()).add((b["files"].get(f) or {}).get("sha"))
            final[f] = (n, (a["files"].get(f) or {}).get("sha"))
    out = {}
    for f, (n, want) in final.items():
        now = _current(project(m) / f)
        if now != want and now in older[f]:
            out[f] = n
    return out


def reapply(m: Mission) -> dict:
    """Put accepted changes that were lost back, byte for byte as they were measured and accepted. Nothing else is touched."""
    res: dict = {"restored": [], "removed": [], "left_alone": []}
    for f, n in lost(m).items():
        p, want = project(m) / f, manifest(m, n, "after")["files"].get(f)
        try:
            if project(m) not in p.parent.resolve().parents and p.parent.resolve() != project(m):
                raise OSError("its folder now points outside the project")
            if want and want["sha"].startswith("unstored:"):
                raise OSError(f"larger than {MAX_FILE // 2**20} MB, so no copy was kept")
            if _current(p) is not None:
                _keep(m, n, f, p)
            if want:
                _put(m, p, want)
            else:
                p.unlink()
            res["restored" if want else "removed"].append(f)
            _forget_bytecode(p)
        except OSError as e:
            res["left_alone"].append({"file": f, "why": str(e)})
    if any(Path(f).suffix in BUILT_FROM for f in res["restored"] + res["removed"]):
        res["rebuild"] = "source of a compiled program was put back: rebuild it before the next run"
    return res


def lost_text(m: Mission) -> str | None:
    gone = lost(m)
    if not gone:
        return None
    return (f"the accepted change of iteration {', '.join(str(n) for n in sorted(set(gone.values())))} is not in the project any more "
            f"({', '.join(sorted(gone)[:5])} went back to the version before it): run `perfctl snapshot reapply`, which needs no contract")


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
