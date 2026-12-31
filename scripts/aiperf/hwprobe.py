"""Hardware and system inventory: study the machine before anything runs on it.

Covers what an AI systems performance engineer captures first (Fregly, AI Systems Performance
Engineering, ch. 2-3): accelerators and their driver state, PCIe link generation and width, NUMA
layout, CPU model, cores and vector/matrix ISA, memory, swap, hugepages, THP, CPU governor, GPU
persistence/MIG/ECC/clocks/power, interconnect topology, NICs and RDMA, storage, container and
cgroup limits, whether a desktop session shares the machine, and the software stack.

probe() is observe-only: it reads /proc and /sys and runs read-only tools with timeouts, and
tolerates any tool being absent. findings() turns the facts into blocking/warning items that the
preflight and the agents act on. Standard library only.
"""
from __future__ import annotations

import json
import os
import platform
import re
import resource
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path

VENDORS = {"10de": "NVIDIA", "1002": "AMD", "8086": "Intel", "1a03": "ASPEED", "15ad": "VMware", "1234": "QEMU", "1d0f": "AWS"}
# PCI classes: 0x03xx display, 0x0302 3D controller (datacenter GPUs), 0x1200 processing accelerators
ACCEL_CLASSES = ("0x0300", "0x0302", "0x0380", "0x1200")
CPU_FLAGS = ("avx2", "avx512f", "avx512_bf16", "avx512_vnni", "amx_bf16", "amx_int8", "amx_tile", "fma", "sse4_2")
SW_PACKAGES = ("torch", "vllm", "sglang", "tensorrt", "tensorrt_llm", "transformers", "triton", "flash-attn", "deepspeed",
               "accelerate", "xformers", "nvidia-nccl-cu12", "llama-cpp-python", "onnxruntime-gpu")
GIB = 1024 ** 3


def _run(cmd, timeout=8):
    """Run a read-only command; return stdout or None when it is missing, fails or hangs."""
    if not shutil.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _read(path, default=None):
    try:
        return Path(path).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return default


def _int(s, default=None):
    try:
        return int(str(s).strip())
    except (TypeError, ValueError):
        return default


def meminfo():
    out = {}
    for line in (_read("/proc/meminfo", "") or "").splitlines():
        k, _, v = line.partition(":")
        parts = v.split()
        if parts:
            n = _int(parts[0], 0)
            out[k] = n * 1024 if len(parts) > 1 and parts[1] == "kB" else n
    return out


def mem_available_bytes():
    return meminfo().get("MemAvailable", 0)


def memory_pressure():
    """PSI 'some avg10' for memory (percent of time tasks stalled on memory), or None."""
    txt = _read("/proc/pressure/memory")
    m = re.search(r"some avg10=([\d.]+)", txt or "")
    return float(m.group(1)) if m else None


def boot_id():
    return _read("/proc/sys/kernel/random/boot_id")


# ---------------------------------------------------------------- sections

def host_info():
    osr = {}
    for line in (_read("/etc/os-release", "") or "").splitlines():
        k, _, v = line.partition("=")
        osr[k] = v.strip('"')
    virt = (_run(["systemd-detect-virt"]) or "").strip() or None
    in_container = Path("/.dockerenv").exists() or Path("/run/.containerenv").exists() or \
        any(x in (_read("/proc/1/cgroup", "") or "") for x in ("docker", "kubepods", "containerd", "lxc"))
    cg = {}
    mm = _read("/sys/fs/cgroup/memory.max")
    if mm and mm != "max":
        cg["memory_max_gb"] = round(_int(mm, 0) / GIB, 2)
    cm = _read("/sys/fs/cgroup/cpu.max")
    if cm and not cm.startswith("max"):
        q, p = cm.split()[:2]
        cg["cpu_quota_cores"] = round(_int(q, 0) / max(_int(p, 1), 1), 2)
    return {"hostname": socket.gethostname(), "kernel": platform.release(), "os": osr.get("PRETTY_NAME"),
            "arch": platform.machine(), "boot_id": boot_id(), "virtualization": virt if virt != "none" else None,
            "container": in_container, "cgroup_limits": cg, "kernel_cmdline": _read("/proc/cmdline")}


def cpu_info():
    info = {"logical_cpus": os.cpu_count(), "usable_cpus": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()}
    lj = _run(["lscpu", "-J"])
    fields = {}
    if lj:
        try:
            for e in json.loads(lj).get("lscpu", []):
                fields[e.get("field", "").rstrip(":")] = e.get("data")
        except ValueError:
            pass
    info["model"] = fields.get("Model name")
    info["sockets"] = _int(fields.get("Socket(s)"))
    info["cores_per_socket"] = _int(fields.get("Core(s) per socket"))
    info["threads_per_core"] = _int(fields.get("Thread(s) per core"))
    info["max_mhz"] = fields.get("CPU max MHz")
    flags = set((fields.get("Flags") or "").split())
    if not flags:
        for line in (_read("/proc/cpuinfo", "") or "").splitlines():
            if line.startswith("flags"):
                flags = set(line.split(":", 1)[1].split())
                break
        if not info["model"]:
            m = re.search(r"model name\s*:\s*(.+)", _read("/proc/cpuinfo", "") or "")
            info["model"] = m.group(1) if m else None
    info["isa"] = sorted(f for f in CPU_FLAGS if f in flags)
    if info["sockets"] and info["cores_per_socket"]:
        info["physical_cores"] = info["sockets"] * info["cores_per_socket"]
    info["governor"] = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    info["energy_perf_pref"] = _read("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference")
    info["smt_active"] = _read("/sys/devices/system/cpu/smt/active")
    return info


def numa_info():
    nodes = []
    for d in sorted(Path("/sys/devices/system/node").glob("node[0-9]*")):
        total = None
        m = re.search(r"MemTotal:\s+(\d+) kB", _read(d / "meminfo", "") or "")
        if m:
            total = round(int(m.group(1)) * 1024 / GIB, 1)
        nodes.append({"node": int(d.name[4:]), "cpus": _read(d / "cpulist"), "mem_gb": total})
    return {"nodes": nodes, "count": len(nodes) or 1, "numa_balancing": _read("/proc/sys/kernel/numa_balancing")}


PERF_ENV_VARS = ("CUDA_LAUNCH_BLOCKING", "TORCH_USE_CUDA_DSA", "NCCL_P2P_DISABLE", "NCCL_SHM_DISABLE", "NCCL_IB_DISABLE", "NCCL_DEBUG")


def env_info(environ=None):
    """Read-only allowlist of runtime environment variables that silence GPU overlap, collectives, or debug overhead (book ch. 4, 13)."""
    src = os.environ if environ is None else environ
    return {k: str(src[k]) for k in PERF_ENV_VARS if src.get(k) not in (None, "")}


def memory_info():
    mi = meminfo()
    thp = _read("/sys/kernel/mm/transparent_hugepage/enabled")
    sel = re.search(r"\[(\w+)\]", thp or "")
    shm_mb = None
    try:
        if Path("/dev/shm").exists():
            st = os.statvfs("/dev/shm")
            shm_mb = round(st.f_blocks * st.f_frsize / (1024 ** 2), 1)
    except OSError:
        pass
    return {"total_gb": round(mi.get("MemTotal", 0) / GIB, 2), "available_gb": round(mi.get("MemAvailable", 0) / GIB, 2),
            "swap_total_gb": round(mi.get("SwapTotal", 0) / GIB, 2), "swap_free_gb": round(mi.get("SwapFree", 0) / GIB, 2),
            "hugepages_total": mi.get("HugePages_Total"), "hugepage_size_kb": (mi.get("Hugepagesize", 0) // 1024) or None,
            "thp": sel.group(1) if sel else thp, "swappiness": _int(_read("/proc/sys/vm/swappiness")),
            "overcommit_memory": _int(_read("/proc/sys/vm/overcommit_memory")), "pressure_some_avg10": memory_pressure(),
            "memlock_limit": _limit(resource.RLIMIT_MEMLOCK), "open_files_limit": _limit(resource.RLIMIT_NOFILE),
            "shm_mb": shm_mb}


def _limit(which):
    soft = resource.getrlimit(which)[0]
    return "unlimited" if soft == resource.RLIM_INFINITY else soft


def _link(dev, name):
    return _read(dev / name)


def pci_accelerators():
    """Every display/3D/accelerator PCI function, with the kernel driver bound to it and its PCIe link."""
    names = {}
    out = _run(["lspci", "-Dnn"])
    for line in (out or "").splitlines():
        addr, _, rest = line.partition(" ")
        names[addr] = rest
    devs = []
    for d in sorted(Path("/sys/bus/pci/devices").glob("*")):
        cls = (_read(d / "class") or "")[:6]
        if cls not in ACCEL_CLASSES:
            continue
        vendor = (_read(d / "vendor") or "").replace("0x", "")
        drv = os.path.basename(os.readlink(d / "driver")) if (d / "driver").exists() else None
        devs.append({"pci": d.name, "vendor": VENDORS.get(vendor, vendor), "vendor_id": vendor,
                     "device_id": (_read(d / "device") or "").replace("0x", ""), "class": cls,
                     "name": names.get(d.name), "driver": drv, "numa_node": _int(_read(d / "numa_node")),
                     "boot_vga": _read(d / "boot_vga") == "1",
                     "link_speed": _link(d, "current_link_speed"), "link_speed_max": _link(d, "max_link_speed"),
                     "link_width": _int(_link(d, "current_link_width")), "link_width_max": _int(_link(d, "max_link_width"))})
    return devs


def nvidia_info(run=None):
    run = run or _run
    q = ("index,name,pci.bus_id,driver_version,memory.total,memory.used,compute_cap,persistence_mode,mig.mode.current,"
         "ecc.mode.current,clocks.max.sm,clocks.sm,power.limit,power.max_limit,temperature.gpu,pcie.link.gen.current,"
         "pcie.link.gen.max,pcie.link.width.current,pcie.link.width.max,display_active,compute_mode")
    out = run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"], timeout=15)
    if out is None:
        return {"usable": False, "nvidia_smi": shutil.which("nvidia-smi") is not None,
                "kernel_module": _read("/proc/driver/nvidia/version"), "gpus": []}
    keys = q.split(",")
    gpus = []
    for line in out.strip().splitlines():
        vals = [v.strip() for v in line.split(",")]
        gpus.append(dict(zip(keys, vals)))
    topo = run(["nvidia-smi", "topo", "-m"], timeout=15)
    cuda = None
    m = re.search(r"CUDA Version:\s*([\d.]+)", run(["nvidia-smi"], timeout=15) or "")
    if m:
        cuda = m.group(1)
    return {"usable": bool(gpus), "gpus": gpus, "driver_cuda": cuda, "topology": topo,
            "nvlink": run(["nvidia-smi", "nvlink", "-s"], timeout=15)}


def parse_gpu_memory(text):
    """Rows of `nvidia-smi --query-gpu=index,memory.total,memory.used --format=csv,noheader,nounits`."""
    rows = []
    for line in (text or "").strip().splitlines():
        try:
            i, total, used = [float(x) for x in line.split(",")]
            rows.append({"index": int(i), "total_mib": total, "used_mib": used})
        except ValueError:
            pass
    return rows


def gpu_memory(run=None):
    """Live per-GPU memory in MiB from nvidia-smi: [{index, total_mib, used_mib}], or [] when it cannot be read."""
    out = (run or _run)(["nvidia-smi", "--query-gpu=index,memory.total,memory.used", "--format=csv,noheader,nounits"], timeout=10)
    return parse_gpu_memory(out)


def amd_info(run=None):
    out = (run or _run)(["rocm-smi", "--showproductname", "--showmeminfo", "vram", "--json"], timeout=15)
    if out is None:
        return {"usable": False, "gpus": []}
    try:
        d = json.loads(out)
        return {"usable": bool(d), "gpus": [dict(v, card=k) for k, v in d.items() if k.startswith("card")]}
    except ValueError:
        return {"usable": False, "gpus": []}


def power_info():
    """Mains or battery, and the platform power profile. A laptop on battery or in power-saver throttles CPU and GPU."""
    base = Path("/sys/class/power_supply")
    mains, battery = None, False
    try:
        for d in sorted(base.iterdir()):
            kind = (_read(d / "type", "") or "").strip()
            if kind == "Battery" and (_read(d / "scope", "") or "").strip() != "Device":
                battery = True
            elif kind in ("Mains", "USB", "USB_C", "USB_PD"):
                online = (_read(d / "online", "") or "").strip()
                if online in ("0", "1"):
                    mains = bool(mains) or online == "1"
    except OSError:
        pass
    profile = (_read("/sys/firmware/acpi/platform_profile", "") or "").strip() or None
    if profile is None:
        profile = ((_run(["powerprofilesctl", "get"]) or "").strip() or None)
    return {"battery_present": battery, "on_mains": mains, "on_battery": bool(battery and mains is False), "profile": profile}


# Process names as /proc/PID/comm holds them: the kernel cuts them at 15 characters.
COMPOSITORS = {n[:15] for n in (
    "gnome-shell", "Xorg", "Xwayland", "kwin_wayland", "kwin_x11", "plasmashell", "sway", "weston", "mutter", "xfwm4", "cinnamon",
    "gdm-x-session", "gdm-wayland-session", "sddm", "lightdm", "WindowServer", "Hyprland", "labwc", "wayfire", "niri", "river", "cosmic-comp")}


def desktop_env(env) -> dict:
    """The variables that prove a desktop on this machine. An ssh login sets XDG_SESSION_TYPE=tty, and X forwarding sets a
    DISPLAY with a host name (localhost:10.0): neither says anything about a screen here."""
    out = {k: env[k] for k in ("WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP") if env.get(k)}
    if str(env.get("DISPLAY") or "").startswith((":", "unix:", "/")):  # a local socket
        out["DISPLAY"] = env["DISPLAY"]
    if env.get("XDG_SESSION_TYPE") in ("x11", "wayland", "mir"):
        out["XDG_SESSION_TYPE"] = env["XDG_SESSION_TYPE"]
    return out


def desktop_logins(folder="/run/systemd/sessions") -> list:
    """Graphical logins systemd knows of: finds a desktop when Claude came in over ssh, whatever its compositor is called."""
    kinds = set()
    try:
        for p in Path(folder).iterdir():
            kinds |= set(re.findall(r"^TYPE=(x11|wayland|mir)$", _read(p, "") or "", re.M))
    except OSError:
        pass
    return sorted(kinds)


def display_info():
    """Is a person using this machine's desktop right now? Then the harness must leave it headroom."""
    env, logins = desktop_env(os.environ), desktop_logins()
    procs = {_read(p / "comm") for p in Path("/proc").glob("[0-9]*")} & COMPOSITORS
    return {"graphical_session": bool(procs or env or logins), "compositor_processes": sorted(procs), "env": env, "logins": logins}


def storage_info(paths):
    out = {"filesystems": []}
    seen = set()
    for p in paths:
        p = Path(os.path.expanduser(str(p)))
        while not p.exists() and p != p.parent:
            p = p.parent
        try:
            st = os.statvfs(p)
        except OSError:
            continue
        key = (st.f_fsid if hasattr(st, "f_fsid") else str(p))
        if key in seen:
            continue
        seen.add(key)
        out["filesystems"].append({"path": str(p), "free_gb": round(st.f_bavail * st.f_frsize / GIB, 1),
                                   "total_gb": round(st.f_blocks * st.f_frsize / GIB, 1)})
    lb = _run(["lsblk", "-J", "-d", "-o", "NAME,ROTA,TYPE,SIZE,MODEL,TRAN"])
    if lb:
        try:
            out["block_devices"] = json.loads(lb).get("blockdevices", [])
        except ValueError:
            pass
    return out


def network_info():
    nics = []
    for d in sorted(Path("/sys/class/net").glob("*")):
        if d.name == "lo":
            continue
        speed = _int(_read(d / "speed"))
        nics.append({"name": d.name, "state": _read(d / "operstate"), "speed_mbps": speed if speed and speed > 0 else None,
                     "mtu": _int(_read(d / "mtu")), "virtual": not (d / "device").exists()})
    ib = [d.name for d in Path("/sys/class/infiniband").glob("*")] if Path("/sys/class/infiniband").exists() else []
    return {"nics": nics, "rdma_devices": ib}


def software_info():
    pkgs = {}
    try:
        from importlib import metadata
        for name in SW_PACKAGES:
            try:
                pkgs[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                pass
    except ImportError:
        pass
    nvcc = _run(["nvcc", "--version"])
    m = re.search(r"release ([\d.]+)", nvcc or "")
    return {"python": sys.version.split()[0], "python_executable": sys.executable, "packages": pkgs,
            "nvcc": m.group(1) if m else None, "docker": shutil.which("docker") is not None,
            "nvidia_container_toolkit": shutil.which("nvidia-ctk") is not None,
            "systemd_run": shutil.which("systemd-run") is not None}


def parse_gpu_telemetry(text):
    """Rows of `nvidia-smi --query-gpu=index,memory.total,memory.used,utilization.gpu,temperature.gpu,power.draw`."""
    rows = []
    for line in (text or "").strip().splitlines():
        parts = [x.strip() for x in line.split(",")]

        def num(i):
            try:
                return float(parts[i])
            except (ValueError, IndexError):
                return None  # "[N/A]" on some cards
        if num(0) is None or num(1) is None or num(2) is None:
            continue
        rows.append({"index": int(num(0)), "total_mib": num(1), "used_mib": num(2), "util_pct": num(3), "temp_c": num(4),
                     "power_w": num(5)})
    return rows


def gpu_telemetry(run=None):
    """Live per-GPU sample: [{index, total_mib, used_mib, util_pct, temp_c, power_w}] plus the pids computing on GPUs."""
    out = (run or _run)(["nvidia-smi", "--query-gpu=index,memory.total,memory.used,utilization.gpu,temperature.gpu,power.draw",
                         "--format=csv,noheader,nounits"], timeout=10)
    return parse_gpu_telemetry(out)


def gpu_compute_pids(run=None):
    out = (run or _run)(["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"], timeout=10)
    return {int(x) for x in (out or "").split() if x.strip().isdigit()}


TOOLS = ("nvidia-smi", "nsys", "ncu", "compute-sanitizer", "dcgmi", "perf", "py-spy", "numactl", "lscpu", "iostat", "fio",
         "docker", "podman", "kubectl", "systemd-run", "mpirun", "genai-perf", "vllm", "nvcc", "ibstat", "ethtool")


def tools_info():
    """Which measurement tools are on PATH. Agents plan only with tools that exist; a breakdown cannot cite a missing one."""
    from .tools import which  # also finds profilers that `perfctl tools --install` set up without sudo
    t = {name: which(name) is not None for name in TOOLS}
    try:
        from importlib import util
        t["torch-profiler"] = util.find_spec("torch") is not None
    except (ImportError, ValueError):
        t["torch-profiler"] = False
    t["timers"] = True
    return t


def probe(extra_paths=()):
    pci = pci_accelerators()
    inv = {"schema": "aiperf.hardware/1", "host": host_info(), "cpu": cpu_info(), "numa": numa_info(),
           "memory": memory_info(), "pci_accelerators": pci, "nvidia": nvidia_info(), "display": display_info(),
           "storage": storage_info([os.getcwd(), "~", os.environ.get("HF_HOME", "~/.cache/huggingface"), "/tmp", *extra_paths]),
           "network": network_info(), "software": software_info(), "tools": tools_info(), "power": power_info(),
           "env": env_info()}
    if any(d["vendor"] == "AMD" and d["class"] != "0x0300" for d in pci) or shutil.which("rocm-smi"):
        inv["amd"] = amd_info()
    from .platforms import tpu_vm
    if tpu_vm.hints():  # only where a TPU can be: the JAX probe holds the TPU while it runs
        inv["tpu"] = tpu_vm.TpuVm().inventory()
    inv["accelerator"] = accelerator_status(inv)
    inv["findings"] = findings(inv)
    from . import platforms  # informational: detection always re-reads the inventory's content
    inv["platform"] = {"name": platforms.detect(inv)}
    return inv


# ---------------------------------------------------------------- interpretation

def _discrete(d):
    """A compute-capable discrete accelerator rather than a BMC or integrated display adapter."""
    if d["vendor"] == "NVIDIA":
        return True
    if d["vendor"] == "AMD":
        return d["class"] in ("0x0302", "0x0380", "0x1200") or d.get("driver") == "amdgpu"
    return d["vendor"] == "Intel" and d["class"] in ("0x0302", "0x1200")


PERFCTL = Path(__file__).resolve().parents[1] / "perfctl.py"


def approve_command(root=None) -> str:
    """The person's own decision for the CPU, as they can paste it, also before a mission is open. `root`: the project's .perf folder."""
    where = f" --perf-dir {shlex.quote(str(Path(root).resolve()))}" if root else ""
    return f"python3 {shlex.quote(str(PERFCTL))}{where} approve-fallback --to cpu --by NAME --reason \"WHY\""


def _unusable(kind, devs, summary, repair):
    return {"status": "present_unusable", "kind": kind, "count": len(devs), "drivers": sorted({d.get("driver") or "none" for d in devs}), "summary": summary,
            "repair": repair, "fix": f"{repair}. A job that does not use it can run now: `perfctl start` finds out by itself. To run a program that does use it on the CPU, "
                                     f"a person decides that, in the project's folder: `{approve_command()}`"}


def accelerator_status(inv):
    """usable | present_unusable | none, with the reason. This decides GPU vs CPU, not a guess."""
    pci = [d for d in inv.get("pci_accelerators", []) if _discrete(d)]
    nv = inv.get("nvidia") or {}
    if nv.get("usable"):
        return {"status": "usable", "kind": "nvidia", "count": len(nv["gpus"]),
                "summary": ", ".join(g.get("name", "?") for g in nv["gpus"])}
    tpu = inv.get("tpu") or {}
    if tpu.get("usable"):
        kinds = sorted({str(d.get("name")) for d in tpu["devices"]})
        return {"status": "usable", "kind": "tpu", "count": len(tpu["devices"]), "summary": f"TPU {', '.join(kinds)} x{len(tpu['devices'])}"}
    amd = inv.get("amd") or {}
    if amd.get("usable"):
        return {"status": "usable", "kind": "amd", "count": len(amd["gpus"]), "summary": "AMD ROCm GPU(s)"}
    nvpci = [d for d in pci if d["vendor"] == "NVIDIA"]
    if nvpci:
        drivers = sorted({d.get("driver") or "none" for d in nvpci})
        install = "a person installs or repairs the NVIDIA driver (Ubuntu: `sudo ubuntu-drivers install`, then reboot)"
        if "nvidia" in drivers:
            return _unusable("nvidia", nvpci, "NVIDIA driver is bound but nvidia-smi fails",
                             "A sandbox around this session may hide the GPU, the driver and its library may differ in version, or a reboot may be pending. Run `nvidia-smi` in a normal "
                             f"terminal. If it works there, it is the sandbox, and only the user can let a command run outside it. If it fails there too, {install}. Then run `perfctl inventory` again")
        return _unusable("nvidia", nvpci, f"NVIDIA GPU on PCI {', '.join(d['pci'] for d in nvpci)} is bound to driver {'/'.join(drivers)}, not the NVIDIA driver, so CUDA cannot use it",
                         f"{install[0].upper()}{install[1:]}. Then run `perfctl inventory` again")
    others = [d for d in pci if d["vendor"] != "NVIDIA"]
    if others:
        return _unusable(others[0]["vendor"].lower(), others, f"{others[0]['vendor']} accelerator found but no working runtime (rocm-smi/oneAPI) was detected",
                         "Its runtime is not installed, or a sandbox around this session hides it: only the user can let a command run outside it. Install the runtime if it is missing. Then run `perfctl inventory` again")
    return {"status": "none", "kind": "cpu", "count": 0, "summary": "no discrete accelerator; CPU only"}


def findings(inv):
    f = []

    def add(code, severity, msg, fix=None):
        f.append({"code": code, "severity": severity, "message": msg, **({"fix": fix} if fix else {})})

    acc = inv.get("accelerator") or accelerator_status(inv)
    if acc["status"] == "present_unusable":
        add("GPU_PRESENT_UNUSABLE", "block", acc["summary"], acc.get("fix"))
    mem = inv.get("memory", {})
    disp = inv.get("display", {})
    if disp.get("graphical_session"):
        add("SHARED_DESKTOP", "warn", "A graphical desktop session runs on this machine. Heavy jobs get hard memory/CPU "
            "limits and leave cores and RAM free so the desktop stays responsive.")
    for d in inv.get("pci_accelerators", []):
        if d.get("boot_vga") and _discrete(d):
            add("GPU_DRIVES_DISPLAY", "warn", f"GPU {d['pci']} also drives the display: leave VRAM headroom "
                "(e.g. vLLM --gpu-memory-utilization <= 0.85) and expect desktop jitter in measurements.")
        w, wm = d.get("link_width"), d.get("link_width_max")
        if _discrete(d) and w and wm and w < wm:
            add("PCIE_LINK_DEGRADED", "warn", f"GPU {d['pci']} PCIe link runs x{w} of x{wm} (slot, riser or BIOS setting); "
                "host<->device bandwidth is reduced.")
    if mem.get("total_gb") and mem.get("available_gb", 0) < 0.25 * mem["total_gb"]:
        add("LOW_MEMORY_HEADROOM", "warn", f"Only {mem['available_gb']} of {mem['total_gb']} GB RAM is available now.")
    if mem.get("swap_total_gb", 0) > 0 and disp.get("graphical_session"):
        add("SWAP_THRASH_RISK", "warn", "Swap is enabled on a desktop machine: a job that overruns RAM swaps and can freeze "
            "the desktop before the kernel OOM killer acts. The resource guard kills jobs on swap growth and memory pressure.")
    if mem.get("pressure_some_avg10") and mem["pressure_some_avg10"] > 10:
        add("MEMORY_PRESSURE", "warn", f"Memory pressure is already {mem['pressure_some_avg10']}% (PSI some avg10).")
    cpu = inv.get("cpu", {})
    if cpu.get("governor") and cpu["governor"] not in ("performance",):
        add("CPU_GOVERNOR", "info", f"CPU frequency governor is '{cpu['governor']}': expect clock ramp noise; "
            "pin threads and warm up, or (live change, needs approval) set 'performance'.")
    pw = inv.get("power") or {}
    if pw.get("on_battery"):
        add("ON_BATTERY", "warn", "This machine is running on battery: the CPU and GPU are throttled, numbers will not repeat, and a "
            "heavy job can drain it mid-run. GPU recipes are refused until it is on mains power.", "Plug in the charger and re-run `perfctl inventory`.")
    if pw.get("profile") in ("low-power", "power-saver", "quiet", "cool"):
        add("POWER_SAVER", "warn", f"The platform power profile is '{pw['profile']}': clocks are capped, so measurements understate "
            "what the machine can do.", "Switch to the balanced or performance profile (a system setting the human changes).")
    if mem.get("thp") == "always":
        add("THP_ALWAYS", "info", "Transparent hugepages = always: can cause latency spikes from compaction (book ch. 3).")
    if inv.get("numa", {}).get("count", 1) > 1:
        add("MULTI_NUMA", "info", f"{inv['numa']['count']} NUMA nodes: bind each worker's threads and memory to the node "
            "local to its GPU/NIC (numactl, VLLM_CPU_OMP_THREADS_BIND, torch threads).")
    for g in (inv.get("nvidia") or {}).get("gpus", []):
        if g.get("persistence_mode") == "Disabled":
            add("GPU_PERSISTENCE_OFF", "info", f"GPU {g.get('index')} persistence mode is off: first-launch latency and clock "
                "ramp add noise (enabling it is a live change).")
        if g.get("mig.mode.current") == "Enabled":
            add("MIG_ENABLED", "info", f"GPU {g.get('index')} is MIG-partitioned: the job sees a slice, not the whole GPU.")
        try:
            if float(g.get("memory.used", 0)) > 0.2 * float(g.get("memory.total", 1)):
                add("GPU_MEMORY_IN_USE", "warn", f"GPU {g.get('index')} already has {g['memory.used']} MiB in use by other processes.")
        except ValueError:
            pass
    gpus = (inv.get("nvidia") or {}).get("gpus", [])
    for g in gpus:
        if (_int(str(g.get("temperature.gpu") or "").split(".")[0]) or 0) >= 83:
            add("GPU_HOT", "warn", f"GPU {g.get('index')} is at {g['temperature.gpu']} C before the job: near the point where it lowers its clock, so timings may not repeat (book ch. 2, A.173).")
        if g.get("ecc.mode.current") == "Disabled" and re.search(r"\b(?:A100|H100|H200|B100|B200|GB200|GH200|A30|A40|L40S?|V100|T4)\b", str(g.get("name") or "")):
            add("ECC_OFF", "info", f"GPU {g.get('index')} runs with error correction off. Keep it on for long or important jobs; turning it off for speed needs the user's yes (A.63).")
    if len(gpus) > 1 and re.search(r"\binactive\b", str((inv.get("nvidia") or {}).get("nvlink") or ""), re.I):
        add("NVLINK_INACTIVE", "warn", "nvidia-smi nvlink -s reports links that are inactive: GPUs may talk over PCIe instead (book ch. 2, 4).")
    fast = [n for n in (inv.get("network") or {}).get("nics", []) if not n.get("virtual") and (n.get("speed_mbps") or 0) >= 25000 and n.get("mtu") and n["mtu"] < 4000]
    if fast:
        add("MTU_SMALL", "info", f"Fast network card {fast[0]['name']} ({fast[0]['speed_mbps'] // 1000} Gb/s) uses MTU {fast[0]['mtu']}: for traffic between nodes jumbo frames are common (a change of the network, needs the user's yes; book ch. 3).")
    if mem.get("swap_total_gb") and mem.get("swap_free_gb") is not None and mem["swap_total_gb"] - mem["swap_free_gb"] > 1:
        add("SWAP_IN_USE", "warn", f"{round(mem['swap_total_gb'] - mem['swap_free_gb'], 1)} GB of swap is in use: pages of a job may come from disk (book ch. 3).")
    for fs in inv.get("storage", {}).get("filesystems", []):
        if fs["free_gb"] < 20:
            add("LOW_DISK", "warn", f"{fs['path']} has {fs['free_gb']} GB free: model downloads and caches may fill it.")
    if mem.get("memlock_limit") not in ("unlimited", None) and isinstance(mem.get("memlock_limit"), int) and mem["memlock_limit"] < 64 * 1024 ** 2:
        add("MEMLOCK_LOW", "info", "Locked-memory ulimit is low: pinned host memory and RDMA registration may fail or fall back.")
    cg = inv.get("host", {}).get("cgroup_limits", {})
    if cg:
        add("CGROUP_LIMITS", "info", f"This process runs under cgroup limits {cg}: budgets use these, not the host totals.")
    if inv.get("host", {}).get("container") and mem.get("shm_mb") is not None and mem["shm_mb"] <= 128:
        add("SMALL_SHM", "warn", f"/dev/shm is {mem['shm_mb']} MB inside a container: PyTorch DataLoader workers and NCCL shared memory can fail or fall back without --ipc=host or a larger --shm-size (book ch. 3).")
    env = inv.get("env") or {}
    dbg = [f"{k}={env[k]}" for k in ("CUDA_LAUNCH_BLOCKING", "TORCH_USE_CUDA_DSA") if str(env.get(k, "")).lower() in ("1", "true", "yes")]
    if dbg:
        add("DEBUG_ENV_SET", "warn", f"Debug environment variable(s) active ({', '.join(dbg)}): GPU kernel launches serialize or pay debug overhead, so timings do not reflect real speed (book ch. 4, 13).")
    nccl_bad = [f"{k}={env[k]}" for k in ("NCCL_P2P_DISABLE", "NCCL_SHM_DISABLE", "NCCL_IB_DISABLE") if str(env.get(k, "")).lower() in ("1", "true", "yes")]
    if str(env.get("NCCL_DEBUG", "")).upper() in ("INFO", "TRACE"):
        nccl_bad.append(f"NCCL_DEBUG={env['NCCL_DEBUG']}")
    if nccl_bad:
        add("NCCL_ENV_OVERRIDE", "warn", f"NCCL override/debug environment variable(s) active ({', '.join(nccl_bad)}): fast transports may be disabled or verbose logging left on in the run (book ch. 4).")
    return f


def summary_lines(inv):
    c, m, a = inv["cpu"], inv["memory"], inv["accelerator"]
    lines = [f"host     {inv['host']['hostname']}  {inv['host'].get('os')}  kernel {inv['host']['kernel']}"
             + ("  [container]" if inv["host"].get("container") else ""),
             f"cpu      {c.get('model')}  {c.get('sockets') or '?'} socket(s), {c.get('physical_cores') or '?'} cores, "
             f"{c['logical_cpus']} threads, ISA {','.join(c.get('isa') or []) or '-'}, governor {c.get('governor') or '-'}",
             f"numa     {inv['numa']['count']} node(s)",
             f"memory   {m['total_gb']} GB total, {m['available_gb']} GB available, swap {m['swap_total_gb']} GB, THP {m.get('thp')}",
             f"accel    {a['status']}: {a['summary']}"]
    for d in inv["pci_accelerators"]:
        lines.append(f"  pci    {d['pci']} {d['vendor']} {d['device_id']} driver={d.get('driver')} "
                     f"link={d.get('link_speed') or '?'} x{d.get('link_width') or '?'}/x{d.get('link_width_max') or '?'}"
                     + (" [drives display]" if d.get("boot_vga") else ""))
    lines.append(f"desktop  {'yes: ' + ','.join(inv['display']['compositor_processes'] or inv['display'].get('logins') or sorted(inv['display'].get('env') or {}) or ['session env']) if inv['display']['graphical_session'] else 'no'}")
    for fs in inv["storage"]["filesystems"]:
        lines.append(f"disk     {fs['path']}: {fs['free_gb']} GB free of {fs['total_gb']}")
    for f in inv["findings"]:
        lines.append(f"{f['severity'].upper():5}    {f['code']}: {f['message']}" + (f"\n         fix: {f['fix']}" if f.get("fix") else ""))
    return lines
