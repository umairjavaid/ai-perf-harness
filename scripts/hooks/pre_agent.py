#!/usr/bin/env python3
"""PreToolUse(Agent|Task): log every delegation to an aiperf agent in .perf/delegations.jsonl, and block
a delegation to an agent that does not exist or does not apply to this machine and task.

perfctl verdict uses this log to prove the method-engine roles (profiling, diagnosis, planning,
verification) were actually run as separate agents, not done by the orchestrator itself.
"""
import sys

from _common import at_least, block, disabled, mission_for, read_input

from aiperf import roster
from aiperf.state import append_jsonl, now_iso


def main():
    if disabled():
        return
    data = read_input()
    m = mission_for(data)
    if not m.exists():
        return
    ti = data.get("tool_input") or {}
    st = ti.get("subagent_type") or ""
    name = st.split(":")[-1]
    if at_least("standard") and m.mission().get("status") == "active" and (st.startswith("aiperf:") or name in roster.agent_ids()):
        if name not in roster.agent_ids():
            block(f"aiperf: there is no agent '{name}'. Run `perfctl roster --applicable` for the agents this mission can use.")
        agent = next((a for a in roster.load()["agents"] if a["id"] == name), None)
        why = roster.why_not(agent, roster.facts(m)) if agent else None
        if why:
            block(f"aiperf: '{name}' does not apply to this mission: it {why}. Choose from `perfctl roster --applicable`.")
    append_jsonl(m.root / "delegations.jsonl", {"subagent_type": st, "description": ti.get("description"), "at": now_iso(),
                                                "session_id": data.get("session_id")})


if __name__ == "__main__":
    main()
    sys.exit(0)
