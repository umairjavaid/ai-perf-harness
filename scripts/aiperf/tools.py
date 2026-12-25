"""perfctl tools: the profilers the book's method needs, and setting up the missing ones without sudo.

The loop needs a profile before every change (nsys for the timeline, ncu for kernels against the
hardware ceiling, py-spy and perf for the host side, the PyTorch profiler inside the workload).
When one is missing the harness installs it in user space from conda-forge with a private
micromamba: no sudo, nothing outside the tools directory, nothing on the system PATH. What does
need root (GPU performance counters for ncu, the kernel's perf_event_paranoid, the perf package)
is never run: it is handed to the user as the exact command, with what it changes.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import urllib.request
from pathlib import Path

MICROMAMBA = "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-{arch}"
# name -> conda-forge package that provides it (user space, no sudo)
CONDA = {"nsys": "nsight-systems-cli", "ncu": "nsight-compute", "py-spy": "py-spy"}


def tools_dir() -> Path:
    return Path(os.path.expanduser(os.environ.get("AIPERF_TOOLS_DIR") or "~/.cache/aiperf/tools"))


def which(name: str) -> str | None:
    """A tool on PATH or in the harness's own tools directory."""
    found = shutil.which(name)
    if found:
        return found
    own = tools_dir() / "bin" / name
    return str(own) if own.exists() and os.access(own, os.X_OK) else None


def add_to_path() -> None:
    """Let this process and what it starts find the profilers `perfctl tools --install` set up. Last, so nothing is shadowed."""
    own = str(tools_dir() / "bin")
    parts = (os.environ.get("PATH") or os.defpath).split(os.pathsep)
    if own not in parts and os.path.isdir(own):
        os.environ["PATH"] = os.pathsep.join([*parts, own])


def required(inv: dict) -> list[str]:
    """Profilers the book's method uses on this machine."""
    acc = inv.get("accelerator") or {}
    nvidia = acc.get("kind") == "nvidia" and acc.get("status") == "usable"
    return (["nsys", "ncu"] if nvidia else []) + ["py-spy", "perf"]


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def system_steps(inv: dict) -> list[dict]:
    """Settings only root can change that the profilers need, as exact commands for the user. Never run here."""
    steps = []
    params = _read("/proc/driver/nvidia/params")
    if "RmProfilingAdminOnly: 1" in params:
        steps.append({"for": "ncu", "why": "the NVIDIA driver lets only root read GPU performance counters, so ncu fails "
                                             "with ERR_NVGPUCTRPERM",
                      "commands": ["echo 'options nvidia NVreg_RestrictProfilingToAdminUsers=0' | "
                                   "sudo tee /etc/modprobe.d/aiperf-nvidia-profiling.conf",
                                   "sudo update-initramfs -u", "sudo reboot"],
                      "undo": "sudo rm /etc/modprobe.d/aiperf-nvidia-profiling.conf && sudo update-initramfs -u && sudo reboot"})
    paranoid = _read("/proc/sys/kernel/perf_event_paranoid").strip()
    if paranoid.lstrip("-").isdigit() and int(paranoid) > 2:
        steps.append({"for": "perf, nsys CPU sampling", "why": f"kernel.perf_event_paranoid is {paranoid}, which blocks "
                                                               "CPU sampling for normal users",
                      "commands": ["sudo sysctl kernel.perf_event_paranoid=2"],
                      "undo": f"sudo sysctl kernel.perf_event_paranoid={paranoid} (also resets on reboot)"})
    if not which("perf"):
        steps.append({"for": "perf", "why": "perf ships with the kernel's tools package",
                      "commands": ["sudo apt install linux-tools-$(uname -r) linux-tools-common"],
                      "undo": "sudo apt remove linux-tools-$(uname -r)"})
    return steps


def check(inv: dict, python: str | None = None) -> dict:
    rows = []
    for name in required(inv):
        path = which(name)
        rows.append({"tool": name, "found": bool(path), "path": path,
                     "setup": ("perfctl tools --install" if name in CONDA else "needs sudo, see system_steps") if not path else None})
    if python:
        r = subprocess.run([python, "-c", "import torch.profiler"], capture_output=True, text=True)
        rows.append({"tool": "torch-profiler", "found": r.returncode == 0, "path": python,
                     "setup": None if r.returncode == 0 else "install torch into the workload's environment"})
    return {"tools_dir": str(tools_dir()), "tools": rows, "system_steps": system_steps(inv),
            "missing_user_space": [r["tool"] for r in rows if not r["found"] and r["tool"] in CONDA]}


def _micromamba(bindir: Path) -> Path:
    mm = bindir / "micromamba"
    if mm.exists():
        return mm
    arch = {"x86_64": "64", "aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine())
    if not arch:
        raise RuntimeError(f"no micromamba build for {platform.machine()}")
    bindir.mkdir(parents=True, exist_ok=True)
    tmp = mm.with_suffix(".part")
    with urllib.request.urlopen(MICROMAMBA.format(arch=arch), timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    tmp.chmod(0o755)
    tmp.rename(mm)
    return mm


def install(names: list[str]) -> dict:
    """Install the named profilers from conda-forge into tools_dir(). No sudo; nothing outside that directory."""
    names = [n for n in names if n in CONDA and not which(n)]
    root = tools_dir()
    if not names:
        return {"installed": [], "tools_dir": str(root), "note": "nothing to install"}
    bindir, env = root / "bin", root / "env"
    mm = _micromamba(bindir)
    cmd = [str(mm), "create" if not env.exists() else "install", "-y", "-q", "-p", str(env), "-c", "conda-forge",
           "--root-prefix", str(root / "mamba"), *[CONDA[n] for n in names]]
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, MAMBA_NO_BANNER="1"))
    if r.returncode != 0:
        raise RuntimeError(f"micromamba failed ({r.returncode}): {(r.stderr or r.stdout)[-800:]}")
    subprocess.run([str(mm), "clean", "-a", "-y", "-q", "--root-prefix", str(root / "mamba")], capture_output=True)  # drop the download cache
    done = []
    for n in names:
        hits = [p for p in env.rglob(n) if p.is_file() and os.access(p, os.X_OK)]
        hits.sort(key=lambda p: ("/bin/" not in str(p), len(str(p))))
        if hits:
            link = bindir / n
            if link.exists() or link.is_symlink():
                link.unlink()
            link.symlink_to(hits[0])
            done.append({"tool": n, "path": str(link), "target": str(hits[0])})
    return {"installed": done, "tools_dir": str(root),
            "missing_after": [n for n in names if not which(n)],
            "note": f"profilers live in {bindir}; perfctl and the hooks find them there. Add it to PATH to call them by name."}
