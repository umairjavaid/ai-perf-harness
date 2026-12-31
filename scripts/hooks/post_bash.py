#!/usr/bin/env python3
"""PostToolUse(Bash|Skill) and PostToolUseFailure(Bash): after /perf was called, write down each command that perfctl does not see, and say beside a command's result what the record still lacks. In every profile. Never refuses."""
import contextlib
import json

from _common import disabled, mission_for, read_input

from aiperf import nudge, sessionlog, trace
from aiperf.state import now_iso


def main():
    if disabled():
        return
    data = read_input()
    ti = data.get("tool_input") or {}
    if data.get("tool_name") == "Skill":
        if nudge.called("/" + str(ti.get("skill") or "")):
            nudge.watch(data.get("session_id"), str(ti.get("args") or ""))
            (mission_for(data, here=True).root / nudge.DECLINED).unlink(missing_ok=True)
            trace.begin(mission_for(data, here=True), data.get("session_id"), str(ti.get("args") or ""))
        return
    if not ti.get("command"):
        return
    event = str(data.get("hook_event_name") or "PostToolUse")
    if event == "PostToolUseFailure":  # it ended with an error or was stopped, but what it changed and printed before that is there
        data["tool_response"] = {"stdout": str(data.get("error") or ""), "stderr": ""}
    m = mission_for(data)
    if data.get("agent_id"):  # what an agent runs belongs to the record; a reminder would reach only the agent
        if not (m.root / nudge.DECLINED).exists() and trace.on(m, data.get("session_id")):
            nudge.see(data.get("session_id"), data.get("tool_response"), ti["command"])
            trace.after(m, data)
        return
    nudge.see(data.get("session_id"), data.get("tool_response"), ti["command"])
    if (m.root / nudge.DECLINED).exists():
        return
    with contextlib.suppress(Exception):  # a record that fails must not disturb the work
        trace.woke(m, data.get("session_id"))
    if trace.on(m, data.get("session_id")):
        try:
            say = trace.after(m, data)
        except Exception as e:  # noqa: BLE001
            trace.trouble(m, "after `" + str(ti["command"])[:200] + "`", e)
            return
        if say:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": say}}))
        return
    nudge.note(m, data.get("session_id"), ti["command"], data.get("tool_response"))
    with contextlib.suppress(Exception):
        sessionlog.session(m, data, now_iso())
    say = nudge.after(m, data.get("session_id"), ti["command"], data.get("tool_response"))
    if say:
        with contextlib.suppress(Exception):
            sessionlog.reminder(m, now_iso())
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": say}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # a reminder that fails must not disturb the work
        pass
