"""Experience store shared by missions: what was tried, where, and what perfctl measured.

Only judged iterations enter it, so an agent's opinion never becomes a memory. A hit is a prior for
the next proposal, not evidence: it still needs its own contract and its own before and after runs.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shlex
import sys
from pathlib import Path

from . import integrity, redact
from .state import Mission, now_iso, read_json, read_jsonl, stable_hash


def store_path() -> Path:
    base = os.environ.get("AIPERF_MEMORY_DIR")
    return (Path(base).expanduser() if base else Path.home() / ".aiperf") / "experience.jsonl"


def load(path: Path | None = None) -> list[dict]:
    """Latest version of each entry."""
    return list({e["id"]: e for e in read_jsonl(path or store_path())}.values())


def _save(entries: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(redact.deep(e)) + "\n" for e in entries), encoding="utf-8")
    os.replace(tmp, path)


def _alone(path: Path):
    """One writer of the store at a time: it is read, changed and written back whole, and every project of this user shares it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return integrity.alone(path.parent, "memory", wait_s=60, name=".experience.lock")


def mission_id(m: Mission) -> str:
    mi = m.mission()
    return stable_hash([mi.get("title"), mi.get("created")])


def program(m: Mission) -> dict:
    """What an entry is recognised by later: the project's folder, and the measured command with the content that its files had at `start`."""
    return {"project": stable_hash(str(m.root.resolve().parent)), "program": m.mission().get("program")}


def print_of(command: str, folder: Path) -> str:
    """The measured command and what the files it names hold: the same program in another folder has the same one."""
    try:
        files = {t: hashlib.sha256((folder / t).read_bytes()).hexdigest() for t in shlex.split(command) if (folder / t).is_file()}
    except (OSError, ValueError):
        files = {}
    return stable_hash([command, files])


def same_program(m: Mission) -> list[dict]:
    """What earlier missions on this very program or in this folder tried, newest first. Another program's results are not among them."""
    mine, mid = program(m), mission_id(m)
    return sorted((e for e in load() if e.get("mission_id") != mid and any(v and e.get(k) == v for k, v in mine.items())), key=lambda e: str(e.get("judged_at") or ""), reverse=True)


def line(e: dict) -> str:
    kept = "kept, later slower again" if e.get("regressed") else "kept" if e["verdict"] == "accept" else "not kept"
    return f"{kept} ({e['gain_pct']:+.0f}%, {e['bottleneck']}): {str(e['change'])[:120]}"


def promote(m: Mission, include_untraced: bool = False) -> dict:
    """Copy this mission's judged iterations into the store. Safe to repeat."""
    try:
        with _alone(store_path()):
            return _promote(m, include_untraced)
    except OSError as e:  # Codex lets a command write in the project only. The mission and its report are whole without the shared store
        if e.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
            raise
        why = f"{store_path().parent} cannot be written here, so other missions will not know what was tried in this one"
        print(f"perfctl: note: {why}", file=sys.stderr)
        return {"store": str(store_path()), "mission_id": mission_id(m), "added": 0, "updated": 0, "skipped_untraced": [], "not_saved": why}


def _promote(m: Mission, include_untraced: bool) -> dict:
    path, mid = store_path(), mission_id(m)
    known = {e["id"]: e for e in load(path)}
    inv, ctx_now = m.context(), m.context_hash()
    keys = [k for k in inv if k not in ("recipe", "kernel")]
    tried = {int(t["iteration"]): t for t in m.tried()}
    regressed = {int(r["iteration"]): r.get("note") for r in m.regressions()}
    added = updated = 0
    skipped = []
    for r in m.ledger():
        n = int(r["iteration"])
        v = read_json(m.verdict_path(n), {}) or {}
        if not v.get("traced") and not include_untraced:
            skipped.append(n)
            continue
        contract = read_json(m.contract_path(n), {}) or {}
        ctx = (tried.get(n) or {}).get("context_hash")
        entry = {
            "id": f"{mid}-{n:03d}", "mission_id": mid, "mission": m.mission().get("title"), "iteration": n,
            "bottleneck": r["bottleneck"], "regime": r["regime"], "change_key": r["change_key"], "change": r["change"],
            "hypothesis": contract.get("hypothesis"), "verdict": r["verdict"], "flags": r.get("flags") or [],
            "reason": v.get("reason"), "gain_pct": r["gain_pct"], "traced": bool(v.get("traced")), "context_hash": ctx,
            # The inventory may have changed since this verdict; only record facts known to be from then.
            "context": {k: inv[k] for k in keys if inv.get(k) is not None} if ctx == ctx_now else None,
            "regressed": regressed.get(n), "judged_at": r.get("at"), **program(m),
        }
        old = known.get(entry["id"])
        if old:
            entry["context"] = entry["context"] or old.get("context")
            if {k: x for k, x in old.items() if k != "stored_at"} == entry:
                continue
            updated += 1
        else:
            added += 1
        known[entry["id"]] = dict(entry, stored_at=now_iso())
    if added or updated:
        _save(list(known.values()), path)
    return {"store": str(path), "mission_id": mid, "added": added, "updated": updated, "skipped_untraced": skipped}


def forget(mid: str) -> dict:
    path = store_path()
    with _alone(path):
        entries = load(path)
        keep = [e for e in entries if e["mission_id"] != mid]
        if len(keep) != len(entries):
            _save(keep, path)
    return {"store": str(path), "removed": len(entries) - len(keep)}


def _words(s) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(s or "").lower()))


def search(query: str = "", regime: str | None = None, context: dict | None = None, limit: int = 5) -> list[dict]:
    """Rank entries by shared words, regime and environment. Every result says why it matched."""
    q, hits = _words(query), []
    for e in load():
        shared = q & (_words(e["bottleneck"]) | _words(e["change_key"]) | _words(e["change"]) | _words(e.get("hypothesis")))
        same_regime = bool(regime) and e["regime"] == regime
        if not shared and not same_regime:
            continue
        theirs = e.get("context") or {}
        same = [k for k, v in (context or {}).items() if v is not None and theirs.get(k) == v]
        differ = [k for k, v in (context or {}).items() if v is not None and k in theirs and theirs[k] != v]
        score = (len(shared) / len(q) if q else 0) * 2 + same_regime + (len(same) / len(context) if context else 0)
        result = e["verdict"] if not e.get("regressed") else "accepted, later regressed"
        hits.append({"result": result, "gain_pct": e["gain_pct"], "change_key": e["change_key"], "change": e["change"],
                     "bottleneck": e["bottleneck"], "regime": e["regime"], "reason": e.get("regressed") or e.get("reason"),
                     "mission": e["mission"], "iteration": e["iteration"], "traced": e["traced"], "score": round(score, 3),
                     "why": {"words": sorted(shared), "regime": same_regime, "context_same": same, "context_differs": differ}})
    return sorted(hits, key=lambda h: -h["score"])[:limit]


ENV_KEYS = ("hardware", "driver", "cuda", "nccl", "framework", "engine", "model", "workload")


def environment(m: Mission) -> dict:
    """The facts a past result is compared on: the mission context without the recipe and host kernel."""
    ctx = m.context()
    return {k: ctx.get(k) for k in ENV_KEYS if ctx.get(k) is not None}


def dead_ends(context: dict, key: str | None = None) -> list[dict]:
    """Changes rejected in earlier missions in this same environment: the cross-mission "do not try" list.

    Same environment means the past entry recorded its context, its hardware matches, and no fact known on
    both sides differs. A result from other hardware, another model or another workload is only a prior
    (`memory search`), never a dead end. Untraced results and later-regressed accepts never count.
    """
    from .contract import norm_key
    out = []
    for e in load():
        if e.get("verdict") != "reject" or not e.get("traced"):
            continue
        if key is not None and norm_key(e.get("change_key")) != norm_key(key):
            continue
        theirs = e.get("context") or {}
        if not theirs or not context.get("hardware") or theirs.get("hardware") != context.get("hardware"):
            continue
        differ = [k for k, v in context.items() if v is not None and k in theirs and theirs[k] != v]
        if differ:
            continue
        out.append({"change_key": e["change_key"], "change": e["change"], "bottleneck": e["bottleneck"], "reason": e.get("reason"),
                    "mission": e["mission"], "mission_id": e["mission_id"], "iteration": e["iteration"], "gain_pct": e["gain_pct"],
                    "same_on": sorted(k for k in context if k in theirs)})
    return out
