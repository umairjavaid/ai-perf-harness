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
    (r"\bkubectl\b.*\b(apply|create|delete|patch|replace|scale|rollout(?!\s+(?:status|history)\b)|edit|set|label|annotate|drain|cordon|taint)\b", "cluster", "kubectl mutation"),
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
    (r"\bperfctl(\.py)?\b.*\s(approve(-fallback)?|confirm-slo|sandbox|pause|resume)\b", "approval", "approvals, the SLO confirmation, sandbox marks and pause are decided by a human only"),
    (r"\bperfctl(\.py)?\b.*\sverify\b.*\s--accept\b", "approval", "accepting protected files changed outside perfctl is decided by a human only"),
]

DRY_RUN = re.compile(r"--dry-run(=(client|server|true))?(?=\s|$)|\bhelm\b.*\b(template|lint|diff)\b|\bterraform\b\s+plan\b")
KUBE_CTX = re.compile(r"--(?:kube-)?context[= ](\S+)")
SEPARATORS = ";&|()\n"
NESTED = re.compile(r"[;&|\n`]|\$\(")


def segments(cmd: str) -> list[dict]:
    """Split a shell line into its simple commands, each judged on its own.

    `nested` marks a command with more shell inside a quoted argument (bash -c '...', "$(...)").
    It cannot be taken apart safely, so it gets no dry-run, sandbox or approval exemption.
    """
    lex = shlex.shlex(cmd.replace("\\\n", " "), posix=True, punctuation_chars=SEPARATORS)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    out, cur = [], []
    try:
        for tok in lex:
            if tok and set(tok) <= set(SEPARATORS):
                out.append(cur)
                cur = []
            else:
                cur.append(tok)
    except ValueError:  # unbalanced quotes: judge the whole line, with no exemptions
        return [{"tokens": cmd.split(), "text": cmd, "nested": True}]
    out.append(cur)
    return [{"tokens": t, "text": " ".join(t), "nested": any(NESTED.search(x) for x in t)} for t in out if t]


def platform_patterns() -> list:
    """Live patterns each platform adapter adds (TPU VM create/delete, ...). Always on, whatever the active platform."""
    from . import platforms
    return [pat for cls in platforms.ORDER for pat in cls.risky_commands]


def _hits(text: str) -> list[dict]:
    flat = " ".join(text.split("\n"))
    return [{"scope": scope, "what": desc} for pat, scope, desc in LIVE_PATTERNS + platform_patterns() if re.search(pat, flat)]


def _live_segments(cmd: str) -> tuple[list[dict], list[dict]]:
    """Return (live commands, dry-run commands) in the line."""
    live, dry = [], []
    for s in segments(cmd):
        hits = _hits(s["text"])
        if not hits:
            continue
        is_dry = not s["nested"] and DRY_RUN.search(s["text"]) and all(h["scope"] == "cluster" for h in hits)
        (dry if is_dry else live).append(dict(s, hits=hits))
    return live, dry


def classify(cmd: str) -> dict:
    live, dry = _live_segments(cmd)
    if live:
        return {"class": "live", "hits": [h for s in live for h in s["hits"]]}
    if dry:
        return {"class": "sandbox", "hits": [h for s in dry for h in s["hits"]], "note": "dry run"}
    return {"class": "observe_or_sandbox", "hits": []}


def _covers(prefix: list[str], tokens: list[str]) -> bool:
    """Whole-token prefix match. The last token may be completed only as an option value (--replicas -> --replicas=4)."""
    if not prefix or len(tokens) < len(prefix) or tokens[:len(prefix) - 1] != prefix[:-1]:
        return False
    last, got = prefix[-1], tokens[len(prefix) - 1]
    return got == last or (last.startswith("-") and got.startswith(last.rstrip("=") + "="))


def approved(segment: dict, cmd: str, m: Mission) -> dict | None:
    """Return the human approval that covers this one command, if any."""
    for p in sorted((m.root / "approvals").glob("*.json")):
        a = read_json(p) or {}
        if a.get("revoked"):
            continue
        for prefix in a.get("command_prefixes", []):
            if prefix.strip() == cmd.strip():  # the human saw this exact line
                return dict(a, file=str(p))
            if not segment["nested"] and any(_covers(s["tokens"], segment["tokens"]) for s in segments(prefix)):
                return dict(a, file=str(p))
    return None


def _exempt(s: dict, cmd: str, env: dict, m: Mission) -> str | None:
    """Why this live command may run, or None."""
    scopes = {h["scope"] for h in s["hits"]}
    if scopes == {"host"} and env.get("sandbox_host"):
        return "a human marked this host as the experiment sandbox (perfctl sandbox)"
    if scopes == {"cluster"} and not s["nested"]:
        ctx = KUBE_CTX.findall(s["text"])
        if ctx and set(ctx) <= set(env.get("sandbox_kube_contexts") or []):
            return f"kube context {ctx[0]} is a sandbox context"
    a = approved(s, cmd, m) if m.exists() else None
    return f"approved by {a.get('approved_by')} in {Path(a['file']).name}" if a else None


def decide_system(cmd: str) -> dict:
    """The always-on part of the gate: privileged and machine-level changes, with or without a mission."""
    hits = [h for h in classify(cmd).get("hits", []) if h["scope"] in ("system", "approval")]
    if not hits:
        return {"allow": True, "hits": []}
    return {"allow": False, "hits": hits, "reason": "machine-level change (sudo, drivers, kernel modules, packages, reboot). "
            "The harness never runs these: tell the human the exact command and why, and let them run it"}


def decide(cmd: str, m: Mission | None = None) -> dict:
    """Return {'allow': bool, 'reason': str, ...}. Every live command in the line needs its own reason to run."""
    c = classify(cmd)
    if c["class"] != "live":
        return {"allow": True, "reason": c.get("note", "not a live command"), **c}
    if any(h["scope"] == "system" for h in c["hits"]):
        return {"allow": False, "reason": decide_system(cmd)["reason"], **c}
    if any(h["scope"] == "approval" for h in c["hits"]):
        return {"allow": False, "reason": "only a human may approve, confirm the SLO, mark a sandbox or pause: ask the user to run it themselves, for example `! python3 <harness>/scripts/perfctl.py confirm-slo --by <name>`", **c}
    m = m or Mission()
    env = (m.mission().get("environment") or {}) if m.exists() else {}
    reasons = []
    for s in _live_segments(cmd)[0]:
        why = _exempt(s, cmd, env, m)
        if not why:
            return {"allow": False, "reason": f"live change without a human approval: `{s['text']}`. Ask Guardrails & Governance, then the "
                                              "human, to approve this exact command (perfctl approve), or run it in the sandbox", **c}
        reasons.append(why)
    return {"allow": True, "reason": "; ".join(dict.fromkeys(reasons)), **c}
