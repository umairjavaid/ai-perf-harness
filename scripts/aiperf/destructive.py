"""Commands that destroy, publish or leak something outside the project (docs/AUDIT.md, F4).

livecheck.py asks this module about each simple command. It judges the program a command starts and its arguments, not words
in the text, so a note or a search that names `mkfs` passes. It reads one line: a script, a make target or a variable set
elsewhere hides what it does. This prevents accidents; it is not a security boundary (docs/DESIGN_PROPOSALS.md, DP-1).
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
import tempfile
from pathlib import Path

SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
CONTAINERS = {"docker", "podman", "nerdctl"}
DISK = re.compile(r"^/dev/(sd|hd|vd|xvd|nvme|mmcblk|disk|mapper|dm-|md)")
FORMATTERS = re.compile(r"^(mkfs(\..+)?|mke2fs|mkswap|wipefs|fdisk|sfdisk|sgdisk|gdisk|parted|blkdiscard|shred)$")
FIREWALL = {"iptables": r"-[ADFIPXZNRE]|--(append|delete|flush|insert|policy|delete-chain|zero|new-chain|replace)",
            "nft": r"add|create|insert|replace|delete|destroy|flush|reset|-f|--file",
            "ufw": r"enable|disable|reload|reset|allow|deny|reject|limit|delete|insert|default|route",
            "firewall-cmd": r"--(add|remove|set|reload|complete-reload|panic-on|permanent|delete|new|change).*"}
PUBLISH = [
    (r"gh pr (merge|close|create|comment|edit|ready|reopen|review)", "changing a pull request"),
    (r"gh (issue|release|repo|secret|variable|workflow|run|gist|label) (create|delete|edit|close|reopen|comment|upload|archive|rename|set|remove|run|enable|"
     r"disable|cancel|rerun|transfer|sync|fork)", "changing something on GitHub"),
    (r"gh api .*(-X|--method)[ =]?(POST|PUT|PATCH|DELETE)", "changing something on GitHub"),
    (r"(npm|pnpm|yarn|bun)( npm)? (publish|unpublish|deprecate)|twine upload|(cargo|uv|poetry|flit|hatch) (publish|yank)|gem (push|yank)", "publishing a package"),
    (r"(hf|huggingface-cli) (upload|upload-large-folder|repo delete|repo-files delete|repo create)", "changing something on Hugging Face"),
]
CREDENTIALS = re.compile(
    r"(^|/)(\.aws/credentials|\.ssh/(id_\w+|[^/]+\.pem|\*)|\.netrc|\.git-credentials|\.docker/config\.json|\.kube/config|\.config/gh/hosts\.yml|"
    r"gcloud/(credentials\.db|application_default_credentials\.json)|huggingface/(token|stored_tokens)|\.huggingface/token|\.claude/\.credentials\.json|"
    r"\.pypirc|\.npmrc)(?!\.pub)(?![\w.-])|^/etc/g?shadow\b|^/proc/[^/]+/environ\b")
SHOWS = {"cat", "tac", "nl", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "sed", "awk", "gawk", "cut", "sort", "strings", "xxd", "od", "hexdump",
         "base64", "cp", "mv", "ln", "scp", "rsync", "tar", "zip", "curl", "wget", "nc", "jq", "yq", "tr", "openssl"}
SEARCH = {"grep", "egrep", "fgrep", "rg", "sed", "awk", "gawk", "jq", "yq"}  # their first argument is a pattern
TOKEN_PRINTERS = re.compile(r"^(gh auth token|gh auth status .*(-t|--show-token)|gcloud auth (application-default )?print-(access|identity)-token|"
                            r"aws configure export-credentials|aws configure get \S*(secret|token)\S*|hf auth token)( |$)")
FETCH = {"curl", "wget"}


def _hit(scope: str, what: str) -> list[dict]:
    return [{"scope": scope, "what": what}]


def _path(word: str, here: Path | None) -> Path | None:
    """The absolute path a word names, or None when only the shell knows (a variable, or a folder the line changed to that way)."""
    word = re.sub(r"\$(HOME|TMPDIR|PWD)\b|\$\{(HOME|TMPDIR|PWD)\}",
                  lambda mm: {"PWD": str(here or "$PWD"), "TMPDIR": tempfile.gettempdir(), "HOME": str(Path.home())}[mm.group(1) or mm.group(2)], word)
    word = os.path.expanduser(word)
    if "$" in word or "`" in word or (here is None and not os.path.isabs(word)):
        return None
    return Path(os.path.normpath(os.path.join(here or "/", word)))


def _within(p: Path, root: Path) -> bool:
    try:
        return p != root and p.is_relative_to(root)
    except ValueError:
        return False


def _delete(words: list[str], here: Path | None, project: Path) -> list[dict]:
    """Deleting whole folders outside the project and the temporary folders."""
    home = Path.home()
    project, scratch = project.resolve(), {Path(t).resolve() for t in (tempfile.gettempdir(), "/tmp", "/var/tmp", "/dev/shm")}
    out = []
    for w in words:
        p = _path(w, here)
        if p is None:
            continue
        everything = p.name in ("*", ".*") or p.name == "{*,.*}"
        base = p.parent if everything else p
        # A folder's own link is deleted, not what it points to; the way to it may go through links.
        real = (base.parent.resolve() / base.name) if base.name and not everything else base.resolve()
        if real == Path("/") or real.parent == Path("/") and real not in scratch or real == home.resolve() or real in home.resolve().parents:
            return _hit("system", f"deleting {w}: a system folder or a whole home folder")
        found = [real] if everything or not re.search(r"[*?\[]", str(p)) else [Path(x).parent.resolve() / Path(x).name for x in glob.glob(str(p))[:200]]
        for q in found:
            inside = q == project or _within(q, project) or any(_within(q, s) for s in scratch)
            if not inside and not out:
                out = _hit("host", f"deleting {w}, outside the project and the temporary folders")
    return out


def _foreign(pid: int) -> bool:
    """A running process that no Claude session started: Claude Code sets CLAUDECODE=1 for what its shell starts, and children inherit it."""
    if pid == 1:
        return True
    try:
        return b"CLAUDECODE=1" not in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except (FileNotFoundError, ProcessLookupError):
        return False  # not running, or a system without /proc: nothing to go by
    except OSError:
        return True  # another user's


def _stop_process(name: str, args: list[str]) -> list[dict]:
    pids, what = [], "stopping a process that this session did not start"
    if name == "kill":
        if any(re.match(r"^(-0|-l|-L|--list|--table)$", a) for a in args) or any(a == "-s" and b == "0" for a, b in zip(args, args[1:])):
            return []
        if args and re.match(r"^-(\d+|[A-Z][A-Z0-9+-]*)$", args[0]) and len(args) > 1:
            args = args[1:]  # the signal
        args = [a for k, a in enumerate(args) if a not in ("--", "-s", "-n") and not (k and args[k - 1] in ("-s", "-n"))]
        if "-1" in args:
            return _hit("system", "stopping every process")
        pids = [abs(int(a)) for a in args if re.match(r"^-?\d+$", a)]
    else:
        keep = [a for a in args if not re.match(r"^-(\d+|(SIG)?[A-Z]{3,}\d*)$", a) and a not in ("-e", "--echo", "-q", "-v", "-w", "-I", "-i")
                and not a.startswith("--signal")]
        if not keep or any("$" in a or "`" in a for a in keep):
            return []
        try:
            r = subprocess.run(["pgrep", *(["-x"] if name == "killall" else []), *keep], capture_output=True, text=True, timeout=3)
            pids = [int(x) for x in r.stdout.split() if x.isdigit()]
        except (OSError, subprocess.SubprocessError):
            return []
    return _hit("host", what) if any(_foreign(p) for p in pids if p != os.getpid()) else []


def _container(text: str) -> list[dict]:
    if re.search(r"\s(run|create|exec)\s", text):
        if re.search(r"\s--privileged(?!=false)\b|\s--cap-add[= ](CAP_)?(ALL|SYS_ADMIN)\b|\s--device[= ]/dev/(sd|nvme|vd|mem|kmem)", text):
            return _hit("host", "a container with control over this machine (privileged)")
        if re.search(r"\s(-v|--volume)[= ]?/:|\bsource=/,|\bsrc=/,|docker\.sock", text):
            return _hit("host", "a container that can write to the whole machine")
    if re.search(r"\s(system|image|volume|builder|container|network|buildx)\s+prune\b", text):
        return _hit("host", "deleting container data that other work may need (prune)")
    if re.search(r"\svolume\s+(rm|remove)\s+(?!(-\S+\s+)*aiperf-)", text):
        return _hit("host", "deleting a container volume")
    return []


def _reads_credentials(name: str, args: list[str], text: str, here: Path | None, project: Path) -> list[dict]:
    secret = _hit("secret", "reading credentials")
    if TOKEN_PRINTERS.match(" ".join([name, *args])):
        return secret
    if re.match(r"(python|pypy)[\d.]*$|^(perl|ruby|node)$", name):
        return secret if any(CREDENTIALS.search(w) for w in re.findall(r"[~\w./*-]+", text)) else []
    skip = next((k for k, a in enumerate(args) if not a.startswith("-")), None) if name in SEARCH else None
    for k, a in enumerate(args):
        before = args[k - 1] if k else ""
        if k == skip or before in ("-i", "-F") and name in ("scp", "rsync", "ssh") or not (name in SHOWS or before == "<" or a.startswith("<")):
            continue
        p = _path(re.sub(r"^(<|@|\w+=@?)", "", a), here)
        if p is not None and CREDENTIALS.search(str(p)) and not _within(p, project):
            return secret
    return []


def _runs_stdin(name: str, args: list[str]) -> bool:
    words = [a for a in args if not a.startswith(("-", ">", "2>"))]
    if name in SHELLS:
        return not words or any(re.match(r"^-[a-z]*s[a-z]*$", a) for a in args)
    return bool(re.match(r"(python|pypy)[\d.]*$|^(perl|ruby|node)$", name)) and not words and not {"-m", "-c", "-e"} & set(args)


def hits(segs: list[dict], here: Path, project: Path) -> list[list[dict]]:
    """For each simple command of one line, what it would destroy, publish or leak."""
    from .livecheck import program, segments
    out, fetched, at = [], False, here
    for k, s in enumerate(segs):
        toks, text, found = s["tokens"], s["text"], []
        i = program(toks)
        fetched = fetched and s.get("sep") in ("|", "|&")
        if i is None:
            out.append(found)
            continue
        name, args = toks[i].rsplit("/", 1)[-1], toks[i + 1:]
        call = " ".join([name, *args])
        if name in ("cd", "pushd"):
            to = [a for a in args if not a.startswith("-")]
            at = _path(to[0], at) if to else Path.home()
        elif name == "rm" and (any(re.match(r"^-[a-zA-Z]*[rR]", a) for a in args) or "--recursive" in args):
            found = _delete([a for a in args if not a.startswith("-")], at, project)
        elif name == "find" and ("-delete" in args or re.search(r"-exec(dir)?\s+(\S*/)?rm\b", call)):
            found = _delete([a for a in args[:next((j for j, a in enumerate(args) if a.startswith("-")), len(args))]], at, project)
        elif name in ("kill", "pkill", "killall"):
            found = _stop_process(name, [a for a in args if not re.match(r"^\d?>", a)])
        elif name in CONTAINERS:
            found = _container(call + " ")
        elif FORMATTERS.match(name) and any(a.startswith("/dev/") for a in args) and not {"-l", "--list", "print", "-n", "--no-act"} & set(args) \
                and not (name == "wipefs" and len(args) == 1):
            found = _hit("system", "formatting or wiping a disk")
        elif name.replace("ip6tables", "iptables") in FIREWALL and any(re.fullmatch(FIREWALL[name.replace("ip6tables", "iptables")], a) for a in args) \
                or name in ("iptables-restore", "ip6tables-restore"):
            found = _hit("system", "firewall change")
        elif name == "crontab" and "-l" not in args:
            found = _hit("host", "changing scheduled jobs")
        found = found or [h for pat, what in PUBLISH if re.match(rf"(?:{pat})(?=\s|$)", call) for h in _hit("cluster", what)][:1]
        if any(DISK.match(re.sub(r"^(of=|\d?>+\|?)", "", a)) and (a.startswith(("of=", ">", "1>")) or j and re.fullmatch(r"\d?>+\|?", args[j - 1]) or name == "tee")
               for j, a in enumerate(args)):
            found = _hit("system", "writing to a disk device")
        found = found or _reads_credentials(name, args, text, at, project)
        if name in SHELLS or name == "eval":
            c = next((j for j, a in enumerate(args) if re.match(r"^-[a-z]*c$", a)), None) if name != "eval" else -1
            inner = " ".join(args) if c == -1 else args[c + 1] if c is not None and c + 1 < len(args) else ""
            if re.search(r"(\$\(|`)\s*(curl|wget)\b", inner):
                found = found or _hit("host", "running a program straight from the internet")
            elif inner:
                found = found or [h for f in hits(segments(inner), at or here, project) for h in f]
        after = segs[k + 1] if k + 1 < len(segs) else None
        if (fetched and _runs_stdin(name, args) or (name in SHELLS or name in ("source", ".")) and args[-1:] == ["<"] and after and after.get("sep") == "("
                and program(after["tokens"]) is not None and after["tokens"][program(after["tokens"])].rsplit("/", 1)[-1] in FETCH):
            found = found or _hit("host", "running a program straight from the internet")
        fetched = fetched or name in FETCH
        out.append(found)
    return out
