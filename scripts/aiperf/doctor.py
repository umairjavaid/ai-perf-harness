"""perfctl doctor: one line per check, with the fix for each failure, before anything heavy runs."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from . import guard, hwprobe

PROFILERS = ("nsys", "ncu", "perf", "py-spy")


def _hooks_registered(cwd: Path) -> bool:
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        return True
    for base in (cwd, *cwd.parents, Path.home()):
        for name in ("settings.json", "settings.local.json"):
            try:
                if "pre_bash.py" in (base / ".claude" / name).read_text():
                    return True
            except OSError:
                pass
    plugins = Path.home() / ".claude" / "plugins"
    return plugins.is_dir() and any(plugins.rglob("aiperf*"))


def python_sees_cuda(python: str) -> tuple[str, str]:
    """Ask the workload's own Python whether CUDA works. An import only: no model, no allocation."""
    code = "import torch;print('cuda' if torch.cuda.is_available() else 'cpu', torch.__version__, torch.version.cuda)"
    try:
        r = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return "warn", f"could not run {python}: {e}"
    if r.returncode != 0:
        return "warn", f"{python} cannot import torch: {(r.stderr.strip().splitlines() or ['?'])[-1]}"
    kind, *rest = r.stdout.split()
    return ("ok" if kind == "cuda" else "fail"), f"{python}: torch {' / CUDA '.join(rest)} sees {'the GPU' if kind == 'cuda' else 'NO GPU'}"


def run(inv: dict | None = None, python: str | None = None, cwd: Path | None = None, job: dict | None = None) -> dict:
    """`job`: what preflight.without_the_gpu says of the job at hand, when there is one. A GPU that cannot be used fails the check only for a job that may need it."""
    inv = inv or hwprobe.probe()
    cwd = Path(cwd or os.getcwd())
    checks = []

    def add(name, status, detail, fix=None):
        checks.append({"check": name, "status": status, "detail": detail, **({"fix": fix} if fix and status in ("warn", "fail") else {})})

    acc = inv.get("accelerator") or {}
    gpus = (inv.get("nvidia") or {}).get("gpus") or []
    if acc.get("status") == "usable":
        drv = gpus[0].get("driver_version") if gpus else None
        add("accelerator", "ok", f"{acc.get('summary')}" + (f", driver {drv}" if drv else ""))
    elif acc.get("status") == "present_unusable" and job:
        add("accelerator", "warn" if job["ok"] else "fail", job["why"], job.get("fix"))
    elif acc.get("status") == "present_unusable":
        add("accelerator", "fail", acc.get("summary", "a GPU is present but unusable"), acc.get("fix"))
    else:
        add("accelerator", "warn", "no usable accelerator: everything will run on CPU", "nothing to fix if that is intended")

    if acc.get("status") == "usable" and acc.get("kind") == "nvidia":
        for row in hwprobe.gpu_memory():
            v = guard.vram_budget(inv, row["index"], [row])
            free = (row["total_mib"] - row["used_mib"]) / 1024
            status = "ok" if v and v["vram_cap_gb"] >= 2 else "warn"
            add(f"gpu {row['index']} memory", status,
                f"{free:.1f} of {row['total_mib'] / 1024:.1f} GB free; a job may take {v['vram_cap_gb'] if v else '?'} GB"
                + (" (the rest is kept for the display)" if v and v.get("drives_display") else ""),
                "close other GPU programs (browser tabs, other model servers), or choose a smaller or quantized model")
        if python:
            status, detail = python_sees_cuda(python)
            add("workload python", status, detail,
                "install a CUDA build of torch that matches the driver into that environment" if status == "fail" else None)

    b = guard.budget(inv)
    add("memory", "ok" if b["memory_cap_gb"] >= 4 else "warn",
        f"{b['available_gb']} of {b['total_gb']} GB RAM available; a job may take {b['memory_cap_gb']} GB "
        f"({b['reserve_gb']} GB kept for the OS{' and desktop' if b['desktop'] else ''}), on {b['cpu_count']} cores",
        "close memory-heavy programs before a heavy run")

    cg = guard.cgroup_available()
    add("resource guard", "ok" if cg else "warn",
        "hard memory cap by cgroup (systemd-run --user --scope)" if cg else "no cgroup cap: the watchdog alone limits memory",
        "use a login session with systemd user services (loginctl enable-linger $USER), or accept the watchdog-only guard")

    capped = bool(os.environ.get("AIPERF_SESSION_SCOPE"))
    add("session cap", "ok" if capped else "warn",
        "this session runs inside one memory-capped scope" if capped else "this session has no memory cap of its own",
        "start Claude Code with `perfctl session -- claude` so anything the hooks miss is still capped")

    hooks = _hooks_registered(cwd)
    add("hooks", "ok" if hooks else "warn", "aiperf hooks are registered" if hooks else "aiperf hooks were not found",
        "install the plugin (/plugin install aiperf@aiperf) or run scripts/install.py; without hooks the gates are advice only")

    from . import tools as T
    need = T.required(inv)
    tools = inv.get("tools") or hwprobe.tools_info()
    missing = [t for t in need if not tools.get(t)]
    user = [t for t in missing if t in T.CONDA]
    add("profilers", "ok" if not missing else "warn",
        "found: " + (", ".join(t for t in need if tools.get(t)) or "none") + ("; missing: " + ", ".join(missing) if missing else ""),
        ("run `perfctl tools --install` (sets up " + ", ".join(user) + " from conda-forge, no sudo)" if user else "")
        + ("; " if user and len(user) < len(missing) else "")
        + ("`perfctl tools` lists the sudo steps for the rest; the harness never runs them" if len(user) < len(missing) else ""))
    # Permissions a profiler needs: found before the run, not when the profiler fails halfway through a mission.
    for st in T.system_steps(inv):
        if st["for"] == "perf" and "perf" not in need:
            continue
        add(f"profiler access: {st['for']}", "warn", st["why"],
            "needs root, so the harness never runs it; the user may: " + " && ".join(st["commands"]) + f" (undo: {st['undo']})")

    try:
        free = shutil.disk_usage(cwd).free / 2**30
        add("disk", "ok" if free >= 10 else "warn" if free >= 2 else "fail", f"{free:.0f} GB free in {cwd}",
            "free disk space: model downloads and traces need room")
    except OSError:
        pass

    for f in inv.get("findings") or []:
        sev = f.get("severity") or f.get("level")
        if f.get("code") == "GPU_PRESENT_UNUSABLE":
            continue  # already reported by the accelerator check
        add(f.get("code", "finding"), "fail" if sev == "block" else "warn" if sev == "warn" else "note",
            f.get("message") or f.get("summary") or "", f.get("fix"))

    return {"ok": not any(c["status"] == "fail" for c in checks), "checks": checks,
            "mode": "light" if small(inv) else "full"}


def small(inv: dict) -> bool:
    """One GPU or none on one machine: the light route is enough."""
    acc = inv.get("accelerator") or {}
    return int(acc.get("count") or 0) <= 1 or acc.get("status") != "usable"


def render(res: dict) -> str:
    mark = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL", "note": "note"}
    lines = []
    for c in res["checks"]:
        lines.append(f"[{mark[c['status']]}] {c['check']}: {c['detail']}")
        if c.get("fix"):
            lines.append(f"       fix: {c['fix']}")
    lines.append("")
    lines.append("ready" if res["ok"] else "NOT READY: fix the FAIL lines before running anything heavy")
    lines.append(f"suggested mode: {res['mode']}")
    return "\n".join(lines)
