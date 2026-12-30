#!/usr/bin/env python3
"""PreToolUse(Agent|Task): record each request for an aiperf agent in .perf/delegations.jsonl (phase "requested"), and block
a delegation to an agent that does not exist, does not apply to this machine and task, or repeats a request whose identical
twin already finished with an answer since the last verdict.

A request is not work done: post_agent.py and subagent.py record the launch, start and finish, and perfctl verdict counts a
role only when its agent finished with an answer (aiperf/delegation.py).
"""
import sys

from _common import at_least, block, disabled, mission_for, read_input

from aiperf import delegation, light, roster, specialist
from aiperf.state import append_jsonl, now_iso


def main():
    if disabled():
        return
    data = read_input()
    m = mission_for(data)
    if not m.exists():
        return
    ti = data.get("tool_input") or {}
    st = delegation.typed(ti, roster.agent_ids())
    name = st.split(":")[-1]
    prompt = str(ti.get("prompt") or "")
    psha = delegation.sha(prompt) if prompt else None
    known = roster.agent_ids()
    if at_least("standard") and m.mission().get("status") == "active" and (st.startswith("aiperf:") or name in known):
        if name == delegation.ENTRY:
            block("aiperf: start the prompt with the name of the agent it is for, for example \"diagnosis: ...\". `perfctl agent` lists them.")
        if name not in known:
            block(f"aiperf: there is no agent '{name}'. Run `perfctl roster --applicable` for the agents this mission can use.")
        agent = next((a for a in roster.load()["agents"] if a["id"] == name), None)
        why = roster.why_not(agent, roster.facts(m)) if agent and not (light.on(m) and specialist.may_be_asked(m, name)) else None
        if why and not m.tracing():
            block(f"aiperf: '{name}' does not apply to this mission: it {why}. Choose from `perfctl roster --applicable`.")
        twin = delegation.duplicate(m.delegations(), delegation.since_last_verdict(m), st, psha, known, delegation.last_measured(m))
        if twin:
            block(f"aiperf: this exact request to '{name}' already ran and finished with an answer at {twin.get('at')} "
                  f"(\"{twin.get('excerpt', '')[:120]}\"). Use that answer, or ask something new: running it again costs the same and "
                  "measures nothing new. After a new measurement the same question is fine.")
    append_jsonl(m.root / "delegations.jsonl", {"phase": "requested", "subagent_type": st, "description": ti.get("description"),
                                                "tool_use_id": data.get("tool_use_id"), "prompt_sha": psha, "prompt_chars": len(prompt),
                                                "at": now_iso(), "at_ns": delegation.now_ns(), "session_id": data.get("session_id")})


if __name__ == "__main__":
    main()
    sys.exit(0)
