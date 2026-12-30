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
  5. The whole tree: on Linux the guard adopts processes that detach from the job (setsid, a double fork), so they count towards
     the cap and end with the run. Containers get the cap themselves (containers.py).
Only the cgroup is enforced by the kernel. Without it, a job can take memory faster than the watchdog looks.
Standard library only.
"""
from __future__ import annotations

import ctypes
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import containers, gpuwatch, hwprobe, jobenv
from .containers import GuardRefused, kill_container  # noqa: F401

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


def user_manager() -> Path:
    """The cgroup of systemd's user session. A scope is gone as soon as it is empty; its count stays here."""
    return Path(f"/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service")


def _stat(pid: int) -> tuple[str, int, int] | None:
    """(state, parent, session) of a process."""
    try:
        f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return f[0], int(f[1]), int(f[3])
    except (OSError, IndexError, ValueError):
        return None


def _processes() -> dict[int, tuple[str, int, int]]:
    return {int(p.name): st for p in Path("/proc").glob("[0-9]*") if (st := _stat(int(p.name)))}


def _children_map():
    kids = {}
    for pid, (_, ppid, _) in _processes().items():
        kids.setdefault(ppid, []).append(pid)
    return kids


def rss(pids) -> int:
    total = 0
    for q in pids:
        try:
            for line in Path(f"/proc/{q}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
                    break
        except OSError:
            pass
    return total


def _adopt(on: bool) -> bool:
    """Make this process the one that orphans below it are handed to, instead of init (Linux only)."""
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(36, int(on), 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


class Job:
    """One guarded job and every process it started, also those that detached from it.

    A process whose parent ends is handed to the guard. The job runs in sessions of its own, so a child of the guard in another
    session than the guard's is such an orphan. `perfctl search` guards several jobs at once: a mark in the environment tells whose it is.
    """
    MARK = "AIPERF_GUARDED_JOB"
    active: dict[str, "Job"] = {}
    lock = threading.RLock()

    def __init__(self):
        self.id, self.pid, self.cgroup = secrets.token_hex(8), None, None
        self.lost, self.oom0 = 0, oom_kills(user_manager())  # orphans that something ended with SIGKILL
        me = os.getpid()
        with Job.lock:
            self.adopts = _adopt(True)
            self.before = {p for p, (_, parent, _) in _processes().items() if parent == me}
            Job.active[self.id] = self

    def _whose(self, pid: int) -> str | None:
        try:
            for x in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                if x.startswith(self.MARK.encode() + b"="):
                    return x.split(b"=", 1)[1].decode()
        except OSError:
            pass
        return None

    def pids(self) -> list[int]:
        """Living processes of the job. Ended orphans are cleared away on the way."""
        with Job.lock:
            known = {j.pid for j in Job.active.values()}  # one of them may end while the processes are listed
        procs, me = _processes(), os.getpid()
        kids: dict[int, list[int]] = {}
        for pid, (_, parent, _) in procs.items():
            kids.setdefault(parent, []).append(pid)
        roots = [self.pid] if self.pid in procs else []
        with Job.lock:
            others, mains = {i for i in Job.active if i != self.id}, known | {j.pid for j in Job.active.values()}
            starting = any(j.pid is None for j in Job.active.values() if j is not self)
        for pid in kids.get(me, []) if self.adopts else []:
            state, _, session = procs[pid]
            if pid in mains or pid in self.before or session == os.getsid(0):
                continue
            if starting and self._whose(pid) != self.id:  # it may be the main process of a job that is being started just now: look again later
                continue
            if state == "Z":
                try:
                    _, how = os.waitpid(pid, os.WNOHANG)
                    self.lost += os.WIFSIGNALED(how) and os.WTERMSIG(how) == signal.SIGKILL
                except ChildProcessError:
                    pass
            elif not others or self._whose(pid) not in others:  # one that hides its mark counts for every running job
                roots.append(pid)
        if self.cgroup is None and self.pid in procs:
            self.cgroup = job_cgroup(self.pid)
        try:
            roots += [int(x) for x in (self.cgroup / "cgroup.procs").read_text().split()] if self.cgroup else []
        except (OSError, ValueError):
            pass
        out, stack = {}, roots
        while stack:
            q = stack.pop()
            if q not in out and q in procs:
                out[q] = procs[q][0]
                stack.extend(kids.get(q, []))
        return [q for q, state in out.items() if state != "Z"]

    def hit_the_cap(self) -> bool:
        """The kernel killed part of the job at its cgroup's memory limit, perhaps an orphan after the main process had ended."""
        return bool(oom_kills(self.cgroup) or self.lost and oom_kills(user_manager()) > self.oom0)

    def kill(self, grace: float = 5.0) -> None:
        """Ask every process to end, then make them. New ones are looked for until none is left."""
        if not Path("/proc/self/stat").exists():  # not Linux: the job's process group is all there is to go by
            for sig, wait in ((signal.SIGTERM, min(grace, 1.0)), (signal.SIGKILL, 0)):
                try:
                    os.killpg(self.pid, sig)
                except (ProcessLookupError, PermissionError):
                    return
                time.sleep(wait)
            return
        self._signal(self.pids(), signal.SIGTERM)
        end = time.time() + grace
        while time.time() < end and self.pids():
            time.sleep(0.05)
        for _ in range(100):
            left = self.pids()
            if not left:
                return
            self._signal(left, signal.SIGKILL)
            time.sleep(0.02)

    @staticmethod
    def _signal(pids, sig) -> None:
        for p in pids:
            try:
                os.kill(p, sig)
            except (ProcessLookupError, PermissionError):
                pass

    def close(self) -> None:
        with Job.lock:
            Job.active.pop(self.id, None)
            if not Job.active:
                _adopt(False)


def contain_container(cmd: list, b: dict) -> tuple[list, str | None]:
    return containers.contain(cmd, b)


GPU_THROTTLE_C = 87  # around here consumer and laptop GPUs start to lower clocks
GPU_MAX_C = 92       # the guard stops the job at this temperature


class Watchdog(threading.Thread):
    LINGER = 2.0  # how long processes that outlive the job's main one may take to end by themselves

    def __init__(self, proc, b, interval=0.2, cgroup=False, on_kill=None, job=None):
        super().__init__(daemon=True)
        self.job, self.left_behind = job or Job(), 0
        self.job.pid = proc.pid
        self.proc, self.b, self.interval, self.cgroup, self.on_kill = proc, b, interval, cgroup, on_kill
        self.killed, self.reason, self.peak_rss, self.pids = False, None, 0, []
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
        pids = self.pids = self.job.pids()
        used = rss(pids)
        self.peak_rss = max(self.peak_rss, used)
        b = self.b
        if used > b["memory_cap_gb"] * GIB:
            return f"job memory {used / GIB:.2f} GB exceeded its cap {b['memory_cap_gb']} GB"
        if len(pids) > b.get("max_processes", containers.MOST_PROCESSES):
            return f"the job has {len(pids)} processes (limit {b.get('max_processes', containers.MOST_PROCESSES)}): it keeps starting new ones"
        # The kernel can kill a worker at the cap between two checks while its parent lives on.
        if self.cgroup and self.job.hit_the_cap():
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
            self.seen_pid = bool(self.platform.compute_pids() & set(self.job.pids()))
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

    def _look(self) -> bool:
        """Check once; stop the whole job when a limit is passed."""
        why = self.check()
        if why:
            self.killed, self.reason = True, why
            if self.on_kill:
                self.on_kill()
            self.job.kill()
        return bool(why)

    def run(self):
        while self.proc.poll() is None:
            if self._look():
                return
            self._done.wait(self.interval)
        # The main process ended. What it left behind may be about to finish; after a moment it is ended with the run.
        end = time.time() + self.LINGER
        while self.job.pids() and time.time() < end:
            if self._look():
                return
            time.sleep(0.05)
        if self._look():  # the last one may have been ended by the kernel just now
            return
        left = self.job.pids()
        if left:
            self.left_behind = len(left)
            self.job.kill()

    def stop(self):
        self._done.set()


def wrap_command(cmd: list, b: dict, before: list = ()) -> list:
    """Prefix with a memory-limited systemd user scope when available."""
    if cgroup_available():
        mem = max(256, int(b["memory_cap_gb"] * 1024))
        return ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={mem}M", "-p", "MemorySwapMax=0",
                "-p", f"TasksMax={containers.MOST_PROCESSES * 4}", "-p", f"AllowedCPUs={','.join(map(str, b['cpus']))}", "--", *before, *cmd]
    return list(cmd)


def run(cmd: list, b: dict, cwd=None, env=None, timeout: float | None = None, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, nice: int = 10) -> dict:
    """Run cmd under the guard. Returns returncode, stdout, stderr and the guard report.

    With `no_gpu` in the budget the job is watched for GPU libraries, and one that reaches for them ends in gpuwatch.ReachedForTheGpu once it is over: it is never stopped halfway for that."""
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
    env = dict(env)
    if Path(str(cmd[0])).name in containers.RUNTIMES:  # the real one: this call is rewritten here, not by a wrapper
        cmd = [shutil.which(str(cmd[0]), path=env.get("PATH")) or str(cmd[0]), *cmd[1:]]
    ids = containers.wrappers(env, b)
    try:
        cmd, cidfile = containers.contain(cmd, dict(b, cwd=cwd and str(cwd), ids=ids and str(Path(ids) / "ids")))
    except GuardRefused:
        shutil.rmtree(ids or "", ignore_errors=True)
        raise
    if ids:
        env["PATH"] = ids + os.pathsep + (env.get("PATH") or os.defpath)
    own = cidfile or containers.parse(cmd) or Path(str(cmd[0])).name in containers.RUNTIMES  # this very call was rewritten above and needs its daemon
    inner = env if own else containers.closed(env)

    def stop_containers():
        kill_container(str(cmd[0]), cidfile)
        containers.stop_all(ids)

    job = Job()
    env[Job.MARK] = inner[Job.MARK] = job.id
    full = wrap_command(cmd, b, [] if own else ["env", *(x for k, v in containers.WAYS_OUT.items() if not v for x in ("-u", k))])
    if full[0] != "systemd-run":
        env = inner
    else:  # systemd-run itself needs the user's service manager; the job behind it does not
        env = {**env, **{k: v for k, v in containers.WAYS_OUT.items() if v and not own}}
    t0 = time.time()
    try:
        proc = subprocess.Popen(full, cwd=cwd, env=env, stdout=stdout, stderr=stderr, text=True, preexec_fn=pre)
    except OSError:
        job.close()
        shutil.rmtree(ids or "", ignore_errors=True)
        raise
    job.pid = proc.pid
    # The job runs in its own session, so a signal to the guard does not reach it. Stopping the guard must stop the
    # job too: an orphaned model server keeps the GPU and the RAM with nothing watching it.
    old_handlers = {}

    def stop_job(signum, _frame):
        stop_containers()
        job.kill()
        shutil.rmtree(ids or "", ignore_errors=True)
        raise SystemExit(128 + signum)

    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            try:
                old_handlers[sig] = signal.signal(sig, stop_job)
            except (ValueError, OSError):
                pass
    wd = Watchdog(proc, b, cgroup=full[0] == "systemd-run", on_kill=stop_containers, job=job)
    wd.start()
    watch = gpuwatch.Watch(proc.pid, lambda: wd.pids) if b.get("no_gpu") else None
    if watch:
        watch.start()
    timed_out = False
    out = err = None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        stop_containers()
        job.kill()
        out, err = proc.communicate()
    finally:
        t1 = time.time()
        gpu = watch.end("\n".join(x for x in (out, err) if x)) if watch else None
        wd.stop()
        wd.join(timeout=60)
        job.close()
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
    running = containers.started(ids)
    left = 0 if wd.killed or timed_out else containers.end_all(ids)
    if left:
        print(f"perfctl: guard: stopped {left} container(s) that the job had left running", file=sys.stderr)
    seen = b["cpu_count"] + len(b.get("reserved_cpus") or []) if ids and (Path(ids) / "ids" / "all-cores").exists() else b["cpu_count"]
    shutil.rmtree(ids or "", ignore_errors=True)
    if wd.left_behind:
        print(f"perfctl: guard: ended {wd.left_behind} process(es) that the job had left running", file=sys.stderr)
    report = {"memory_cap_gb": b["memory_cap_gb"], "cpus": b["cpu_count"], "cores": [seen, b["cpu_count"] + len(b.get("reserved_cpus") or [])], "cgroup": in_cgroup, "enforced_by": "kernel (cgroup)" if in_cgroup else f"watchdog, every {wd.interval} s", "left_behind": wd.left_behind, "container": bool(cidfile or running),
              "peak_rss_gb": round(wd.peak_rss / GIB, 3), "peak_gpu_used_gb": round(wd.peak_vram, 3) if wd.vram else None, "killed": wd.killed or timed_out, "telemetry": wd.telemetry(),
              "reason": wd.reason or ("timeout" if timed_out else None), "wall_seconds": round(time.time() - t0, 1),
              "seconds": round(t1 - t0, 4), **({"gpu_watch": gpu} if gpu else {})}
    if gpu and gpu["found"] and not proc.returncode and not report["killed"]:  # one that failed or was stopped counts for nothing anyway, and its own reason goes first
        raise gpuwatch.ReachedForTheGpu(b["no_gpu"].replace("{found}", gpu["found"]), out or "", err or "")
    return {"returncode": proc.returncode, "stdout": out or "", "stderr": err or "", "guard": report}
