"""Shared helpers for harness hooks. Hooks read the Claude Code hook JSON on stdin.

Profiles (env AIPERF_HOOK_PROFILE):
  minimal  - live-change gate and state-file guard only
  standard - + a pointer to /perf when a performance request arrives and no mission is open, contract gate on edits, contract/run/breakdown validation, session status, and refuse to end a
             turn while a contract awaits its verdict (default)
  strict   - same as standard today; kept so existing settings keep working
Set AIPERF_HOOKS=off to disable every hook.

Every refusal is also logged to .perf/audit.jsonl when the project has a mission (see block()).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from aiperf.state import Mission, append_jsonl, now_iso, perf_dir  # noqa: E402

PROFILES = ("minimal", "standard", "strict")


def profile() -> str:
    p = os.environ.get("AIPERF_HOOK_PROFILE", "standard").strip().lower()
    return p if p in PROFILES else "standard"


def at_least(level: str) -> bool:
    return PROFILES.index(profile()) >= PROFILES.index(level)


def disabled() -> bool:
    return os.environ.get("AIPERF_HOOKS", "on").strip().lower() in ("off", "0", "false", "no")


def read_input() -> dict:
    try:
        return json.load(sys.stdin)
    except Exception:
        return {}


_SEEN: dict = {}  # the hook input and mission of this run, so block() can log what it refused


def mission_for(data: dict) -> Mission:
    cwd = data.get("cwd") or os.getcwd()
    m = Mission(perf_dir(cwd))
    _SEEN.update(data=data, mission=m)
    return m


def _what(data: dict) -> str:
    ti = data.get("tool_input") or {}
    w = ti.get("command") or ti.get("file_path") or ti.get("path") or ti.get("subagent_type") or ""
    return str(w)[:500]


def log_refusal(msg: str) -> None:
    """Append the refusal to .perf/audit.jsonl (integrity-tracked). Never let logging stop the refusal itself."""
    m, data = _SEEN.get("mission"), _SEEN.get("data") or {}
    try:
        if m is None or not m.mission_path.exists():
            return
        append_jsonl(m.root / "audit.jsonl", {"at": now_iso(), "hook": Path(sys.argv[0]).stem, "event": data.get("hook_event_name"),
                                              "tool": data.get("tool_name"), "input": _what(data), "reason": msg.strip()[:1000],
                                              "session_id": data.get("session_id")})
    except Exception:
        pass


def block(msg: str) -> None:
    """Exit 2: Claude Code blocks the tool call (PreToolUse) or feeds the message back (PostToolUse/Stop)."""
    log_refusal(msg)
    sys.stderr.write(msg.rstrip() + "\n")
    sys.exit(2)


def stop_first_edit(data: dict, m: Mission, changes_project) -> None:
    """Flag `mission_gate`: after a performance request, refuse the first project edit made without a mission, once."""
    from aiperf import flags, intent
    if flags.on("mission_gate") and at_least("standard") and not m.exists() and changes_project() and intent.take(data.get("session_id")):
        block("aiperf: the user asked for performance work and no mission is open, so nothing has been measured yet. " + intent.note(ROOT)
              + " This stop happens once: if a mission does not fit, tell the user why and repeat the edit.")


def rel_to_perf(path: str, m: Mission) -> str | None:
    """Return the path relative to .perf/ if it is inside it, else None."""
    try:
        return str(Path(path).resolve().relative_to(m.root.resolve()))
    except (ValueError, OSError):
        return None
