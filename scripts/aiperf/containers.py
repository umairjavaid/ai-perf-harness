"""Hold containers to the guard's budget, however a job starts them.

A container is a child of the container daemon, not of the guard: the guard's cgroup, process-tree watch and kill do not
reach it. So the limits go on the container itself (book ch. 3, "Memory Isolation and Avoiding the OOM Killer"), and the guard
keeps its id to stop it. A start in the recipe's own command is rewritten before it runs. For one inside a script, a make target or
`bash -c`, `wrappers` puts a small `docker` in front of the real one on the job's PATH, which rewrites the call the same way.
A program that talks to the daemon directly, or calls /usr/bin/docker by its full path, is not seen.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GIB = 1024 ** 3
RUNTIMES = ("docker", "podman", "nerdctl", "docker-compose", "podman-compose")
STARTS = ("run", "create", "start", "restart", "up", "watch", "unpause")


class GuardRefused(ValueError):
    """The guard will not start this command as written."""


_BOOL_FLAGS = {"--rm", "-i", "-t", "-it", "-ti", "--init", "--privileged", "--read-only", "-P", "--publish-all", "-d", "--detach", "--tty", "--interactive",
               "--no-healthcheck", "--oom-kill-disable", "--quiet", "-q", "--replace", "--rmi", "--env-host", "--no-hosts"}
_GLOBAL_BOOL = {"-D", "--debug", "--tls", "--tlsverify", "--remote", "-r"}
_COMPOSE_BOOL = {"--compatibility", "--dry-run", "--all-resources", "--verbose"}


def _size_gb(v: str) -> float | None:
    got = re.match(r"^([\d.]+)\s*([bkmgt]?)i?b?$", v.strip().lower())
    if not got:
        return None
    return float(got.group(1)) * {"": 1 / GIB, "b": 1 / GIB, "k": 1 / 1024 ** 2, "m": 1 / 1024, "g": 1, "t": 1024}[got.group(2)]


def _split(words: list[str], flags: set) -> tuple[list[str], list[str]]:
    """(options, the rest): options end at the first word that is neither an option nor an option's value."""
    i = 0
    while i < len(words) and words[i].startswith("-"):
        bundle = flags is _BOOL_FLAGS and re.fullmatch(r"-[ditqP]+", words[i])  # -dit
        i += 1 if "=" in words[i] or words[i] in flags or bundle else 2
    return words[:i], words[i:]


def parse(cmd: list) -> tuple[list[str], str, list[str]] | None:
    """(program and its options, what it starts, the arguments) for a command that starts a container; None for any other."""
    words = [str(x) for x in cmd]
    name = Path(words[0]).name if words else ""
    if name not in RUNTIMES:
        return None
    head, rest = words[:1], words[1:]
    if not name.endswith("-compose"):
        opts, rest = _split(rest, _GLOBAL_BOOL)
        head += opts
        if rest[:1] == ["container"]:
            rest = rest[1:]
        if rest[:1] != ["compose"]:
            return (head, rest[0], rest[1:]) if rest and rest[0] in ("run", "create", "start", "restart", "unpause") else None
        head, rest = [*head, "compose"], rest[1:]
    opts, rest = _split(rest, _COMPOSE_BOOL)
    return ([*head, *opts], "compose", rest) if rest and rest[0] in STARTS else None


def contain(cmd: list, b: dict, detached_ok: bool = False) -> tuple[list, str | None]:
    """Make a container start obey the budget. Returns (command, file with the container's id), or (cmd, None) for other commands."""
    got = parse(cmd)
    if got is None:
        return list(cmd), None
    head, what, rest = got
    if what in ("run", "create"):
        return _run(head, what, rest, b, detached_ok or what == "create")
    if what == "compose":
        return _compose(head, rest, b, detached_ok), None
    for name in [x for x in rest if not x.startswith("-")]:  # start, restart, unpause: it exists already, with the limits it was made with
        got = _ask([*head, "inspect", "--format", "{{.HostConfig.Memory}}", name])
        has = float(got.strip()) / GIB if got and re.fullmatch(r"\d+", got.strip()) else 0
        if not 0 < has <= b["memory_cap_gb"] + 0.01:
            raise GuardRefused(f"container {name} exists already and {'has no memory limit' if not has else f'may take {has:.1f} GB'}; the safe budget is "
                               f"{b['memory_cap_gb']} GB. Make a new one with `docker run`, which gets the limit")
    return list(cmd), None


def _ask(argv: list[str], timeout: int = 60, cwd: str | None = None) -> str | None:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _run(head: list[str], what: str, words: list[str], b: dict, detached_ok: bool) -> tuple[list, str]:
    opts, rest = _split(words, _BOOL_FLAGS)
    ours = []  # they go first, so an option this parser does not know cannot push them behind the image's name

    def value(*names):
        for j, t in enumerate(opts):
            for n in names:
                if t == n and j + 1 < len(opts):
                    return opts[j + 1]
                if t.startswith(n + "="):
                    return t.split("=", 1)[1]
                if len(n) == 2 and re.match(rf"^{n}[\d.]+[bkmgBKMG]?$", t):
                    return t[2:]
        return None

    if not detached_ok and any(t in ("-d", "--detach", "--detach=true") or re.match(r"^-[a-zA-Z]*d[a-zA-Z]*$", t) for t in opts):
        raise GuardRefused("a detached container (-d) outlives the guard: run it in the foreground so the guard can stop it")
    cap = b["memory_cap_gb"]
    mem = value("--memory", "-m")
    if mem is not None:
        got = _size_gb(mem)
        if not got or got > cap:
            raise GuardRefused(f"container --memory {mem} is above the safe budget of {cap} GB")
    else:
        ours += [f"--memory={max(256, int(cap * 1024))}m"]
    if value("--memory-swap") is None:
        ours += [f"--memory-swap={value('--memory', '-m') or str(max(256, int(cap * 1024))) + 'm'}"]  # equal to memory: no swap
    if value("--cpus") is None and value("--cpuset-cpus") is None and b.get("cpus"):
        ours += [f"--cpuset-cpus={','.join(map(str, b['cpus']))}"]
    cid = value("--cidfile")
    if cid is None:
        fd, cid = tempfile.mkstemp(prefix="aiperf-cid-", dir=b.get("ids"))
        os.close(fd)
        os.unlink(cid)  # docker refuses an existing cidfile
        ours += [f"--cidfile={cid}"]
    return [*head, what, *ours, *opts, *rest], cid


def _compose(head: list[str], rest: list[str], b: dict, detached_ok: bool) -> list[str]:
    """`compose` has no option for a limit: resolve the project's files, add the limit to each service, and use the result."""
    if not detached_ok and rest[0] == "up" and any(t in ("-d", "--detach", "--wait") for t in rest):
        raise GuardRefused("a detached deployment (up -d) outlives the guard: run it in the foreground so the guard can stop it")
    if not detached_ok and rest[0] in ("start", "restart", "unpause"):
        raise GuardRefused("`compose " + rest[0] + "` leaves its containers running after the guard: use `compose up` in the foreground")
    at = os.path.abspath(b.get("cwd") or os.getcwd())  # where the job starts: the compose file is found from there
    text = _ask([*head, "--profile", "*", "config", "--format", "json"], cwd=at) or _ask([*head, "config", "--format", "json"], cwd=at)
    try:
        doc = json.loads(text or "")
        services = doc["services"]
    except (ValueError, KeyError, TypeError):
        raise GuardRefused("`compose config --format json` did not answer, so its containers cannot be given a memory limit. Fix the compose file, use "
                           "Docker Compose v2, or start the service with `docker run`") from None
    cap = b["memory_cap_gb"]
    for name, s in services.items():
        own = ((s.get("deploy") or {}).get("resources") or {}).get("limits") or {}
        has = [x for x in (s.get("mem_limit"), own.get("memory")) if x]
        if any(not _size_gb(str(x)) or _size_gb(str(x)) > cap for x in has):
            raise GuardRefused(f"service {name} asks for {has[0]} bytes of memory, above the safe budget of {cap} GB")
        limit = has[0] if has else str(int(max(0.25, cap) * GIB))
        if own.get("memory"):
            s.pop("mem_limit", None)
        else:
            s["mem_limit"] = limit
        s.setdefault("memswap_limit", limit)  # equal to memory: no swap
        if b.get("cpus") and not (s.get("cpus") or s.get("cpuset") or own.get("cpus")):
            s["cpuset"] = ",".join(map(str, b["cpus"]))
    fd, path = tempfile.mkstemp(prefix="aiperf-compose-", suffix=".json", dir=b.get("ids"))  # mode 0600: it holds the services' environment
    with os.fdopen(fd, "w") as f:
        json.dump(doc, f)
    keep, i = [], 0
    while i < len(head):  # the resolved file replaces -f; everything else stays
        if head[i] in ("-f", "--file") and "compose" in " ".join(head[:i]):
            i += 2
            continue
        if not head[i].startswith("--file="):
            keep.append(head[i])
        i += 1
    named = any(x in ("-p", "--project-name") or x.startswith("--project-name=") for x in keep)
    where = any(x == "--project-directory" or x.startswith("--project-directory=") for x in keep)
    out = [*keep, *([] if named or not doc.get("name") else ["-p", doc["name"]]), *([] if where else ["--project-directory", at]), "-f", path]
    if b.get("ids"):
        Path(b["ids"], "compose-" + Path(path).name).write_text(json.dumps(out))  # how to stop it
    return [*out, *rest]


def wrappers(path: str, b: dict) -> str | None:
    """A folder with a `docker` (and so on) that holds each start to the budget, to go first on the job's PATH. None without a runtime here."""
    real = {n: shutil.which(n, path=path) for n in RUNTIMES}
    real = {n: p for n, p in real.items() if p}
    if not real:
        return None
    d = tempfile.mkdtemp(prefix="aiperf-containers-")
    (Path(d) / "ids").mkdir()
    (Path(d) / "budget.json").write_text(json.dumps({"memory_cap_gb": b["memory_cap_gb"], "cpus": b.get("cpus"), "ids": str(Path(d) / "ids")}))
    for n, p in real.items():
        sh = Path(d) / n  # a plain shell test first: `docker exec` in a loop must not pay for starting Python
        sh.write_text(f'#!/bin/sh\ncase " $* " in {"|".join(f"*{chr(92)} {s}{chr(92)} *" for s in STARTS)}) '
                      f'exec {shlex.quote(sys.executable)} -I {shlex.quote(str(Path(__file__).resolve()))} {shlex.quote(d)} {shlex.quote(p)} "$@";; esac\n'
                      f'exec {shlex.quote(p)} "$@"\n')
        sh.chmod(0o755)
    return d


def started(d: str | None) -> list[tuple[str, str]]:
    """(runtime, id) of the containers the job started through the wrappers."""
    out = []
    for f in sorted((Path(d) / "ids").glob("aiperf-cid-*")) if d else []:
        try:
            cid, runtime = f.read_text().strip(), f.with_name("runtime-" + f.name)
            if cid:
                out.append((runtime.read_text() if runtime.exists() else "docker", cid))
        except OSError:
            pass
    return out


def stop_all(d: str | None) -> None:
    """The guard stopped the job: stop what it started through the wrappers too."""
    for runtime, cid in started(d):
        _ask([runtime, "kill", cid], 30)
    for f in sorted((Path(d) / "ids").glob("compose-*")) if d else []:
        _ask([*json.loads(f.read_text()), "kill"], 60)


def kill_container(runtime: str, cidfile: str | None) -> None:
    try:
        cid = Path(cidfile).read_text().strip() if cidfile else ""
    except OSError:
        cid = ""
    if cid:
        _ask([runtime, "kill", cid], 30)


def main(argv: list[str]) -> None:
    """What a wrapper runs: <folder> <real program> <arguments>."""
    d, real, args = argv[0], argv[1], argv[2:]
    b = json.loads((Path(d) / "budget.json").read_text())
    try:
        cmd, cid = contain([real, *args], b, detached_ok=True)
    except GuardRefused as e:
        sys.stderr.write(f"perfctl: the resource guard refused this container: {e}\n")
        sys.exit(125)
    if cid and Path(cid).parent == Path(b["ids"]):
        Path(cid).with_name("runtime-" + Path(cid).name).write_text(real)
    os.execv(real, cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
