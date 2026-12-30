"""Classify shell commands by permission class: observe, sandbox or live.

Live commands change a real cluster, deployment, or machine-wide setting. The harness blocks
them unless a human-written approval in .perf/approvals/ names the command, or the mission marks
this host or kube context as the sandbox.
"""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from . import destructive, pywrites, redact
from .state import Mission, perf_dir, read_json

# (regex, scope, description). scope 'host' = a machine-wide setting; 'cluster' = shared infrastructure; 'secret' = credentials (no sandbox mark covers it);
# 'system' = privileged or machine-level changes (sudo, drivers, kernel modules, packages, reboot). 'system' is gated
# even outside a mission and even on a sandbox host: only a human approval or the human running it themselves.
HUMAN_ONLY = "approvals, the SLO confirmation, sandbox marks and pause are decided by a human only"
ONLY_NAMED = ("If this command only says it in a text, such as an answer or a report, write \"the line that confirms the goal\" there instead of the command itself, and run it again")
PACKAGES = "system package change"
LIVE_PATTERNS = [
    (r"\bkubectl\b.*\b(apply|create|delete|patch|replace|scale|rollout(?!\s+(?:status|history)\b)|edit|set|label|annotate|drain|cordon|taint)\b", "cluster", "kubectl mutation"),
    (r"\bhelm\b.*\b(install|upgrade|uninstall|rollback|delete)\b", "cluster", "helm release change"),
    (r"\bterraform\b.*\b(apply|destroy)\b", "cluster", "terraform apply/destroy"),
    (r"\bscontrol\b.*\b(update|create|delete|reconfigure)\b", "cluster", "SLURM control change"),
    (r"\bnvidia-smi\b.*(\s-pl\b|--power-limit|\s-lgc\b|--lock-gpu-clocks|\s-rgc\b|\s-lmc\b|\s-ac\b|\s-rac\b|\s-pm\b|--persistence-mode|\s-e\b|--ecc-config|\s-c\b|--compute-mode|\s-mig\b|\bmig\b\s+-(cgi|dgi|cci|dci)|\s-r\b|--gpu-reset)", "host", "nvidia-smi device setting"),
    (r"\bnvidia-cuda-mps-control\b", "host", "MPS daemon control"),
    (r"\bsysctl\b.*(\s-w\b|\s--write\b|\s-p\b|\s--(?:system|load)\b)|\bsysctl\b(?:\s+(?:-\S+|[\w./][\w./-]*))*\s+[A-Za-z_]\w*[./][\w./-]*=", "host", "kernel parameter write"),
    (r"(>|\btee\b)\s*/(proc|sys)/", "host", "write to /proc or /sys"),
    (r"\bsystemctl\b.*\b(start|stop|restart|reload|enable|disable|mask|isolate)\b", "host", "service change"),
    (r"\b(cpupower|tuned-adm)\b.*\b(frequency-set|idle-set|set|profile)\b", "host", "CPU power policy"),
    (r"\bethtool\b\s+-[GKLCAs]\b", "host", "NIC setting"),
    (r"\bip\s+link\s+set\b", "host", "NIC link change"),
    (r"\b(docker|podman)\b\s+push\b", "cluster", "image push"),
    (r"(^|[;&|]\s*|\s)(sudo|doas|pkexec)\s", "system", "privileged command (sudo)"),
    (r"(^|[;&|(]\s*|\bsudo\s+|\bsystemctl\s+)(reboot|shutdown|poweroff|halt|kexec)\b", "system", "reboot or shutdown"),
    (r"\b(modprobe|rmmod|insmod)\b", "system", "kernel module change"),
    (r"\b(ubuntu-drivers|nvidia-installer|dkms)\b\s+(install|autoinstall|remove|uninstall|add|build)", "system", "GPU driver install"),
    (r"\b(apt|apt-get|dnf|yum|zypper|pacman|snap)\b(?:\s+-\S+(?:\s+[\w:.-]+=\S+)?)*\s+(install|reinstall|autoremove|remove|purge|upgrade|dist-upgrade|-S|refresh)", "system", PACKAGES),
    (r"\bupdate-initramfs\b|\bgrub-(install|mkconfig)\b|\bupdate-grub\b", "system", "boot configuration change"),
    (r"\bperfctl(\.py)?\b.*\s(approve(-fallback)?|confirm-slo|sandbox|pause|resume|allow-live-load)\b", "approval", HUMAN_ONLY),
    (r"\bperfctl(\.py)?\b.*\sverify\b.*\s--accept\b", "approval", "accepting protected files changed outside perfctl is decided by a human only"),
]

# Judged only when the command starts a program that could act on them: `grep "docker restart" notes.md` reads.
_READ_ONLY_EXEC = (r"(?:\S+/)?(?:cat|ls|ps|df|du|env|printenv|nvidia-smi|head|tail|grep|free|uptime|lscpu|numactl\s+-H|hostname|date|id|uname|"
                   r"ip\s+addr|ibstat|curl\s+-s\S*\s+\S*(?:localhost|127\.0\.0\.1)\S*)(?:\s|$)")
_OWN = r"\s+(?!(?:-\S+\s+(?:\d+\s+)?)*aiperf-[\w.-]+(?:\s+aiperf-[\w.-]+)*\s*$)"  # containers the mission started itself, named aiperf-*
ACTING_PATTERNS = [
    (r"\b(docker|podman)\b\s+(?:container\s+)?(restart|stop|kill|pause|unpause|update)\b" + _OWN, "host", "stopping or restarting a container"),
    (r"\b(docker|podman)\b\s+(?:container\s+)?rm\b.*\s(-\w*f\w*|--force)\b" + _OWN, "host", "removing a running container"),
    (r"\b(docker|podman)(-|\s+)compose\b.*\s(up|down|restart|stop|start|kill|rm|scale)\b", "host", "changing a compose deployment"),
    (r"\bdocker\b\s+(service|stack|swarm|node)\s+(create|update|scale|rm|remove|deploy|rollback|init|join|leave|promote|demote)\b", "cluster", "Docker Swarm change"),
    (r"\bkubectl\b.*\sexec\b(?!.*\s--\s+" + _READ_ONLY_EXEC + ")", "cluster", "running a command inside a live pod"),
    (r"\bkubectl\b.*\s(run|debug|cp|autoscale|expose|uncordon)\s", "cluster", "kubectl mutation"),
    (r"\baws\b(?:\s+--\S+(?:\s+\S+)?)*\s+[\w-]+\s+(terminate|delete|stop|start|reboot|run|create|modify|update|put|attach|detach|associate|"
     r"disassociate|register|deregister|cancel|scale|set|remove|reset|restore|send|execute|invoke)(-[\w-]+)?\b", "cluster", "AWS change"),
    (r"\baws\b.*\ss3\s+(rm|rb|mb)\b|\baws\b.*\ss3\s+(cp|mv|sync)\s+(?!s3://)\S+\s+s3://", "cluster", "writing to an S3 bucket"),
    (r"\bgcloud\b(?!\s+config\b)(?!.*\s(ssh|scp)\s)(?:\s+\S+)*?\s(create|delete|update|stop|start|reset|resize|suspend|resume|deploy|move|patch|"
     r"set-[\w-]+|add-[\w-]+|remove-[\w-]+)(\s|$)", "cluster", "Google Cloud change"),
    (r"\b(gsutil|gcloud\s+storage)\b.*\s(rm|rb|mb)\s", "cluster", "deleting from or creating a storage bucket"),
    (r"\baz\b\s+(?!(login|account\s+(show|list|set))\b)(?:[\w-]+\s+)+?(create|delete|update|start|stop|restart|deallocate|scale|upgrade)(\s|$)", "cluster", "Azure change"),
    (r"\bgit\b(?:\s+(?:-[cC]|--(?:git-dir|work-tree|namespace|exec-path))\s+\S+|\s+--?[\w-]+(?:=\S+)?)*\s+push\b", "cluster", "publishing commits to a shared repository"),
]
READERS = {"grep", "egrep", "fgrep", "rg", "cat", "echo", "printf", "less", "head", "tail", "man", "jq", "wc", "ls", "which"}
HUMAN_COMMANDS = {"approve", "approve-fallback", "confirm-slo", "sandbox", "pause", "resume", "allow-live-load"}
UNKNOWN = re.compile(r"[$`*?\[]")  # part of a word the shell fills in later

DRY_RUN = re.compile(r"--dry-run(=(client|server|true))?(?=\s|$)|\bhelm\b.*\b(template|lint|diff)\b|\bterraform\b\s+plan\b")
KUBE_CTX = re.compile(r"--(?:kube-)?context[= ](\S+)")
SEPARATORS = ";&|()\n"
NESTED = re.compile(r"[;&|\n`]|\$\(")


ANSI_C = re.compile(r"(?<![\\\w$])\$'((?:[^'\\]|\\.)*)'", re.S)


def _plain(found) -> str:
    """bash reads $'a\\x20b' as 'a b', so the text is judged with its escapes filled in."""
    try:
        text = re.sub(r"\\e|\\E", "", found.group(1)).encode("latin-1", "backslashreplace").decode("unicode_escape")
    except (UnicodeDecodeError, ValueError):
        return found.group()
    return "'" + text.replace("'", "'\"'\"'") + "'"  # always quoted, so that the quotes of the line stay in pairs


CONSTANT = re.compile(r"""\$\(\s*(echo|printf)\s+([\w./:=@,+%'" -]+?)\s*\)|`\s*(echo|printf)\s+([\w./:=@,+%'" -]+?)\s*`""")


def _spoken(found) -> str:
    """$(echo delete) is the word that it prints, so the line is judged with that word in its place."""
    how, words = found.group(1) or found.group(3), re.sub(r"['\"]", "", found.group(2) or found.group(4)).split()
    while words and (words[0] in ("-n", "-e", "--") or how == "printf" and "%" in words[0]):
        words.pop(0)
    return " ".join(words)


def filled(cmd: str) -> str:
    """The line with everything in it that is fixed text written another way."""
    cmd = ANSI_C.sub(_plain, cmd).replace("\\\n", " ")
    for _ in range(4):  # one inside another
        cmd, before = CONSTANT.sub(_spoken, cmd), cmd
        if cmd == before:
            break
    return cmd


ASSIGN = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.S)
VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
WRAPPERS = {"env", "sudo", "doas", "nohup", "time", "exec", "command", "builtin", "nice", "ionice", "stdbuf", "setsid", "timeout", "then", "do", "else", "{", "!"}


def program(tokens: list[str]) -> int | None:
    """Index of the program a simple command starts, past assignments and wrappers such as env and timeout."""
    after_wrapper = False
    for i, t in enumerate(tokens):
        name = t.rsplit("/", 1)[-1]
        if ASSIGN.match(t):
            continue
        if name in WRAPPERS:
            after_wrapper = True
            continue
        if after_wrapper and (t.startswith("-") or re.match(r"^\d+(\.\d+)?[smhd]?$", t)):
            continue
        return i
    return None


def _expand(segs: list[dict]) -> list[dict]:
    """Fill in variables the same line sets, so `P=perfctl.py; python3 $P confirm-slo` is judged as what it runs."""
    known: dict[str, str] = {}
    out = []
    for s in segs:
        toks = [VAR.sub(lambda mm: known.get(mm.group(1) or mm.group(2), mm.group(0)), t) for t in s["tokens"]]
        body = toks[1:] if toks[0] in ("export", "declare", "local", "readonly") else toks
        sets = [ASSIGN.match(t) for t in body if not t.startswith("-")]
        if sets and all(sets):
            known.update({mm.group(1): mm.group(2) for mm in sets if not UNKNOWN.search(mm.group(2))})
            for mm in sets:
                if UNKNOWN.search(mm.group(2)):
                    known.pop(mm.group(1), None)
        out.append(dict(s, tokens=toks, text=" ".join(toks)))
    return out


def segments(cmd: str) -> list[dict]:
    """Split a shell line into its simple commands, each judged on its own.

    `nested` marks a command with more shell inside a quoted argument (bash -c '...', "$(...)").
    It cannot be taken apart safely, so it gets no dry-run, sandbox or approval exemption.
    """
    lex = shlex.shlex(filled(cmd), posix=True, punctuation_chars=SEPARATORS)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    out, cur, sep, seps = [], [], "", []
    try:
        for tok in lex:
            if tok and set(tok) <= set(SEPARATORS):
                out.append(cur)
                seps.append(sep)
                cur, sep = [], tok
            else:
                cur.append(tok)
    except ValueError:  # unbalanced quotes: judge the whole line, with no exemptions
        return [{"tokens": cmd.split(), "text": cmd, "nested": True}]
    out.append(cur)
    seps.append(sep)
    return _expand([{"tokens": t, "text": " ".join(t), "nested": any(NESTED.search(x) for x in t), "sep": sp} for t, sp in zip(out, seps) if t])


def platform_patterns() -> list:
    """Live patterns each platform adapter adds (TPU VM create/delete, ...). Always on, whatever the active platform."""
    from . import platforms
    return [pat for cls in platforms.ORDER for pat in cls.risky_commands]


def _hits(text: str) -> list[dict]:
    flat = " ".join(text.split("\n"))
    return [{"scope": scope, "what": desc} for pat, scope, desc in LIVE_PATTERNS + platform_patterns() if re.search(pat, flat)]


# Programs that run a command given to them as text. For any other program a quoted argument with spaces is data.
RUNNERS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "eval", "ssh", "su", "xargs", "parallel", "watch", "tmux", "screen", "script", "flock",
           "find", "srun", "salloc", "sbatch", "mpirun", "mpiexec", "pdsh", "clush", "ansible", "docker", "podman", "nerdctl", "kubectl", "oc",
           "gcloud", "aws", "az", "adb", "uv", "perl", "ruby", "node", "make", "just", "crontab", "at", "batch", "trap", "source"}


def _runs_text(tokens: list[str]) -> bool:
    names = {t.rsplit("/", 1)[-1] for t in tokens if t and not re.search(r"\s", t)}
    return bool(names & RUNNERS) or any(re.match(r"(python|pypy)[\d.]*$", n) for n in names)


def _acting_hits(s: dict) -> list[dict]:
    toks = s["tokens"]
    i = program(toks)
    if i is None and not s["nested"]:
        return []
    reads = i is not None and toks[i].rsplit("/", 1)[-1] in READERS
    if reads and not s["nested"]:
        return []
    if not _runs_text(toks) and not (i is not None and UNKNOWN.search(toks[i])):
        # A note, a JSON answer or a commit message may name a live command. Only $(...) and backticks inside it would run.
        toks = [t for t in toks if not re.search(r"\s", t) or "$(" in t or "`" in t]
        if reads and not any("$(" in t or "`" in t for t in toks):
            return []
    flat = " ".join(" ".join(toks).split("\n"))
    return [{"scope": scope, "what": desc} for pat, scope, desc in ACTING_PATTERNS if re.search(pat, flat)]


ONLY_HELP = re.compile(r"""(?:do\s+)?(?:[\w./-]*python[\d.]*\s+)?["']?[\w./-]*\bperfctl(?:\.py)?["']?\s+["']?\$\{?\w+\}?["']?\s+(?:-h|--help)(?:\s+2>&1)?""")


def _human_hits(s: dict) -> list[dict]:
    """A human-only perfctl command whose program name is hidden: in a variable, a pattern, a copy, or inline Python."""
    toks = s["tokens"]
    i = program(toks)
    if i is None:
        return []
    exe = toks[i].rsplit("/", 1)[-1]
    runs = exe.startswith(("python", "perfctl")) or bool(UNKNOWN.search(toks[i])) or exe in ("uv", "bash", "sh", "zsh", "eval", "xargs")
    if not runs:
        return []
    words = set(toks[i + 1:])
    hidden = any(UNKNOWN.search(t) for t in toks[i:i + 3])
    inline = re.search(r"\b(confirm-slo|approve-fallback)\b|\b(cmd_(approve|confirm_slo|sandbox|pause|resume)|slo_confirmed|_switch)\b", s["text"])
    k = next((k for k, t in enumerate(toks) if re.search(r"(^|/)perfctl(\.py)?$", t)), None)
    if not s["nested"] and ONLY_HELP.fullmatch(s["text"].strip()):
        return []  # perfctl answers any line that ends so with its help
    unknown = k is not None and len(toks) > k + 1 and re.match(r"[$`]", toks[k + 1])  # which command it is can only be seen when it runs
    if inline or unknown or (hidden and words & HUMAN_COMMANDS):
        return [{"scope": "approval", "what": HUMAN_ONLY}]
    return []


def _asks_for_help(s: dict) -> bool:
    """`perfctl confirm-slo --help` and nothing more: it prints text and decides nothing."""
    toks = [t for t in s["tokens"] if t not in ("2>", "2>/dev/null")]
    i = program(toks)
    if s["nested"] or i is None:
        return False
    if re.match(r"python[\d.]*$", toks[i].rsplit("/", 1)[-1]):
        i += 1
    rest = toks[i:]
    return (len(rest) == 3 and rest[0].rsplit("/", 1)[-1] in ("perfctl", "perfctl.py") and rest[1] in HUMAN_COMMANDS | {"verify"}
            and rest[2] in ("-h", "--help"))


_BEFORE = r"^(\s*(?:(?:mkdir\s+-p|cd)\s+[\w./ -]+&&\s*)*"
_HERE = r"\s*<<\s*(['\"]?)(\w+)\3\s*$"
DATA_FILE = re.compile(_BEFORE + r"cat\s*>>?\s*['\"]?([\w./-]*(?:\.(?:json|jsonl|md|txt|csv|log|[Dd]ockerfile)|\bDockerfile[\w.-]*))['\"]?)" + _HERE)
STDIN_BUILD = re.compile(_BEFORE + r"(docker|podman)\s+build\s[^|;&<>]*)" + _HERE)
FILE_BODY = re.compile(r"(^|\n)([^\n|]*\bcat\s*>[^\n|]*)<<-?\s*(['\"]?)(\w+)\3[^\n|]*\n(.*?)\n\4(?=\n|$)", re.S)
# What lets a container or a build reach the machine it runs on.
OTHER_ORDER = re.compile(_BEFORE + r")(?:cat\s*<<\s*(['\"]?\w+['\"]?)\s*(>>?)\s*(\S+)|tee\s+(?:-a\s+)?([^\s-]\S*)\s*<<\s*(['\"]?\w+['\"]?)(?:\s*>\s*/dev/null)?)\s*$")
REACHES_HOST = re.compile(r"(^|\s)(--(privileged|allow|volumes?|volumes-from|mount|pid|ipc|uts|userns|cap-add|security-opt|device)\b|-[a-zA-Z]*v)")


SYSTEM_DIRS = re.compile(r"^/(?:$|(?:usr|etc|var|lib\w*|bin|sbin|opt|root|boot|dev|proc|sys|run)(?:/|$))")
VOLUME = re.compile(r"(?:^|\s)(?:-v|--volume)[ =](\S+)")


def _packages_stay_inside(s: dict) -> bool:
    """A container that sees a project folder of the machine, but none of the folders that packages go to."""
    t, text = s["tokens"], s["text"].replace("$(pwd)", "$PWD")
    if len(t) < 3 or t[0] not in ("docker", "podman") or t[1] not in ("run", "build") or "$(" in text or "`" in text:
        return False
    for mount in VOLUME.findall(text):
        parts = mount.split(":")
        if len(parts) < 2 or not re.match(r"^(\$PWD|\$\{PWD\}|\.|/)", parts[0]) or ".." in mount or any(SYSTEM_DIRS.match(p) for p in parts[:2]):
            return False
    return not REACHES_HOST.search(VOLUME.sub(" ", text))


def _only_writes_data(s: dict) -> bool:
    """`python3 -c` that is understood as a whole: it starts no program, and it writes text or data files only. What it says is not run."""
    t = s["tokens"]
    if len(t) < 3 or not re.match(r"python[\d.]*$", t[0].rsplit("/", 1)[-1]) or t[1] != "-c":
        return False
    known = pywrites.targets(t[2])
    return known is not None and not known[1] and all(re.search(r"\.(json|jsonl|md|txt|csv|log)$", p) for p in known[0])


def in_container(s: dict) -> bool:
    """`docker run|exec|build` without a way out: what it installs stays inside the container or image."""
    t = s["tokens"]
    return (len(t) > 2 and t[0] in ("docker", "podman") and t[1] in ("run", "exec", "build") and not REACHES_HOST.search(s["text"])
            and "$(" not in s["text"] and "`" not in s["text"])


def _could_run(name: str, rest: str) -> bool:
    """Could the rest of the line run the stored file? Containers without a way out cannot; anything unclear can."""
    bodies = "\n".join(mm.group(5) for mm in FILE_BODY.finditer(rest))
    if name in bodies:
        return True
    return any(name in s["text"] or UNKNOWN.search(s["text"]) or set(re.findall(r"[\w-]+", s["text"])) & RUNNERS
               for s in segments(FILE_BODY.sub(r"\1\2", rest)) if not in_container(s) and not _takes_words(s))


def _takes_words(s: dict) -> bool:
    """`./tool answer answer.json`: a program that is given a stored text as its answer reads it."""
    t, i = [re.sub(r"\$\(cat [\w./-]+\)", "words", x) for x in s["tokens"]], program(s["tokens"])
    if i is not None and re.match(r"python[\d.]*$", t[i].rsplit("/", 1)[-1]) and t[i + 1:i + 2] and t[i + 1].endswith(".py"):
        i += 1
    return (i is not None and i + 1 < len(t) and t[i].rsplit("/", 1)[-1] not in RUNNERS | READERS and not re.match(r"(?:python|pypy)[\d.]*$", t[i].rsplit("/", 1)[-1])
            and bool(re.fullmatch(SAY, t[i + 1])) and not any(UNKNOWN.search(x) or ">" in x for x in t))


# Words after which a program is only told something: `./tool answer '...'`, `./tool close --why "..."`. `submit` may hand over a job, so its text counts only as JSON.
SAY = r"(?:answer|report|note|comment|conclude|conclusion|explain|diagnos(?:e|is)|finding|summary)"
SAY_WORD = re.compile(rf"^(?:{SAY}|submit)$")
SAY_OPTION = re.compile(r"^--(?:answer|why|reason|cause|root-cause|notes?|message|comment|summary|explanation|evidence|description|rationale|because|recommendation)$")
TOLD = re.compile(_BEFORE + r"(?:python[\d.]*\s+)?([\w./-]+)\s+" + SAY + r"\b[^|;&<>`$]*)" + _HERE)
QUOTED_BODY = re.compile(r"""\"\$\(cat\s*<<\s*'(\w+)'\n(.*?)\n\1\n?\s*\)\"""", re.S)  # "$(cat <<'EOF' ... EOF)" is the text itself, and the shell expands nothing in it


def _expands(cmd: str) -> bool:
    """Would the shell run something inside this line, `...` or $(...)? Not between single quotes."""
    quote, i = "", 0
    while i < len(cmd):
        c = cmd[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "\\":
            i += 1
        elif c == "`" or cmd.startswith("$(", i):
            return True
        elif c == quote:
            quote = ""
        elif c in "'\"" and not quote:
            quote = c
        i += 1
    return False


def _tells(s: dict, others: list[dict], expands: bool) -> set:
    """Which words of this command are only told to a program, as an answer or a reason. None when its output or a file could carry them to a shell."""
    t, i = s["tokens"], program(s["tokens"])
    if i is None or expands and any("`" in x or "$(" in x for x in t):
        return set()
    if re.match(r"python[\d.]*$", t[i].rsplit("/", 1)[-1]) and t[i + 1:i + 2] and t[i + 1].endswith(".py"):
        i += 1
    plain = [x["tokens"][1:] if x["tokens"][0] in ("do", "then", "else") else x["tokens"] for x in others]
    others = [dict(x, tokens=p) for x, p in zip(others, plain) if p and (p[0] not in ("for", "done", "fi") or any(">" in w for w in p))]
    name = t[i].rsplit("/", 1)[-1]
    if name in RUNNERS | READERS or UNKNOWN.search(t[i]) or re.match(r"(?:python|pypy)[\d.]*$", name) or not _only_read([x for x in others if x["tokens"][:i + 1] != t[:i + 1]]):
        return set()
    verb = t[i + 1] if i + 1 < len(t) and SAY_WORD.match(t[i + 1]) else ""
    told = {k for k in range(i + 1, len(t)) if re.search(r"\s", t[k]) and (verb and (verb != "submit" or _json(t[k])) or SAY_OPTION.match(t[k - 1]))}
    if any(">" in x and k not in told and not re.search(r">/dev/null$", x) and not (x.endswith(">") and t[k + 1:k + 2] in ([], ["/dev/null"])) for k, x in enumerate(t)):
        return set()
    return told


def judged(cmd: str) -> list[dict]:
    """The commands of this line, without what they are only told."""
    expands = _expands(QUOTED_BODY.sub("", cmd))
    segs = segments(without_data(cmd))
    out = []
    for k, s in enumerate(segs):
        told = _tells(s, [x for n, x in enumerate(segs) if n != k and not _joined(segs, n)], expands)
        toks = ["words" if n in told else x for n, x in enumerate(s["tokens"])]
        out.append(dict(s, tokens=toks, text=" ".join(toks), nested=any(NESTED.search(x) for x in toks)) if told else s)
    return out


def without_data(cmd: str) -> str:
    """The line without text that is only stored (`cat > notes.json <<'EOF'`, a Dockerfile) or read by `docker build -`.

    Kept in, and so judged: text the shell expands with $(...), any other kind of file, and a file that the rest of the line
    could run outside a container."""
    cmd = QUOTED_BODY.sub(lambda mm: shlex.quote(mm.group(2)), cmd)
    lines, out, i = [OTHER_ORDER.sub(lambda mm: f"{mm.group(1)}cat {mm.group(3) or '>'} {mm.group(4) or mm.group(5)} <<{mm.group(2) or mm.group(6)}", x)
                     for x in cmd.split("\n")], [], 0
    while i < len(lines):
        stored, build = DATA_FILE.match(lines[i]), STDIN_BUILD.match(lines[i])
        told = TOLD.match(lines[i])
        if told and (told.group(2).rsplit("/", 1)[-1] in RUNNERS or re.match(r"(?:python|pypy)[\d.]*$", told.group(2).rsplit("/", 1)[-1])):
            told = None
        mm = stored or build or told
        end = next((k for k in range(i + 1, len(lines)) if lines[k] == mm.group(4)), None) if mm else None
        body = "\n".join(lines[i + 1:end]) if end is not None else ""
        drop = end is not None and (mm.group(3) or not ("$(" in body or "`" in body))
        if drop and stored:
            drop = not _could_run(mm.group(2).rsplit("/", 1)[-1], "\n".join(lines[:i] + lines[end + 1:]))
        elif drop and build:
            drop = not REACHES_HOST.search(mm.group(1))
        out.append(mm.group(1) if drop else lines[i])
        i = end + 1 if drop else i + 1
    return "\n".join(out)


def stores_text(cmd: str) -> bool:
    """Nothing but `echo`/`printf` into a data file and `git add|commit`: the text is data, whatever command it names."""
    if any(x in cmd for x in ("$(", "`", "$'", '$"', "\n")):
        return False
    try:
        shlex.split(cmd)
    except ValueError:
        return False

    def stores(t: list[str]) -> bool:
        if t[:1] == ["git"]:
            return t[1:2] in (["add"], ["commit"])
        return (t[0] in ("echo", "printf") and len(t) > 3 and t[-2] in (">", ">>") and bool(re.fullmatch(r"[\w./-]+\.(json|jsonl|md|txt|csv|log)", t[-1]))
                and not any(re.match(r"\d*[<>&]", x) for x in t[:-2]))
    return all(stores(s["tokens"]) for s in segments(cmd))


def _only_read(others: list[dict]) -> bool:
    """Is what this command says at most read by the rest of the line? A pipe or a file can carry the text to a shell."""
    def reads(s: dict) -> bool:
        i = program(s["tokens"])
        return not s["nested"] and i is not None and s["tokens"][i].rsplit("/", 1)[-1] in READERS | {"cd"} and not _runs_text(s["tokens"])
    return all(reads(s) for s in others)


def _joined(segs: list[dict], k: int) -> bool:
    """`2>&1` is taken apart at its &, so what follows belongs to the command before it."""
    return 0 < k < len(segs) and segs[k].get("sep") == "&" and segs[k]["tokens"][0] in ("1", "2") and segs[k - 1]["tokens"][-1].endswith(">")


def _after(segs: list[dict], k: int) -> list[dict]:
    """The commands that this one's output is piped to."""
    out = []
    for i, s in enumerate(segs[k + 1:], k + 1):
        if _joined(segs, i):
            continue
        if set(s.get("sep") or "") != {"|"} and s.get("sep") != "|&":
            break
        out.append(s)
    return out


def _said(s: dict, segs: list[dict] | None = None) -> str:
    """The command without its JSON arguments: a report that names a command is data, unless the program runs text that it is given.
    The same for the words that perfctl only writes down."""
    toks, i = s["tokens"], program(s["tokens"])
    segs = segs or [s]
    here = next(k for k, x in enumerate(segs) if x is s)
    words = _noted(s, toks, i)
    if words and _only_read(_after(segs, here)):
        return " ".join("words" if k in words else t for k, t in enumerate(toks))
    if s["nested"] or i is None or UNKNOWN.search(toks[i]) or _runs_text(toks) or not any(map(_json, toks)) or not _only_read([x for k, x in enumerate(segs) if k != here and not _joined(segs, k)]) or any(
            ">" in t and not _json(t) and not re.search(r">/dev/null$", t) and not (t.endswith(">") and toks[k + 1:k + 2] == ["/dev/null"])
            for k, t in enumerate(toks[:-1] if _joined(segs, here + 1) else toks)):
        return s["text"]
    return " ".join(t for t in toks if not _json(t))


NOTES = {"--why", "--because", "--does", "--undid", "--untimed", "--left", "--stopped", "--keep", "--tried"}  # none of these is ever run
PERFCTL = Path(__file__).resolve().parent.parent / "perfctl.py"


def _noted(s: dict, toks: list, i: int | None) -> set:
    """Where this harness's own perfctl is given words for its record, such as the command that undid a change."""
    if s["nested"] or i is None:
        return set()
    if re.match(r"python[\d.]*$", toks[i].rsplit("/", 1)[-1]):
        i += 1
    if i >= len(toks) - 1 or not toks[i].startswith("/") or Path(toks[i]).resolve() != PERFCTL:
        return set()
    end = toks.index("--") if "--" in toks else len(toks)
    return {k for k in range(i + 2, end) if toks[k - 1] in NOTES or toks[k].partition("=")[0] in NOTES and "=" in toks[k] or k == i + 2 and toks[i + 1] in ("check", "start") and not toks[k].startswith("-")}


def _json(token: str) -> bool:
    if token[:1] not in ("{", "["):
        return False
    try:
        return isinstance(json.loads(token), (dict, list))
    except ValueError:
        return False


def _live_segments(cmd: str, cwd=None) -> tuple[list[dict], list[dict]]:
    """Return (live commands, dry-run commands) in the line, started in `cwd`."""
    if stores_text(cmd):
        return [], []
    live, dry, segs = [], [], judged(cmd)
    here = Path(cwd or Path.cwd())
    for s, worse in zip(segs, destructive.hits(segs, here, perf_dir(here).parent)):
        hits = _hits(_said(s, segs)) + _acting_hits(s) + _human_hits(s) + worse
        if in_container(s) or _packages_stay_inside(s):
            hits = [h for h in hits if h["what"] != PACKAGES]
        if _asks_for_help(s) or _only_writes_data(s):
            hits = [h for h in hits if h["scope"] != "approval"]
        hits = [h for i, h in enumerate(hits) if h not in hits[:i]]
        if not hits:
            continue
        is_dry = not s["nested"] and DRY_RUN.search(s["text"]) and all(h["scope"] == "cluster" for h in hits)
        (dry if is_dry else live).append(dict(s, hits=hits))
    return live, dry


def classify(cmd: str, cwd=None) -> dict:
    live, dry = _live_segments(cmd, cwd)
    if live:
        return {"class": "live", "hits": [h for s in live for h in s["hits"]]}
    if dry:
        return {"class": "sandbox", "hits": [h for s in dry for h in s["hits"]], "note": "dry run"}
    return {"class": "observe_or_sandbox", "hits": []}


def _covers(prefix: list[str], tokens: list[str]) -> bool:
    """Whole-token prefix match. The last token may be completed only as an option value (--replicas -> --replicas=4)."""
    if not prefix or len(tokens) < len(prefix) or tokens[:len(prefix) - 1] != prefix[:-1]:
        return False
    last, got = prefix[-1], tokens[len(prefix) - 1]
    return got == last or (last.startswith("-") and got.startswith(last.rstrip("=") + "="))


def approved(segment: dict, cmd: str, m: Mission) -> dict | None:
    """Return the human approval that covers this one command, if any."""
    for p in sorted((m.root / "approvals").glob("*.json")):
        a = read_json(p) or {}
        if a.get("revoked"):
            continue
        for prefix in a.get("command_prefixes", []):
            if prefix.strip() == redact.clean(cmd.strip()):  # the human saw this exact line
                return dict(a, file=str(p))
            if not segment["nested"] and any(_covers(s["tokens"], [redact.clean(t) for t in segment["tokens"]]) for s in segments(prefix)):
                return dict(a, file=str(p))
    return None


def _exempt(s: dict, cmd: str, env: dict, m: Mission) -> str | None:
    """Why this live command may run, or None."""
    scopes = {h["scope"] for h in s["hits"]}
    if scopes == {"host"} and env.get("sandbox_host"):
        return "a human marked this host as the experiment sandbox (perfctl sandbox)"
    if scopes == {"cluster"} and not s["nested"]:
        ctx = KUBE_CTX.findall(s["text"])
        if ctx and set(ctx) <= set(env.get("sandbox_kube_contexts") or []):
            return f"kube context {ctx[0]} is a sandbox context"
    a = approved(s, cmd, m) if m.exists() else None
    return f"approved by {a.get('approved_by')} in {Path(a['file']).name}" if a else None


READS = {"cat", "head", "tail", "ls", "wc", "pwd", "cd", "grep", "jq"}


def only_reads(cmd: str) -> bool:
    """Plain reading, or perfctl's own look at the mission: what stays possible while a mission file is damaged."""
    def reads(s: dict) -> bool:
        t = s["tokens"]
        if s["nested"] or any(set(x) & set("<>$`") for x in t):
            return False
        if re.match(r"python[\d.]*$", t[0].rsplit("/", 1)[-1]):
            t = t[1:]
        return bool(t) and (t[0] in READS or (len(t) == 2 and t[0].rsplit("/", 1)[-1] in ("perfctl", "perfctl.py") and t[1] in ("verify", "next", "status")))
    return all(reads(s) for s in segments(cmd))


def decide_argv(cmd, m: Mission | None = None, cwd=None) -> dict:
    """The same decision for a command that perfctl is about to start itself, from a recipe or an option."""
    return decide(cmd if isinstance(cmd, str) else shlex.join(str(t) for t in cmd), m, cwd)


def human_only_reason(cmd: str, m: Mission | None) -> str:
    """Why a human-only perfctl command is refused, and what to do instead, given where the goal stands."""
    me = Path(__file__).resolve().parents[1] / "perfctl.py"
    text = "nothing in this command line ran, so run its other commands again without the human-only one. "
    mission = m.mission() if m is not None and m.exists() else {}
    if "confirm-slo" in cmd and m is not None and m.tracing():
        return text + "In a session with /perf nothing has to be confirmed: go on with the work"
    if "confirm-slo" not in cmd:
        return text + "Tell the user the exact command and why it is needed, and ask them to run it themselves (`! python3 " + f"{me} ...`)"
    if mission.get("confirmed_by_user"):
        step = "`perfctl next` and carry on"
        if mission.get("mode") == "light" and not m.baseline():
            step = "`perfctl measure` by itself: that one is yours to run"
        return text + f"The user has already confirmed the goal: there is nothing to wait for and nothing to ask them. Run {step}"
    return text + ("Ask the user to run it themselves, for example "
                   f"`! python3 {me} confirm-slo --by <name>`. `perfctl next`, run alone, shows whether the goal is confirmed")


def decide_system(cmd: str, m: Mission | None = None, cwd=None) -> dict:
    """The always-on part of the gate: privileged and machine-level changes, with or without a mission."""
    hits = [h for h in classify(cmd, cwd).get("hits", []) if h["scope"] in ("system", "approval")]
    if not hits:
        return {"allow": True, "hits": []}
    if all(h["scope"] == "approval" for h in hits):
        return {"allow": False, "hits": hits, "reason": human_only_reason(cmd, m)}
    return {"allow": False, "hits": hits, "reason": "machine-level change (sudo, drivers, kernel modules, packages, reboot, disks, firewall, system folders). "
            "The harness never runs these: tell the human the exact command and why, and let them run it"}


def decide(cmd: str, m: Mission | None = None, cwd=None) -> dict:
    """Return {'allow': bool, 'reason': str, ...}. Every live command in the line needs its own reason to run."""
    m = m or Mission()
    cwd = cwd or (m.root.parent if m.exists() else None)
    c = classify(cmd, cwd)
    if c["class"] != "live":
        return {"allow": True, "reason": c.get("note", "not a live command"), **c}
    if any(h["scope"] == "system" for h in c["hits"]):
        return {"allow": False, "reason": decide_system(cmd, m, cwd)["reason"], **c}
    if any(h["scope"] == "approval" for h in c["hits"]):
        return {"allow": False, "reason": human_only_reason(cmd, m), **c}
    env = (m.mission().get("environment") or {}) if m.exists() else {}
    reasons = []
    for s in _live_segments(cmd, cwd)[0]:
        why = _exempt(s, cmd, env, m)
        if not why:
            return {"allow": False, "reason": f"live change without a human approval: `{s['text']}`. Ask Guardrails & Governance, then the "
                                              "human, to approve this exact command (perfctl approve), or run it in the sandbox", **c}
        reasons.append(why)
    return {"allow": True, "reason": "; ".join(dict.fromkeys(reasons)), **c}
