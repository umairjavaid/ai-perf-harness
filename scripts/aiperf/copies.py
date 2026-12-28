"""A copy of the project for each search candidate, so that builds and checks that run side by side cannot overwrite each other's files.

`perfctl search` makes them when the recipe says `"search": {"separate_copies": true}`. A copy holds what a version's copy holds: the files that git lists, new ones too, or
every file without git, and none of what git ignores (build output, environments, data). Timing never moves: every candidate is timed alone and in the project itself.
"""
from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
from pathlib import Path

from . import snapshot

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
