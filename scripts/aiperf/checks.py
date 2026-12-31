"""Did a version also change what checks it: a test, the settings of the tests, or the lines that work out the number that shows the answer?

A faster version that passes a weaker test was not shown to be right. The files are compared (the copies in snapshot.py), not the commands that changed
them, so `git apply`, `patch` or an editor make no difference. New tests are fine, and so is what the user changed during `perfctl pause`.
A finding is a doubt: `perfctl check` asks for a reason, `perfctl verdict` warns. With the flag `protect_checks` such a version is not judged at all until
the check is back as it was, or the user changed it during a pause.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from pathlib import Path

from . import snapshot
from .state import Mission, now_iso, read_json, write_json

SETTINGS = ("conftest.py", "pytest.ini", ".pytest.ini", "tox.ini", "noxfile.py", ".coveragerc", ".flake8", ".pylintrc", "pylintrc", "ruff.toml", ".ruff.toml", "mypy.ini", ".mypy.ini",
            ".pre-commit-config.yaml", ".pre-commit-config.yml", ".golangci.yml", ".golangci.yaml", ".clang-tidy", "CTestTestfile.cmake", ".eslintrc*", "eslint.config.*",
            "jest.config.*", "vitest.config.*", "karma.conf.*", "playwright.config.*")
TESTS = ("test_*.py", "*_test.py", "*_test.go", "*.test.[cm][jt]s", "*.test.[jt]s", "*.test.[jt]sx", "*.spec.[jt]s", "*.spec.[jt]sx", "*_test.cc", "*_test.cpp", "test_*.c", "test_*.cpp",
         "*Test.java", "*Tests.java", "*Test.kt", "*_spec.rb", "*_test.rs")
FOLDERS = {"tests", "test", "__tests__", "testdata"}
TOOLS = r"pytest|tox|coverage|ruff|mypy|pylint|flake8|black|isort|nox"
SECTION = re.compile(rf"^\s*\[+\s*(?:tool[.:])?\"?({TOOLS})\b", re.I)  # of pyproject.toml and setup.cfg, which hold other things too
SCRIPTS = re.compile(r"test|lint|typecheck|check", re.I)  # of package.json
YES = "checks.json"  # what the user changed, beside the other things that only a person decides


def _part(name: str, text: str) -> str:
    """The part of a mixed settings file that has to do with tests and lint."""
    if name == "package.json":
        try:
            doc = json.loads(text)
            own = {k: doc[k] for k in ("jest", "vitest", "mocha", "eslintConfig") if doc.get(k)}
            own["scripts"] = {k: v for k, v in (doc.get("scripts") or {}).items() if SCRIPTS.search(k)}
            return json.dumps(own, sort_keys=True) if any(own.values()) else ""
        except (ValueError, AttributeError):
            return text
    out, inside = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("["):
            inside = bool(SECTION.match(line))
        if inside and line.strip():
            out.append(line.strip())
    return "\n".join(out)


def kind(f: str) -> str | None:
    """`test`, `settings` or `mixed` for a file that checks the project, by its name and place."""
    p = Path(f)
    if any(fnmatch.fnmatchcase(p.name, s) for s in SETTINGS):
        return "settings"
    if p.name in ("pyproject.toml", "setup.cfg", "package.json"):
        return "mixed"
    return "test" if any(fnmatch.fnmatchcase(p.name, s) for s in TESTS) or FOLDERS & set(p.parts[:-1]) else None


def weakened(diff: dict, texts=lambda f: ("", "")) -> list[str]:
    """Of a version's changed files {path: added|removed|modified}, those that check it. `texts` gives a file's text before and after."""
    out = []
    for f, how in sorted(diff.items()):
        what = kind(f)
        if what == "test" and how != "added":  # a new test takes nothing away
            out.append(f)
        elif what == "settings":
            out.append(f)
        elif what == "mixed":
            old, new = (_part(Path(f).name, t or "") for t in texts(f))
            out += [f] if old != new else []
    return out


def answer_names(m: Mission) -> list[str]:
    """The printed numbers that the user confirmed as the check of the answer, as the recipe and the program call them."""
    mi, names = m.mission(), []
    fields = ((read_json(m.root / "recipes" / "main.json", {}) or {}).get("parse") or {}).get("guards") or {}
    for g in mi.get("guards") or []:
        if g.get("checks_answer") is True and g.get("name"):
            names += [g["name"], str(fields.get(g["name"]) or g["name"])]
    return sorted(set(names))


def says(files: list[str], names: list[str], added: str, removed: str) -> list[str]:
    """The doubts in words, for `perfctl check` and `perfctl verdict`."""
    out = [f"it also changed what checks the program ({', '.join(files[:5])}), so passing that check shows less than before"] if files else []
    hit = [n for n in names if re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", f"{added}\n{removed}")]
    if hit:
        out.append(f"it changed lines that name {', '.join(hit)}, the number that shows that the answer is right, so that number may not mean the same any more")
    return out


def _by_the_user(m: Mission) -> dict:
    return (read_json(m.root / "approvals" / YES, {}) or {}).get("changed") or {}


def _text(m: Mission, sha: str | None) -> str:
    p = m.root / "snapshots" / "objects" / str(sha)
    return p.read_text(encoding="utf-8", errors="replace") if sha and p.is_file() else ""


def changed(m: Mission, n: int, diff: dict) -> list[str]:
    """The checks that version n changed. What the user changed during a pause, and still looks that way, is not counted."""
    b, a = (((snapshot.manifest(m, n, p) or {}).get("files") or {}) for p in ("before", "after"))
    text = lambda rows, f: _text(m, (rows.get(f) or {}).get("sha"))  # noqa: E731
    yes, others = _by_the_user(m), snapshot.others(m, n)
    return [f for f in weakened(diff, lambda f: (text(b, f), text(a, f))) if f not in others and not (f in yes and yes[f] == (a.get(f) or {}).get("sha"))]


def refusal(files: list[str]) -> str:
    return (f"this version also changed what checks the program: {', '.join(files[:5])}. A faster version has to pass the checks as they were: put them back. If a check itself is wrong, "
            "tell the user: only they can run `perfctl pause`, change it and run `perfctl resume`")


def at_pause(m: Mission) -> None:
    write_json(m.root / "approvals" / YES, dict(read_json(m.root / "approvals" / YES, {}) or {}, at_pause=_now(m)))


def at_resume(m: Mission) -> list[str]:
    """Note which checks changed during the pause: they are the user's change from now on, and `resume` names them."""
    doc = read_json(m.root / "approvals" / YES, {}) or {}
    was, now = doc.pop("at_pause", None), _now(m)
    if was is None:
        return []
    new = {f: now.get(f) for f in sorted({*was, *now}) if was.get(f) != now.get(f)}
    write_json(m.root / "approvals" / YES, {"changed": {**(doc.get("changed") or {}), **new}, "at": now_iso()})
    return list(new)


def _now(m: Mission) -> dict:
    root = m.root.parent.resolve()
    out = {}
    for f in snapshot._listing(root, []):
        if kind(f) is not None and (root / f).is_file():
            try:
                out[f] = hashlib.sha256((root / f).read_bytes()).hexdigest()
            except OSError:
                continue
    return out
