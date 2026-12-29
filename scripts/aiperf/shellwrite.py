"""Which files a shell command writes, so the Bash hook applies the same rules as the Edit hook.

Follows `cd` along the line and resolves simple variables (`F=x; echo > $F`), then finds the targets of redirects and of
the usual writing tools. It reads the command, not the programs it starts: `python3 fix.py` may write anything, and that
stays a known gap (docs/REFERENCE.md, "What the hooks cannot stop").
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import pywrites, redact
from .livecheck import program, segments
from .state import Damaged, Mission

PROTECTED_FILES = {"baseline.json", "baselines.jsonl", "ledger.jsonl", "tried.jsonl", "delegations.jsonl", "confirmations.jsonl",
                   "captures.jsonl", "timings.jsonl", "left.json", "rounds.json", ".mission.lock", "intent.json", "regressions.jsonl", "voids.jsonl", "profiles.jsonl", "integrity.jsonl", "audit.jsonl", "status.jsonl", "unattended.jsonl", "briefs.jsonl", "readings.jsonl", "steps.json", "steps.jsonl"}
PROTECTED_DIRS = ("approvals", "verdicts", "inventory", "snapshots", "outputs", "provenance", "history", "trace")

HARNESS = Path(__file__).resolve().parents[2]
HARNESS_PARTS = {"scripts", "spec", "agents", "hooks", "rules", "skills", "commands", "schemas", "evals", "config"}

MARK = "\ue000"  # stands for a `>` the shell acts on; one inside quotes is text
REDIRECT = re.compile(rf"{MARK}{{1,2}}\s*(?!&)([^\s<{MARK}|]+)")
CUT = re.compile(rf"^(\d|&)?[<{MARK}]")
CODE_SUFFIXES = {".py", ".pyx", ".c", ".cc", ".cpp", ".cxx", ".cu", ".cuh", ".h", ".hpp", ".rs", ".go", ".js", ".ts", ".java", ".sh", ".bash",
                 ".cmake", ".mk", ".proto", ".sql", ".jl", ".ipynb", ".service", ".toml", ".cfg", ".ini", ".conf", ".env", ".patch"}
CODE_NAMES = re.compile(r"^(Makefile|Dockerfile.*|CMakeLists\.txt|requirements.*\.txt|\.env.*|setup\.cfg)$")
PY_WRITE = re.compile(r"""['"][wax]b?\+?['"]|\bwrite(_text|_bytes|lines)?\(|\bunlink\(|\brename\(|\breplace\(|\bremove\(|\brmtree\(|"""
                      r"""\btruncate\(|\bdump\(|\bmove\(|\bcopy\w*\(|\bos\.system\(|\bsubprocess\b""")
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
STRING = re.compile(r"""['"]([^'"\s]+)['"]""")
QUIET = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}


def _python(code: str, removed: bool = False, fallback: str | None = None) -> list[str]:
    """What inline Python writes (or removes). Code that is not understood as a whole counts as writing every file it names."""
    text = code if fallback is None else fallback
    if not (PY_REMOVE if removed else PY_WRITE).search(text):
        return []
    known = pywrites.targets(code)
    if known is None:
        return STRING.findall(text)
    return known[1] if removed else known[0] + known[1]


def _args(tokens: list[str]) -> list[str]:
    return [t for t in tokens if not t.startswith("-")]


def _tool_targets(tokens: list[str]) -> list[str]:
    i = program(tokens)
    if i is None:
        return []
    name, rest = os.path.basename(tokens[i]), tokens[i + 1:]
    if name.startswith("python"):
        k = next((k for k, t in enumerate(rest) if t.startswith("<<<")), None)
        if k is not None:
            code = " ".join([rest[k][3:], *rest[k + 1:]])
            return _python(code)
    cut = next((k for k, t in enumerate(rest) if CUT.match(t)), len(rest))  # redirects are read separately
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
    if name == "git":
        return _git_targets(rest)
    if name in ("curl", "wget"):
        return _download_targets(name, rest)
    if name in ("tar", "bsdtar", "unzip"):
        return _unpack_targets(name, rest)
    if name in ("awk", "gawk") and any(a in ("-i", "--include") and b == "inplace" or a in ("-iinplace", "--include=inplace")
                                       for a, b in zip(rest, [*rest[1:], ""])):
        return args
    if name.startswith("python") and "-c" in rest:
        after = rest[rest.index("-c") + 1:]
        return _python(after[0] if after else "", fallback=" ".join(after))
    if name in ("find", "xargs"):
        # The files come from elsewhere; what counts is that a writing tool is started on them.
        for k, t in enumerate(rest):
            if t == "-delete":
                return [args[0]] if args else ["."]
            if os.path.basename(t) in ("sed", "perl", "rm", "tee", "mv", "cp", "truncate") and _tool_targets(rest[k:] + ["x"]):
                return [args[0]] if name == "find" and args else ["."]
    return []


def _git_targets(rest: list[str]) -> list[str]:
    """What a git command does to the working tree: these can throw away edits nobody committed."""
    base, i = ".", 0
    while i < len(rest) and rest[i].startswith("-"):
        if rest[i] == "-C" and i + 1 < len(rest):
            base = os.path.join(base, rest[i + 1])
        i += 2 if rest[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path") else 1
    sub, opts = (rest[i] if i < len(rest) else ""), rest[i + 1:]
    args, flags = _args(opts), {t.split("=", 1)[0] for t in opts if t.startswith("-")}
    short = set("".join(t[1:] for t in flags if not t.startswith("--")))
    hit = [base]
    if sub == "checkout":
        if "--" in opts:
            return [os.path.join(base, t) for t in opts[opts.index("--") + 1:]] or hit
        new = short & set("bB") or "--orphan" in flags
        return [] if not args or new and len(args) == 1 else hit
    if sub == "switch":
        new = short & set("cC") or flags & {"--create", "--force-create"}
        return [] if new and len(args) == 1 else hit
    if sub == "restore":
        index_only = ("--staged" in flags or "S" in short) and not ("--worktree" in flags or "W" in short)
        return [] if index_only else hit
    if sub == "stash":
        return [] if args[:1] and args[0] in ("list", "show", "drop", "clear", "create", "store") else hit
    if sub == "reset":
        return hit if flags & {"--hard", "--merge", "--keep"} else []
    if sub == "clean":
        return [] if "n" in short or "--dry-run" in flags else hit
    if sub == "rm":
        return [] if "--cached" in flags or "n" in short or "--dry-run" in flags else [os.path.join(base, t) for t in args]
    if sub == "mv":
        return [os.path.join(base, t) for t in args]
    if sub == "apply":
        return [] if flags & {"--check", "--stat", "--numstat", "--summary", "--cached"} else hit
    if sub == "read-tree":
        return hit if "u" in short or "--reset" in flags else []
    return hit if sub in ("pull", "merge", "rebase", "cherry-pick", "revert", "am", "checkout-index") else []


def _download_targets(name: str, rest: list[str]) -> list[str]:
    long, letter = ("--output", "o") if name == "curl" else ("--output-document", "O")
    out, folder, named = [], ".", False
    for k, t in enumerate(rest):
        after = rest[k + 1] if k + 1 < len(rest) else ""
        if t in ("--output-dir", "--directory-prefix") or name == "wget" and t == "-P":
            folder = after
        elif t.startswith(("--output-dir=", "--directory-prefix=")):
            folder = t.split("=", 1)[1]
        elif t == long or re.match(rf"^-[a-zA-Z]*{letter}$", t):
            out.append(after)
        elif t.startswith(long + "="):
            out.append(t.split("=", 1)[1])
        elif re.match(rf"^-{letter}.", t):
            out.append(t[2:])
        if name == "curl" and (t in ("--remote-name", "--remote-name-all") or re.match(r"^-[a-zA-Z]*O[a-zA-Z]*$", t)):
            named = True
    if named or name == "wget" and not out and "--spider" not in rest:
        out += [os.path.basename(re.split(r"[?#]", t)[0]) for t in rest if "://" in t]
    return [os.path.join(folder, t) for t in out if t and t != "-"]


def _unpack_targets(name: str, rest: list[str]) -> list[str]:
    if name == "unzip":
        k = next((k for k, t in enumerate(rest) if t == "-d"), None)
        short = "".join(t[1:] for t in rest if t.startswith("-") and not t.startswith("--"))
        return [] if set(short) & set("lvtpnzZ") else [rest[k + 1] if k is not None and k + 1 < len(rest) else "."]
    first = rest[0] if rest else ""
    short = first.lstrip("-") if not first.startswith("--") else ""
    short += "".join(t[1:] for t in rest[1:] if re.match(r"^-[a-zA-Z]+$", t))
    if not ("x" in short or {"--extract", "--get"} & set(rest)) or "O" in short or {"--to-stdout", "--keep-old-files", "--skip-old-files"} & set(rest):
        return []
    for k, t in enumerate(rest):
        if (t == "--directory" or re.match(r"^-[a-zA-Z]*C$", t)) and k + 1 < len(rest):
            return [rest[k + 1]]
        if t.startswith("--directory="):
            return [t.split("=", 1)[1]]
    return ["."]


def _mark(cmd: str) -> str:
    """Replace each `>` the shell would act on with MARK. Text in quotes is data, except `$(...)` and backticks in double quotes."""
    out, stack, i = [], [], 0  # stack of open contexts: `"`, `(` for $(...), "`"
    while i < len(cmd):
        ch, top = cmd[i], stack[-1] if stack else ""
        if ch == "\\":
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if ch == "'" and top != '"':
            end = cmd.find("'", i + 1)
            end = len(cmd) - 1 if end < 0 else end
            out.append(cmd[i:end + 1])
            i = end + 1
            continue
        if ch == '"':
            stack.pop() if top == '"' else stack.append('"')
        elif ch == "`":
            stack.pop() if top == "`" else stack.append("`")
        elif cmd.startswith("$(", i):
            stack.append("(")
            out.append("$(")
            i += 2
            continue
        elif ch == "(" and top == "(":
            stack.append("(")
        elif ch == ")" and top == "(":
            stack.pop()
        elif ch == ">" and top != '"':
            out.append(MARK)
            i += 2 if cmd.startswith(">|", i) else 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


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


PY_REMOVE = re.compile(r"\bos\.(unlink|remove|rename|replace)\(|\.unlink\(|\brmtree\(|\bshutil\.move\(")


def _removed(tokens: list[str], here: Path) -> list[str]:
    """Paths a simple command deletes or moves away."""
    i = program(tokens)
    if i is None:
        return []
    name, rest = os.path.basename(tokens[i]), tokens[i + 1:]
    rest = rest[:next((k for k, t in enumerate(rest) if CUT.match(t)), len(rest))]
    args = _args(rest)
    if name in ("rm", "unlink", "shred"):
        return args
    if name == "mv":
        to = next((rest[k + 1] for k, t in enumerate(rest[:-1]) if t in ("-t", "--target-directory")), None)
        return [a for a in args if a != to] if to or any(t.startswith("--target-directory=") for t in rest) else args[:-1]
    if name == "find" and not any(t in ("-name", "-iname", "-path", "-regex") for t in rest):
        if "-delete" in rest or any(t in ("-exec", "-execdir") and os.path.basename(rest[k + 1]) in ("rm", "mv", "unlink", "shred")
                                    for k, t in enumerate(rest[:-1])):
            return [args[0]] if args and rest[0] == args[0] else ["."]
    if name.startswith("python") and "-c" in rest:
        after = rest[rest.index("-c") + 1:]
        return _python(after[0] if after else "", True, " ".join(after))
    if name == "git":
        return _git_removed(rest, here)
    return []


def _git_removed(rest: list[str], here: Path) -> list[str]:
    """`git clean -d` and `git stash -u` take files away that git does not track, which a mission folder usually is."""
    base = next((rest[k + 1] for k, t in enumerate(rest[:-1]) if t == "-C"), ".")
    k = next((k for k, t in enumerate(rest) if t in ("clean", "stash")), None)
    if k is None:
        return []
    opts, args = rest[k + 1:], _args(rest[k + 1:])
    short = set("".join(t[1:] for t in opts if re.match(r"^-[a-zA-Z]+$", t)))
    if rest[k] == "stash":
        takes = short & set("ua") or {"--include-untracked", "--all"} & set(opts)
        takes, everything = takes and args[:1] in ([], ["push"], ["save"]), "a" in short or "--all" in opts
        args = []
    else:
        kept = [t.split("=", 1)[-1] if "=" in t else (opts[j + 1] if t in ("-e", "--exclude") and j + 1 < len(opts) else t[2:])
                for j, t in enumerate(opts) if t.startswith(("-e", "--exclude"))]
        takes = "d" in short and not ("n" in short or "--dry-run" in opts) and not any(x.strip("/") == ".perf" for x in kept)
        args, everything = [a for a in args if a not in kept], bool(short & set("xX"))
    if not takes:
        return []
    if not everything:  # an ignored folder is left alone
        try:
            r = subprocess.run(["git", "check-ignore", "-q", ".perf"], cwd=here / base, capture_output=True, timeout=5)
            if r.returncode == 0:
                return []
        except (OSError, subprocess.SubprocessError):
            pass
    return [os.path.join(base, a) for a in args] or [base]


def removals(cmd: str, cwd: str | os.PathLike) -> list[Path]:
    return targets(cmd, cwd, removed=True)


def _spelled_out(p: Path) -> list[Path]:
    """The files a pattern such as `.perf/*.json` stands for, and the pattern itself."""
    return [p, *map(Path, sorted(glob.glob(str(p)))[:500])] if re.search(r"[*?\[]", str(p)) else [p]


def _folder(cmd: str, n: int, cwd: Path) -> Path:
    """The folder in which here-document number `n` of this command is read: after every `cd` in front of it."""
    lines, before, i, seen = cmd.split("\n"), [], 0, 0
    while i < len(lines):
        line = lines[i]
        i += 1
        for mm in HEREDOC.finditer(line):
            if seen == n:
                before.append(HEREDOC.sub(" ", line[:mm.start()]))
                for s in segments(_mark("\n".join(before))):
                    k = program(s["tokens"])
                    if k is not None and s["tokens"][k] in ("cd", "pushd"):
                        to = _args(s["tokens"][k + 1:])
                        cwd = cwd / os.path.expanduser(to[0]) if to else Path.home()
                return cwd
            seen += 1
            while i < len(lines) and lines[i].strip() != mm.group(2):
                i += 1
            i += 1
        before.append(HEREDOC.sub(" ", line))
    return cwd


def targets(cmd: str, cwd: str | os.PathLike, removed: bool = False) -> list[Path]:
    """Absolute paths the line writes (or, with `removed`, deletes or moves away), as far as the text shows."""
    here, out, typed = Path(cwd), [], cmd
    cmd, bodies = _split_heredocs(cmd)
    for n, (line, body) in enumerate(bodies):  # a body is data, unless an interpreter reads it
        if py := re.search(r"(?:^|[\s/;&|])python[\d.]*(?:\s+-\w*)*((?<=\s-)(?:\s+[^\s<>|;&]+)+)?\s*<<", line):
            args = [t.strip("'\"") for t in (py.group(1) or "").split()]
            if args:
                body = re.sub(r"\b(?:sys\.)?argv\[([1-9])\]", lambda k: repr(args[int(k.group(1)) - 1]) if int(k.group(1)) <= len(args) else k.group(0), body)
            at = _folder(typed, n, here)
            for t in _python(body, removed):
                p = Path(os.path.normpath(at / os.path.expanduser(t)))
                out.append(p if p.exists() or not (q := Path(os.path.normpath(here / os.path.expanduser(t)))).exists() else q)
        elif re.search(r"(^|[\s/;&|])(ba|z|da)?sh(\s+-\w*)*\s*<<", line):
            out += targets(body, _folder(typed, n, here), removed)
    for s in segments(_mark(cmd)):
        toks = s["tokens"]
        i = program(toks)
        if i is not None and toks[i] in ("cd", "pushd"):
            to = _args(toks[i + 1:])
            here = here / os.path.expanduser(to[0]) if to else Path.home()
            continue
        found = _removed(toks, here) if removed else _tool_targets(toks) + REDIRECT.findall(s["text"])
        if i is not None and os.path.basename(toks[i]) in ("bash", "sh", "zsh", "dash"):
            k = next((k for k in range(i + 1, len(toks)) if re.match(r"^-[a-z]*c$", toks[k])), None)
            if k is not None and k + 1 < len(toks):
                out += targets(toks[k + 1], here, removed)
                found = [] if removed else REDIRECT.findall(" ".join(toks[k + 2:]))
            k = next((k for k in range(i + 1, len(toks)) if toks[k].startswith("<<<")), None)
            if k is not None:
                out += targets(toks[k][3:] or " ".join(toks[k + 1:k + 2]), here, removed)
        for t in found:
            t = os.path.expanduser(t.strip("'\"`").rstrip(")"))
            if t and t not in QUIET and not t.startswith("/dev/fd"):
                out += _spelled_out(Path(os.path.normpath(here / t)))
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
    if r.as_posix() in PROTECTED_FILES or r.parts[0] in PROTECTED_DIRS or r.name.startswith(("integrity.", ".integrity.", ".audit-here")):
        return r.as_posix()
    return None


def scratch(path: Path, m: Mission) -> bool:
    """A file in the system's temporary folder and outside the project: not a change to what is measured."""
    return rel_to(path, Path(tempfile.gettempdir())) is not None and rel_to(path, m.root.parent) is None


def new_note(path: Path, m: Mission) -> bool:
    """A Markdown file that does not exist yet, in the project's root, docs/ or notes/: it cannot change what the program does.

    Elsewhere a new .md can be input (a prompt folder), and CLAUDE.md or AGENTS.md would change what Claude does.
    """
    root = m.root.resolve().parent
    p = Path(path)
    return (p.suffix.lower() == ".md" and not os.path.lexists(p) and p.stem.upper() not in ("CLAUDE", "CLAUDE.LOCAL", "AGENTS")
            and p.parent.resolve() in (root, root / "docs", root / "notes"))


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


def unconfirmed(path: str | Path, mission: dict) -> str:
    """Why a project file may not change yet: a mission is open and its goal is not (or no longer) confirmed."""
    if mission.get("mode") == "light" and not mission.get("confirmation_stale") and not mission.get("provisional_over"):
        from . import flags
        if flags.on("provisional_goal"):
            return (f"aiperf method gate: the original was not timed yet, so {path} may not change yet. Run `perfctl measure` first: it works with the goal as provisional until the user "
                    "confirms it.")
    why = ("the goal, guards, budget or thresholds changed after the user confirmed them" if mission.get("confirmation_stale")
           else "the user took the yes back, or its goal changed after the original was measured (then put it back as it was)" if mission.get("provisional_over") else "the user has not confirmed its goal")
    return (f"aiperf method gate: a mission is open and {why}, so {path} may not change yet. Show the user the target, guards and budget and "
            "ask them to run `perfctl confirm-slo --by <name>` (you cannot run it). `perfctl next` shows whether they have; check it once, "
            "do not wait in a loop. A benchmark or measuring script goes in `.perf/bench/`, which needs no contract. "
            "To edit outside the mission, ask them to run `perfctl pause`.")


ONLY_PERFCTL = ("Only perfctl ends a mission: finish it with `perfctl close`; if the user wants to end it here, `perfctl close --stopped \"<reason>\"`. "
                "To edit outside the mission, ask the user to run `perfctl pause`")


def _ends_the_mission(cmd: str, m: Mission, cwd: str | os.PathLike, paths: list[Path]) -> str | None:
    """Would the line take the mission away, or write mission.json where its content cannot be judged?"""
    mission, root = m.mission_path.resolve(), m.root.resolve()
    for p in removals(cmd, cwd):
        p = p.resolve()
        if p in (mission, root) or p in root.parents:
            return (f"aiperf: this would remove {'mission.json' if p == mission else 'the mission folder .perf/'}. {ONLY_PERFCTL}. "
                    "For `git clean`, add `-e .perf`; for `git stash`, leave out untracked files.")
    if any(p.resolve() == mission for p in paths) and m.mission_path.exists() and m.mission().get("status") != "draft":
        return ("aiperf: the user confirmed this goal, so a shell command may not write .perf/mission.json. "
                f"{ONLY_PERFCTL}. To propose another goal, change it with the Edit tool; the user then has to confirm it again.")
    return None


def status_change(m: Mission, new: str) -> str | None:
    """Why this new text of mission.json may not be written: it claims an end, or takes one back."""
    try:
        said = json.loads(new).get("status")
    except (ValueError, AttributeError):
        return None  # not valid JSON: the hook after the write says so, and until then every gate refuses
    try:
        now = m.status()
    except Damaged:  # no record to go by, and the old text is unreadable
        now = None
    ended = ("done", "stopped")
    if said == now or not (said in ended or now in ended):
        return None
    if now in ended:
        return f"aiperf: this mission is {now} and stays as it was. Start a new one with `perfctl start` or `perfctl init`; the old record is kept."
    return f"aiperf: mission.json may not set the status to {said!r}. {ONLY_PERFCTL}."


def decide(cmd: str, m: Mission, cwd: str | os.PathLike, method_gate: bool = True) -> str | None:
    """Why this command may not write what it writes, or None."""
    paths = targets(cmd, cwd)
    for p in paths:
        r = protected(p, m)
        if r:
            return (f"aiperf: .perf/{r} changes only through perfctl (ratchet and audit trail) or, for approvals, by a human. "
                    "Ledgers, baseline, verdicts and approvals are never edited: use scripts/perfctl.py verdict/baseline instead.")
    if redact.held(cmd) and any(rel_to(p, m.root) is not None for p in paths):
        return ("aiperf: this would store a password or key in .perf/. Leave it in the shell's environment and give the recipe its name: "
                "\"pass_env\": [\"HF_TOKEN\"].")
    if m.exists():
        why = _ends_the_mission(cmd, m, cwd, paths)
        if why:
            return why
    if not method_gate or not m.exists():
        return None
    mi = m.mission()
    if mi.get("status") not in ("active", "draft"):
        return None
    for p in paths:
        if judges_the_mission(p, m):
            return (f"aiperf: {p} is part of the harness that judges this mission, so it cannot change while the mission is active, "
                    "even under a contract. Improve the harness separately with /perf-improve.")
    if mi.get("tracing"):
        return None
    draft = mi["status"] == "draft"
    hit = next((p for p in paths if is_project_code(p, m)), None)
    if hit and not draft:
        from . import light
        if light.on(m):
            why = light.closed(m)
            return f"aiperf: this command changes {hit}, but {why}" if why else None
    if hit:
        from . import contract
        ready, bad = ([], None) if draft else contract.usable(m)
    if hit and not ready:
        if draft:
            return unconfirmed(hit, mi)
        from . import snapshot
        if snapshot.lost(m):
            return f"aiperf method gate: {snapshot.lost_text(m)}."
        if bad:
            return f"aiperf method gate: this command changes {hit}, but {bad}"
        return (f"aiperf method gate: this command changes {hit}, and no experiment contract is open, so no change may be made yet. "
                "Run the loop: baseline -> profile -> diagnose -> plan (write .perf/contracts/NNN.json) -> then change one thing. "
                "After a reject, perfctl puts the files back itself. A benchmark or measuring script goes in `.perf/bench/`, which needs no contract. "
                "To edit outside the loop, ask the user to run `perfctl pause`.")
    return None


def changes_project(cmd: str, m: Mission, cwd: str | os.PathLike) -> bool:
    return any(is_project_code(p, m) for p in targets(cmd, cwd))
