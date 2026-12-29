#!/usr/bin/env python3
"""PostToolUse(Bash|Skill): after /perf was called, write down each command that perfctl does not see, and say beside a command's result what the record still lacks. In every profile. Never refuses."""
import contextlib
import json

from _common import disabled, mission_for, read_input

from aiperf import nudge, trace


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
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": say}}))
        return
    nudge.note(m, data.get("session_id"), ti["command"], data.get("tool_response"))
    say = nudge.after(m, data.get("session_id"), ti["command"], data.get("tool_response"))
    if say:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": say}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # a reminder that fails must not disturb the work
        pass
