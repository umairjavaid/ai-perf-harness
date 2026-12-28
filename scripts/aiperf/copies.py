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


def _place(m: Mission, top: Path, f: str, row: dict | None) -> None:
    """Put this file of the best version into a copy, or take it out. One that is too large to be kept is a link to the project's own."""
    p, root = top / f, snapshot.project(m)
    if p.is_symlink() or row is None:
        p.unlink(missing_ok=True)
    if row is None:
        pass
    elif row["sha"].startswith("link:"):
        to = row["sha"][5:].split("|")[0]
        p.parent.mkdir(parents=True, exist_ok=True)
        inside = Path(to).is_absolute() and root in Path(to).parents
        p.symlink_to(top / Path(to).relative_to(root) if inside else to if Path(to).is_absolute() or root in (root / f).resolve().parents else (root / f).resolve())
    elif ":" in row["sha"]:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.symlink_to((root / f).resolve())
    else:
        snapshot._put(m, p, row)
    snapshot._forget_bytecode(p)


def _fill(m: Mission, top: Path, files: dict) -> None:
    size = sum((m.root / "snapshots" / "objects" / r["sha"]).stat().st_size for r in files.values() if ":" not in r["sha"])
    top.parent.mkdir(parents=True, exist_ok=True)
    if size + LEFT_FREE > shutil.disk_usage(top.parent).free:
        raise ValueError(f"a copy of {size / 2**20:.0f} MB does not fit on the disk")
    for f, row in files.items():
        _place(m, top, f, row)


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
            _fill(m, folder(m, name), files)
            link(m, name, links)
        except (OSError, ValueError):
            shutil.rmtree(folder(m, name), ignore_errors=True)
            raise
        doc[name] = made[name] = {"part": part, "idea": idea, "version": m.next_iteration(), "files": files, "generated": [], "links": links, "at": now_iso()}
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
    """{file: what it is now} in a copy. Links are left out: they lead to the project."""
    out = {}
    for d, dirs, names in os.walk(top):
        dirs[:] = [x for x in dirs if x not in snapshot.SKIP_DIRS and not (Path(d) / x).is_symlink()]
        for f in names:
            p = Path(d) / f
            if not p.is_symlink():
                out[p.relative_to(top).as_posix()] = snapshot._current(p)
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
    was, now, skip = row["files"], _here(folder(m, name)), set(row["generated"])
    out = {f: "modified" for f, x in now.items() if f in was and x != was[f]["sha"] and f not in skip}
    extra = [f for f in now if f not in was and f not in skip]
    out.update({f: "added" for f in set(extra) - _ignored(m, extra)})
    out.update({f: "removed" for f in was if f not in now and not os.path.lexists(folder(m, name) / f)})
    # A link in place of a file of ours leads to the project; a new link of the writer's is not carried over.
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
    sha = lambda files, f: (files.get(f) or {}).get("sha")  # noqa: E731
    moved = [f for f in sorted({*was, *best}) if sha(was, f) != sha(best, f)]
    if not moved:
        if row["version"] != m.next_iteration():
            row.update(version=m.next_iteration(), files=best)
            save(m, doc)
        return []
    objects, write, bad = m.root / "snapshots" / "objects", {}, []
    for f in moved:
        if f not in mine:
            write[f] = best.get(f)
        elif ":" in (sha(was, f) or "") + (sha(best, f) or "") or mine[f] != "modified" or f not in best:
            same = (top / f).is_file() and snapshot._current(top / f) == sha(best, f) or mine[f] == "removed" and f not in best
            bad += [] if same else [f]
        else:
            data = _merge((objects / sha(was, f)).read_bytes(), (objects / sha(best, f)).read_bytes(), (top / f).read_bytes())
            bad += [f] if data is None else []
            write[f] = data
    if bad:
        return bad
    for f, x in write.items():
        if isinstance(x, bytes):
            (top / f).write_bytes(x)
            snapshot._forget_bytecode(top / f)
        else:
            _place(m, top, f, x)
    row.update(version=m.next_iteration(), files=best, generated=[f for f in row["generated"] if f not in write])
    row.pop("result", None)  # timed on another version
    save(m, doc)
    return []


def bring(m: Mission, name: str) -> list[str]:
    """Write the change of this copy into the project, which holds the best version. Doing it twice is fine; other edits there are not touched but refused."""
    bad = update(m, name)
    if bad:
        raise ValueError(f"{', '.join(bad)} was changed here and in the version that was kept since, on the same lines. Make this change in {folder(m, name)} again, or in the project by hand")
    mine, top, root = changed(m, name), folder(m, name), snapshot.project(m)
    if not mine:
        raise ValueError(f"nothing was changed in {top}")
    want = {f: None if how == "removed" else snapshot._current(top / f) for f, how in mine.items()}
    other = [f for f in light.edits(m) if f not in want or snapshot._current(root / f, root) != want[f]]
    if other:
        raise ValueError(f"the project holds edits that were not checked and are not from this copy ({', '.join(other[:5])}): check them, or `perfctl use best`, first. A repair that you made in the project "
                         "is checked without --from")
    late = [f for f, how in mine.items() if how == "added" and (root / f).exists() and snapshot._current(root / f, root) != want[f]]
    if late:
        raise ValueError(f"{late[0]} is new in the copy, and the project has another file of that name")
    n = m.next_iteration()
    for f, how in mine.items():
        p = root / f
        if snapshot._current(p, root) == want[f]:
            continue  # done before
        if root not in p.parent.resolve().parents and p.parent.resolve() != root:
            raise ValueError(f"the folder of {f} leads outside the project")
        if how == "removed":
            p.unlink(missing_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(top / f, p)
            p.touch()  # a build decides by the time of a file
        snapshot._forget_bytecode(p)
    snapshot.note_written(m, n, mine)
    return list(mine)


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
