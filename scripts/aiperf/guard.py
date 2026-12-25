"""Resource guard: run heavy work without taking the machine down.

A model server or training job that overruns RAM does not fail cleanly on a workstation: it pushes
the desktop into swap, the session freezes, and the kernel OOM killer may pick the compositor
before the job (book ch. 3, "Memory Isolation and Avoiding the OOM Killer"). The guard prevents
that with layered limits:

  1. Budget from the inventory: RAM minus a reserve for the OS and desktop, CPUs minus reserved cores.
  2. Preflight: the job's declared memory need must fit the budget before it starts.
  3. Containment: the job runs in its own process group, niced, pinned to the allowed CPUs, and
     (when systemd user scopes work) in a cgroup with MemoryMax and MemorySwapMax=0.
  4. Watchdog: every 0.2 s it checks the job's resident memory, system MemAvailable, swap growth and
     memory pressure (PSI), and kills the whole process group before any of them reaches the danger
     line. The kill is reported as a guard verdict, not a crash.
Standard library only.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import hwprobe, jobenv

GIB = 1024 ** 3
_CGROUP_OK = None


def budget(inv: dict | None = None, memory_gb: float | None = None, cpus: int | None = None) -> dict:
    """What a guarded job may use on this machine right now."""
    mi = hwprobe.meminfo()
    total = mi.get("MemTotal", 0)
    avail = mi.get("MemAvailable", 0)
    cg = ((inv or {}).get("host") or {}).get("cgroup_limits") or hwprobe.host_info()["cgroup_limits"]
    if cg.get("memory_max_gb"):
        total = min(total, int(cg["memory_max_gb"] * GIB))
        avail = min(avail, total)
    desktop = ((inv or {}).get("display") or hwprobe.display_info()).get("graphical_session", False)
    reserve = max(6 * GIB, int(0.20 * total)) if desktop else max(2 * GIB, int(0.08 * total))
    cap = max(0, min(avail, total) - reserve)
    if memory_gb:
        cap = min(cap, int(memory_gb * GIB))
    allowed = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else list(range(os.cpu_count() or 1))
    keep = 2 if desktop else 1
    if len(allowed) <= 2:
        keep = 0 if not desktop else 1
    use = allowed[: max(1, len(allowed) - keep)]
    if cpus:
        use = use[: max(1, min(cpus, len(use)))]
    return {"memory_cap_gb": round(cap / GIB, 2), "reserve_gb": round(reserve / GIB, 2), "total_gb": round(total / GIB, 2),
            "available_gb": round(avail / GIB, 2), "min_available_gb": round(max(reserve * 0.5, 1 * GIB) / GIB, 2),
            "cpus": use, "cpu_count": len(use), "reserved_cpus": allowed[len(use):], "desktop": desktop,
            "max_swap_growth_gb": 0.5, "max_pressure_pct": 60.0}


def vram_budget(inv: dict | None = None, gpu_index: int = 0, live: list | None = None) -> dict | None:
    """GPU memory a guarded job may use on one NVIDIA GPU right now, or None when it cannot be known.

    The card's free memory minus a reserve. A GPU that also drives the display keeps max(1 GB, 15%)
    for the compositor: a server that takes the whole card freezes the desktop (book ch. 3, "GPU Memory
    Oversubscription, Fragmentation, and Out-of-Memory Handling").
    """
    inv = inv or {}
    if live is None:
        from . import platforms
        live = platforms.for_inventory(inv).memory()
    rows = live
    gpus = (inv.get("nvidia") or {}).get("gpus") or []
    if not rows:
        for g in gpus:
            try:
                rows.append({"index": int(g.get("index", 0)), "total_mib": float(g["memory.total"]), "used_mib": float(g["memory.used"])})
            except (KeyError, ValueError, TypeError):
                pass
    row = next((r for r in rows if r["index"] == gpu_index), None)
    if not row or row["total_mib"] <= 0:
        return None
    meta = next((g for g in gpus if str(g.get("index")) == str(gpu_index)), {})
    display = (str(meta.get("display_active", "")).lower() == "enabled"
               or any(f.get("code") == "GPU_DRIVES_DISPLAY" for f in inv.get("findings") or [])
               or (len(rows) == 1 and (inv.get("display") or {}).get("graphical_session", False) and row["used_mib"] > 64))
    total, used = row["total_mib"] / 1024, row["used_mib"] / 1024
    reserve = max(1.0, 0.15 * total) if display else 0.3
    cap = max(0.0, total - used - reserve)
    return {"gpu_index": gpu_index, "total_gb": round(total, 2), "used_gb": round(used, 2), "reserve_gb": round(reserve, 2),
            "vram_cap_gb": round(cap, 2), "drives_display": bool(display),
            "fraction": round(int(cap / total * 100) / 100, 2), "kill_used_gb": round(total - reserve / 2, 2)}


def cgroup_available() -> bool:
    """True when `systemd-run --user --scope` can place a job in a memory-limited cgroup."""
    global _CGROUP_OK
    if _CGROUP_OK is None:
        if os.environ.get("AIPERF_GUARD_CGROUP", "auto").lower() == "off":
            _CGROUP_OK = False
        else:
            try:
                r = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "-p", "MemoryMax=256M", "true"],
                                   capture_output=True, timeout=15)
                _CGROUP_OK = r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                _CGROUP_OK = False
    return _CGROUP_OK


def job_cgroup(pid: int, root: str = "/sys/fs/cgroup") -> Path | None:
    """The job's own cgroup (v2), or None while it still shares ours."""
    try:
        theirs, ours = (Path(f"/proc/{p}/cgroup").read_text().strip().rsplit("::", 1) for p in (pid, "self"))
    except OSError:
        return None
    return Path(root) / theirs[1].lstrip("/") if len(theirs) == 2 and theirs != ours else None


def oom_kills(cgroup: Path | None) -> int:
    """Processes the kernel killed in this cgroup for going over its memory limit."""
    try:
        for line in (cgroup / "memory.events").read_text().splitlines() if cgroup else []:
            if line.startswith("oom_kill "):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def _children_map():
    kids = {}
    for p in Path("/proc").glob("[0-9]*"):
        try:
            ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
            kids.setdefault(ppid, []).append(int(p.name))
        except (OSError, IndexError, ValueError):
            pass
    return kids


def tree_rss(pid: int) -> int:
    """Resident bytes of pid and all its descendants (catches workers that left the process group)."""
    kids, total, stack, seen = _children_map(), 0, [pid], set()
    while stack:
        q = stack.pop()
        if q in seen:
            continue
        seen.add(q)
        stack.extend(kids.get(q, []))
        try:
            for line in Path(f"/proc/{q}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
                    break
        except OSError:
            pass
    return total


def _tree_pids(pid):
    kids, out, stack = _children_map(), [], [pid]
    while stack:
        q = stack.pop()
        out.append(q)
        stack.extend(kids.get(q, []))
    return out


def kill_tree(proc: subprocess.Popen, grace: float = 5.0) -> None:
    pids = _tree_pids(proc.pid)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        for p in pids:
            try:
                os.kill(p, sig)
            except (ProcessLookupError, PermissionError):
                pass
        try:
            proc.wait(timeout=grace)
            if sig == signal.SIGTERM:
                time.sleep(0.2)
                pids = [p for p in pids if Path(f"/proc/{p}").exists()]
                if not pids:
                    return
        except subprocess.TimeoutExpired:
            continue


class GuardRefused(ValueError):
    """The guard will not start this command as written."""


_BOOL_FLAGS = {"--rm", "-i", "-t", "-it", "-ti", "--init", "--privileged", "--read-only", "-P", "--publish-all", "-d", "--detach", "--tty", "--interactive"}


def _size_gb(v: str) -> float | None:
    got = re.match(r"^([\d.]+)\s*([bkmgt]?)i?b?$", v.strip().lower())
    if not got:
        return None
    return float(got.group(1)) * {"": 1 / GIB, "b": 1 / GIB, "k": 1 / 1024 ** 2, "m": 1 / 1024, "g": 1, "t": 1024}[got.group(2)]


def contain_container(cmd: list, b: dict) -> tuple[list, str | None]:
    """Make `docker run` / `podman run` obey the budget. Returns (command, cidfile), or (cmd, None) for other commands.

    A container is a child of the container daemon, not of the guard: the guard's cgroup, process-tree
    watch and kill do not reach it. So the limits go on the container itself (book ch. 3, "Memory
    Isolation and Avoiding the OOM Killer"), and the guard keeps its id to stop it.
    """
    if len(cmd) < 2 or Path(str(cmd[0])).name not in ("docker", "podman") or cmd[1] != "run":
        return list(cmd), None
    opts, i = [], 2
    while i < len(cmd):  # options end at the image name
        t = str(cmd[i])
        if not t.startswith("-"):
            break
        opts.append(t)
        if "=" not in t and t not in _BOOL_FLAGS and i + 1 < len(cmd):
            opts.append(str(cmd[i + 1]))
            i += 1
        i += 1
    rest = [str(x) for x in cmd[i:]]

    def value(*names):
        for j, t in enumerate(opts):
            for n in names:
                if t == n and j + 1 < len(opts):
                    return opts[j + 1]
                if t.startswith(n + "="):
                    return t.split("=", 1)[1]
        return None

    if any(t in ("-d", "--detach") or re.match(r"^-[a-zA-Z]*d[a-zA-Z]*$", t) for t in opts):
        raise GuardRefused("a detached container (-d) outlives the guard: run it in the foreground so the guard can stop it")
    cap = b["memory_cap_gb"]
    mem = value("--memory", "-m")
    if mem is not None:
        got = _size_gb(mem)
        if got is None or got > cap:
            raise GuardRefused(f"container --memory {mem} is above the safe budget of {cap} GB")
    else:
        opts += [f"--memory={max(256, int(cap * 1024))}m"]
    if value("--memory-swap") is None:
        opts += [f"--memory-swap={value('--memory', '-m') or str(max(256, int(cap * 1024))) + 'm'}"]  # equal to memory: no swap
    if value("--cpus") is None and value("--cpuset-cpus") is None and b.get("cpus"):
        opts += [f"--cpuset-cpus={','.join(map(str, b['cpus']))}"]
    cid = value("--cidfile")
    if cid is None:
        fd, cid = tempfile.mkstemp(prefix="aiperf-cid-")
        os.close(fd)
        os.unlink(cid)  # docker refuses an existing cidfile
        opts += [f"--cidfile={cid}"]
    return [str(cmd[0]), "run", *opts, *rest], cid


def kill_container(runtime: str, cidfile: str | None) -> None:
    try:
        cid = Path(cidfile).read_text().strip() if cidfile else ""
    except OSError:
        cid = ""
    if cid:
        try:
            subprocess.run([runtime, "kill", cid], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass


GPU_THROTTLE_C = 87  # around here consumer and laptop GPUs start to lower clocks
GPU_MAX_C = 92       # the guard stops the job at this temperature


class Watchdog(threading.Thread):
    def __init__(self, proc, b, interval=0.2, cgroup=False, on_kill=None):
        super().__init__(daemon=True)
        self.proc, self.b, self.interval, self.cgroup, self.on_kill = proc, b, interval, cgroup, on_kill
        self.killed, self.reason, self.peak_rss = False, None, 0
        self.swap0 = self._swap_used()
        self.vram = b.get("vram")  # set by preflight for GPU jobs
        from . import platforms  # the device the job runs on is read through its platform adapter
        self.platform = platforms.get(b.get("platform"), cfg=b.get("edge") or b.get("cluster"))
        self.peak_vram = 0.0
        self._vram_at = 0.0
        # What the GPU did while the job ran. A run that never touched the GPU, or ran hot, is not a clean measurement.
        self.vram0, self.util, self.peak_temp, self.peak_power, self.seen_pid, self.hot = None, [], None, None, False, 0
        self.power = []  # samples, for energy (edge devices, and any device that reports power)
        self._done = threading.Event()  # not _stop: Thread uses that name on Python < 3.13

    @staticmethod
    def _swap_used():
        mi = hwprobe.meminfo()
        return mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)

    def check(self):
        rss = tree_rss(self.proc.pid)
        self.peak_rss = max(self.peak_rss, rss)
        b = self.b
        if rss > b["memory_cap_gb"] * GIB:
            return f"job memory {rss / GIB:.2f} GB exceeded its cap {b['memory_cap_gb']} GB"
        # The kernel can kill a worker at the cap between two checks while its parent lives on.
        if self.cgroup and oom_kills(job_cgroup(self.proc.pid)):
            return f"the kernel killed part of the job: it exceeded its cap {b['memory_cap_gb']} GB"
        avail = hwprobe.mem_available_bytes()
        if avail < b["min_available_gb"] * GIB:
            return f"system MemAvailable fell to {avail / GIB:.2f} GB (floor {b['min_available_gb']} GB kept for the OS/desktop)"
        grew = self._swap_used() - self.swap0
        if grew > b["max_swap_growth_gb"] * GIB:
            return f"swap use grew {grew / GIB:.2f} GB during the job (swap thrash freezes desktops)"
        psi = hwprobe.memory_pressure()
        if psi is not None and psi > b["max_pressure_pct"]:
            return f"memory pressure {psi:.0f}% (PSI some avg10) above {b['max_pressure_pct']}%"
        return self.check_vram()

    def check_vram(self):
        """Once a second: stop the job before the card is full or too hot, and record what the GPU did."""
        if not self.vram or time.time() - self._vram_at < 1.0:
            return None
        self._vram_at = time.time()
        row = next((r for r in self.platform.telemetry() if r["index"] == self.vram["gpu_index"]), None)
        if not row:
            return None
        used = row["used_mib"] / 1024
        self.vram0 = used if self.vram0 is None else self.vram0
        self.peak_vram = max(self.peak_vram, used)
        if row.get("util_pct") is not None:
            self.util.append(row["util_pct"])
        if row.get("power_w") is not None:
            self.peak_power = max(self.peak_power or 0, row["power_w"])
            self.power.append(row["power_w"])
        if not self.seen_pid:
            self.seen_pid = bool(self.platform.compute_pids() & set(_tree_pids(self.proc.pid)))
        if used > self.vram["kill_used_gb"]:
            return (f"GPU {self.vram['gpu_index']} memory in use reached {used:.2f} of {self.vram['total_gb']} GB "
                    f"(limit {self.vram['kill_used_gb']} GB, the rest is kept for the display and other users)")
        t = row.get("temp_c")
        if t is not None:
            self.peak_temp = max(self.peak_temp or 0, t)
            self.hot += t >= self.b.get("gpu_throttle_temp_c", GPU_THROTTLE_C)
            if t >= self.b.get("max_gpu_temp_c", GPU_MAX_C):
                return (f"GPU {self.vram['gpu_index']} reached {t:.0f} C (limit {self.b.get('max_gpu_temp_c', GPU_MAX_C)} C): "
                        "stopped to protect the hardware. Let it cool, check airflow or lower the load")
        return None

    def telemetry(self) -> dict | None:
        if not self.vram or self.vram0 is None:
            return None
        grew = self.peak_vram - self.vram0
        return {"gpu_index": self.vram["gpu_index"], "samples": len(self.util),
                "gpu_util_mean_pct": round(sum(self.util) / len(self.util), 1) if self.util else None,
                "gpu_temp_peak_c": self.peak_temp, "gpu_power_peak_w": self.peak_power,
                "gpu_power_mean_w": round(sum(self.power) / len(self.power), 2) if self.power else None,
                "gpu_memory_growth_gb": round(grew, 3),
                # Seen by process id, or (inside a container, where ids differ) by memory the job took on the card.
                "job_seen_on_gpu": bool(self.seen_pid or grew >= 0.2),
                "thermal_throttle_likely": self.hot >= 3}

    def run(self):
        while not self._done.is_set() and self.proc.poll() is None:
            why = self.check()
            if why:
                self.killed, self.reason = True, why
                if self.on_kill:
                    self.on_kill()
                kill_tree(self.proc)
                return
            self._done.wait(self.interval)

    def stop(self):
        self._done.set()


def wrap_command(cmd: list, b: dict) -> list:
    """Prefix with a memory-limited systemd user scope when available."""
    if cgroup_available():
        mem = max(256, int(b["memory_cap_gb"] * 1024))
        return ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={mem}M", "-p", "MemorySwapMax=0",
                "-p", f"AllowedCPUs={','.join(map(str, b['cpus']))}", "--"] + list(cmd)
    return list(cmd)


def run(cmd: list, b: dict, cwd=None, env=None, timeout: float | None = None, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, nice: int = 10) -> dict:
    """Run cmd under the guard. Returns returncode, stdout, stderr and the guard report."""
    cpus = set(b["cpus"])

    def pre():
        os.setsid()
        try:
            os.nice(nice)
        except OSError:
            pass
        if hasattr(os, "sched_setaffinity") and cpus:
            try:
                os.sched_setaffinity(0, cpus)
            except OSError:
                pass
        try:  # make the job, not the desktop, the OOM killer's first choice
            Path("/proc/self/oom_score_adj").write_text("800")
        except OSError:
            pass

    env = jobenv.build() if env is None else env
    cmd, cidfile = contain_container(cmd, b)  # raises GuardRefused
    stop_container = (lambda: kill_container(str(cmd[0]), cidfile)) if cidfile else None
    full = wrap_command(cmd, b)
    t0 = time.time()
    proc = subprocess.Popen(full, cwd=cwd, env=env, stdout=stdout, stderr=stderr, text=True, preexec_fn=pre)
    # The job runs in its own session, so a signal to the guard does not reach it. Stopping the guard must stop the
    # job too: an orphaned model server keeps the GPU and the RAM with nothing watching it.
    old_handlers = {}

    def stop_job(signum, _frame):
        if stop_container:
            stop_container()
        kill_tree(proc)
        raise SystemExit(128 + signum)

    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            try:
                old_handlers[sig] = signal.signal(sig, stop_job)
            except (ValueError, OSError):
                pass
    wd = Watchdog(proc, b, cgroup=full[0] == "systemd-run", on_kill=stop_container)
    wd.start()
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if stop_container:
            stop_container()
        kill_tree(proc)
        out, err = proc.communicate()
    finally:
        t1 = time.time()
        wd.stop()
        wd.join(timeout=5)
        for sig, h in old_handlers.items():
            signal.signal(sig, h)
    in_cgroup = full[0] == "systemd-run"
    if in_cgroup and not (wd.killed or timed_out) and proc.returncode in (-signal.SIGTERM, -signal.SIGKILL):
        # systemd stops the whole scope when the kernel hits the cap, faster than the watchdog can look.
        wd.killed = True
        wd.reason = (f"the system stopped the job with signal {-proc.returncode} inside its {b['memory_cap_gb']} GB cgroup: "
                     "most likely it exceeded its memory cap")
    if cidfile:
        try:
            os.unlink(cidfile)
        except OSError:
            pass
    report = {"memory_cap_gb": b["memory_cap_gb"], "cpus": b["cpu_count"], "cgroup": in_cgroup, "container": bool(cidfile),
              "peak_rss_gb": round(wd.peak_rss / GIB, 3), "peak_gpu_used_gb": round(wd.peak_vram, 3) if wd.vram else None, "killed": wd.killed or timed_out, "telemetry": wd.telemetry(),
              "reason": wd.reason or ("timeout" if timed_out else None), "wall_seconds": round(time.time() - t0, 1),
              "seconds": round(t1 - t0, 4)}
    return {"returncode": proc.returncode, "stdout": out or "", "stderr": err or "", "guard": report}
