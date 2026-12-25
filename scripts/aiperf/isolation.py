"""Contain a whole unattended session (docs/DESIGN_PROPOSALS.md, DP-1): Claude Code's sandbox runtime (`srt`) inside the session's memory scope.

The sandbox is not ours: srt (npm: @anthropic-ai/sandbox-runtime, beta) and bubblewrap build it. This file writes its settings, starts it with
an allow-listed environment, and proves from the inside that each limit holds before the session starts. A missing limit refuses the start.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import jobenv

ROOT = Path(__file__).resolve().parents[2]
MODEL_HOSTS = ["api.anthropic.com", "claude.ai", "platform.claude.com"]  # the model and its sign-in
NEEDS = {"srt": "npm install -g @anthropic-ai/sandbox-runtime", "bwrap": "the bubblewrap package", "socat": "the socat package", "rg": "the ripgrep package"}


class Refused(RuntimeError):
    """The session cannot be contained as asked."""


def missing() -> list[str]:
    return [f"{n} ({how})" for n, how in NEEDS.items() if not shutil.which(n)]


def _toolchain(home: Path, path: str, cmd: list[str]) -> list[str]:
    """Folders under the hidden home that hold programs: those on PATH, this Python and the command itself."""
    out = set()
    programs = [Path(p) for p in path.split(os.pathsep) if p]
    found = shutil.which(cmd[0], path=path) if cmd else None
    programs += [Path(found).resolve().parent] if found else []
    programs += [Path(sys.prefix) / "bin", Path(sys.base_prefix) / "bin"]
    for p in programs:
        if home in p.parents and p.is_dir():
            top = p.parent if p.name in ("bin", "condabin") else p
            if top in (home, home / ".local"):  # not the whole home folder, and not what programs keep in ~/.local/share
                out |= {str(x) for x in (p, top / "lib") if x.is_dir()}
            else:
                out.add(str(top))
    return sorted(out)


def _memory(home: Path) -> Path:
    """What perfctl remembers across projects (memory.py); lost with the sandbox unless it is opened."""
    base = os.environ.get("AIPERF_MEMORY_DIR")
    return Path(base).expanduser() if base else home / ".aiperf"


def gpu_nodes(which: str | None) -> list[str]:
    """Device files for `--gpu all` or `--gpu 0,1`."""
    if not which:
        return []
    own = glob.glob("/dev/nvidia[0-9]*") + glob.glob("/dev/dri/renderD*") if which == "all" else [f"/dev/nvidia{int(i)}" for i in which.split(",")]
    if not own or not all(os.path.exists(p) for p in own):
        raise Refused(f"--gpu {which}: no such GPU device in /dev")
    shared = ["/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia-uvm-tools", "/dev/nvidia-modeset", *(["/dev/kfd"] if which == "all" else [])]
    return sorted(own) + [p for p in shared if os.path.exists(p)]


def settings(project: Path, tmp: Path, home: Path, cmd: list[str], path: str, hosts=(), reads=(), bwrap: str | None = None) -> dict:
    """What srt gets. A denied path wins inside an allowed one; allowRead opens a part of a hidden folder again."""
    client = [home / ".claude", home / ".claude.json", _memory(home)]
    perf = project / ".perf"
    keep = [perf / "approvals", perf / "isolation.json", project / ".claude", ROOT, *(client[0] / x for x in ("settings.json", "settings.local.json", "plugins", "hooks"))]
    doc = {
        "network": {"allowedDomains": [*MODEL_HOSTS, *hosts], "deniedDomains": [], "allowLocalBinding": True,
                    "allowAllUnixSockets": True},  # Python's worker processes need them; the machine's own are in the hidden /run and /tmp
        "filesystem": {
            "denyRead": [str(p) for p in (home, "/root", "/home", "/run", "/tmp", "/mnt", "/media", "/srv") if Path(p).is_dir()],
            "allowRead": [str(p) for p in (project, tmp, ROOT, *client, *_toolchain(home, path, cmd), *reads)],
            "allowWrite": [str(p) for p in (project, tmp, *client)],
            "denyWrite": [str(p) for p in keep if p.parent.exists() and p != project and p not in project.parents]}}
    if bwrap:
        doc["bwrapPath"] = bwrap
    return doc


def _bwrap_with(nodes: list[str], at: Path) -> str:
    """srt gives the sandbox an empty /dev. This adds the GPU's device files right after it, through srt's own `bwrapPath` setting."""
    extra = " ".join(f"--dev-bind {shlex.quote(n)} {shlex.quote(n)}" for n in nodes)
    at.write_text(f"""#!/bin/bash
a=()
while [ $# -gt 0 ]; do
  if [ "$1" = --dev ] && [ "$2" = /dev ]; then a+=(--dev /dev {extra}); shift 2; else a+=("$1"); shift; fi
done
exec {shlex.quote(shutil.which('bwrap') or 'bwrap')} "${{a[@]}}"
""")
    at.chmod(0o755)
    return str(at)


class Sandbox:
    """The settings, temporary folder and environment of one contained session."""

    def __init__(self, project: Path, cmd: list[str], hosts=(), reads=(), gpu: str | None = None, pass_env=()):
        lacks = missing()
        if lacks:
            raise Refused("an isolated session needs " + "; ".join(lacks))
        home, project = Path.home().resolve(), project.resolve()
        if project == home or project in home.parents:
            raise Refused(f"{project} holds the home folder: start in the project's own folder")
        if os.geteuid() == 0:
            raise Refused("an isolated session runs as an ordinary user, not as root")
        self.nodes = gpu_nodes(gpu)
        (project / ".perf" / "approvals").mkdir(parents=True, exist_ok=True)
        (home / ".claude").mkdir(exist_ok=True)
        _memory(home).mkdir(parents=True, exist_ok=True)
        if not (home / ".claude.json").exists():
            (home / ".claude.json").write_text("{}\n")
        self.own = Path(tempfile.mkdtemp(prefix="aiperf-session-"))  # not visible inside, except for tmp
        self.tmp = self.own / "tmp"
        self.tmp.mkdir()
        login = [k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_"))]
        self.env = jobenv.build(named=[*pass_env, *login])
        self.project, self.cmd, self.secrets = project, cmd, {k: hashlib.sha256(f"{k}={v}".encode()).hexdigest() for k, v in os.environ.items()
                                                              if k not in self.env and len(v) > 5}
        doc = settings(project, self.tmp, home, cmd, self.env.get("PATH", os.defpath), hosts, reads,
                       _bwrap_with(self.nodes, self.own / "bwrap") if self.nodes else None)
        (self.own / "settings.json").write_text(json.dumps(doc, indent=1))
        self.doc = doc

    def argv(self, cmd: list[str]) -> list[str]:
        """srt sets TMPDIR itself, so the session's own folder is named behind it."""
        t = str(self.tmp)
        return [shutil.which("srt"), "--settings", str(self.own / "settings.json"), "env", f"TMPDIR={t}", f"CLAUDE_CODE_TMPDIR={t}", *cmd]

    def close(self) -> None:
        shutil.rmtree(self.own, ignore_errors=True)


def check(box: Sandbox, scope: list[str], cap_gb: float) -> list[dict]:
    """Try each escape from the inside. `scope` is the command prefix that sets the memory limit."""
    home = Path.home().resolve()
    fd, canary = tempfile.mkstemp(prefix=".aiperf-canary-", dir=home)
    os.close(fd)
    host = subprocess.Popen(["sleep", "120"], start_new_session=True)
    try:
        want = {"canary": canary, "pid": host.pid, "project": str(box.project), "secrets": box.secrets, "cap": int(cap_gb * 1024 ** 3), "gpu": box.nodes,
                "home": str(home)}
        r = subprocess.run([*scope, *box.argv([sys.executable, "-I", str(Path(__file__).with_name("isolation_probe.py")), json.dumps(want)])],
                           cwd=box.project, env=box.env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        try:
            rows = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
            raise Refused("the sandbox did not start: " + (" / ".join(tail) or f"exit code {r.returncode}")) from None
        if host.poll() is not None or Path(canary).read_text():
            rows.append({"limit": "outside", "ok": False, "detail": "the check changed a file or stopped a process outside the sandbox"})
        return rows
    finally:
        host.kill()
        host.wait()
        os.unlink(canary)
