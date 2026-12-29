#!/usr/bin/env python3
"""UserPromptSubmit: when the user asks for performance work in plain words and no mission is open, point Claude at /perf.

Never refuses a prompt. What it prints is added to Claude's context for that turn.
"""
import sys

from _common import ROOT, at_least, disabled, mission_for, read_input

from aiperf import flags, intent, liveload, nudge, trace


def keep(m, session) -> None:
    """Open the record before the first command (D-038), and name the guides that are near the goal."""
    try:
        if trace.begin(m, session, (nudge.watched(session) or {}).get("goal") or "") and flags.on("trace_guide"):
            near = trace.nearest((nudge.watched(session) or {}).get("goal") or "")
            if near:
                print(near)
    except Exception:  # noqa: BLE001  a record that fails must not keep the prompt back
        pass


def main():
    if disabled():
        return
    data = read_input()
    prompt = str(data.get("prompt") or "").lstrip()
    if nudge.called(prompt):
        nudge.watch(data.get("session_id"), prompt)
        (mission_for(data).root / nudge.DECLINED).unlink(missing_ok=True)
        if hint := liveload.hint(prompt):
            print(hint)
        keep(mission_for(data), data.get("session_id"))
    else:
        nudge.more(data.get("session_id"), prompt)  # "it serves live users" may come later
    if not at_least("standard"):
        return
    m = mission_for(data)
    if prompt.startswith("/") or (m.exists() and m.mission().get("status") not in ("done", "stopped")):
        return  # a command already chose its path; an open mission has its own gates
    if intent.performance_request(prompt):
        print(intent.note(ROOT))
        if flags.on("mission_gate") and not m.exists():
            intent.remember(data.get("session_id"))


if __name__ == "__main__":
    main()
    sys.exit(0)
