"""The quick-win checklist: cheap, well-known settings worth checking against the first profile.

Items live in spec/checklist.json. `perfctl checklist` lists the ones that apply to this machine
and task and are not yet checked; their state is kept in .perf/checklist.json. An unmet item still
goes through a contract and a verdict, and the verdict needs a profile in which the share it targets
was measured: the list says where to look first, not what is true, and never replaces the profile.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import roster
from .state import Mission, now_iso, read_json, write_json

SPEC = Path(__file__).resolve().parent.parent.parent / "spec" / "checklist.json"
STATES = ("met", "unmet", "na")


def items() -> list:
    return json.loads(SPEC.read_text())["items"]


def state_path(m: Mission) -> Path:
    return m.root / "checklist.json"


def _engine(m: Mission) -> str:
    wl = m.inventory() if m.exists() else {}
    return " ".join(str(wl.get(k) or "") for k in ("engine", "framework", "workload", "model")).lower()


def why_not(item: dict, m: Mission, f: dict) -> str | None:
    w = dict(item.get("applies_when") or {})
    engines = w.pop("engine", None)
    reason = roster.why_not({"applies_when": w}, f)
    if reason:
        return reason
    if engines and f.get("inventory"):
        seen = _engine(m)
        if seen.strip() and not any(e in seen for e in engines):
            return f"is for {' or '.join(engines)}; the workload file names none of them"
    return None


def listing(m: Mission) -> dict:
    f = roster.facts(m)
    state = read_json(state_path(m), {}) or {}
    todo, done, skipped = [], [], []
    for it in items():
        st = (state.get(it["id"]) or {}).get("state")
        reason = why_not(it, m, f)
        row = {k: it[k] for k in ("id", "title", "how_to_check", "change_key", "book_ref") if k in it}
        if it.get("outside_book"):
            row["outside_book"] = True
        if reason:
            skipped.append({"id": it["id"], "why_not": reason})
        elif st in ("met", "na"):
            done.append({"id": it["id"], "state": st})
        else:
            todo.append(dict(row, state=st or "unchecked"))
    return {"facts": f, "todo": todo, "done": done, "not_applicable_here": skipped}


def set_state(m: Mission, assignments: list) -> dict:
    known = {it["id"] for it in items()}
    state = read_json(state_path(m), {}) or {}
    for a in assignments:
        key, _, val = a.partition("=")
        if key not in known:
            raise ValueError(f"unknown checklist item '{key}'")
        if val not in STATES:
            raise ValueError(f"state for '{key}' must be one of {', '.join(STATES)}")
        state[key] = {"state": val, "at": now_iso()}
    write_json(state_path(m), state)
    return state
