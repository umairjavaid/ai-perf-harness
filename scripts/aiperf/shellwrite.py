"""Which files a shell command writes, so the Bash hook applies the same rules as the Edit hook.

Follows `cd` along the line and resolves simple variables (`F=x; echo > $F`), then finds the targets of redirects and of
the usual writing tools. It reads the command, not the programs it starts: `python3 fix.py` may write anything, and that
stays a known gap (README, "What the hooks cannot stop").
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .livecheck import program, segments
from .state import Mission

PROTECTED_FILES = {"baseline.json", "baselines.jsonl", "ledger.jsonl", "tried.jsonl", "delegations.jsonl", "confirmations.jsonl",
                   "captures.jsonl", "regressions.jsonl", "voids.jsonl", "profiles.jsonl", "integrity.jsonl", "audit.jsonl"}
PROTECTED_DIRS = ("approvals", "verdicts", "inventory", "snapshots", "outputs")

HARNESS = Path(__file__).resolve().parents[2]
HARNESS_PARTS = {"scripts", "spec", "agents", "hooks", "rules", "skills", "commands", "schemas", "evals", "config"}

REDIRECT = re.compile(r"(?:^|\s)(?:\d|&)?>>?\|?\s*(?!&)([^\s<>|]+)")
CODE_SUFFIXES = {".py", ".pyx", ".c", ".cc", ".cpp", ".cxx", ".cu", ".cuh", ".h", ".hpp", ".rs", ".go", ".js", ".ts", ".java", ".sh", ".bash",
                 ".cmake", ".mk", ".proto", ".sql", ".jl", ".ipynb", ".service", ".toml", ".cfg", ".ini", ".conf", ".env", ".patch"}
CODE_NAMES = re.compile(r"^(Makefile|Dockerfile.*|CMakeLists\.txt|requirements.*\.txt|\.env.*|setup\.cfg)$")
PY_WRITE = re.compile(r"""['"][wax]b?\+?['"]|\bwrite(_text|_bytes|lines)?\(|\bunlink\(|\brename\(|\breplace\(|\bremove\(|\brmtree\(|"""
                      r"""\btruncate\(|\bdump\(|\bmove\(|\bcopy\w*\(|\bos\.system\(|\bsubprocess\b""")
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
STRING = re.compile(r"""['"]([^'"\s]+)['"]""")
QUIET = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}


def _args(tokens: list[str]) -> list[str]:
    return [t for t in tokens if not t.startswith("-")]


def _tool_targets(tokens: list[str]) -> list[str]:
    i = program(tokens)
    if i is None:
        return []
    name, rest = os.path.basename(tokens[i]), tokens[i + 1:]
    cut = next((k for k, t in enumerate(rest) if re.match(r"^(\d|&)?[<>]", t)), len(rest))  # redirects are read separately
    rest = rest[:cut]
    args = _args(rest)
    if name in ("tee", "rm", "touch", "truncate", "unlink", "shred", "mv", "chmod", "chown"):
        return args
    if name in ("cp", "ln", "install", "rsync"):
        for k, t in enumerate(rest):
            if t in ("-t", "--target-directory") and k + 1 < len(rest):
                return [rest[k + 1]]
            if t.startswith("--target-directory="):
                return [t.split("=", 1)[1]]
        if len(args) < 2:
            return args
        # Into a directory: name the files that appear there, so a copy into .perf/verdicts/ or over a source file is seen.
        return [args[-1], *[os.path.join(args[-1], os.path.basename(a.rstrip("/"))) for a in args[:-1]]]
    if name == "sed" and any(re.match(r"^(-[a-zA-Z]*i|--in-place)", t) for t in rest):
        return args
    if name in ("perl", "ruby") and any(re.match(r"^-[a-zA-Z]*i", t) for t in rest):
        return args
    if name == "dd":
        return [t[3:] for t in rest if t.startswith("of=")]
    if name == "patch":
        return [args[0] if args else "."]
    if name == "git" and args[:1] == ["apply"]:
        return ["."]
    if name.startswith("python") and "-c" in rest:
        code = " ".join(rest[rest.index("-c") + 1:])
        return STRING.findall(code) if PY_WRITE.search(code) else []
    if name in ("find", "xargs"):
        # The files come from elsewhere; what counts is that a writing tool is started on them.
        for k, t in enumerate(rest):
            if t == "-delete":
                return [args[0]] if args else ["."]
            if os.path.basename(t) in ("sed", "perl", "rm", "tee", "mv", "cp", "truncate") and _tool_targets(rest[k:] + ["x"]):
                return [args[0]] if name == "find" and args else ["."]
    return []


def _split_heredocs(cmd: str) -> tuple[str, list[tuple[str, str]]]:
    """The command without its here-document bodies, and each body with the line that reads it."""
    lines, kept, bodies, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(HEREDOC.sub(" ", line))
        i += 1
        for mm in HEREDOC.finditer(line):
            body = []
            while i < len(lines) and lines[i].strip() != mm.group(2):
                body.append(lines[i])
                i += 1
            i += 1
            bodies.append((line, "\n".join(body)))
    return "\n".join(kept), bodies


def targets(cmd: str, cwd: str | os.PathLike) -> list[Path]:
    """Absolute paths the line writes, as far as the text shows."""
    here, out = Path(cwd), []
    cmd, bodies = _split_heredocs(cmd)
    for line, body in bodies:  # a body is data, unless an interpreter reads it
        if re.search(r"(^|[\s/;&|])python[\d.]*(\s+-\w*)*\s*<<", line):
            if PY_WRITE.search(body):
                out += [Path(os.path.normpath(here / os.path.expanduser(t))) for t in STRING.findall(body)]
        elif re.search(r"(^|[\s/;&|])(ba|z|da)?sh(\s+-\w*)*\s*<<", line):
            out += targets(body, here)
    for s in segments(cmd):
        toks = s["tokens"]
        i = program(toks)
        if i is not None and toks[i] in ("cd", "pushd"):
            to = _args(toks[i + 1:])
            here = here / os.path.expanduser(to[0]) if to else Path.home()
            continue
        found = _tool_targets(toks) + REDIRECT.findall(s["text"])
        if i is not None and os.path.basename(toks[i]) in ("bash", "sh", "zsh") and "-c" in toks[i + 1:]:
            k = toks.index("-c", i)
            if k + 1 < len(toks):
                out += targets(toks[k + 1], here)
                found = []
        for t in found:
            t = os.path.expanduser(t.strip("'\"`").rstrip(")"))
            if t and t not in QUIET and not t.startswith("/dev/fd"):
                out.append(Path(os.path.normpath(here / t)))
    return out


def rel_to(path: Path, root: Path) -> Path | None:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve())
    except (ValueError, OSError):
        return None


def protected(path: Path, m: Mission) -> str | None:
    """The path inside .perf/ when only perfctl or a human may write it."""
    r = rel_to(path, m.root)
    if r is None and ".perf" in path.parts:  # another project's mission
        r = Path(*path.parts[path.parts.index(".perf") + 1:])
    if r is None:
        return None
    if not r.parts:
        return "(the whole directory)"
    if r.as_posix() in PROTECTED_FILES or r.parts[0] in PROTECTED_DIRS or r.name.startswith("integrity."):
        return r.as_posix()
    return None


def judges_the_mission(path: Path, m: Mission) -> bool:
    """True for the harness's own files: an agent may not rewrite what judges or limits it mid-mission."""
    r = rel_to(path, HARNESS)
    if r is not None and r.parts and r.parts[0] in HARNESS_PARTS:
        return True
    claude = m.root.resolve().parent / ".claude"
    p = Path(path).resolve()
    return (p.parent == claude and p.name.startswith("settings")) or (claude / "rules" / "aiperf") in p.parents or (claude / "aiperf") in p.parents


def is_project_code(path: Path, m: Mission) -> bool:
    """A file of the system under test: any file that exists, or a new one that is code or config.

    New result files and logs (`python bench.py > out.json`) are not changes to the system.
    """
    r = rel_to(path, m.root.parent)
    if r is None or rel_to(path, m.root) is not None or ".git" in r.parts:
        return False
    if not r.parts:
        return True
    coded = path.suffix in CODE_SUFFIXES or bool(CODE_NAMES.match(path.name))
    return coded or (path.suffix in (".json", ".yaml", ".yml", ".txt") and path.is_file()) or path.is_dir() and _holds_code(path)


def _holds_code(d: Path) -> bool:
    for i, p in enumerate(d.rglob("*")):
        if p.suffix in CODE_SUFFIXES or CODE_NAMES.match(p.name):
            return True
        if i > 2000:
            return True
    return False


def decide(cmd: str, m: Mission, cwd: str | os.PathLike, method_gate: bool = True) -> str | None:
    """Why this command may not write what it writes, or None."""
    paths = targets(cmd, cwd)
    for p in paths:
        r = protected(p, m)
        if r:
            return (f"aiperf: .perf/{r} changes only through perfctl (ratchet and audit trail) or, for approvals, by a human. "
                    "Ledgers, baseline, verdicts and approvals are never edited: use scripts/perfctl.py verdict/baseline instead.")
    if not method_gate or not m.exists():
        return None
    mi = m.mission()
    if mi.get("status") != "active":
        return None
    for p in paths:
        if judges_the_mission(p, m):
            return (f"aiperf: {p} is part of the harness that judges this mission, so it cannot change while the mission is active, "
                    "even under a contract. Improve the harness separately with /perf-improve.")
    if not m.open_contracts():
        hit = next((p for p in paths if is_project_code(p, m)), None)
        if hit:
            return (f"aiperf method gate: this command changes {hit}, and no experiment contract is open, so no change may be made yet. "
                    "Run the loop: baseline -> profile -> diagnose -> plan (write .perf/contracts/NNN.json) -> then change one thing. "
                    "After a reject, perfctl puts the files back itself. To edit outside the loop, ask the user to run `perfctl pause`.")
    return None


def changes_project(cmd: str, m: Mission, cwd: str | os.PathLike) -> bool:
    return any(is_project_code(p, m) for p in targets(cmd, cwd))
