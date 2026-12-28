"""What a mission cost in model tokens and dollars, read from Claude Code's own session transcripts (an idea from ecc).

The transcript is a JSON-lines file Claude Code writes for each session; assistant entries carry `message.usage` with the
real token counts. Its format belongs to Claude Code and is not documented, so every figure here is an estimate: check the
bill. Nothing here judges a change or refuses anything. Subagent transcripts are read from `<session>/subagents/*.jsonl`
beside the main one when present, and from sidechain entries inside it in older versions.

Prices are per million tokens, Anthropic first-party list prices cached on 2026-12-10. A file named by AIPERF_PRICES
(JSON: {"model-prefix": {"input": x, "output": y, "cache_write": z, "cache_read": w}}) replaces the table, for partner
platforms or new models. A model with no price is counted in tokens and named under `unpriced`.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

PRICED_ON = "2026-12-10"

# input, output; cache write is 1.25 x input (five-minute cache); cache read as listed, else 0.1 x input.
_LIST = {
    "claude-fable-5-2": (8.00, 40.00, 0.20), "claude-mythos-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, None), "claude-mythos-5-1": (10.00, 50.00, None), "claude-fable-5": (10.00, 50.00, None),
    "claude-opus-5-6": (4.00, 20.00, 0.20), "claude-opus-5-5": (4.00, 20.00, 0.20), "claude-opus-5": (5.00, 25.00, None),
    "claude-opus-4-8": (5.00, 25.00, None), "claude-opus-4-7": (5.00, 25.00, None), "claude-opus-4-6": (5.00, 25.00, None),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10), "claude-sonnet-5-5": (2.00, 10.00, 0.10), "claude-sonnet-5": (2.00, 10.00, None),
    "claude-sonnet-4-6": (3.00, 15.00, None), "claude-haiku-5-5": (0.10, 0.50, None), "claude-haiku-4-5": (1.00, 5.00, None),
}
PRICES = {k: {"input": i, "output": o, "cache_write": round(i * 1.25, 4), "cache_read": r if r is not None else round(i * 0.1, 4)}
          for k, (i, o, r) in _LIST.items()}
KINDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_PRICE_OF = {"input_tokens": "input", "output_tokens": "output", "cache_creation_input_tokens": "cache_write",
             "cache_read_input_tokens": "cache_read"}


def prices() -> dict:
    path = os.environ.get("AIPERF_PRICES")
    if path:
        try:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                return doc
        except (OSError, ValueError):
            pass
    return PRICES


def model_key(model: str, table: dict) -> str | None:
    """The table's entry for a model id: `claude-opus-5-5[1m]` and `us.anthropic.claude-opus-5-5-20260101` find claude-opus-5-5."""
    m = re.sub(r"\[.*?\]$", "", str(model or "")).split(".")[-1]
    best = None
    for k in table:
        if m == k or m.startswith(k + "-") or m.startswith(k + "@"):
            if best is None or len(k) > len(best):
                best = k
    return best


def _entries(path: Path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def transcripts(main: Path) -> list[Path]:
    """The main transcript and its subagents' transcripts, when Claude Code keeps them beside it."""
    main = Path(main)
    out = [main] if main.is_file() else []
    sub = main.with_suffix("") / "subagents"
    if sub.is_dir():
        out += sorted(sub.glob("*.jsonl"))
    return out


def usage(paths: list[Path]) -> dict:
    """Token totals per model and per agent. A message streamed in several entries is counted once (by message id)."""
    seen, per_model, per_agent = set(), {}, {}
    for p in paths:
        agent = "main" if p == paths[0] else p.stem
        for row in _entries(p):
            msg = row.get("message") if isinstance(row.get("message"), dict) else None
            if row.get("type") != "assistant" or not msg or not isinstance(msg.get("usage"), dict):
                continue
            key = msg.get("id") or row.get("uuid")
            if key in seen:
                continue
            seen.add(key)
            who = agent if agent != "main" or not row.get("isSidechain") else (row.get("agentId") or "sidechain")
            for bucket, name in ((per_model, msg.get("model") or "unknown"), (per_agent, who)):
                tot = bucket.setdefault(name, dict.fromkeys(KINDS, 0))
                for k in KINDS:
                    v = msg["usage"].get(k)
                    tot[k] += int(v) if isinstance(v, (int, float)) else 0
    return {"models": per_model, "agents": per_agent, "messages": len(seen)}


def dollars(per_model: dict, table: dict | None = None) -> tuple[float, list]:
    table = table or prices()
    total, unpriced = 0.0, []
    for model, tok in per_model.items():
        k = model_key(model, table)
        if not k:
            unpriced.append(model)
            continue
        total += sum(tok[t] * float(table[k].get(_PRICE_OF[t]) or 0) for t in KINDS) / 1e6
    return round(total, 4), sorted(unpriced)


def estimate(main: Path) -> dict:
    paths = transcripts(main)
    u = usage(paths)
    usd, unpriced = dollars(u["models"])
    tokens = {k: sum(t[k] for t in u["models"].values()) for k in KINDS}
    return {"estimate": True, "usd": usd, "tokens": tokens, "models": u["models"], "agents": u["agents"],
            "messages": u["messages"], "transcripts": len(paths), "unpriced": unpriced, "priced_on": PRICED_ON,
            "note": "read from Claude Code's session transcript, whose format is not documented: an estimate, check the bill"}


def record(m, main: Path, session_id: str | None) -> dict | None:
    """Append one row per call to .perf/cost.jsonl; the latest row per session is that session's total so far."""
    from .state import append_jsonl, keep_out_of_git, now_iso
    if not main or not Path(main).is_file():
        return None
    est = estimate(Path(main))
    row = {"at": now_iso(), "session_id": session_id, "usd": est["usd"], "tokens": est["tokens"], "agents": {
        a: sum(t.values()) for a, t in est["agents"].items()}, "unpriced": est["unpriced"], "estimate": True}
    keep_out_of_git(m.root, "cost.jsonl")
    append_jsonl(m.root / "cost.jsonl", row)
    return row


def mission_total(m) -> dict:
    """The latest row of each session, added up."""
    last = {}
    for row in _entries(m.root / "cost.jsonl"):
        last[row.get("session_id") or "?"] = row
    tok = dict.fromkeys(KINDS, 0)
    for r in last.values():
        for k in KINDS:
            tok[k] += int((r.get("tokens") or {}).get(k) or 0)
    return {"sessions": len(last), "usd": round(sum(float(r.get("usd") or 0) for r in last.values()), 4), "tokens": tok,
            "unpriced": sorted({u for r in last.values() for u in r.get("unpriced") or []}), "estimate": True}
