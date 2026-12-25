"""Hand-offs to other teams, checked against the mission's own evidence.

An agent often finds a cause it may not fix itself: a slow NIC for the network team, a kernel for the kernel team, a
node pool for platform. The fix then depends on a written request that someone else acts on. `perfctl handoff`
refuses a request unless every claim in it points to an artifact perfctl itself produced and the quoted text is really
in that artifact, and unless it names the exact ask, an owner, the risk, a rollback and a deadline. The request is
written to .perf/handoffs/ for a human to send; perfctl never sends anything.

Evidence perfctl accepts (paths relative to .perf/):
  - a profile registered by `perfctl profile` whose SHA-256 still matches (or its .top.json table),
  - a run captured by `perfctl capture` whose timings still match the capture record,
  - a verdict file of an iteration in the ledger,
  - perfctl-owned records: ledger.jsonl, tried.jsonl, baseline.json, voids.jsonl, inventory/hardware.json.
Standard library only.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from . import profiler, redact
from .state import Mission, append_jsonl, now_iso, read_json, read_jsonl, run_digest, stable_hash, write_json

TEAMS = ("infra", "platform", "kernel", "network", "storage", "data", "serving", "product", "security", "vendor", "other")
KINDS = ("handoff", "approval_request")
REQUIRED = ("to", "summary", "ask", "owner", "evidence", "risk", "rollback", "deadline")
OWNED = ("ledger.jsonl", "tried.jsonl", "baseline.json", "voids.jsonl", "inventory/hardware.json")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _source_problem(m: Mission, src: str) -> tuple[str | None, str]:
    """(why this source is not acceptable evidence, or None; the text a quote is checked against)."""
    root = m.root.resolve()
    p = (root / src).resolve()
    try:
        rel = p.relative_to(root).as_posix()
    except ValueError:
        return f"{src} is outside the mission's .perf directory", ""
    if not p.is_file():
        return f"{src} does not exist", ""
    if rel in OWNED:
        return None, p.read_text(errors="replace")
    if rel.startswith("verdicts/"):
        try:
            n = int(Path(rel).stem)
        except ValueError:
            return f"{src} is not a verdict file", ""
        if not any(int(r.get("iteration", -1)) == n for r in m.ledger()):
            return f"{src} has no row in the ledger: verdicts count only when perfctl recorded them", ""
        return None, p.read_text(errors="replace")
    if rel.startswith("runs/"):
        caps = [c for c in m.captures() if Path(c.get("run", "")).resolve() == p]
        if not caps:
            return f"{src} was not produced by `perfctl capture`, so its numbers cannot be traced", ""
        if caps[-1].get("digest") != run_digest(read_json(p) or {}):
            return f"{src} changed after it was captured (its timings no longer match the capture record)", ""
        return None, p.read_text(errors="replace")
    if rel.startswith("profiles/"):
        entries = profiler.registered(root)
        target = rel
        if rel.endswith(".top.json"):
            entry = next((e for e in entries if profiler.top_path(Path(e["file"])).as_posix() == rel), None)
        else:
            entry = next((e for e in entries if e.get("file") == target), None)
        if entry is None:
            return f"{src} is not a profile registered by `perfctl profile`", ""
        why = profiler.verify(root, entry) if entry.get("sha256") else f"{entry['file']} was recorded without a checksum"
        if why:
            return why, ""
        if rel.endswith(".top.json") or p.suffix in (".txt", ".json", ".csv", ".log"):
            return None, p.read_text(errors="replace")
        top = root / profiler.top_path(Path(entry["file"]))
        return None, top.read_text(errors="replace") if top.is_file() else ""
    return (f"{src} is not an artifact perfctl produced (registered profiles, captured runs, recorded verdicts, the ledger, "
            "the baseline or the inventory)"), ""


def check(doc: dict, m: Mission, today: date | None = None) -> dict:
    """{"ok": bool, "problems": [...], "warnings": [...]}"""
    problems, warnings = [], []
    if not isinstance(doc, dict):
        return {"ok": False, "problems": ["a hand-off is a JSON object"], "warnings": []}
    for k in REQUIRED:
        v = doc.get(k)
        if v is None or (isinstance(v, (str, list)) and not v):
            problems.append(f"missing '{k}'")
    if doc.get("kind", "handoff") not in KINDS:
        problems.append(f"kind must be one of {', '.join(KINDS)}")
    if doc.get("to") and doc["to"] not in TEAMS:
        problems.append(f"'to' must be one of {', '.join(TEAMS)}")
    for k in ("summary", "ask", "owner", "risk", "rollback"):
        if doc.get(k) is not None and not isinstance(doc[k], str):
            problems.append(f"'{k}' must be text")
    if isinstance(doc.get("ask"), str) and doc["ask"] and len(_norm(doc["ask"]).split()) < 4:
        problems.append("'ask' must say exactly what the other team should do (a sentence, not a word)")
    dl = doc.get("deadline")
    if isinstance(dl, str) and dl and dl != "none":
        try:
            d = date.fromisoformat(dl)
            if d < (today or date.today()):
                warnings.append(f"the deadline {dl} has passed")
        except ValueError:
            problems.append("'deadline' must be a date (YYYY-MM-DD) or \"none\"")
    ev = doc.get("evidence") or []
    if not isinstance(ev, list):
        problems.append("'evidence' must be a list")
        ev = []
    for i, e in enumerate(ev, 1):
        if not isinstance(e, dict) or not all(isinstance(e.get(k), str) and e.get(k) for k in ("claim", "source", "quote")):
            problems.append(f"evidence {i}: needs 'claim', 'source' and 'quote'")
            continue
        why, text = _source_problem(m, e["source"])
        if why:
            problems.append(f"evidence {i}: {why}")
        elif _norm(e["quote"]) not in _norm(text):
            problems.append(f"evidence {i}: the quote {e['quote']!r} is not in {e['source']}")
    return {"ok": not problems, "problems": problems, "warnings": warnings}


def render(doc: dict) -> str:
    title = "Approval request" if doc.get("kind") == "approval_request" else f"Request to the {doc['to']} team"
    L = [f"# {title}: {doc['summary']}", "", f"**Ask:** {doc['ask']}", "", f"**Owner:** {doc['owner']}",
         f"**Deadline:** {doc['deadline']}", "", "## Evidence", ""]
    L += [f"- {e['claim']} (`{e['source']}`: \"{e['quote']}\")" for e in doc["evidence"]]
    L += ["", f"**Risk:** {doc['risk']}", "", f"**Rollback:** {doc['rollback']}"]
    if doc.get("context"):
        L += ["", f"**Context:** {doc['context']}"]
    L += ["", "_Every claim above was checked by `perfctl handoff` against the mission's recorded artifacts._"]
    return "\n".join(L) + "\n"


def write(doc: dict, m: Mission) -> dict:
    res = check(doc, m)
    if not res["ok"]:
        return res
    d = m.root / "handoffs"
    d.mkdir(parents=True, exist_ok=True)
    n = len(read_jsonl(m.root / "handoffs.jsonl")) + 1
    base = f"{n:03d}-{doc['to']}"
    write_json(d / f"{base}.json", doc)
    (d / f"{base}.md").write_text(redact.clean(render(doc)))
    append_jsonl(m.root / "handoffs.jsonl", {"n": n, "to": doc["to"], "kind": doc.get("kind", "handoff"), "file": f"handoffs/{base}.md",
                                             "digest": stable_hash(doc), "at": now_iso()})
    return dict(res, file=str((d / f"{base}.md").relative_to(m.root)))
