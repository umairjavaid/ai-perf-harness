#!/usr/bin/env python3
"""PreToolUse(Bash): block unguarded heavy jobs, live changes without human approval, tampering with ledgers, and shell
writes the Edit hook would refuse (no open contract, the harness's own files)."""
import os
import sys
from pathlib import Path

from _common import at_least, block, disabled, mission_for, read_input, stop_first_edit

from aiperf import attended, checks, flags, heavycheck, learned, livecheck, shellwrite, snapshot
from aiperf.state import Damaged


def main():
    if disabled():
        return
    data = read_input()
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not cmd:
        return
    try:
        gates(cmd, data)
    except Damaged:
        if not livecheck.only_reads(cmd):
            raise  # refused, with the way to repair the file


def gates(cmd: str, data: dict) -> None:
    m = mission_for(data)
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".")
    why = attended.refusal(cmd, data.get("permission_mode"), project)
    if why:
        block(why)
    attended.record(m, data.get("permission_mode"), data.get("session_id"), project)
    why = shellwrite.decide(cmd, m, data.get("cwd") or os.getcwd(), method_gate=at_least("standard"))
    if why:
        block(why)
    cwd = data.get("cwd") or os.getcwd()
    stop_first_edit(data, m, lambda: shellwrite.changes_project(cmd, m, cwd))
    h = heavycheck.decide(cmd, m.root if m.exists() else None)
    if not h["allow"]:
        block(f"aiperf resource gate: blocked ({h['what']}). {h['reason']}")
    sysd = livecheck.decide_system(cmd, m, cwd)
    if not sysd["allow"]:
        gate = "human-only gate" if all(h["scope"] == "approval" for h in sysd["hits"]) else "system gate"
        block(f"aiperf {gate}: blocked ({', '.join(h['what'] for h in sysd['hits'])}). {sysd['reason']}.")
    if m.exists() and flags.on("learned_rules"):
        why = learned.refusal(cmd, m)
        if why:
            block(why + ".")
    if flags.on("protect_checks") and at_least("standard") and m.exists() and m.mission().get("status") in ("active", "draft"):
        why = checks.skips_hooks(cmd) or next(filter(None, (checks.refusal(p, m) for p in shellwrite.targets(cmd, cwd))), None)
        if why:
            block(why + ".")
    if not m.exists() and os.environ.get("AIPERF_LIVE_GATE", "mission").lower() != "always":
        return
    d = livecheck.decide(cmd, m, cwd)
    if not d["allow"]:
        what = ", ".join(h["what"] for h in d.get("hits", []))
        block(f"aiperf live-change gate: blocked ({what}). {d['reason']}.")
    if at_least("standard") and m.exists() and m.mission().get("status") == "active" and shellwrite.changes_project(cmd, m, data.get("cwd") or os.getcwd()):
        snapshot.ensure_before(m, deadline_s=5)
    if at_least("standard") and m.exists() and m.mission().get("status") == "active":
        gone = {p.resolve() for p in shellwrite.removals(cmd, cwd)}
        for p in shellwrite.targets(cmd, cwd):
            why = snapshot.before_edit(m, p, cmd, p.resolve() in gone)
            if why:
                block(f"aiperf: {why}.")


if __name__ == "__main__":
    main()
    sys.exit(0)
