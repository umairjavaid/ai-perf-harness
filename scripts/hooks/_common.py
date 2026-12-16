"""Shared helpers for harness hooks. Hooks read the Claude Code hook JSON on stdin.

Profiles (env AIPERF_HOOK_PROFILE):
  minimal  - live-change gate and state-file guard only
  standard - + contract gate on edits, contract/run/breakdown validation, session status (default)
  strict   - + refuse to end a turn while a contract awaits its verdict
Set AIPERF_HOOKS=off to disable every hook.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiperf.state import Mission, perf_dir  # noqa: E402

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


def mission_for(data: dict) -> Mission:
    cwd = data.get("cwd") or os.getcwd()
    return Mission(perf_dir(cwd))


def block(msg: str) -> None:
    """Exit 2: Claude Code blocks the tool call (PreToolUse) or feeds the message back (PostToolUse/Stop)."""
    sys.stderr.write(msg.rstrip() + "\n")
    sys.exit(2)


def rel_to_perf(path: str, m: Mission) -> str | None:
    """Return the path relative to .perf/ if it is inside it, else None."""
    try:
        return str(Path(path).resolve().relative_to(m.root.resolve()))
    except (ValueError, OSError):
        return None
