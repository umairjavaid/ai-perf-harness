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
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import redact
from .state import MISSION_NOTE, Mission, append_jsonl, keep_out_of_git, now_iso, read_json, read_jsonl, write_json

MAX_FILE = 10 * 2**20     # larger files are listed but not stored
MAX_FILES = 20000
MAX_TOTAL = 500 * 2**20
MAX_SUBMODULE_FILES, MAX_SUBMODULES = 2000, 50 * 2**20
MAX_WATCHED = 50000       # files without a copy whose size and time are noted, so that a change can at least be named
MAX_FOLDER_FILES, MAX_FOLDER = 100, 20 * 2**20  # how much of a folder that git ignores is copied before a command changes it
SKIP_DIRS = {".git", ".hg", ".perf", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache"}
BUILT_FROM = {".c", ".cc", ".cpp", ".cxx", ".cu", ".cuh", ".h", ".hpp", ".rs", ".go", ".java", ".pyx"}


# Results, inputs and notes. A new one may be the user's, so it is never moved away with a version that is not kept.
DATA = {".arrow", ".bin", ".csv", ".db", ".feather", ".gz", ".html", ".jpg", ".json", ".jsonl", ".log", ".md", ".npy", ".npz", ".out", ".parquet", ".pdf",
        ".pickle", ".pkl", ".png", ".prof", ".sqlite", ".svg", ".tsv", ".txt", ".zip"}
SETTINGS = ("requirements*.txt", "constraints*.txt", "CMakeLists.txt", "package*.json", "tsconfig*.json")

BUILD_FILES = ("CMakeLists.txt", "CMakeCache.txt", "*.cmake", "Makefile", "makefile", "GNUmakefile", "*.mk", "meson.build", "Cargo.toml", "build.rs", "setup.py")


def needs_build(f: str) -> bool:
    """Does a change of this file show only after the program is built again?"""
    return Path(f).suffix in BUILT_FROM or any(Path(f).match(x) for x in BUILD_FILES)


class Incomplete(Exception):
    pass


def _most(root: Path, names, size=lambda f: 1) -> str:
    """Which folder makes the project too large to copy, and the way out."""
    sums: dict[str, int] = {}
    for f in names:
        top = f.split("/")[0] + "/" if "/" in f else "the project's own folder"
        sums[top] = sums.get(top, 0) + size(f)
    out = "add it to .gitignore if it holds no part of the program" if (root / ".git").exists() else "move it out of the project if it holds no part of the program"
    return f"most of it is in {max(sums, key=sums.get)}: {out}, then run the same command again" if sums else ""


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


def _ignored_code(root: Path) -> list[str]:
    """Code and settings files that git ignores one by one, such as local_settings.py or settings.local.json. Ignored folders are not opened, and files with secrets stay out."""
    from .shellwrite import CODE_NAMES, CODE_SUFFIXES
    try:
        r = subprocess.run(["git", "ls-files", "-oi", "--exclude-standard", "--directory", "-z"], cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return []
    names = [f for f in r.stdout.decode(errors="surrogateescape").split("\0") if f and not f.endswith("/")] if r.returncode == 0 else []
    return [f for f in names if (Path(f).suffix in CODE_SUFFIXES | {".json", ".yaml", ".yml"} or CODE_NAMES.match(Path(f).name)) and (root / f).is_file()
            and (root / f).stat().st_size <= MAX_FILE and not redact.secret_file(root / f)]


def _submodules(root: Path, depth: int = 3) -> set[str]:
    """The files that git lists in each submodule, asked there one by one."""
    def ask(where: Path, *args) -> list[str]:
        try:
            r = subprocess.run(["git", "ls-files", *args, "-z"], cwd=where, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return []
        return [x for x in r.stdout.decode(errors="surrogateescape").split("\0") if x] if r.returncode == 0 else []

    found: set[str] = set()
    for sub in [x.split("\t", 1)[1] for x in ask(root, "-s") if x.startswith("160000 ")]:
        if (root / sub / ".git").exists():  # else it was never fetched, and git would answer for the project around it
            found |= {f"{sub}/{x}" for x in ask(root / sub, "-co", "--exclude-standard") if not (root / sub / x).is_dir()}
            found |= {f"{sub}/{x}" for x in _submodules(root / sub, depth - 1)} if depth else set()
    return found


def _inside(d: Path, root: Path) -> set[str]:
    found: set[str] = set()
    for top, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        found |= {(Path(top) / f).relative_to(root).as_posix() for f in files if not redact.secret_file(Path(top) / f)}
        if len(found) > MAX_FILES:
            break
    return found


def _hidden_program(m: Mission) -> list[str]:
    """Folders that the measured command names and git does not list: the program itself is in there, so they are copied like the rest."""
    root, listed = project(m), None
    recipe = read_json(m.root / "recipes" / "main.json") or {}
    out = set()
    for word in re.split(r"[\s;&|()'\"=]+", " ".join(map(str, [recipe.get("cwd") or "", *(recipe.get("command") or [])]))):
        p = (root / word).resolve() if word else root
        d = p if p.is_dir() else p.parent
        if root not in d.parents or not p.exists() or m.root.resolve() in (d, *d.parents) or SKIP_DIRS & set(d.relative_to(root).parts):
            continue
        listed = _listing(root, []) if listed is None else listed
        f = d.relative_to(root).as_posix()
        if not any(x.startswith(f + "/") for x in listed):
            out.add(f)
    return sorted(out)


def _begin(m: Mission) -> dict:
    """Fixed when a mission's first copy is taken: a file that only later copies hold would look new, and be removed with a version."""
    root, subs = project(m), sorted(_submodules(project(m)))
    small = len(subs) <= MAX_SUBMODULE_FILES and sum((root / f).lstat().st_size for f in subs if os.path.lexists(root / f)) <= MAX_SUBMODULES
    return {"files": [], "not_covered": {}, "ignored": True, "links": True, "submodules": small, "folders": _hidden_program(m)}


def also(m: Mission) -> dict:
    """What the copies hold beside the files git lists: `files` that Claude was about to change, `ignored` code files, `links`, `submodules`, `folders`
    of the program itself. `not_covered` names folders with too much in them to copy. A mission from before this file has none of it."""
    return read_json(m.root / "snapshots" / "also.json") or {"files": [], "not_covered": {}}


def _listing(root: Path, extra: list[str], more: dict | None = None) -> list[str]:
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
    found = {f for f in found if not SKIP_DIRS & set(Path(f).parts[:-1])}
    if more and git:
        found |= set(_ignored_code(root)) if more.get("ignored") else set()
        found |= _submodules(root) if more.get("submodules") else set()
    for d in more.get("folders", []) if more else []:
        found |= _inside(root / d, root)
    return sorted(found | set(more["files"] if more else []))


def by_build_tool(files) -> set[str]:
    """Those of these files that CMake, Ninja or Cargo made in a folder of its own, or beside the sources. They come back with the next build. An extension module may be what runs, and CMake's cache holds the
    options of the build (`-DCMAKE_BUILD_TYPE=Release`), so they are not among them."""
    trees = {Path(f).parent for f in files if Path(f).name in ("CMakeCache.txt", "CACHEDIR.TAG", ".ninja_log")}
    inside = {t for t in trees if (t / "CMakeLists.txt").as_posix() in files}  # built beside the sources
    apart, own = trees - inside, ("cmake_install.cmake", "Makefile", "build.ninja", ".ninja_log")
    return {f for f in files for p in (Path(f),) if p.name != "CMakeCache.txt" and apart & set(p.parents) and p.suffix not in (".so", ".pyd")
            or p.parent in inside and p.name in own or any(t / "CMakeFiles" in p.parents for t in inside)} if trees else set()


def compiled(m: Mission, files) -> set[str]:
    """Those of these files that a compiler wrote: a program, an object or a library, by its name and its content."""
    out = set()
    for f in files:
        if Path(f).suffix in ("", ".o", ".a", ".d", ".exe", ".class"):
            try:
                with open(project(m) / f, "rb") as h:
                    if b"\0" in h.read(4096):
                        out.add(f)
            except OSError:
                pass
    return out


def scan(m: Mission, n: int, keep: bool = True, deadline_s: float | None = None, known: dict | None = None, objects: Path | None = None) -> dict:
    """{path: {sha, size, mode, stamp}} for the project now; with keep, contents go into the store, or into `objects` with `known` as the last look at the files."""
    own, root, objects = objects is not None, project(m), objects or store(m) / "objects"
    c = read_json(m.contract_path(n)) or {}
    extra = [f for f in (c.get("change") or {}).get("files") or [] if isinstance(f, str)]
    more = {"ignored": True, "links": True, "folders": [], "submodules": False, "files": []} if own else also(m)
    names, links = _listing(root, extra, more), more.get("links")
    if len(names) > MAX_FILES:
        raise Incomplete(f"the project holds more than {MAX_FILES} files; {_most(root, names)}")
    known = dict(known or {})
    for phase in () if own else ("before", "after"):
        known.update((manifest(m, n, phase) or {}).get("files") or {})
    files, total, t0 = {}, 0, time.time()
    for f in names:
        p = root / f
        if p.is_symlink() and links:
            files[f] = {"size": 0, "mode": 0o644, "stamp": [0, 0, 0], "sha": _current(p, root)}
        if p.is_symlink() or not p.is_file():
            continue
        st = p.stat()
        stamp = [st.st_size, st.st_mtime_ns, st.st_ctime_ns]
        row = {"size": st.st_size, "mode": st.st_mode & 0o777, "stamp": stamp}
        old = known.get(f)
        if st.st_size > MAX_FILE:
            row["sha"] = f"unstored:{st.st_size}:{st.st_mtime_ns}"
        elif own and redact.SECRET_FILES.match(p.name):  # a folder without git lists such files too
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
            raise Incomplete(f"the project's files add up to more than {MAX_TOTAL // 2**20} MB; {_most(root, files, lambda x: files[x]['size'])}")
        if deadline_s and time.time() - t0 > deadline_s:
            raise Incomplete("reading the project took too long")
        files[f] = row
    return files


def take(m: Mission, n: int, phase: str, deadline_s: float | None = None) -> dict:
    if not any(store(m).glob("[0-9]*-*.json")):  # a mission that began without them keeps going without: they would look like new files
        write_json(m.root / "snapshots" / "also.json", _begin(m))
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


def _links(root: Path) -> list[Path]:
    try:
        r = subprocess.run(["git", "ls-files", "-co", "-z"], cwd=root, capture_output=True, timeout=30)
        if r.returncode == 0:
            return [root / f for f in r.stdout.decode(errors="surrogateescape").split("\0") if f and (root / f).is_symlink()]
    except (OSError, subprocess.TimeoutExpired):
        pass
    out = []
    for d, dirs, files in os.walk(root):
        out += [Path(d) / f for f in dirs + files if (Path(d) / f).is_symlink()]
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
    return out


def _cover(m: Mission, rows: dict) -> None:
    """Add files to the copies. One that is there looks as it did in every version so far, because its first edit comes only now."""
    late = [f for f in unseen(m) if f in rows]
    if late:  # a script was there first: the copy taken now is not what earlier versions had
        seen = read_json(m.root / WATCHED)
        write_json(m.root / WATCHED, dict(seen, late=sorted({*seen["late"], *late})))
    write_json(m.root / "snapshots" / "also.json", dict(also(m), files=sorted({*also(m)["files"], *rows})))
    for p in (m.root / "snapshots").glob("[0-9]*-*.json"):
        doc = read_json(p)
        new = {f: row for f, row in rows.items() if row and f not in doc["files"]}
        if new:
            write_json(p, dict(doc, files={**doc["files"], **new}))


def _copy(m: Mission, p: Path) -> dict:
    st, sha = p.stat(), _current(p)
    if not sha.startswith("unstored:") and not (store(m) / "objects" / sha).exists():
        tmp = store(m) / "objects" / f".{os.getpid()}.tmp"
        tmp.write_bytes(p.read_bytes())
        tmp.replace(store(m) / "objects" / sha)
    return {"size": st.st_size, "mode": st.st_mode & 0o777, "stamp": [st.st_size, st.st_mtime_ns, st.st_ctime_ns], "sha": sha}


def before_edit(m: Mission, path: Path, text: str = "", removes: bool = False) -> str | None:
    """Claude is about to write this file: make sure that perfctl can put it back. Returns why it cannot, and then the write is refused.

    Most files are in the before copy already. This is for the others: files that git ignores, in a submodule or an environment, or behind a link."""
    from .shellwrite import is_project_code
    lone = read_json(m.mission_path, {}).get("mode") == "light"
    n = m.next_iteration() if lone else max(m.open_contracts(), default=0)
    doc, root = manifest(m, n, "before"), project(m)
    if not doc:
        return None
    here, real = path.parent.resolve() / path.name, path.resolve()
    inside = root in real.parents
    if lone and (inside or real == root) and m.root.resolve() not in (real, *real.parents):
        note_written(m, n, [os.path.relpath(x, root) for x in {real, here} if root in (x, *x.parents)])
    if real == root or m.root.resolve() in (real, *real.parents) or root / ".git" in (real, *real.parents):
        return None
    if here.is_symlink() and root in here.parents and (real.is_file() or removes):
        return (f"{path} is a link to {real}, and perfctl cannot put links back. " +
                ("Change that file itself" if inside else "That file is outside the project, so it could not be put back either. Give the program a copy inside the project, or ask the user"))
    if not inside:
        if real.is_file() and (root in Path(os.path.abspath(path)).parents or any(k.resolve() in (real, *real.parents) for k in _links(root))):
            return (f"{path} is reached through a link in the project but lies outside it ({real}), so perfctl could not put it back. "
                    "Give the program a copy inside the project, or ask the user")
        return None
    f, more = real.relative_to(root).as_posix(), also(m)
    if f in doc["files"] or f in more["files"]:
        return None
    if real.is_dir():
        return _before_folder(m, real, f, removes)
    if not real.exists() and not is_project_code(real, m):
        return None  # a new result file
    if f in _listing(root, [], more):
        return None
    if redact.secret_text(text, real.suffix not in redact.CONFIG) or redact.secret_file(real):
        return (f"{path} is not in perfctl's copies, because git ignores it or it lies in another repository, and it may hold a password or key, which perfctl does not store. "
                "So the change could not be undone. Put the setting in another file, or ask the user to make this change")
    _cover(m, {f: _copy(m, real) if real.exists() else None})
    return None


def leaves_the_project(m: Mission, path: Path) -> str | None:
    """Why a write to this path cannot be put back: it goes through a link in the project to a file outside. Holds in every mode."""
    root, real = project(m), path.resolve()
    if real == root or root in real.parents or root not in Path(os.path.abspath(path)).parents or not real.exists():
        return None
    return (f"{path} is reached through a link in the project but lies outside it ({real}), so it could not be put back. "
            "Give the program a copy inside the project, or ask the user")


def note_written(m: Mission, n: int, files) -> None:
    """Remember what Claude's own calls write for version n (the hooks see them before they run)."""
    for f in sorted(set(files) - written(m, n)):
        append_jsonl(store(m) / "written.jsonl", {"n": n, "file": f})


def written(m: Mission, n: int) -> set[str]:
    return {r["file"] for r in read_jsonl(m.root / "snapshots" / "written.jsonl") if r["n"] == n and "file" in r}


OWN = re.compile(r"\s*(?:\S*python[\d.]*\s+)?\S*perfctl(?:\.py)?(?:\s|$)")


def note_call(m: Mission, command: str | None = None) -> None:
    """A shell command may write files that no hook can name, so note when it starts; the next call, or the end of the turn, bounds it.

    perfctl's own commands do not count: they can take minutes, in which the user may be editing."""
    if read_json(m.mission_path, {}).get("mode") == "light" and m.baseline():
        append_jsonl(store(m) / "written.jsonl", {"n": m.next_iteration(), "at": time.time_ns(), "ran": bool(command) and not OWN.match(command)})


def _during_a_call(m: Mission, n: int):
    """A test: did this file change while a command of Claude's ran? By its ctime, which moving or unpacking a file does not carry over."""
    calls = [r for r in read_jsonl(m.root / "snapshots" / "written.jsonl") if "at" in r]
    spans = [(r["at"] - 10**7, calls[i + 1]["at"] if i + 1 < len(calls) else None) for i, r in enumerate(calls) if r["ran"] and r["n"] == n]

    def test(f: str) -> bool:
        p = project(m) / f
        if not os.path.lexists(p):
            return bool(spans)  # it is gone: nothing says when
        times = {p.lstat().st_ctime_ns, *([p.stat().st_ctime_ns] if p.exists() else [])}  # a link, and the file it leads to
        return any(a <= t and (b is None or t <= b) for a, b in spans for t in times)
    return test


def mark_others(m: Mission, n: int, dropping: bool = False) -> list[str]:
    """Which changed files no call of Claude's was seen to write: they may be the user's own work, so dropping a version leaves them alone.

    Where nothing was seen at all (no hooks), a version that Claude checks counts as Claude's, without the files that were left alone before.
    When Claude is only `dropping` what is there, hooks that saw its earlier writes would have seen these too."""
    mine, doc, during = written(m, n), manifest(m, n, "after"), _during_a_call(m, n)
    if not doc:
        return []
    diff = list(changed(m, n))
    left = [f for f in diff if not mine & {f, *(p.as_posix() for p in Path(f).parents)} and not during(f)]
    if not mine and len(left) == len(diff) and not (dropping and (m.root / "snapshots" / "written.jsonl").exists()):
        left = [f for f in diff if f in still_others(m, n, doc["files"])]
    write_json(store(m) / f"{n:03d}-after.json", dict(doc, others=left))
    return left


def still_others(m: Mission, n: int, files: dict) -> set[str]:
    """Files that the version before n left alone, and that look the same in `files`."""
    was = (manifest(m, n - 1, "after") or {}).get("files") or {}
    return {f for f in others(m, n - 1) if (files.get(f) or {}).get("sha") == (was.get(f) or {}).get("sha")}


def others(m: Mission, n: int) -> set[str]:
    return set((manifest(m, n, "after") or {}).get("others") or [])


def _before_folder(m: Mission, d: Path, f: str, removes: bool) -> None:
    listed, rows, size, whole = set(_listing(project(m), [], also(m))), {}, 0, True
    for top, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for x in files:
            p = Path(top) / x
            name = p.relative_to(project(m)).as_posix()
            if name in listed or p.suffix in (".pyc", ".o") or p.is_symlink():
                continue
            size += p.stat().st_size
            if len(rows) >= MAX_FOLDER_FILES or size > MAX_FOLDER:
                rows, whole = {}, False
                break
            if redact.secret_file(p):
                whole = False
            else:
                rows[name] = p
        if not whole and not rows:
            break
    if rows:
        _cover(m, {name: _copy(m, p) for name, p in rows.items()})
    if removes and not whole:
        doc = also(m)
        doc["not_covered"][f] = "a command removed or moved it, and perfctl has no full copy of it: git ignores it, and it holds many files or a secret"
        write_json(m.root / "snapshots" / "also.json", doc)


def not_covered(m: Mission) -> dict:
    """For an answer that says a version is in place: files and folders of which that may not be true."""
    changed, late = unseen(m), (read_json(m.root / WATCHED) or {}).get("late", [])
    gone = {**also(m)["not_covered"], **{f: LATE if f in late else UNSEEN for f in changed[:10]}}
    if len(changed) > 10:
        gone[f"{len(changed) - 10} more files"] = "as the files above"
    gone.update({d: "perfctl neither copies nor watches what is in there" for d in (read_json(m.root / WATCHED) or {}).get("unwatched", [])})
    return {"not_covered": gone, "about_not_covered": "these may differ from that version: tell the user"} if gone else {}


WATCHED = "snapshots/watched.json"
LATE = "changed by a script or the program itself before the agent edited it. perfctl copied it only then, so what it held in the original is lost"
UNSEEN = "changed since the original was measured, without an edit that perfctl saw (a script or the program itself). There is no copy, so it was not put back"


def _uncopied(m: Mission) -> tuple[dict, list[str]]:
    """Size and time of the files that perfctl has no copy of: mostly those in folders that git ignores. And what is too much to look at."""
    root, more = project(m), also(m)

    def ask(*args) -> list[str]:
        try:
            r = subprocess.run(["git", "ls-files", *args, "--exclude-standard", "-z"], cwd=root, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return []
        return [x for x in r.stdout.decode(errors="surrogateescape").split("\0") if x] if r.returncode == 0 else []

    skip, listed = {"__pycache__", ".mypy_cache", ".pytest_cache", ".git", m.root.name}, set(_listing(root, [], more))
    names = [f for f in ask("-oi") + ([] if more.get("submodules") else sorted(_submodules(root)))
             if f not in listed and not skip & set(Path(f).parts) and not f.endswith(".pyc")]
    unwatched = {f for f in names + ask("-o") if f.endswith("/")}  # another repository inside this one
    by_top: dict[str, list[str]] = {}
    for f in names:
        if not f.endswith("/"):
            by_top.setdefault(Path(f).parts[0], []).append(f)
    while sum(map(len, by_top.values())) > MAX_WATCHED:
        top = max(by_top, key=lambda d: len(by_top[d]))
        del by_top[top]
        unwatched.add(f"{top}/")
    files = {}
    for f in (f for group in by_top.values() for f in group):
        try:
            st = (root / f).stat()
        except OSError:
            continue
        files[f] = [st.st_size, st.st_mtime_ns]
    return files, sorted(unwatched)


def watch(m: Mission) -> None:
    """Before the original runs: note how the files without a copy look."""
    files, unwatched = _uncopied(m)
    write_json(m.root / WATCHED, {"files": files, "unwatched": unwatched, "written": [], "late": []})


def watch_ran(m: Mission) -> None:
    """After the original ran: what changed meanwhile is the program's own result."""
    seen = read_json(m.root / WATCHED)
    if seen:
        now = _uncopied(m)[0]
        write_json(m.root / WATCHED, dict(seen, written=sorted(f for f in {*now, *seen["files"]} if now.get(f) != seen["files"].get(f))))


def uncopied_now(m: Mission) -> dict:
    """Snapshot of currently ignored/uncopied files before a --build step."""
    return _uncopied(m)[0] if (m.root / WATCHED).exists() else {}


def watch_built(m: Mission, before: dict) -> None:
    """After --build ran: ignored files written strictly by the build command are compiled artifacts, not unseen edits."""
    seen = read_json(m.root / WATCHED)
    if not seen:
        return
    now = _uncopied(m)[0]
    built = [f for f in {*now, *before} if now.get(f) != before.get(f)]
    if built:
        write_json(m.root / WATCHED, dict(seen, written=sorted({*seen.get("written", []), *built})))


def unseen(m: Mission) -> list[str]:
    """Files without a copy that changed since then. Of new files only code and settings: a version may write other results."""
    from .shellwrite import CODE_SUFFIXES
    seen = read_json(m.root / WATCHED)
    if not seen:
        return []
    now, known = _uncopied(m)[0], {*also(m)["files"], *seen["written"]}
    was = seen["files"]
    root, folders = project(m), {str(Path(f).parent) for f in was}

    def places(f: str) -> set:
        """Where a result like this one may turn up: its folder, and the one above when each run makes a folder of its own."""
        d = Path(f).parent
        up = d.parent if str(d) not in folders and len(d.parts) > 1 else d
        return {(str(d), Path(f).suffix), (str(up), Path(f).suffix)}

    results = set().union(*(places(f) for f in seen["written"] if f not in was))

    def counts(f: str) -> bool:
        return Path(f).suffix in CODE_SUFFIXES or (Path(f).suffix in {".json", ".yaml", ".yml"} and not places(f) & results)

    return sorted({*seen["late"], *(f for f, x in was.items() if f not in known and now.get(f) != x and (f in now or not (root / f).exists())),
                   *(f for f in now if f not in was and f not in known and counts(f))})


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
    beside = scratch(m, b["files"], a["files"])
    return {f: how for f, how in out.items() if f not in beside}


def scratch(m: Mission, b: dict, a: dict) -> set[str]:
    """The files of `a` in a new top folder whose name stands in no other file and not in the recipe: a copy with timers, a try. They are no part of
    a version: nobody compares, moves or undoes them, and they may come and go."""
    old = {f.split("/")[0] for f in b}
    tops = {f.split("/")[0] for f in a if f not in b and "/" in f and not f.startswith(".")} - old
    if not tops or m.mission().get("mode") != "light":  # a contract names the files of its change itself
        return set()
    texts = [m.root / "recipes" / "main.json", *(m.root / "bench").rglob("*")]
    for f, row in a.items():
        if f.split("/")[0] not in tops and Path(f).suffix.lower() not in (".md", ".log", ".csv", ".tsv", ".html", ".svg"):
            kept = store(m) / "objects" / str((row or {}).get("sha"))  # as it stood in that version: another one may be in place now
            texts.append(kept if kept.is_file() else project(m) / f)
    for p in texts:
        try:
            text = p.read_text(errors="replace") if p.is_file() and p.stat().st_size < 2**20 else ""
        except OSError:
            continue
        tops = {t for t in tops if not re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text)}
    return {f for f in a if f.split("/")[0] in tops}


def best_copy(m: Mission, n: int) -> Path:
    """The best version's own files in a folder outside the project, for timers while a change is already in the project."""
    d = copy_folder(m, n)
    if d.is_dir():
        return d  # Claude may have put timers in it already
    d.mkdir(parents=True, exist_ok=True)
    (d / MISSION_NOTE).write_text(f"{m.root.resolve()}\n")  # so that perfctl finds the mission from there
    for f, row in ((manifest(m, n, "before") or {}).get("files") or {}).items():
        try:
            _put(m, d / f, row)
        except (OSError, KeyError):
            continue  # a file too large to be stored, or a link
    return d


def copy_folder(m: Mission, n: int) -> Path:
    key = hashlib.sha256(f"{m.root.resolve()}:{m.mission().get('created')}".encode()).hexdigest()[:8]
    return Path(tempfile.gettempdir()) / f"aiperf-best-{key}-{n}"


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
    return [f for f in ours(m, n)[0] if _current(project(m) / f, project(m)) != (files.get(f) or {}).get("sha")]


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


def _current(p: Path, root: Path | None = None) -> str | None:
    """What is there now: a hash, `link:<where to>` for a link, with the hash of the file it leads to when that is outside the project, or None."""
    if p.is_symlink():
        to = p.resolve()
        own = root in to.parents if root else False
        return f"link:{os.readlink(p)}" + (f"|{_current(to)}" if to.is_file() and not own else "")
    if not p.is_file():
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


def _put_link(p: Path, was: str | None) -> str | None:
    """Make p the link it was. Returns why not; a file or folder that took its place stays."""
    to = was[5:].split("|")[0] if was and was.startswith("link:") else None
    if p.is_symlink() and to == os.readlink(p):
        return f"it is a link to {p.resolve()}, outside the project, and that file changed: put it back by hand"
    if to is None:
        return "it is now a link or a folder"
    if os.path.lexists(p) and not p.is_symlink():
        return f"it was a link to {to} and is a file or a folder now: put the link back by hand"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.unlink(missing_ok=True)
    p.symlink_to(to)
    return None


def _forget_bytecode(p: Path) -> None:
    if p.suffix == ".py":  # Python compares whole seconds and size, so a quick swap could run the old bytecode
        for pyc in (p.parent / "__pycache__").glob(f"{p.stem}.*.pyc"):
            pyc.unlink(missing_ok=True)


def restore(m: Mission, n: int, to: str = "before", force: bool = False, everything: bool = False, skip=()) -> dict:
    """Put the change's files into the `to` state. A file edited since the other state is left alone, or with force
    replaced after a copy of it is kept (`edits_kept`). Files in `skip` stay as they are."""
    b, a = manifest(m, n, "before"), manifest(m, n, "after")
    res: dict = {"restored": [], "moved_aside": [], "left_alone": [], "edits_kept": {}}
    if not b or not a:
        return dict(res, note=f"iteration {n} has no {'before' if not b else 'after'} snapshot")
    root = project(m)
    if b.get("project") != str(root):
        return dict(res, note=f"the snapshot was taken in {b.get('project')}, not here")
    target, other = (b, a) if to == "before" else (a, b)
    mine, extra = ours(m, n)
    mine = [f for f in mine if f not in skip]
    if extra:
        res["not_declared"] = {"files": extra, "why": "these changed while the contract was open, but change.files does not name them, so they "
                               "stay as they are. If one belongs to the change, put it back by hand: `perfctl snapshot restore --iteration "
                               f"{n} --all`"}
    for f in mine + (extra if everything else []):
        p, want, had = root / f, target["files"].get(f), other["files"].get(f)
        if root not in p.parent.resolve().parents and p.parent.resolve() != root:
            res["left_alone"].append({"file": f, "why": "its folder now points outside the project"})
            continue
        now, was = _current(p, root), (want or {}).get("sha")
        if now == was and (not want or p.is_symlink() or runnable(p.stat().st_mode) == runnable(want["mode"])):
            continue
        if p.is_symlink() and not (was or "").startswith(("link:", "unstored:")):  # a link holds no work of its own
            p.unlink()
            now = None
            if not want:
                res["moved_aside"].append(f)
                continue
        if p.is_dir() or p.is_symlink() or (was or "").startswith("link:"):
            why = _put_link(p, was)
            if why:
                res["left_alone"].append({"file": f, "why": why})
            else:
                res["restored"].append(f)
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


def _moved(m: Mission, root: Path) -> bool:
    """Is this the same project in another folder? Only when every file that a version changed holds, here, what one of the versions had."""
    done = versions(m)
    for f in {f for k in done for f in changed(m, k)}:
        had = {(manifest(m, k, phase)["files"].get(f) or {}).get("sha") for k in done for phase in ("before", "after")}
        try:
            if _current(root / f, root) not in had:
                return False
        except OSError:
            return False
    return bool(done)


def place(m: Mission, target: dict, tag: int, everything: bool = False) -> dict:
    """Give every file that any version changed the content it has in `target`, a copy of the whole project's files.

    Files that no version changed, or that changed without a call of Claude's, are the user's own work and stay (unless `everything`). Content that no version ever had is kept as a copy first (`edits_kept`)."""
    res: dict = {"restored": [], "moved_aside": [], "left_alone": [], "edits_kept": {}, "stay": []}
    root = project(m)
    if target.get("project") != str(root) and not _moved(m, root):
        return dict(res, left_alone=[{"file": "every file", "why": f"the copy was taken in {target.get('project')}, not here"}])
    known: dict[str, set] = {}
    done = versions(m)
    for k in done:
        for f in changed(m, k):
            if everything or f not in others(m, k):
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
        now, was = _current(p, root), (want or {}).get("sha")
        if now == was and (not want or p.is_symlink() or runnable(p.stat().st_mode) == runnable(want["mode"])):
            continue
        if p.is_symlink() and not (was or "").startswith(("link:", "unstored:")):  # a link holds no work of its own
            p.unlink()
            now = None
            if not want:
                res["moved_aside"].append(f)
                continue
        if p.is_dir() or p.is_symlink() or (was or "").startswith("link:"):
            why = _put_link(p, was)
            if why:
                res["left_alone"].append({"file": f, "why": why})
            else:
                res["restored"].append(f)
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
        now = _current(project(m) / f, project(m))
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
