"""Edge devices over ssh (Jetson) or adb (Android): the harness runs on a laptop and measures on the device.
Not yet validated on a real device.

Declared in .perf/workload.json, because the device is not the machine perfctl runs on:

  "platform": "edge-remote",
  "edge": {"device": "jetson" | "android", "target": "user@jetson.local" | "<adb serial>", "max_temp_c": 85}

Reads (read-only): L4T release, power mode (`nvpmodel -q`), one tegrastats sample (RAM, GPU load, temperatures, power
rails) on Jetson; model, SoC, Android version, battery and thermal state on Android. A recipe's command runs on the
device; the guard watches the device's temperature through this adapter and stops the run at `max_temp_c`.
Flashing firmware or JetPack is never done by the harness; power modes, clocks, app installs and system properties are
live changes that need the owner's yes.
"""
from __future__ import annotations

import os
import re
import shlex

from .base import Platform

DEFAULT_MAX_TEMP_C = 85.0


def parse_tegrastats(line: str) -> dict | None:
    """One tegrastats line -> {ram_used_mib, ram_total_mib, gpu_util_pct, temps_c, power_mw: {rail: now}}."""
    if not line:
        return None
    m = re.search(r"RAM (\d+)/(\d+)MB", line)
    if not m:
        return None
    gpu = re.search(r"GR3D_FREQ (\d+)%", line)
    temps = {k.lower(): float(v) for k, v in re.findall(r"\b(\w+)@(-?[\d.]+)C\b", line)}
    rails = {k: float(now) for k, now, _ in re.findall(r"\b(VDD_\w+|VIN\w*|POM_\w+)\s+(\d+)mW/(\d+)mW", line)}
    return {"ram_used_mib": float(m.group(1)), "ram_total_mib": float(m.group(2)), "gpu_util_pct": float(gpu.group(1)) if gpu else None,
            "temps_c": temps, "power_mw": rails}


def parse_android_battery(text: str) -> dict:
    """`dumpsys battery`: temperature is in tenths of a degree, voltage in mV."""
    out = {}
    for key, name in (("temperature", "temp_c"), ("level", "level_pct"), ("voltage", "voltage_mv"), ("status", "status")):
        m = re.search(rf"^\s*{key}:\s*(-?\d+)", text or "", re.M)
        if m:
            out[name] = int(m.group(1))
    if "temp_c" in out:
        out["temp_c"] = out["temp_c"] / 10.0
    return out


def parse_android_thermal(text: str) -> dict:
    """`dumpsys thermalservice`: current temperatures by sensor name."""
    text = text or ""
    if "Current temperatures from HAL" in text:  # later sections repeat cached values
        text = text.split("Current temperatures from HAL", 1)[1].split("\n\n", 1)[0]
    temps = {}
    for body in re.findall(r"Temperature\{([^}]*)\}", text):
        v, n = re.search(r"mValue=(-?[\d.]+)", body), re.search(r"mName=([^,\s]+)", body)
        if v and n:
            temps[n.group(1)] = float(v.group(1))
    return temps


class EdgeRemote(Platform):
    name = "edge-remote"
    summary = "Jetson boards over ssh and Android phones over adb: latency, energy, heat"
    status = "implemented"
    remote = True
    roster_facts = ("edge",)
    profilers = ("trtexec", "tflite-benchmark", "nsys", "perf")
    recipe_kinds = ("trtexec", "tflite", "script")
    risky_commands = (
        # Never: these can brick a device. 'system' scope is refused even with an approval; the human runs them.
        (r"\b(flash\.sh|l4t_initrd_flash\.sh|sdkmanager)\b", "system", "flashing a Jetson (can brick the device)"),
        (r"\bfastboot\b\s+(flash|erase|format|oem\s+unlock|flashing\s+unlock|update)\b", "system", "flashing or unlocking a phone (can brick the device)"),
        (r"\badb\b.*\b(reboot\s+(bootloader|recovery|edl|fastboot)|sideload)\b", "system", "phone bootloader, recovery or sideload"),
        # Live: the owner approves the exact command.
        (r"\bnvpmodel\b\s+(-m|--mode)\b", "device", "Jetson power mode change"),
        (r"\bjetson_clocks\b(?!\s+--show)", "device", "Jetson clock lock"),
        (r"\badb\b.*\b(install|install-multiple|uninstall)\b", "device", "installing or removing an app on the phone"),
        (r"\badb\b.*\bshell\b.*\b(setprop|settings\s+put|svc\s+power|cmd\s+thermalservice|cmd\s+power)\b", "device",
         "changing a phone setting or power/thermal state"),
    )

    def __init__(self, runner=None, cfg: dict | None = None):
        super().__init__(runner=runner)
        self.cfg = cfg or {}

    @classmethod
    def detect(cls, inv):
        return bool((inv.get("edge") or {}).get("usable"))

    # -- reaching the device
    def remote_argv(self, cmd: list) -> list:
        kind, target = self.cfg.get("device"), self.cfg.get("target")
        if not target:
            raise ValueError("edge.target is not set in workload.json")
        if kind == "android":
            return ["adb", "-s", target, "shell", " ".join(shlex.quote(c) for c in cmd)]
        # -tt: the remote command gets a hang-up when the guard stops the local ssh, so a stopped run stops on the device
        return ["ssh", "-o", "BatchMode=yes", "-tt", target, " ".join(shlex.quote(c) for c in cmd)]

    def _remote(self, cmd: list, timeout=15):
        return self.sh(self.remote_argv(cmd), timeout=timeout)

    def _tegrastats(self):
        out = self._remote(["timeout", "3", "tegrastats", "--interval", "1000"], timeout=10)
        lines = [l for l in (out or "").splitlines() if "RAM " in l]
        return parse_tegrastats(lines[-1]) if lines else None

    # -- the interface
    def inventory(self):
        kind = self.cfg.get("device")
        if not self.cfg.get("target") or kind not in ("jetson", "android"):
            return {"usable": False, "devices": [], "note": "set edge.device (jetson or android) and edge.target in workload.json"}
        if kind == "jetson":
            release = self._remote(["cat", "/etc/nv_tegra_release"])
            mode = self._remote(["nvpmodel", "-q"])
            ts = self._tegrastats()
            usable = bool(release or ts)
            return {"usable": usable, "device": "jetson", "target": self.cfg["target"],
                    "l4t": (release or "").strip().splitlines()[0] if release else None,
                    "power_mode": (mode or "").strip().splitlines()[0] if mode else None, "sample": ts,
                    "devices": [{"index": 0, "name": "Jetson GPU", "memory_total_mib": ts["ram_total_mib"] if ts else None}] if usable else []}
        model = (self._remote(["getprop", "ro.product.model"]) or "").strip()
        soc = (self._remote(["getprop", "ro.soc.model"]) or "").strip()
        ver = (self._remote(["getprop", "ro.build.version.release"]) or "").strip()
        battery = parse_android_battery(self._remote(["dumpsys", "battery"]) or "")
        usable = bool(model)
        return {"usable": usable, "device": "android", "target": self.cfg["target"], "model": model or None, "soc": soc or None,
                "android": ver or None, "battery": battery,
                "devices": [{"index": 0, "name": f"{model} ({soc})" if soc else model, "memory_total_mib": None}] if usable else []}

    def devices(self, inv):
        return list((inv.get("edge") or {}).get("devices") or [])

    def telemetry(self):
        if self.cfg.get("device") == "jetson":
            ts = self._tegrastats()
            if not ts:
                return []
            temps = [v for k, v in ts["temps_c"].items() if not k.startswith("pmic")]
            power = ts["power_mw"].get("VDD_IN") or ts["power_mw"].get("POM_5V_IN") or (sum(ts["power_mw"].values()) or None)
            return [{"index": 0, "total_mib": ts["ram_total_mib"], "used_mib": ts["ram_used_mib"], "util_pct": ts["gpu_util_pct"],
                     "temp_c": max(temps) if temps else None, "power_w": power / 1000.0 if power else None}]
        if self.cfg.get("device") == "android":
            temps = parse_android_thermal(self._remote(["dumpsys", "thermalservice"]) or "")
            bat = parse_android_battery(self._remote(["dumpsys", "battery"]) or "")
            hot = [v for k, v in temps.items() if any(s in k.lower() for s in ("cpu", "gpu", "soc", "skin"))] or list(temps.values())
            t = max(hot) if hot else bat.get("temp_c")
            return [{"index": 0, "total_mib": 1.0, "used_mib": 0.0, "util_pct": None, "temp_c": t, "power_w": None}] if t is not None else []
        return []

    def guard_limits(self, inv, device_index=0, live=None):
        """No memory cap on the device (its own OOM killer acts), but the guard watches its temperature."""
        rows = live if live is not None else self.telemetry()
        if not rows:
            return None
        r = rows[0]
        total = r["total_mib"] / 1024
        return {"gpu_index": 0, "total_gb": round(total, 2), "used_gb": round(r["used_mib"] / 1024, 2), "reserve_gb": 0.0,
                "vram_cap_gb": round(total, 2), "drives_display": False, "fraction": 1.0, "kill_used_gb": round(total * 2 + 1, 2)}

    def run(self, cmd, budget, **kw):
        from .. import guard, jobenv
        if budget.get("edge"):
            self.cfg = budget["edge"]
        env = dict(kw.pop("env", None) or jobenv.build())
        env.update({k: os.environ[k] for k in ("SSH_AUTH_SOCK", "ANDROID_HOME", "ANDROID_SERIAL") if k in os.environ})  # for ssh and adb, not the job
        kw["env"] = env
        kw.pop("cwd", None)  # the command runs on the device, in its own working directory
        return guard.run(self.remote_argv(list(cmd)), budget, **kw)

    def parsers(self):
        from .. import profiler
        return {"tegrastats": parse_tegrastats, "android_battery": parse_android_battery, "android_thermal": parse_android_thermal,
                "trtexec_profile": profiler.trtexec_profile_top, "tflite_ops": profiler.tflite_op_profile_top}
