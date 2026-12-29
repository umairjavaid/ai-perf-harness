"""Hold containers to the guard's budget, however a job starts them.

A container is a child of the container daemon, not of the guard: the guard's cgroup, process-tree watch and kill do not
reach it. So the limits go on the container itself (book ch. 3, "Memory Isolation and Avoiding the OOM Killer"), and the guard
keeps its id to stop it. A start in the recipe's own command is rewritten before it runs. For one inside a script, a make target or
`bash -c`, `wrappers` puts a small `docker` in front of the real one on the job's PATH, which rewrites the call the same way.
The job itself is given no way to the daemon (`closed`): a program that calls /usr/bin/docker by its full path or uses Docker's API finds nobody
there. Only the wrapper knows the real address. What the job started ends with it.
"""
from __future__ import annotations

import contextlib
import fcntl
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
MOST_PROCESSES = 4096
# Where programs look for a container daemon or the user's service manager, which would start something outside the guard for them.
NOBODY = "unix:///nonexistent/aiperf-guard-allows-containers-only-through-the-docker-command.sock"
WAYS_OUT = {"DOCKER_HOST": NOBODY, "CONTAINER_HOST": NOBODY, "CONTAINERD_ADDRESS": NOBODY[7:], "XDG_RUNTIME_DIR": None, "DBUS_SESSION_BUS_ADDRESS": None}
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


def closed(env: dict) -> dict:
    """The environment for a job, without a way to a service that would start processes outside the guard."""
    return {**{k: v for k, v in env.items() if k not in WAYS_OUT}, **{k: v for k, v in WAYS_OUT.items() if v}}


def _inside(path: str) -> bool:
    """A mount that would give the container the machine: its whole disk, or a container daemon."""
    p = os.path.realpath(os.path.expanduser(path)) if path.startswith(("/", "~", ".")) else ""
    return p == "/" or p.endswith(("docker.sock", "podman.sock", "containerd.sock", "crio.sock")) or p in ("/run", "/var/run", "/proc", "/sys", "/etc", "/var", "/var/lib/docker")


def _no_way_out(words: list[str]) -> None:
    """Refuse options that lift the limits from inside: the container could then change the machine or start others."""
    text = " ".join(words)
    if re.search(r"--privileged(?!=false)|--cap-add[= ](CAP_)?(ALL|SYS_ADMIN)\b|--cgroup-parent|--oom-kill-disable(?!=false)|--cgroupns[= ]host", text):
        raise GuardRefused("--privileged, --cap-add ALL or SYS_ADMIN, --cgroup-parent, --cgroupns host and --oom-kill-disable let a container out of its limits")
    for t, after in zip(words, [*words[1:], ""]):
        got = re.match(r"(?:--volume=|-v=?|--mount=)(.+)", t)
        value = got.group(1) if got else after if t in ("-v", "--volume", "--mount") else ""
        src = re.search(r"(?:^|,)(?:source|src)=([^,]+)", value)
        if value and _inside(src.group(1) if src else value.split(":")[0]):
            raise GuardRefused(f"the mount {value} gives the container the machine or its container daemon: mount the project's folder instead")


def _cpus(text: str) -> set[int]:
    out: set[int] = set()
    for part in filter(None, text.split(",")):
        a, _, z = part.partition("-")
        out |= set(range(int(a), int(z or a) + 1)) if a.isdigit() and (z or a).isdigit() else {-1}
    return out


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
    names = [x for x in rest if not x.startswith("-")]
    if b.get("ids") and what == "start":
        _note(b["ids"], head[0], names)
    for name in names:  # start, restart, unpause: it exists already, with the limits it was made with
        got = _ask([*head, "inspect", "--format", "{{.HostConfig.Memory}}", name])
        has = float(got.strip()) / GIB if got and re.fullmatch(r"\d+", got.strip()) else 0
        if not 0 < has <= b["memory_cap_gb"] + 0.01:
            raise GuardRefused(f"container {name} exists already and {'has no memory limit' if not has else f'may take {has:.1f} GB'}; the safe budget is "
                               f"{b['memory_cap_gb']} GB. Make a new one with `docker run`, which gets the limit")
        _room(has, b)
    return list(cmd), None


def _note(ids: str, runtime: str, names: list[str]) -> None:
    """Remember containers that exist already and that the job starts, so that they are stopped with it."""
    for name in names:
        if (_ask([runtime, "inspect", "--format", "{{.State.Running}}", name]) or "").strip() == "true":
            continue
        fd, path = tempfile.mkstemp(prefix="aiperf-cid-", dir=ids)
        with os.fdopen(fd, "w") as f:
            f.write(name)
        Path(path).with_name("runtime-" + Path(path).name).write_text(runtime)


def _running(ids: str) -> float:
    """GB that the job's running containers may take together."""
    total, all_ = 0.0, started(str(Path(ids).parent))
    if len(all_) > 1:  # one question for all, so that a start does not take longer after each earlier one; without an answer every container is asked about
        for runtime in {r for r, _ in all_}:
            now = _ask([runtime, "ps", "--no-trunc", "--format", "{{.ID}} {{.Names}}"])
            if now is not None:
                on = [w for line in now.splitlines() for w in line.replace(",", " ").split()]
                all_ = [(r, c) for r, c in all_ if r != runtime or any(w == c or len(c) >= 12 and w.startswith(c) for w in on)]
    for runtime, cid in all_:
        got = (_ask([runtime, "inspect", "--format", "{{.State.Running}} {{.HostConfig.Memory}}", cid]) or "").split()
        if len(got) == 2 and got[0] == "true" and got[1].isdigit():
            total += int(got[1]) / GIB
    for f in Path(ids).glob("want-*"):  # being started right now: the client runs, the container has no id yet
        pid, gb = f.read_text().split()
        cid = f.with_name(f.name[5:])
        if not (cid.exists() and cid.read_text().strip()) and int(pid) != os.getpid() and os.path.exists(f"/proc/{pid}"):
            total += float(gb)
    return total


def _room(want: float, b: dict) -> None:
    """The containers of one job share its budget: each has its own limit, so the limits must add up to no more than that."""
    has = _running(b["ids"]) if b.get("ids") else 0
    if has and has + want > b["memory_cap_gb"] + 0.01:
        raise GuardRefused(f"containers of this job may take {has:.2f} GB already and this one {want:.2f} GB more; the safe budget is {b['memory_cap_gb']} GB for "
                           "all of them. Give each its own --memory, so that they fit together")


def _ask(argv: list[str], timeout: int = 60, cwd: str | None = None) -> str | None:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _within(cpus, b: dict) -> bool:
    """Does the container's own CPU limit (`--cpus 1`) keep it at or below the cores that the guard allows?"""
    try:
        return 0 < float(cpus) <= len(b["cpus"])
    except (TypeError, ValueError):
        return False


def _sees_all(b: dict) -> None:
    if b.get("ids"):
        Path(b["ids"], "all-cores").touch()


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
    _no_way_out(opts)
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
    if what == "run":
        want = _size_gb(mem) if mem is not None else max(0.25, cap)
        _room(want, b)
    if value("--pids-limit") is None:
        ours += [f"--pids-limit={MOST_PROCESSES}"]
    mine = value("--cpuset-cpus")
    if b.get("cpus"):
        if mine is not None and not _cpus(mine) <= set(b["cpus"]):
            raise GuardRefused(f"--cpuset-cpus {mine} takes cores kept for the system; the job may use {','.join(map(str, b['cpus']))}")
        if mine is None and _within(value("--cpus"), b):  # its own limit holds it below ours, and a program that counts the cores would run with other threads than by hand
            ours += [] if value("--cpu-shares", "-c") else ["--cpu-shares=128"]
            _sees_all(b)
        elif mine is None:
            ours += [f"--cpuset-cpus={','.join(map(str, b['cpus']))}"]
    cid = value("--cidfile")
    if cid is None:
        fd, cid = tempfile.mkstemp(prefix="aiperf-cid-", dir=b.get("ids"))
        os.close(fd)
        os.unlink(cid)  # docker refuses an existing cidfile
        ours += [f"--cidfile={cid}"]
    if what == "run" and b.get("ids") and Path(cid).parent == Path(b["ids"]):
        Path(cid).with_name("want-" + Path(cid).name).write_text(f"{os.getpid()} {want}")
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
    if any(t.startswith("--scale") for t in rest):
        raise GuardRefused("--scale starts more containers than the compose file says: set `scale` and `mem_limit` in the file")

    def own_limit(s):
        return s.get("mem_limit") or (((s.get("deploy") or {}).get("resources") or {}).get("limits") or {}).get("memory")

    def copies(s):
        return int(s.get("scale") or (s.get("deploy") or {}).get("replicas") or 1)

    named_gb = sum((_size_gb(str(own_limit(s))) or 0) * copies(s) for s in services.values() if own_limit(s))
    without = sum(copies(s) for s in services.values() if not own_limit(s))
    share = max(0.0, cap - named_gb) / without if without else 0  # the services share the budget
    if named_gb > cap + 0.01 or without and share < 0.1:
        raise GuardRefused(f"the services' memory limits add up to {named_gb:.2f} GB{' and others have none' if without else ''}; the safe budget is {cap} GB for all of them")
    limits = {}
    for name, s in services.items():
        _no_way_out([*(["--privileged"] if s.get("privileged") else []), *(["--cgroup-parent"] if s.get("cgroup_parent") else []),
                     *(["--oom-kill-disable"] if s.get("oom_kill_disable") else []), *[f"--cap-add={c}" for c in s.get("cap_add") or []],
                     *[f"--volume={v if isinstance(v, str) else v.get('source') or 'none'}" for v in s.get("volumes") or []]])
        own = ((s.get("deploy") or {}).get("resources") or {}).get("limits") or {}
        has = [x for x in (s.get("mem_limit"), own.get("memory")) if x]
        if any(not _size_gb(str(x)) or _size_gb(str(x)) > cap for x in has):
            raise GuardRefused(f"service {name} asks for {has[0]} bytes of memory, above the safe budget of {cap} GB")
        limit = has[0] if has else str(int(share * GIB))
        limits[name] = _size_gb(str(limit)) or 0
        s.setdefault("pids_limit", MOST_PROCESSES)
        if own.get("memory"):
            s.pop("mem_limit", None)
        else:
            s["mem_limit"] = limit
        s.setdefault("memswap_limit", limit)  # equal to memory: no swap
        if b.get("cpus") and not s.get("cpuset") and _within(s.get("cpus") or own.get("cpus"), b):
            s.setdefault("cpu_shares", 128)
            _sees_all(b)
        elif b.get("cpus") and not s.get("cpuset"):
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
    if rest[0] == "run":
        _room(next((limits[t] for t in rest[1:] if t in limits), share), b)
    if b.get("ids"):
        Path(b["ids"], "compose-" + Path(path).name).write_text(json.dumps(out))  # how to stop it
    return [*out, *rest]


def wrappers(env: dict, b: dict) -> str | None:
    """A folder with a `docker` (and so on) that holds each start to the budget, to go first on the job's PATH. None without a runtime here."""
    real = {n: shutil.which(n, path=env.get("PATH") or os.defpath) for n in RUNTIMES}
    real = {n: p for n, p in real.items() if p}
    if not real:
        return None
    d = tempfile.mkdtemp(prefix="aiperf-containers-")
    (Path(d) / "ids").mkdir()
    (Path(d) / "budget.json").write_text(json.dumps({"memory_cap_gb": b["memory_cap_gb"], "cpus": b.get("cpus"), "ids": str(Path(d) / "ids")}))
    way = "".join(f"export {k}={shlex.quote(env[k])}\n" if k in env else f"unset {k}\n" for k in WAYS_OUT)  # the job itself does not get these
    for n, p in real.items():
        sh = Path(d) / n  # a plain shell test first: `docker exec` in a loop must not pay for starting Python
        sh.write_text(f'#!/bin/sh\n{way}case " $* " in {"|".join(f"*{chr(92)} {s}{chr(92)} *" for s in STARTS)}) '
                      f'exec {shlex.quote(sys.executable)} -I {shlex.quote(str(Path(__file__).resolve()))} {shlex.quote(d)} {shlex.quote(p)} "$@";; esac\n'
                      f'exec {shlex.quote(p)} "$@"\n')
        sh.chmod(0o755)
    return d


def _by_wrapper(d: str, runtime: str) -> str:
    """The wrapper knows the daemon that the job's containers run in, which may not be the guard's own."""
    w = Path(d) / Path(runtime).name
    return str(w) if w.exists() else runtime


def started(d: str | None) -> list[tuple[str, str]]:
    """(runtime, id) of the containers the job started through the wrappers."""
    out = []
    for f in sorted((Path(d) / "ids").glob("aiperf-cid-*")) if d else []:
        try:
            cid, runtime = f.read_text().strip(), f.with_name("runtime-" + f.name)
            if cid:
                out.append((_by_wrapper(d, runtime.read_text() if runtime.exists() else "docker"), cid))
        except OSError:
            pass
    for f in sorted((Path(d) / "ids").glob("compose-*")) if d else []:
        try:
            cmd = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        cmd[0] = _by_wrapper(d, cmd[0])
        out += [(cmd[0], cid) for cid in (_ask([*cmd, "ps", "--quiet"]) or "").split() if (cmd[0], cid) not in out]
    return out


def end_all(d: str | None) -> int:
    """The job ended by itself: end the containers it left running. Returns how many."""
    n = 0
    for runtime, cid in started(d):
        if (_ask([runtime, "inspect", "--format", "{{.State.Running}}", cid]) or "").strip() == "true":
            with contextlib.suppress(OSError):
                _ask([runtime, "stop", "--time", "10", cid], 60)
                n += 1
    return n


def stop_all(d: str | None) -> None:
    """The guard stopped the job: stop what it started through the wrappers too."""
    for runtime, cid in started(d):
        _ask([runtime, "kill", cid], 30)
    for f in sorted((Path(d) / "ids").glob("compose-*")) if d else []:
        cmd = json.loads(f.read_text())
        _ask([_by_wrapper(d, cmd[0]), *cmd[1:], "kill"], 60)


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
        with open(Path(d) / "lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # two starts at once must not both see an empty budget
            cmd, cid = contain([real, *args], b, detached_ok=True)
    except GuardRefused as e:
        sys.stderr.write(f"perfctl: the resource guard refused this container: {e}\n")
        sys.exit(125)
    if cid and Path(cid).parent == Path(b["ids"]):
        Path(cid).with_name("runtime-" + Path(cid).name).write_text(real)
    os.execv(real, cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
