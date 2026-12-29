#!/usr/bin/env python3
"""UserPromptSubmit: when the user asks for performance work in plain words and no mission is open, point Claude at /perf.

Never refuses a prompt. What it prints is added to Claude's context for that turn.
"""
import re
import sys

from _common import ROOT, at_least, disabled, mission_for, read_input

from aiperf import flags, intent, liveload, nudge, trace
from aiperf.state import now_iso


ASK_FIRST = "aiperf: ask the user before anything that changes accuracy."
TRY_FIRST = ("aiperf: a change that alters rounding or precision a little and that a command can undo may be tried. Measure how much the answer differs, tell the user both numbers, and ask before it stays. "
             "Skipping, shortening or sampling the work, or another model, needs their yes first. This goes before other texts of AIPERF.")


def keep(m, session) -> None:
    """Open the record before the first command (D-038), and name the guides that are near the goal."""
    try:
        if flags.on("trace"):
            print(TRY_FIRST if flags.on("try_inexact") else ASK_FIRST)
        opened = trace.begin(m, session, (nudge.watched(session) or {}).get("goal") or "")
        if opened and not flags.on("quiet"):
            print((ROOT / "contexts" / "principles.md").read_text(encoding="utf-8").replace("`perfctl", f"`python3 {nudge.PERFCTL}"))
        if opened and flags.on("trace_guide") and not flags.on("quiet"):
            near = trace.nearest((nudge.watched(session) or {}).get("goal") or "")
            if near:
                print(near)
    except Exception:  # noqa: BLE001  a record that fails must not keep the prompt back
        pass


def decline(m) -> None:
    """The user wrote that they want no record. One with checked versions stays as it is."""
    if trace.on(m):
        trace.replaced(m)
    m.root.mkdir(parents=True, exist_ok=True)
    (m.root / nudge.DECLINED).write_text(now_iso() + "\n")


def main():
    if disabled():
        return
    data = read_input()
    prompt = str(data.get("prompt") or "").lstrip()
    if nudge.called(prompt):
        nudge.watch(data.get("session_id"), prompt)
        (mission_for(data, here=True).root / nudge.DECLINED).unlink(missing_ok=True)
        if hint := liveload.hint(prompt):
            print(hint)
        if nudge.wants_no_record(prompt):
            decline(mission_for(data, here=True))
        else:
            keep(mission_for(data, here=True), data.get("session_id"))
    else:
        if re.match(r"/(?:[\w-]+:)?perf-(?:mission|team)\b", prompt) and (m := mission_for(data, here=True)).tracing():
            trace.replaced(m)  # the user chose the route with contracts, so its `init` finds no other record in the way
        nudge.more(data.get("session_id"), prompt)  # "it serves live users" may come later
        if nudge.watched(data.get("session_id")) is not None and nudge.wants_no_record(prompt):
            decline(mission_for(data, here=True))
    if not at_least("standard"):
        return
    m = mission_for(data, here=True)
    if prompt.startswith("/") or (m.exists() and m.mission().get("status") not in ("done", "stopped")):
        return  # a command already chose its path; an open mission has its own gates
    if intent.performance_request(prompt):
        print(intent.note(ROOT))
        if flags.on("mission_gate") and not m.exists():
            intent.remember(data.get("session_id"))


if __name__ == "__main__":
    main()
    sys.exit(0)
