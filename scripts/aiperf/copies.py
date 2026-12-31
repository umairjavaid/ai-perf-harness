"""A copy of the project for each idea, so that what is written or built side by side cannot overwrite each other's files.

A copy holds what a version's copy holds: the files that git lists, new ones too, or every file without git, and none of what git ignores (build output, environments, data).

`of` is for `perfctl search`: a copy per candidate when the recipe says `"search": {"separate_copies": true}`; every candidate is still timed in the project itself.

The rest is `perfctl copies` (D-036), for the light route. Several ideas are written at the same time, each in its own copy of the BEST version (.perf/copies/<name>), by the main session or by
agents. They are built side by side and timed one after another, beside an unchanged copy. That only chooses: the one to keep goes through `perfctl check --from <name>` like every version.
Claude Code's own worktrees do not fit here: they start from a commit, and the kept versions of a light mission are not committed.
"""
from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import statistics as st
import subprocess
import tempfile
from pathlib import Path

from . import light, snapshot
from .state import Mission, keep_out_of_git, now_iso, read_json, write_json

ALSO = {"files": [], "ignored": True, "links": True, "submodules": True}
LEFT_FREE = 2 * 2**30  # bytes that stay free on the disk


def problems(root: Path, cwd: Path, commands: list) -> list[str]:
    """Why copies would not keep the candidates apart."""
    root, out = Path(root).resolve(), []
    if root != cwd.resolve() and root not in cwd.resolve().parents:
        out.append(f"the recipe's cwd ({cwd}) is outside the project ({root}), so a copy of the project would not hold it")
    if any(str(root) in json.dumps(c, ensure_ascii=False) for c in commands if c):
        out.append(f"a search command names the project by its full path ({root}), so every copy would still build there: use paths relative to cwd")
    return out


@contextlib.contextmanager
def of(root: Path, cwd: Path, ids: list[str]):
    """{id: the folder in its copy where the commands run}. The copies are removed afterwards, also when something fails."""
    root, cwd = Path(root).resolve(), cwd.resolve()
    names = [f for f in snapshot._listing(root, [], ALSO) if (root / f).is_symlink() or (root / f).is_file()]
    if len(names) > snapshot.MAX_FILES:
        raise snapshot.Incomplete(f"the project holds more than {snapshot.MAX_FILES} files; {snapshot._most(root, names)}")
    size = sum((root / f).lstat().st_size for f in names)
    base = Path(tempfile.mkdtemp(prefix="aiperf-copies-"))
    try:
        if size * len(ids) + LEFT_FREE > shutil.disk_usage(base).free:
            raise snapshot.Incomplete(f"{len(ids)} copies of {size / 2**20:.0f} MB do not fit into {base.parent}; {snapshot._most(root, names, lambda f: (root / f).lstat().st_size)}")
        out = {}
        for i, key in enumerate(ids):
            top = base / f"c{i:02d}"
            for f in names:
                (top / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / f, top / f, follow_symlinks=False)
            out[key] = top / cwd.relative_to(root)
            out[key].mkdir(parents=True, exist_ok=True)
        yield out
    finally:
        shutil.rmtree(base, ignore_errors=True)


# ------------------------------------------------------------------ perfctl copies

MOST = 4            # ideas at a time: each costs a writer and three timed runs
ROUNDS = 3          # timed runs of each copy; `check` judges with more
SLOWER = 1.05       # this much slower than the unchanged copy after a round: not timed again
SAME = 0.02         # copies that all differ less than this from the unchanged one may not run their own files at all
CONTROL = "best"    # the unchanged copy
NAMES = "abcdefgh"


def folder(m: Mission, name: str) -> Path:
    return m.root.resolve() / "copies" / name


def load(m: Mission) -> dict:
    """{name: {part, idea, version, files, generated, links, result}} of the copies that still stand."""
    return {k: v for k, v in (read_json(m.root / "copies.json") or {}).items() if folder(m, k).is_dir()}


def save(m: Mission, doc: dict) -> None:
    write_json(m.root / "copies.json", doc)


def _best(m: Mission) -> dict:
    doc = snapshot.manifest(m, m.next_iteration(), "before") or {}
    files = doc.get("best_files") or doc.get("files")  # `close` lends this place to the original's files for a while
    if not files:
        raise ValueError("there is no copy of the best version to start from")
    return files


def _mark(p: Path) -> str | None:
    """What stands here: the content and whether it may be run, or `link:<where to>`. None when there is nothing."""
    if p.is_symlink():
        return f"link:{os.readlink(p)}"
    now = snapshot._current(p)
    return now and now + ("|x" if snapshot.runnable(p.stat().st_mode) else "")


def _was(row: dict | None) -> str | None:
    """The mark that a file of the best version had when it was put into the copy."""
    return row and (row.get("mark") or row["sha"] + ("|x" if snapshot.runnable(row["mode"]) else ""))


def _large(m: Mission, src: Path, dst: Path, f: str, row: dict) -> None:
    """A real copy of a file that is too large for the snapshots, so that nothing written in the copy reaches the project's own. It shares the blocks on the disk where the file system can."""
    now = snapshot._current(src)
    if now is None or now != row["sha"] and f not in ((snapshot.manifest(m, m.next_iteration(), "before") or {}).get("generated") or []):
        raise ValueError(f"{f} is not in the project as the best version had it, and perfctl keeps no copy of a file above {snapshot.MAX_FILE // 2**20} MB")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    with open(src, "rb") as a, open(dst, "wb") as b:
        try:
            import fcntl
            fcntl.ioctl(b.fileno(), 0x40049409, a.fileno())  # FICLONE: Btrfs, XFS and others
        except (ImportError, OSError):
            size = src.stat().st_size
            if size + LEFT_FREE > shutil.disk_usage(dst.parent).free:
                raise ValueError(f"{f} has {size / 2**30:.1f} GB, and a copy of it for each idea does not fit on the disk. Free some space, or make the ideas in the project, one after another") from None
            shutil.copyfileobj(a, b, 2**22)
    shutil.copystat(src, dst)


def _place(m: Mission, top: Path, f: str, row: dict | None) -> dict | None:
    """Put this file of the best version into a copy, or take it out. Returns its row, with the mark that it has in the copy."""
    p, root = top / f, snapshot.project(m)
    if p.is_symlink() or row is None:
        p.unlink(missing_ok=True)
    if row is None:
        snapshot._forget_bytecode(p)
        return None
    if row["sha"].startswith("link:"):
        to = row["sha"][5:].split("|")[0]
        p.unlink(missing_ok=True)
        p.parent.mkdir(parents=True, exist_ok=True)
        inside = Path(to).is_absolute() and root in Path(to).parents
        p.symlink_to(top / Path(to).relative_to(root) if inside else to if Path(to).is_absolute() or root in (root / f).resolve().parents else (root / f).resolve())
    elif ":" in row["sha"]:
        _large(m, root / f, p, f, row)
    else:
        snapshot._put(m, p, row)
    snapshot._forget_bytecode(p)
    return dict(row, mark=_mark(p))


def _fill(m: Mission, top: Path, files: dict) -> dict:
    """Returns the files with their marks."""
    size = sum((m.root / "snapshots" / "objects" / r["sha"]).stat().st_size for r in files.values() if ":" not in r["sha"])
    top.parent.mkdir(parents=True, exist_ok=True)
    if size + LEFT_FREE > shutil.disk_usage(top.parent).free:
        raise ValueError(f"a copy of {size / 2**20:.0f} MB does not fit on the disk")
    return {f: _place(m, top, f, row) for f, row in files.items()}


def missing(m: Mission, files: dict, links: list[str]) -> list[str]:
    """What stands at the top of the project and not in a copy, because git ignores it."""
    have = {f.split("/")[0] for f in files} | {x.split("/")[0] for x in links}
    return sorted(p.name for p in snapshot.project(m).iterdir() if p.name not in have and p.name not in (".git", ".perf", ".claude", "__pycache__", ".pytest_cache", ".mypy_cache"))[:12]


def link(m: Mission, name: str, links: list[str]) -> None:
    """Let a copy use something of the project that git ignores, such as a data folder. It is the project's own, not a copy."""
    root = snapshot.project(m)
    for x in links:
        src, dst = root / x, folder(m, name) / x
        if Path(x).is_absolute() or ".." in Path(x).parts or not src.exists() or Path(x).parts[0] in (".git", ".perf"):
            raise ValueError(f"--link takes something inside the project, as a path from its top: {x} is not there")
        if not os.path.lexists(dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.symlink_to(src.resolve())
    doc = load(m)
    if name in doc:
        doc[name]["links"] = sorted({*doc[name]["links"], *links})
        save(m, doc)


def new(m: Mission, ideas: list[tuple[str, str]], links: list[str]) -> dict:
    """One copy of the best version per (part, idea). Returns {name: row}."""
    doc, files = load(m), _best(m)
    if len(doc) + len(ideas) > MOST:
        raise ValueError(f"{len(doc)} copies stand already, and {MOST} are the most: `perfctl copies drop <name>` first" if doc else f"at most {MOST} ideas at a time")
    made = {}
    keep_out_of_git(m.root, "copies/", "copies.json")
    for part, idea in ideas:
        name = next(x for x in NAMES if x not in doc)
        shutil.rmtree(folder(m, name), ignore_errors=True)
        try:
            marked = _fill(m, folder(m, name), files)
            link(m, name, links)
        except (OSError, ValueError):
            for k in [name, *made]:  # all or none
                shutil.rmtree(folder(m, k), ignore_errors=True)
            raise
        doc[name] = made[name] = {"part": part, "idea": idea, "version": m.next_iteration(), "files": marked, "generated": [], "links": links, "at": now_iso()}
    save(m, doc)
    return made


def drop(m: Mission, names=None) -> list[str]:
    doc = read_json(m.root / "copies.json") or {}
    gone = [k for k in (list(doc) if names is None else names) if k in doc]
    for k in gone:
        shutil.rmtree(folder(m, k), ignore_errors=True)
        doc.pop(k)
    if not doc:
        shutil.rmtree(m.root / "copies", ignore_errors=True)
    if gone:
        save(m, doc)
    return gone


def keep_results(m: Mission, res: dict) -> None:
    doc = load(m)
    for k, r in res.items():
        doc[k]["result"] = r
    save(m, doc)


def here(m: Mission, name: str) -> dict:
    return _here(folder(m, name))


def _here(top: Path) -> dict:
    """{file or link: its mark} in a copy."""
    out = {}
    for d, dirs, names in os.walk(top):
        links = [x for x in dirs if (Path(d) / x).is_symlink()]
        dirs[:] = [x for x in dirs if x not in snapshot.SKIP_DIRS and x not in links]
        for f in names + links:
            out[(Path(d) / f).relative_to(top).as_posix()] = _mark(Path(d) / f)
    return out


def _ignored(m: Mission, names: list[str]) -> set[str]:
    """Those that git would ignore in the project, such as what a build leaves."""
    if not names:
        return set()
    try:
        r = subprocess.run(["git", "check-ignore", "-z", "--stdin"], cwd=snapshot.project(m), input="\0".join(names).encode(), capture_output=True, timeout=30)
        return set(r.stdout.decode(errors="surrogateescape").split("\0")) - {""}
    except (OSError, subprocess.TimeoutExpired):
        return set()


def changed(m: Mission, name: str) -> dict:
    """{file: added|removed|modified} that was written in this copy; not what a build or a run left there."""
    row = load(m)[name]
    was, now, skip = row["files"], _here(folder(m, name)), {*row["generated"], *row["links"]}
    out = {f: "modified" for f, x in now.items() if f in was and x != _was(was[f]) and f not in skip}
    extra = [f for f in now if f not in was and f not in skip]
    out.update({f: "added" for f in set(extra) - _ignored(m, extra)})
    out.update({f: "removed" for f in was if f not in now and f not in skip})
    return dict(sorted(out.items()))


def note_generated(m: Mission, name: str, before: dict) -> None:
    """What a build or a run wrote in the copy is no part of the idea."""
    doc, now = load(m), _here(folder(m, name))
    doc[name]["generated"] = sorted({*doc[name]["generated"], *(f for f in {*now, *before} if now.get(f) != before.get(f))})
    save(m, doc)


def _merge(base: bytes, ours: bytes, theirs: bytes) -> bytes | None:
    """Both changes in one file, or None when they touch the same lines."""
    with tempfile.TemporaryDirectory() as t:
        for k, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            (Path(t) / k).write_bytes(data)
        try:
            r = subprocess.run(["git", "merge-file", "-p", "ours", "base", "theirs"], cwd=t, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout if r.returncode == 0 else None


def update(m: Mission, name: str) -> list[str]:
    """Bring a copy that was made from an earlier best version up to the best one now, with its own change on top. Returns the files where that is not possible; then nothing is changed."""
    doc = load(m)
    row, top, best = doc[name], folder(m, name), _best(m)
    was, mine = row["files"], changed(m, name)
    is_x = lambda files, f: snapshot.runnable((files.get(f) or {}).get("mode", 0))  # noqa: E731
    sha = lambda files, f: (files.get(f) or {}).get("sha")  # noqa: E731
    moved = [f for f in sorted({*was, *best}) if sha(was, f) != sha(best, f) or is_x(was, f) != is_x(best, f)]
    files = {f: was[f] if f in was and f not in moved else r for f, r in best.items()}  # with their marks
    if not moved:
        if row["version"] != m.next_iteration():
            row.update(version=m.next_iteration(), files=files)
            save(m, doc)
        return []
    objects, merged, bad = m.root / "snapshots" / "objects", {}, []
    for f in [f for f in moved if f in mine]:
        now = _mark(top / f)
        if now == _was(best.get(f)):
            continue  # the same change was kept meanwhile
        if ":" in (sha(was, f) or ":") + (sha(best, f) or ":") + (now or ":"):  # a link, a large file, or one that is new or gone on one side
            bad.append(f)
            continue
        base, ours, theirs = (objects / sha(was, f)).read_bytes(), (objects / sha(best, f)).read_bytes(), (top / f).read_bytes()
        data = ours if theirs == base else theirs if ours == base else _merge(base, ours, theirs)
        if data is None:
            bad.append(f)
        merged[f] = data, is_x(best, f) if now.endswith("|x") == is_x(was, f) else now.endswith("|x")
    if bad:
        return bad
    for f in sorted((f for f in moved if f not in mine), key=lambda f: "unstored:" not in (sha(best, f) or "")):  # the large ones first: only they can fail
        placed = _place(m, top, f, best.get(f))
        if placed:
            files[f] = placed
    for f, (data, x) in merged.items():
        p = top / f
        p.write_bytes(data)
        mode = p.stat().st_mode
        p.chmod(mode | 0o111 if x else mode & ~0o111)
        snapshot._forget_bytecode(p)
    row.update(version=m.next_iteration(), files=files, generated=[f for f in row["generated"] if f not in moved])
    row.pop("result", None)  # timed on another version
    save(m, doc)
    return []


def _goes_to(top: Path, root: Path, f: str) -> str:
    """Where this link of a copy has to lead when it stands in the project."""
    to, at = os.readlink(top / f), (top / f).resolve()
    if top not in at.parents:
        raise ValueError(f"{f} is now a link out of the copy, to {to}. perfctl does not bring that in: make this change in the project, and check it without --from")
    return str(root / Path(to).relative_to(top)) if Path(to).is_absolute() and top in Path(to).parents else to


def bring(m: Mission, name: str) -> list[str]:
    """Write the change of this copy into the project, which holds the best version. Doing it twice is fine; other edits there are not touched but refused. Everything that can be refused is, before the first write."""
    bad = update(m, name)
    if bad:
        raise ValueError(f"{', '.join(bad)} was changed here and in the version that was kept since, on the same lines. Make this change in {folder(m, name)} again, or in the project by hand")
    mine, top, root = changed(m, name), folder(m, name), snapshot.project(m)
    if not mine:
        raise ValueError(f"nothing was changed in {top}")
    was, want = load(m)[name]["files"], {}
    for f, how in mine.items():
        now = None if how == "removed" else _mark(top / f)
        want[f] = f"link:{_goes_to(top, root, f)}" if now and now.startswith("link:") else now
    large = [f for f in mine if (was.get(f) or {}).get("sha", "").startswith("unstored:")]
    if large:
        raise ValueError(f"{large[0]} is above {snapshot.MAX_FILE // 2**20} MB, so perfctl keeps no copy of it and could not put it back if this version is not kept. Leave it as it was in the copy; to change it, ask the user first")
    there = {f: _mark(root / f) for f in mine}
    other = [f for f in light.edits(m) if f not in want or there[f] != want[f]]
    if other:
        raise ValueError(f"the project holds edits that were not checked and are not from this copy ({', '.join(other[:5])}): check them, or `perfctl use best`, first. A repair that you made in the project "
                         "is checked without --from")
    for f, how in mine.items():
        p = root / f
        if p.parent.resolve() != p.parent:
            raise ValueError(f"the folder of {f} is reached through a link in the project")
        if p.is_dir() and not p.is_symlink():
            raise ValueError(f"{f} is a folder in the project")
        if how == "added" and there[f] is not None and there[f] != want[f]:
            raise ValueError(f"{f} is new in the copy, and the project has another file of that name")
    doc = load(m)
    fresh = {d.relative_to(root).as_posix() for f, how in mine.items() if how != "removed" for d in (root / f).parents if root in d.parents and not d.exists()}
    doc[name]["made"] = sorted({*doc[name].get("made", []), *fresh})
    doc[name]["brought"] = {**doc[name].get("brought", {}), **{f: want[f] for f, how in mine.items() if how == "added" and there[f] is None}}
    save(m, doc)
    for f in sorted(mine, key=lambda f: want[f] is not None):  # what goes first makes room, for example for a folder of the same name
        p = root / f
        if there[f] == want[f]:
            continue  # done before
        if want[f] is None:
            p.unlink(missing_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            new = p.with_name(f".{p.name}.{os.getpid()}.aiperf")  # takes the place of what is there: nothing is written through a link
            if want[f].startswith("link:"):
                new.symlink_to(want[f][5:])
            else:
                shutil.copy2(top / f, new)
                if ":" not in want[f]:
                    new.touch()  # a build decides by the time of a file; a large one is recognised by it
            new.replace(p)
        snapshot._forget_bytecode(p)
    snapshot.note_written(m, m.next_iteration(), mine)
    return list(mine)


def tidy(m: Mission, n: int, names=None) -> None:
    """The version of these copies is gone from the project: take out what `bring` added and the undo leaves because it may be the user's (data files, a folder that no program names),
    and the folders it made, when nothing else is in them. A copy of each file is kept with those of version n."""
    doc, root = load(m), snapshot.project(m)
    for k in list(doc) if names is None else [k for k in names if k in doc]:
        for f, mark in doc[k].pop("brought", {}).items():
            p = root / f
            if p.parent.resolve() == p.parent and _mark(p) == mark:  # nobody changed it since
                if not p.is_symlink():
                    snapshot._keep(m, n, f, p)
                p.unlink()
                snapshot._forget_bytecode(p)
        for d in sorted(doc[k].get("made", []), key=len, reverse=True):
            for x in (root / d / "__pycache__", root / d):
                if not x.is_symlink() and root in x.resolve().parents:
                    with contextlib.suppress(OSError):  # something is in it, or it is gone
                        x.rmdir()
    save(m, doc)


def recipe_for(m: Mission, name: str) -> Path:
    """The mission's recipe, run in this copy. Raises ValueError when it would run the project's files instead."""
    main, root = m.root.resolve() / "recipes" / "main.json", snapshot.project(m)
    recipe = read_json(main)
    cwd = (main.parent / recipe.get("cwd", ".")).resolve()
    cmd = recipe["command"] if isinstance(recipe["command"], list) else shlex.split(recipe["command"])
    texts = "\n".join(light._command_texts(recipe, root)[0]) if light.scripted(recipe) else ""
    out = recipe.get("outputs") or {}
    if root != cwd and root not in cwd.parents:
        raise ValueError(f"the measured command runs in {cwd}, outside the project")
    if str(root) in json.dumps([cmd, out.get("file"), recipe.get("parse")], ensure_ascii=False) or str(root) in texts or "__file__" in texts and light.scripted(recipe):
        raise ValueError("the measured command, or its script in .perf/bench/, finds the project by its own place, so every copy would run the project's files")
    if light.elsewhere(recipe, root):
        raise ValueError("the program runs in a container or another place, which a copy of the files does not change")
    recipe = dict(recipe, name=f"copy-{name}", cwd=str(folder(m, name) / cwd.relative_to(root)), command=[str(cwd / t) if set(Path(t).parts) & snapshot.SKIP_DIRS and (cwd / t).exists() else t for t in cmd])
    recipe.pop("hash_files", None)
    p = m.root / "recipes" / f"copy-{name}.json"
    write_json(p, recipe)
    return p


def surroundings(m: Mission, name: str, env: dict) -> dict:
    """Variables that name folders of the project, such as PYTHONPATH, for this copy. A folder that only the project has, such as an environment, stays."""
    root, top, out = snapshot.project(m), folder(m, name), {}
    for k, v in env.items():
        if str(root) not in v:
            continue
        new = []
        for x in v.split(os.pathsep):
            p = Path(x)
            inside = p.is_absolute() and (p == root or root in p.parents)
            new.append(str(top / p.relative_to(root)) if inside and (top / p.relative_to(root)).exists() else x)
        out[k] = os.pathsep.join(new)
    return {k: v for k, v in out.items() if v != env[k]}


def control(m: Mission, links: list[str]) -> None:
    """The unchanged copy: it shows that the program works in a copy at all, and it is what the others are compared with."""
    shutil.rmtree(folder(m, CONTROL), ignore_errors=True)
    _fill(m, folder(m, CONTROL), _best(m))
    link(m, CONTROL, links)


def rank(times: dict, lower: bool) -> dict:
    """{name: how many times better than the unchanged copy, by round}. Each round has its own unchanged run, so a machine that drifts does not count."""
    return {k: [b / x if lower else x / b for b, x in zip(times[CONTROL], v)] for k, v in times.items() if k != CONTROL and v}


def verdicts(gains: dict) -> dict:
    """{name: faster|not faster}: faster is better in every round and by more than a small gain on the whole."""
    return {k: "faster" if min(g) > 1 and st.median(g) >= 1 + light.SMALL_GAIN_PCT / 200 else "not faster" for k, g in gains.items()}


def all_alike(gains: dict) -> bool:
    return bool(gains) and all(abs(st.median(g) - 1) < SAME for g in gains.values())


def brief(m: Mission, name: str) -> str:
    """What the agent that writes this idea has to know."""
    row, mi = load(m)[name], m.mission()
    keep = (mi.get("constraints") or {}).get("work_to_keep") or []
    return "\n".join([
        f"Make one change in {folder(m, name)}, a copy of the project's best version: {row['idea']}.",
        f"Why: the goal is \"{mi['title']}\", and {row['part']} is a large part of the time.",
        "The answer has to stay the same" + (f", and so does this work: {'; '.join(keep)}" if keep else "") + ". Nothing may be skipped, shortened, sampled or taken from an earlier run.",
        "- Read and write only in that folder. Other agents write in other copies, and the project itself is being measured.",
        "- Do not run, time or profile the program: perfctl does it afterwards, and it would disturb the timings that run now. A syntax check of a file is fine.",
        "- No git command, no package to install, no other agent. If the idea does not work out, say why and leave the copy unchanged.",
        "End with three lines: Changed: <files and what>. Same answer because: <reason>. Not sure about: <what to look at, or nothing>."])


def busy(m: Mission) -> str | None:
    """Which perfctl command is measuring or judging this mission now, or None."""
    p = m.root / ".mission.lock"
    try:
        import fcntl
        with open(p, encoding="utf-8") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return fh.read().strip() or "a perfctl command"
    except (ImportError, OSError):
        pass
    return None


def standing(m: Mission) -> str | None:
    """What to do with the copies that hold ideas, for `next`."""
    doc = load(m)
    if not doc:
        return None
    timed = {k: r["result"] for k, r in doc.items() if r.get("result", {}).get("verdict", "not timed") != "not timed"}
    good = sorted((k for k, r in timed.items() if r["verdict"] == "faster"), key=lambda k: -timed[k]["times_better"])
    if good:
        return f"Copy {good[0]} was the fastest that is left: `{check_line(m, good[0])}`"
    todo = [k for k in doc if k not in timed]
    return f"Ideas stand in copies ({', '.join(todo)}): write them there, then `perfctl copies compare` times them. `perfctl copies drop` gives them up" if todo else None


def check_line(m: Mission, name: str) -> str:
    row = load(m)[name]
    return f"perfctl check {shlex.quote(row['idea'])} --from {name} --less none{light.does(m)}"


def hint(m: Mission, parts: int, failed: int) -> str:
    """When several ideas at once pay: more than one part is open, or one try at the largest gained nothing (flag side_by_side)."""
    from . import flags
    if not flags.on("side_by_side") or light.in_system(m) or load(m) or parts < 2 and not failed:
        return ""
    try:
        recipe_for(m, CONTROL)
    except (OSError, ValueError, KeyError):
        return ""
    return " Or write two or three ideas at once, each in its own copy: `perfctl copies new \"<part>: <idea>\" \"<part>: <idea>\"`."
