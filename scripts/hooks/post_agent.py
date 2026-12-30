#!/usr/bin/env python3
"""PostToolUse(Agent|Task): record that the client launched the agent (phase "launched") and the agent id it gave.

This is not a finish: with Claude Code 2.1.358 this event fires as soon as the agent is launched, before it works
(tool_response.status "async_launched"). The finish comes from SubagentStop (subagent.py). Never refuses.
"""
import sys

from _common import disabled, mission_for, read_input

from aiperf import delegation, roster
from aiperf.delegation import role_of
from aiperf.state import append_jsonl, now_iso


def main():
    if disabled():
        return
    data = read_input()
    m = mission_for(data)
    if not m.exists():
        return
    ti, tr = data.get("tool_input") or {}, data.get("tool_response")
    st = delegation.typed(ti, roster.agent_ids())
    if not role_of(st, roster.agent_ids()):
        return
    tr = tr if isinstance(tr, dict) else {}
    append_jsonl(m.root / "delegations.jsonl", {"phase": "launched", "subagent_type": st, "tool_use_id": data.get("tool_use_id"),
                                                "agent_id": tr.get("agentId"), "status": tr.get("status"), "at": now_iso(), "at_ns": delegation.now_ns(),
                                                "session_id": data.get("session_id")})


if __name__ == "__main__":
    main()
    sys.exit(0)
