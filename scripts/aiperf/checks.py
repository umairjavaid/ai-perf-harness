"""The project's own checks: tests, lint and format settings, and the commands a recipe uses to check an answer (an idea from ecc).

ecc refuses edits to linter and formatter settings made to get a check to pass, and refuses git's skip-the-hooks flags.
Here (flag `protect_checks`, off by default) the edit hooks refuse a change to such a file while a mission is open, so a
faster version cannot pass by weakening the test that checks its answer. A test that is truly broken is fixed by the
user's own switch: `perfctl pause`, the fix, `perfctl resume`.
"""
from __future__ import annotations

import fnmatch
import re
import shlex
from pathlib import Path

from .state import Mission, read_json

CONFIG_NAMES = {"conftest.py", "pytest.ini", "tox.ini", "noxfile.py", ".flake8", ".pylintrc", "pylintrc", "ruff.toml", ".ruff.toml", "mypy.ini",
                ".mypy.ini", ".pre-commit-config.yaml", ".pre-commit-config.yml", ".golangci.yml", ".golangci.yaml", ".clang-tidy", ".clang-format",
                ".editorconfig", "biome.json", ".stylelintrc", ".stylelintrc.json"}
CONFIG_GLOBS = (".eslintrc*", "eslint.config.*", ".prettierrc*", "prettier.config.*", "jest.config.*", "vitest.config.*", "karma.conf.*")
TEST_GLOBS = ("test_*.py", "*_test.py", "*_test.go", "*.test.[jt]s", "*.test.[jt]sx", "*.spec.[jt]s", "*.spec.[jt]sx", "*_test.cc", "*_test.cpp",
              "*Test.java", "*Tests.java", "*_spec.rb")
TEST_DIRS = {"tests", "test", "__tests__", "spec", "testing"}
SKIP_HOOKS = re.compile(r"\bgit\b(?:\s+-c\s+core\.hooks[pP]ath=\S+|.*\s(?:commit|push|merge|rebase|am|cherry-pick)\b.*\s(?:--no-verify|-n)(?=\s|$))"
                        r"|\bgit\b\s+config\b.*\bcore\.hooks[pP]ath\b|\b(?:HUSKY=0|SKIP=\S+\s+git)\b")


def _recipe_files(m: Mission) -> set[Path]:
    """Files named in the commands a recipe uses to check an answer, as far as the text shows."""
    out = set()
    for r in (m.root / "recipes").glob("*.json"):
        doc = read_json(r) or {}
        base = (r.parent / (doc.get("cwd") or ".")).resolve() if not str(doc.get("cwd") or "").startswith("/") else Path(doc["cwd"])
        cmds = [((doc.get("search") or {}).get("check")), doc.get("check"), (doc.get("outputs") or {}).get("compare")]
        for c in cmds:
            if not c:
                continue
            try:
                toks = c if isinstance(c, list) else shlex.split(str(c))
            except ValueError:
                continue
            for t in toks:
                p = (base / t).resolve() if not t.startswith("/") else Path(t)
                if p.suffix and p.is_file() and m.root.resolve() not in p.parents:
                    out.add(p)
    return out


def why(path: Path, m: Mission) -> str | None:
    """Why this file checks the project, or None."""
    p = Path(path)
    try:
        rel = p.resolve().relative_to(m.root.resolve().parent)
    except (ValueError, OSError):
        return None
    name = p.name
    if p.resolve() in _recipe_files(m):
        return "the recipe uses it to check the answer"
    if name in CONFIG_NAMES or any(fnmatch.fnmatch(name, g) for g in CONFIG_GLOBS):
        return "it configures the project's tests, lint or format checks"
    if any(fnmatch.fnmatch(name, g) for g in TEST_GLOBS) or (TEST_DIRS & set(rel.parts[:-1]) and p.suffix):
        return "it is one of the project's tests"
    return None


def refusal(path: Path, m: Mission) -> str | None:
    w = why(path, m)
    if not w:
        return None
    return (f"aiperf: {path} checks the project ({w}), and while a mission is open it does not change: a faster version must pass "
            "the checks as they are. If the test itself is broken, tell the user; only they can run `perfctl pause`, fix it and `perfctl resume`")


def skips_hooks(cmd: str) -> str | None:
    if SKIP_HOOKS.search(cmd):
        return ("aiperf: this skips the project's git hooks (--no-verify, core.hooksPath or a skip variable), and while a mission is open "
                "the project's checks always run. Fix what the hook reports, or ask the user")
    return None


def first_edit(path: Path, m: Mission) -> str | None:
    """Flag `edit_facts` (ecc's GateGuard): on the light route, the first edit of each project file in a mission stops once and
    asks which measured part it targets. Facts, not "are you sure"; asked once per file, never per edit."""
    seen = m.root / ".edit-facts"
    key = f"{(read_json(m.mission_path) or {}).get('created')} {Path(path).resolve()}"
    try:
        said = seen.read_text().splitlines() if seen.exists() else []
        if key in said:
            return None
        seen.write_text("\n".join([*said[-500:], key]) + "\n")
    except OSError:
        return None
    return (f"aiperf: first edit of {Path(path).name} in this mission. Say in one line which measured part this edit targets and its share "
            "of the time, as `perfctl time` or `perfctl where` showed it (or that it is a timer in a scratch copy), then repeat the edit. "
            "This asks once per file")
