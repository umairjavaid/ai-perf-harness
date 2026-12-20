"""The agent roster and which agents apply to this machine and task.

A specialist for multi-node collectives has nothing to do on a one-GPU laptop. Filtering the
roster by the hardware inventory and the task keeps the team small and stops agents from
proposing fixes for hardware that is not there.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import platforms
from .preflight import inventory_path
from .state import Mission, read_json

ROSTER = Path(__file__).resolve().parent.parent.parent / "spec" / "roster.json"


def load() -> dict:
    return json.loads(ROSTER.read_text())


def agent_ids() -> set:
    r = load()
    return {a["id"] for a in r["agents"]} | {d["id"] for d in r["divisions"].values() if d.get("lead")}


def task_kind(task_type: str | None) -> str | None:
    t = (task_type or "").lower()
    if "train" in t or "finetun" in t or "fine_tun" in t:
        return "training"
    if any(w in t for w in ("infer", "serv", "deploy")):
        return "inference"
    return None


def facts(m: Mission) -> dict:
    """What the filter knows: GPUs and tools from `perfctl inventory`, nodes and task from the mission's own files."""
    hw = read_json(inventory_path(m)) or {}
    wl = m.inventory() if m.exists() else {}
    tools = hw.get("tools") or {}
    acc = hw.get("accelerator") or {}
    gpus = int(acc.get("count") or 0) if acc.get("status") == "usable" else 0
    present = set()
    if gpus:  # each platform adapter that fits the inventory names its facts (nvidia-local: nvidia_gpu)
        for cls in platforms.ORDER:
            if cls.detect(hw):
                present.update(cls.roster_facts)
    if tools.get("kubectl"):
        present.add("kubernetes")
    if tools.get("kubectl") or tools.get("docker") or tools.get("podman"):
        present.add("container")
    if tools.get("ibstat") or any("rdma" in str(n).lower() or "infiniband" in str(n).lower() for n in (hw.get("network") or {}).values()):
        present.add("infiniband")
    for extra in wl.get("has") or []:  # e.g. the workload runs on a remote Kubernetes cluster this machine only submits to
        present.add(str(extra))
    task = task_kind((m.mission() if m.exists() else {}).get("task_type")) or task_kind(wl.get("task"))
    return {"gpus": max(gpus, int(wl.get("gpus") or 0)), "nodes": int(wl.get("nodes") or 1), "has": sorted(present), "task": task,
            "inventory": bool(hw)}


def why_not(agent: dict, f: dict) -> str | None:
    """Why this agent does not apply here, or None when it does. Unknown facts never exclude."""
    w = agent.get("applies_when") or {}
    if not f.get("inventory"):
        return None
    if w.get("min_gpus") and f["gpus"] < w["min_gpus"]:
        return f"needs at least {w['min_gpus']} GPUs; this mission has {f['gpus']}"
    if w.get("min_nodes") and f["nodes"] < w["min_nodes"]:
        return f"needs at least {w['min_nodes']} nodes; this mission has {f['nodes']}"
    missing = [n for n in w.get("needs") or [] if n not in f["has"]]
    if missing:
        return f"needs {', '.join(missing)}, which the inventory does not show"
    if w.get("needs_any") and not set(w["needs_any"]) & set(f["has"]):
        return f"needs one of {', '.join(w['needs_any'])}, which the inventory does not show"
    if w.get("task") and f.get("task") and f["task"] not in w["task"]:
        return f"is for {' or '.join(w['task'])} tasks; this mission is {f['task']}"
    return None


def applicable(m: Mission) -> dict:
    r, f = load(), facts(m)
    yes, no = [], []
    for a in r["agents"]:
        reason = why_not(a, f)
        (no if reason else yes).append({"id": a["id"], "level": a["level"], "division": a["division"], "model": a["model"],
                                        **({"why_not": reason} if reason else {})})
    return {"facts": f, "applicable": yes, "excluded": no}


def route(m: Mission, division: str | None) -> dict | None:
    """Who handles a work order for this division: the lead, or the specialists directly when there is no lead."""
    r = load()
    d = (r["divisions"] or {}).get(str(division))
    if not d:
        return None
    ok = {a["id"] for a in applicable(m)["applicable"]}
    members = [x for x in d["members"] if x in ok]
    return {"division": division, "name": d["name"], "lead": d["id"] if d.get("lead") and len(members) > 1 else None,
            "specialists": members}
