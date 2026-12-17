"""Classify shell commands by permission class: observe, sandbox or live.

Live commands change a real cluster, deployment, or machine-wide setting. The harness blocks
them unless a human-written approval in .perf/approvals/ names the command, or the mission marks
this host or kube context as the sandbox.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path

from .state import Mission, read_json

# (regex, scope, description). scope 'host' = a machine-wide setting; 'cluster' = shared infrastructure;
# 'system' = privileged or machine-level changes (sudo, drivers, kernel modules, packages, reboot). 'system' is gated
# even outside a mission and even on a sandbox host: only a human approval or the human running it themselves.
LIVE_PATTERNS = [
    (r"\bkubectl\b.*\b(apply|create|delete|patch|replace|scale|rollout|edit|set|label|annotate|drain|cordon|taint)\b", "cluster", "kubectl mutation"),
    (r"\bhelm\b.*\b(install|upgrade|uninstall|rollback|delete)\b", "cluster", "helm release change"),
    (r"\bterraform\b.*\b(apply|destroy)\b", "cluster", "terraform apply/destroy"),
    (r"\bscontrol\b.*\b(update|create|delete|reconfigure)\b", "cluster", "SLURM control change"),
    (r"\bnvidia-smi\b.*(\s-pl\b|--power-limit|\s-lgc\b|--lock-gpu-clocks|\s-rgc\b|\s-lmc\b|\s-ac\b|\s-rac\b|\s-pm\b|--persistence-mode|\s-e\b|--ecc-config|\s-c\b|--compute-mode|\s-mig\b|\bmig\b\s+-(cgi|dgi|cci|dci)|\s-r\b|--gpu-reset)", "host", "nvidia-smi device setting"),
    (r"\bnvidia-cuda-mps-control\b", "host", "MPS daemon control"),
    (r"\bsysctl\b.*(\s-w\b|\s--write\b|\s-p\b)", "host", "kernel parameter write"),
    (r"(>|\btee\b)\s*/(proc|sys)/", "host", "write to /proc or /sys"),
    (r"\bsystemctl\b.*\b(start|stop|restart|reload|enable|disable|mask|isolate)\b", "host", "service change"),
    (r"\b(cpupower|tuned-adm)\b.*\b(frequency-set|idle-set|set|profile)\b", "host", "CPU power policy"),
    (r"\bethtool\b\s+-[GKLCAs]\b", "host", "NIC setting"),
    (r"\bip\s+link\s+set\b", "host", "NIC link change"),
    (r"\b(docker|podman)\b\s+push\b", "cluster", "image push"),
    (r"(^|[;&|]\s*|\s)(sudo|doas|pkexec)\s", "system", "privileged command (sudo)"),
    (r"(^|[;&|(]\s*|\bsudo\s+|\bsystemctl\s+)(reboot|shutdown|poweroff|halt|kexec)\b", "system", "reboot or shutdown"),
    (r"\b(modprobe|rmmod|insmod)\b", "system", "kernel module change"),
    (r"\b(ubuntu-drivers|nvidia-installer|dkms)\b\s+(install|autoinstall|remove|uninstall|add|build)", "system", "GPU driver install"),
    (r"\b(apt|apt-get|dnf|yum|zypper|pacman|snap)\b\s+(install|remove|purge|upgrade|dist-upgrade|-S|refresh)", "system", "system package change"),
    (r"\bupdate-initramfs\b|\bgrub-(install|mkconfig)\b|\bupdate-grub\b", "system", "boot configuration change"),
    (r"\bperfctl(\.py)?\b.*\bapprove(-fallback)?\b", "approval", "approvals are written by a human only"),
]

DRY_RUN = re.compile(r"--dry-run(=(client|server|true))?\b|\bhelm\b.*\b(template|lint|diff)\b|\bterraform\b\s+plan\b")
KUBE_CTX = re.compile(r"--context[= ](\S+)")


def classify(cmd: str) -> dict:
    hits = []
    for pat, scope, desc in LIVE_PATTERNS:
        if re.search(pat, cmd):
            hits.append({"scope": scope, "what": desc})
    if not hits:
        return {"class": "observe_or_sandbox", "hits": []}
    if DRY_RUN.search(cmd) and all(h["scope"] == "cluster" for h in hits):
        return {"class": "sandbox", "hits": hits, "note": "dry run"}
    return {"class": "live", "hits": hits}


def _norm(s: str) -> str:
    try:
        return " ".join(shlex.split(s))
    except ValueError:
        return " ".join(s.split())


def approved(cmd: str, m: Mission) -> dict | None:
    """Return the approval that covers this command, if any. Approvals are prefix matches on the normalized command."""
    ncmd = _norm(cmd)
    for p in sorted((m.root / "approvals").glob("*.json")):
        a = read_json(p) or {}
        if a.get("revoked"):
            continue
        for prefix in a.get("command_prefixes", []):
            if ncmd.startswith(_norm(prefix)):
                return dict(a, file=str(p))
    return None


def decide_system(cmd: str) -> dict:
    """The always-on part of the gate: privileged and machine-level changes, with or without a mission."""
    hits = [h for h in classify(cmd).get("hits", []) if h["scope"] in ("system", "approval")]
    if not hits:
        return {"allow": True, "hits": []}
    return {"allow": False, "hits": hits, "reason": "machine-level change (sudo, drivers, kernel modules, packages, reboot). "
            "The harness never runs these: tell the human the exact command and why, and let them run it"}


def decide(cmd: str, m: Mission | None = None) -> dict:
    """Return {'allow': bool, 'reason': str, ...} for a shell command."""
    c = classify(cmd)
    if c["class"] != "live":
        return {"allow": True, "reason": c.get("note", "not a live command"), **c}
    if any(h["scope"] == "system" for h in c["hits"]):
        return {"allow": False, "reason": decide_system(cmd)["reason"], **c}
    if any(h["scope"] == "approval" for h in c["hits"]):
        return {"allow": False, "reason": "only a human may write approvals: run `! python3 <harness>/scripts/perfctl.py approve ...` yourself", **c}
    m = m or Mission()
    env = (m.mission().get("environment") or {}) if m.exists() else {}
    scopes = {h["scope"] for h in c["hits"]}
    if scopes == {"host"} and env.get("sandbox_host"):
        return {"allow": True, "reason": "host is marked as the experiment sandbox in mission.json", **c}
    if scopes == {"cluster"}:
        ctxm = KUBE_CTX.search(cmd)
        if ctxm and ctxm.group(1) in (env.get("sandbox_kube_contexts") or []):
            return {"allow": True, "reason": f"kube context {ctxm.group(1)} is a sandbox context", **c}
    a = approved(cmd, m) if m.exists() else None
    if a:
        return {"allow": True, "reason": f"approved by {a.get('approved_by')} in {Path(a['file']).name}", **c}
    return {"allow": False, "reason": "live change without a human approval. Ask Guardrails & Governance, then the human, "
                                      "to approve this exact command (perfctl approve), or run it in the sandbox", **c}
