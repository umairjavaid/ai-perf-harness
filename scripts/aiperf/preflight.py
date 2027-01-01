"""Preflight: list every known failure point before a recipe runs, and refuse if any is blocking.

Checked, in order: a fresh hardware inventory for this boot; the accelerator decision (a GPU that
is present but cannot be used stops every job that uses it, or may use it, unless a human approved
the CPU; see `without_the_gpu`); the recipe's declared device; its declared peak memory against the guard budget; disk for downloads and caches; ports
it will bind; and that its command exists.
"""
from __future__ import annotations

import math
import os
import re
import shlex
import shutil
import socket
import time
from pathlib import Path

from . import gpuprofile, gpuwatch, guard, hwprobe, jobenv, livecheck, platforms
from .state import Mission, read_json

INVENTORY_MAX_AGE_S = 24 * 3600


def home() -> Path:
    return Path(os.path.expanduser(os.environ.get("AIPERF_HOME") or "~/.aiperf"))


def inventory_path(m: Mission) -> Path:
    """The mission's hardware inventory, or the machine-wide one when there is no mission."""
    return m.root / "inventory" / "hardware.json" if m.exists() else home() / "inventory" / "hardware.json"


def needs_inventory(m: Mission) -> bool:
    """No inventory of this machine, or one from before the last boot or older than allowed."""
    inv = read_json(inventory_path(m))
    return not inv or inv.get("host", {}).get("boot_id") != hwprobe.boot_id() or time.time() - os.path.getmtime(inventory_path(m)) > INVENTORY_MAX_AGE_S


def fallback_approval(m: Mission) -> dict | None:
    for p in sorted((m.root / "approvals").glob("fallback-*.json")):
        a = read_json(p) or {}
        if not a.get("revoked"):
            return dict(a, file=str(p))
    return None


def without_the_gpu(m: Mission, recipe: dict, acc: dict, base: Path | None = None) -> dict:
    """May this job run while the machine has a GPU (or another accelerator) that cannot be used? {ok, why, fix, no_gpu} (D-044).

    perfctl decides it: a job whose code names no GPU runs on the CPU and is watched while it runs (`no_gpu`: what to say when it reaches for a GPU after all, gpuwatch.py). A job that
    may need the GPU stops until a person approves the CPU, so that no GPU program quietly runs there. Without a way to watch, somebody has to state that it is a CPU job."""
    top, device, what = m.root.resolve().parent, recipe.get("device"), acc.get("summary") or "a GPU is present but cannot be used"
    repair = acc.get("repair") or acc.get("fix") or "Repair its driver"
    decide = f"a person decides that: `{hwprobe.approve_command(m.root)}`"
    fb = fallback_approval(m)
    if fb:
        return {"ok": True, "why": f"running on CPU although a GPU is present: approved by {fb.get('approved_by')} ({fb.get('reason')})"}
    if device == "edge":
        return {"ok": True, "why": f"{what}. The job runs on the edge device, not here"}
    if device in ("gpu", "tpu"):
        return {"ok": False, "why": what, "fix": f"{repair}. To run it on the CPU instead, {decide}. Then start it again with `--device cpu`"}
    stated = device == "cpu" and recipe.get("device_from") != "inventory"
    here = gpuwatch.possible() and platforms.detect({"accelerator": acc}, (m.inventory() if m.exists() else {}).get("platform")) != "cluster"
    if not stated and (device not in (None, "cpu") or not here):
        return {"ok": False, "why": f"{what}. Nobody said whether this program uses the GPU, and perfctl cannot " + ("decide that for a recipe that allows both" if here else "watch it while it runs"),
                "fix": "If it does not, say so with `--device cpu`, before `--` where the command has one (in a recipe: \"device\": \"cpu\", without \"device_from\"). "
                       f"If it does: {repair[0].lower()}{repair[1:]}. To run it on the CPU all the same, {decide}"}
    sign = gpuprofile.sign_of_a_gpu(top, base or Path.cwd(), recipe.get("command") or "")
    if sign:
        return {"ok": False, "why": f"{what}, and {sign}. So this may be a GPU program, and it would quietly run on the CPU", "fix": f"{repair}. To run it on the CPU all the same, {decide}"}
    return {"ok": True, "why": f"{what}. This job runs on the CPU: {'it is stated to need no GPU' if stated else 'AIPERF decided that by itself'}, and nothing in its code names one",
            **({"no_gpu": f"this run does not count: {{found}}, while {what}. So this may be a GPU program that went on on the CPU; its code alone did not show it. Files that it wrote are still there. "
                          f"{repair}. If it is a CPU program all the same, {decide}. Then run the same command again"} if here else {})}


def _port_free(port: int) -> bool:
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _cluster_checks(m: Mission, fails: list, warns: list) -> dict | None:
    """A cluster mission is judged on the cluster inventory (every node), not on the machine perfctl runs on."""
    cfg = platforms.cluster.config(m.inventory())
    fails += [f"cluster: {p}" for p in platforms.cluster.config_problems(cfg)]
    path = m.root / "inventory" / "cluster.json"
    cinv = read_json(path)
    if not cinv:
        fails.append("no cluster inventory: run `perfctl inventory --cluster` first (study every node before running on them)")
        return None
    if time.time() - os.path.getmtime(path) > INVENTORY_MAX_AGE_S:
        fails.append("the cluster inventory is too old: re-run `perfctl inventory --cluster`")
    if len(cinv.get("nodes") or []) != int(cfg.get("nodes") or 0):
        fails.append(f"the cluster inventory has {len(cinv.get('nodes') or [])} nodes but workload.json asks for {cfg.get('nodes')}")
    for f in cinv.get("findings") or []:
        (fails if f["severity"] == "block" else warns).append(f"{f['code']}: {f['message']}")
    warns.append("cluster: GPU memory per node is not checked from here; the job's own limits and the scheduler's apply")
    return cinv.get("accelerator")


def _edge_checks(m: Mission, fails: list, warns: list) -> None:
    """An edge recipe runs on the declared device: it must be reachable and studied first."""
    wl = m.inventory() if m.exists() else {}
    if wl.get("platform") != "edge-remote":
        fails.append("an edge recipe needs workload.json to declare \"platform\": \"edge-remote\" with an \"edge\" block (device, target)")
        return
    path = m.root / "inventory" / "edge.json"
    einv = read_json(path)
    if not einv or not einv.get("usable"):
        fails.append("no usable edge inventory: run `perfctl inventory --edge` first (study the device before running on it)")
    elif time.time() - os.path.getmtime(path) > INVENTORY_MAX_AGE_S:
        fails.append("the edge inventory is too old: re-run `perfctl inventory --edge`")
    warns.append("edge: memory on the device is not capped from here; the guard watches its temperature and stops the run at "
                 f"edge.max_temp_c ({(wl.get('edge') or {}).get('max_temp_c', platforms.edge_remote.DEFAULT_MAX_TEMP_C)} C)")


def _script_missing(cmd, base: Path, cwd: str | None) -> list:
    """A `python3 measure.py` whose file is not in the folder the command will start in. Says which folder that is."""
    words = cmd if isinstance(cmd, list) else shlex.split(str(cmd))
    rule = "`cwd` is relative to the recipe file" + ("" if cwd else " and defaults to the recipe's own folder")
    if not base.is_dir():
        return [f"cwd '{cwd}' is not a folder: {base.resolve()} ({rule}; from .perf/recipes/ the project root is \"../..\")"]
    if not re.match(r"(python|pypy)[\d.]*$|(ba|da|z)?sh$", os.path.basename(words[0])) or len(words) < 2:
        return []
    script = words[1]  # with an option first (-m, -c, -u) the file is not this word
    if not script.endswith((".py", ".sh")) or (base / os.path.expanduser(script)).exists():
        return []
    return [f"script '{script}' not found in {base.resolve()}, where the command starts ({rule}; from .perf/recipes/ the project root is "
            "\"../..\")"]


def valid_memory_gb(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < math.inf


def memory_ways(cap: float) -> str:
    """What Claude can do about a job that does not fit, without a decision from the user."""
    if cap < 0.1:
        return ("Nothing can be measured until memory is free. Do the work that needs no run, then tell the user these numbers and what you "
                "found so far; do not stop some other program to make room")
    return (f"You can settle this without the user: use a smaller model, input or cache, or, when limits.memory_gb was a guess, set it to what "
            f"the job really needs, at most {cap} (from its data size, or the memory limit its container already has). The guard stops a job "
            "that takes well over its number, so a low guess cannot hurt the machine. The reserve itself cannot be lowered")


def check(m: Mission, recipe: dict, recipe_path: Path | None = None) -> dict:
    fails, warns = jobenv.problems(recipe), []
    if not m.baseline_path.exists():  # once, before the first measurement
        unseen = jobenv.used(jobenv.left_out(recipe), m.root.parent) if m.exists() else []
        if unseen:
            warns.append(f"the project's code names {', '.join(unseen[:12])}, which this shell sets but the job does not get. If the program needs it, add the name to the recipe's pass_env")
    if recipe.get("command"):  # the Bash gate sees only `perfctl capture --recipe ...`, not the command inside the recipe
        live = livecheck.decide_argv(recipe["command"], m)
        if not live["allow"]:
            fails.append(f"live-change gate: {', '.join(h['what'] for h in live['hits'])}. {live['reason']}")
    inv = read_json(inventory_path(m))
    if not inv:
        fails.append("no hardware inventory: run `perfctl inventory` first (study the machine before running on it)")
        inv = {}
    else:
        if inv.get("host", {}).get("boot_id") != hwprobe.boot_id():
            fails.append("the hardware inventory is from a previous boot: re-run `perfctl inventory`")
        age = time.time() - os.path.getmtime(inventory_path(m))
        if age > INVENTORY_MAX_AGE_S:
            fails.append(f"the hardware inventory is {age / 3600:.0f} h old: re-run `perfctl inventory`")
    acc = inv.get("accelerator") or {}
    declared = (m.inventory() if m.exists() else {}).get("platform")
    if declared == "cluster":
        acc = _cluster_checks(m, fails, warns) or acc
    limits = recipe.get("limits", {})
    if not isinstance(limits, dict):
        fails.append("recipe limits must be an object")
        limits = {}
    device = recipe.get("device")
    if device not in ("gpu", "tpu", "edge", "cpu", "any"):
        fails.append("recipe must declare \"device\": \"gpu\" | \"tpu\" | \"edge\" | \"cpu\" | \"any\" (decided from the inventory, never assumed)")
    if device == "edge":
        _edge_checks(m, fails, warns)
    gpu = None
    if acc.get("status") == "present_unusable":
        gpu = without_the_gpu(m, recipe, acc, recipe_path.parent / recipe.get("cwd", ".") if recipe_path else None)
        (warns if gpu["ok"] else fails).append(gpu["why"] + (f". {gpu['fix']}" if gpu.get("fix") else ""))
    if device == "gpu" and (inv.get("power") or {}).get("on_battery"):
        retry = "finish" if m.exists() and m.raw().get("trace") else "start"
        fails.append("the machine is on battery: a GPU job would be throttled and could drain it mid-run. Plug in the charger and "
                     "re-run `perfctl inventory`" + (f". A program that does not use the GPU: `perfctl {retry}` again with --device cpu" if recipe.get("device_from") else ""))
    if device == "gpu" and acc.get("status") != "usable":
        fails.append(f"recipe needs a GPU but the accelerator status is '{acc.get('status')}'" + (". A person approved the CPU: start it again with `--device cpu`" if acc.get("status") == "present_unusable" and fallback_approval(m) else ""))
    elif device == "gpu" and acc.get("kind") == "tpu":
        fails.append("recipe declares device gpu but this machine's accelerator is a TPU: declare \"device\": \"tpu\"")
    if device == "tpu" and (acc.get("status") != "usable" or acc.get("kind") != "tpu"):
        fails.append(f"recipe needs a TPU but the accelerator is '{acc.get('kind')}' with status '{acc.get('status')}'")
    if device in ("cpu", "any") and acc.get("status") == "usable":
        warns.append(f"a usable accelerator ({acc.get('summary')}) exists but this recipe may run on CPU: confirm that is intended")
    explicit_cpu = device == "cpu" and recipe.get("device_from") != "inventory"
    gpu_only_codes = {"PCIE_LINK_DEGRADED", "GPU_PERSISTENCE_OFF"}
    for f in inv.get("findings", []):
        if f["severity"] == "block" and f["code"] != "GPU_PRESENT_UNUSABLE":
            fails.append(f"{f['code']}: {f['message']}")
        elif f["severity"] == "warn" and not (explicit_cpu and f["code"] in gpu_only_codes):
            warns.append(f"{f['code']}: {f['message']}")
    b = guard.budget(inv or None, None, limits.get("cpus"))
    need = limits.get("memory_gb")
    if not valid_memory_gb(need):
        fails.append("recipe must declare limits.memory_gb as a positive finite number: the expected peak host RAM of the whole job (server + client), "
                     "estimated with the workload-memory-estimation skill")
        need = None
    elif need > b["memory_cap_gb"]:
        fails.append(f"job needs ~{need} GB RAM but only {b['memory_cap_gb']} GB can be used safely now "
                     f"({b['available_gb']} GB available minus {b['reserve_gb']} GB kept for the OS"
                     f"{' and desktop' if b['desktop'] else ''}). " + memory_ways(b["memory_cap_gb"]))
    elif need > 0.8 * b["memory_cap_gb"]:
        warns.append(f"job needs ~{need} GB of a {b['memory_cap_gb']} GB budget: little margin before the guard stops it")
    vram, vneed = None, limits.get("vram_gb")
    label = "TPU" if device == "tpu" else "GPU"
    if device in ("gpu", "tpu") and acc.get("status") == "usable":
        vram = platforms.for_inventory(inv).guard_limits(inv, int(limits.get("gpu_index", 0)))
        if not valid_memory_gb(vneed):
            fails.append(f"a {label} recipe must declare limits.vram_gb as a positive finite number: the expected peak {label} memory of the job (weights + KV cache "
                         "or activations + runtime), estimated with the workload-memory-estimation skill")
            vneed = None
        elif vram is None:
            warns.append("GPU memory could not be read (not an NVIDIA GPU, or nvidia-smi failed): limits.vram_gb was not checked"
                         if device == "gpu" else "TPU memory could not be read (tpu-info missing or the runtime not up): "
                         "limits.vram_gb was not checked")
        elif vneed > vram["vram_cap_gb"]:
            fails.append(f"job needs ~{vneed} GB {label} memory but only {vram['vram_cap_gb']} GB can be used safely now on {label} "
                         f"{vram['gpu_index']} ({vram['total_gb']} GB total, {vram['used_gb']} GB in use, {vram['reserve_gb']} GB kept"
                         f"{' for the display' if vram['drives_display'] else ''}). Use a smaller or quantized model, a shorter "
                         "context, or free GPU memory first")
        elif vneed > 0.9 * vram["vram_cap_gb"]:
            warns.append(f"job needs ~{vneed} GB of a {vram['vram_cap_gb']} GB {label} memory budget: little margin")
    disk = limits.get("disk_gb")
    if disk:
        where = Path(os.path.expanduser(limits.get("disk_path") or os.environ.get("HF_HOME") or "~"))
        while not where.exists() and where != where.parent:
            where = where.parent
        free = shutil.disk_usage(where).free / 1024 ** 3
        if disk > free - 5:
            fails.append(f"needs ~{disk} GB disk at {where} but {free:.1f} GB is free (5 GB kept)")
    for port in recipe.get("ports") or []:
        if not _port_free(port):
            fails.append(f"port {port} is already in use: another server is running (stop it first or change the port)")
    cmd = recipe.get("command")
    if cmd and device != "edge":  # an edge command runs on the device, not here
        exe = cmd[0] if isinstance(cmd, list) else str(cmd).split()[0]
        base = recipe_path.parent / recipe.get("cwd", ".") if recipe_path else Path(".")
        if not (shutil.which(exe) or (base / exe).exists() or Path(os.path.expanduser(exe)).exists()):
            fails.append(f"command '{exe}' not found")
        fails += _script_missing(cmd, base, recipe.get("cwd"))
    if need and need <= b["memory_cap_gb"]:
        b["declared_memory_gb"] = need
        b["memory_cap_gb"] = round(min(b["memory_cap_gb"], need * 1.5), 2)  # the watchdog stops a job that overruns its estimate
    if vram and vneed and vneed <= vram["vram_cap_gb"]:
        # The declared need becomes the job's GPU limit: self-sizing engines get it as their memory fraction,
        # and the watchdog stops the job if the card fills past what was there before plus the need and a margin.
        vram = dict(vram, physical_cap_gb=vram["vram_cap_gb"], vram_cap_gb=round(float(vneed), 2),
                    fraction=round(int(float(vneed) / vram["total_gb"] * 100) / 100, 2),
                    kill_used_gb=round(min(vram["kill_used_gb"], vram["used_gb"] + float(vneed) * 1.25), 2))
    if vram:
        b["vram"] = vram
    if gpu and gpu.get("no_gpu"):
        b["no_gpu"] = gpu["no_gpu"]
    declared = (m.inventory() if m.exists() else {}).get("platform")
    b["platform"] = platforms.detect(inv, declared)
    if b["platform"] == "cluster":
        b["cluster"] = platforms.cluster.config(m.inventory())
    if b["platform"] == "edge-remote":
        e = dict(m.inventory().get("edge") or {})
        b["edge"] = e
        limit = float(e.get("max_temp_c", platforms.edge_remote.DEFAULT_MAX_TEMP_C))
        b["max_gpu_temp_c"], b["gpu_throttle_temp_c"] = limit, limit - 5
        if device == "edge":
            ev = platforms.get("edge-remote", cfg=e).guard_limits({}, 0)
            if ev:
                b["vram"] = ev  # the watchdog then reads the device's temperature once a second
    return {"ok": not fails, "failures": fails, "warnings": warns, "budget": b, "vram": vram,
            "accelerator": acc.get("status"), "device": device, **({"without_the_gpu": gpu["why"]} if gpu else {})}
