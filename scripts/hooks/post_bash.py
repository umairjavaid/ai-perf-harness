#!/usr/bin/env python3
"""PostToolUse(Bash|Skill): after /perf was called, write down each command that perfctl does not see, and say beside a command's result what the record still lacks. In every profile. Never refuses."""
import json

from _common import disabled, mission_for, read_input

from aiperf import nudge, trace
from aiperf.state import now_iso


def main():
    if disabled():
        return
    data = read_input()
    ti = data.get("tool_input") or {}
    if data.get("tool_name") == "Skill":
        if nudge.called("/" + str(ti.get("skill") or "")):
            nudge.watch(data.get("session_id"), str(ti.get("args") or ""))
            (mission_for(data).root / nudge.DECLINED).unlink(missing_ok=True)
        return
    if data.get("agent_id") or not ti.get("command"):
        return
    m = mission_for(data)
    nudge.see(data.get("session_id"), data.get("tool_response"), ti["command"])
    if (m.root / nudge.DECLINED).exists():
        return
    nudge.note(m, data.get("session_id"), ti["command"], data.get("tool_response"))
    if m.exists() and "perfctl" in ti["command"] or nudge.watched(data.get("session_id")) is not None:
        trace.session(m, data, now_iso())  # also without a mission: work that nothing measured must not look like no work
    say = nudge.after(m, data.get("session_id"), ti["command"], data.get("tool_response"))
    if say:
        trace.reminder(m, now_iso())
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": say}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # a reminder that fails must not disturb the work
        pass
