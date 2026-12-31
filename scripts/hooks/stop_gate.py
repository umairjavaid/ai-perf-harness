#!/usr/bin/env python3
"""Stop: do not end a turn while a contract waits for its verdict, and not, once per mission, right after the user confirmed
the goal and before any change was judged (standard and strict profiles; minimal skips both).

After /perf, in every profile: Claude is sent back once when the record is open and nothing was measured, once when its message names a higher gain than the record, and the user gets one line from the record itself: the
gain, or that there is no record or that it is still open (aiperf/ending.py)."""
from __future__ import annotations

import contextlib
import json
import sys

from _common import at_least, block, disabled, mission_for, read_input

from aiperf import ending, flags, light, nudge, snapshot, story, trace
from aiperf.state import read_json


def first_time(m, about: str) -> bool:
    """True once per mission and subject."""
    at = f"{(read_json(m.mission_path) or {}).get('created')} {about}"
    seen = m.root / ".stop-reminder"
    try:
        said = seen.read_text().splitlines() if seen.exists() else []
        if at in said:
            return False
        seen.write_text("\n".join([*said[-20:], at]) + "\n")
        return True
    except OSError:
        return False  # without a record it could repeat on every turn


def waiting(data: dict) -> bool:
    """Claude ends its turn while an agent or a perfctl run of this session still works: its result starts the next turn."""
    tasks = data.get("background_tasks")
    return any(isinstance(t, dict) and (t.get("type") == "subagent" or "perfctl" in str(t.get("command") or ""))
               for t in (tasks if isinstance(tasks, list) else []))


def main():
    if disabled():
        return
    data = read_input()
    if waiting(data):
        return
    m = mission_for(data)
    trace.recover(m)
    trace.woke(m, data.get("session_id"))  # a command whose end no hook saw
    if trace.on(m, data.get("session_id")):
        back, line = trace.stop(m, data.get("session_id"), str(data.get("last_assistant_message") or ""), bool(data.get("stop_hook_active")), data.get("transcript_path"))
        if back:
            block(back)
        if line:
            print(json.dumps({"systemMessage": line}))
        return
    if not data.get("stop_hook_active"):
        gates(m)
    if m.exists():
        trace.last_answer(m, data.get("session_id"), str(data.get("last_assistant_message") or ""), data.get("transcript_path"))
    with contextlib.suppress(Exception):
        story.after_turn(m)
    record(m, data)


def unmeasured(m, session) -> str | None:
    """The record is open, nothing keeps the first measurement back, and Claude ends its turn: most often to wait for an answer that is not needed yet."""
    if not nudge.watched(session) or not m.exists() or not light.on(m) or m.baseline():
        return None
    mi = m.mission()
    if mi.get("status") not in ("draft", "active") or not (mi.get("may_work") or flags.on("provisional_goal") and not (m.switches().get("provisional") or {}).get("refused")):
        return None
    return ("aiperf: the record is open and the original was not measured yet. Nothing has to be waited for: " + ("the goal is confirmed" if mi.get("confirmed_by_user") else "until the user confirms the goal it is provisional, and the report says so")
            + ". Run `perfctl measure` now, in a call of its own, and go on from what it names. If the user asked you to wait, or you need something that only they can give, say so and stop again; this reminder comes once.")


def record(m, data: dict) -> None:
    session, text = data.get("session_id"), str(data.get("last_assistant_message") or "")
    waits = None if data.get("stop_hook_active") else unmeasured(m, session)
    if waits and first_time(m, "unmeasured"):
        block(waits)
    back = None if data.get("stop_hook_active") else ending.ask(m, session, text)
    if back and first_time(m, "claim"):
        block(back)
    line = ending.tell(m, session, text)
    if line:
        print(json.dumps({"systemMessage": line}))


def gates(m) -> None:
    status = m.mission().get("status") if m.exists() else None
    if status in ("active", "done", "stopped") and at_least("standard"):
        gone = snapshot.lost_text(m)
        # once per loss: after the reminder it is the user's choice, for example to go back to the old version
        if gone and first_time(m, "lost " + ",".join(sorted(f"{f}:{n}" for f, n in snapshot.lost(m).items()))):
            block(f"aiperf: {gone}. If the user asked for the old version, say so and stop again; this reminder comes once.")
    if status != "active" or m.tracing():
        return
    snapshot.note_call(m)
    oc = m.open_contracts()
    if not at_least("standard"):
        return
    if light.on(m) and m.baseline():
        step = light.advise(m)
        if step["action"] == "check":
            if first_time(m, f"unmeasured {m.next_iteration()}"):
                block(f"aiperf: {step['why']}. If you are waiting for the user, say so and stop again; this reminder comes once per version.")
            return
        if m.ledger() and first_time(m, "open"):
            block("aiperf: the mission is still open. Go on, or end it with `perfctl close`, which compares the original and the best version once more "
                  f"and writes the report. Next: {step['why']}. This reminder comes once.")
    if not oc and not m.ledger() and first_time(m, "confirmed"):
        block("aiperf: the user has confirmed the goal and no change has been judged yet. Run `perfctl next`, alone, and carry on from the step "
              "it names. If you are waiting for something only the user can give, say what it is and stop again; this reminder comes once.")
    if oc:
        block(f"aiperf: contract(s) {', '.join(map(str, oc))} are open without a final verdict. "
              "Finish the after-run and call perfctl verdict, or roll back and record a reject, before stopping.")


if __name__ == "__main__":
    main()
    sys.exit(0)
