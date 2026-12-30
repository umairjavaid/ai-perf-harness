#!/usr/bin/env python3
"""PreToolUse(Bash): block unguarded heavy jobs, live changes without human approval, tampering with ledgers, and shell
writes the Edit hook would refuse (no open contract, the harness's own files)."""
import os
import re
import sys
from pathlib import Path

from _common import at_least, block, disabled, mission_for, read_input, stop_first_edit

from aiperf import attended, heavycheck, livecheck, liveload, nudge, shellwrite, snapshot, trace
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
        return
    write_down(cmd, data)


def write_down(cmd: str, data: dict) -> None:
    """The program as this command will run it, and the time (D-038). A record that fails must not disturb the work."""
    m = mission_for(data)
    try:
        session = data.get("session_id")
        if nudge.watched(session) is None or livecheck.only_reads(cmd) or not trace.without_perfctl(cmd).strip():
            return
        trace.recover(m)
        trace.wake(m, session, shellwrite.changes_project(cmd, m, data.get("cwd") or os.getcwd()) or trace.changes_system(cmd))
        if trace.on(m, session):
            why = trace.before(m, data)
            if why:
                block(why)
    except Exception as e:  # noqa: BLE001
        trace.trouble(m, "before a command", e)


def gates(cmd: str, data: dict) -> None:
    m = mission_for(data)
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".")
    why = attended.refusal(cmd, data.get("permission_mode"), project)
    if why:
        block(why)
    attended.record(m, data.get("permission_mode"), data.get("session_id"), project)
    if re.search(r"\bperfctl(?:\.py)?['\"]?\s(?:[^;|&]*\s)?decline\b", cmd) and trace.on(m, data.get("session_id")):
        block("aiperf: whether this work is recorded is for the user to say, and they have not said that they want no record. Code keeps it without any step of yours: go on with the work")
    why = shellwrite.decide(cmd, m, data.get("cwd") or os.getcwd(), method_gate=at_least("standard"))
    if why:
        block(why)
    cwd = data.get("cwd") or os.getcwd()
    stop_first_edit(data, m, lambda: shellwrite.changes_project(cmd, m, cwd))
    h = heavycheck.decide(cmd, m.root if m.exists() and not m.raw().get("trace") else None)  # after /perf Claude runs the program itself, and code writes it down
    if not h["allow"]:
        block(f"aiperf resource gate: blocked ({h['what']}). {h['reason']}")
    sysd = livecheck.decide_system(cmd, m, cwd)
    if not sysd["allow"]:
        gate = "human-only gate" if all(h["scope"] == "approval" for h in sysd["hits"]) else "system gate"
        block(f"aiperf {gate}: blocked ({', '.join(h['what'] for h in sysd['hits'])}). {sysd['reason']}." + (f" {livecheck.ONLY_NAMED}." if gate == "human-only gate" else ""))
    seen = nudge.watched(data.get("session_id")) or {}
    why = liveload.refusal(m, seen.get("live"), cmd, seen.get("goal") or "")
    why = why or liveload.protects_others(m, nudge.watched(data.get("session_id")), cmd)
    if why:
        block(why)
    if not m.exists() and os.environ.get("AIPERF_LIVE_GATE", "mission").lower() != "always":
        return
    d = livecheck.decide(cmd, m, cwd)
    if not d["allow"]:
        what = ", ".join(h["what"] for h in d.get("hits", []))
        block(f"aiperf live-change gate: blocked ({what}). {d['reason']}.")
    if m.tracing():
        why = next((w for p in shellwrite.targets(cmd, cwd) if (w := snapshot.leaves_the_project(m, p))), None)
        if why:
            block(f"aiperf: {why}.")
        return
    if at_least("standard") and m.exists() and m.mission().get("status") == "active" and shellwrite.changes_project(cmd, m, data.get("cwd") or os.getcwd()):
        snapshot.ensure_before(m, deadline_s=5)
    if at_least("standard") and m.exists() and m.mission().get("status") == "active":
        snapshot.note_call(m, cmd)
        gone = {p.resolve() for p in shellwrite.removals(cmd, cwd)}
        for p in shellwrite.targets(cmd, cwd):
            why = snapshot.before_edit(m, p, cmd, p.resolve() in gone)
            if why:
                block(f"aiperf: {why}.")


if __name__ == "__main__":
    main()
    sys.exit(0)
