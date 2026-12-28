"""A separate git worktree for each search candidate (an idea from ecc's orchestrate-worktrees and DevFleet).

Flag `search_worktrees` (off by default), used by `perfctl search` with `parallel_search`. Candidates' fingerprint
builds and reference checks run side by side, each in its own copy of the project, so one build cannot overwrite another's
files. Timing never moves: perfctl still times every candidate one at a time in the project itself, and only the chosen
change goes into a contract. The copies are made from the working tree as it is (`git stash create`, so uncommitted edits
of tracked files are in them; untracked files are not), live in the system's temporary folder, and are removed after the
round, also when it fails.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


class NoGit(Exception):
    pass


def _git(top: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise NoGit(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def top_of(cwd: Path) -> Path:
    if not shutil.which("git"):
        raise NoGit("git is not installed")
    try:
        return Path(_git(Path(cwd), "rev-parse", "--show-toplevel"))
    except NoGit:
        raise NoGit(f"{cwd} is not inside a git repository, so no worktree can be made; turn the flag off or `git init` the project")


def make(cwd: Path, keys: list[str]) -> dict:
    """One worktree per key, all from the working tree as it is now. Returns {key: the recipe's cwd inside that worktree}."""
    top = top_of(cwd)
    commit = _git(top, "stash", "create") or _git(top, "rev-parse", "HEAD")
    sub = Path(cwd).resolve().relative_to(top.resolve())
    base = Path(tempfile.mkdtemp(prefix="aiperf-wt-"))
    out = {}
    try:
        for i, k in enumerate(dict.fromkeys(keys)):
            path = base / f"c{i:02d}"
            _git(top, "worktree", "add", "--detach", "--quiet", str(path), commit)
            out[k] = path / sub
    except NoGit:
        remove(cwd, out)
        raise
    return out


def remove(cwd: Path, trees: dict) -> None:
    try:
        top = top_of(cwd)
    except NoGit:
        top = None
    bases = set()
    for where in trees.values():
        root = next((p for p in [Path(where), *Path(where).parents] if p.name.startswith("c") and p.parent.name.startswith("aiperf-wt-")), None)
        if root is None:
            continue
        bases.add(root.parent)
        if top is not None:
            subprocess.run(["git", "-C", str(top), "worktree", "remove", "--force", str(root)], capture_output=True, timeout=120)
    for b in bases:
        shutil.rmtree(b, ignore_errors=True)
    if top is not None:
        subprocess.run(["git", "-C", str(top), "worktree", "prune"], capture_output=True, timeout=60)
