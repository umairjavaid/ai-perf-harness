#!/usr/bin/env python3
"""SubagentStart and SubagentStop: record when an aiperf agent starts and when it finishes, with the size, hash and a short
cleaned excerpt of its last message (phases "started" and "finished"). perfctl verdict counts a role only from a finish
with an answer.

On SubagentStop, an aiperf agent that ends with no answer is sent back once to state its findings (exit 2 keeps a subagent
going); the second time it may stop, and the record shows the empty finish.
"""
import sys

from _common import at_least, block, disabled, mission_for, read_input

from aiperf import delegation, flags, roster, trace
from aiperf.redact import clean
from aiperf.state import append_jsonl, now_iso


def main():
    if disabled():
        return
    data = read_input()
    m = mission_for(data)
    if not m.exists():
        return
    event, at = data.get("hook_event_name"), data.get("agent_type") or ""
    if not delegation.role_of(at, roster.agent_ids()):
        return
    at = delegation.of_agent(m.delegations(), at, data.get("agent_id"))
    row = {"phase": "started" if event == "SubagentStart" else "finished", "agent_type": at, "agent_id": data.get("agent_id"),
           "at": now_iso(), "at_ns": delegation.now_ns(), "session_id": data.get("session_id")}
    if event == "SubagentStop":
        text = delegation.answer_of(data.get("last_assistant_message"))
        row.update(answer_chars=len(text), answer_sha=delegation.sha(text) if text else None, excerpt=clean(text[:delegation.EXCERPT_CHARS]))
        append_jsonl(m.root / "delegations.jsonl", row)
        if flags.on("checker") and delegation.role_of(at, roster.agent_ids()) == trace.CHECKER:
            trace.second_look(m, text)
        if (len(text) < delegation.MIN_ANSWER_CHARS and not data.get("stop_hook_active") and at_least("standard")
                and m.mission().get("status") == "active"):
            block("aiperf: you are ending without an answer. State what you found, the evidence (file and measured number) and what "
                  "you propose, in a few lines: the main session and perfctl count your work only from that answer.")
        return
    if event == "SubagentStart":
        append_jsonl(m.root / "delegations.jsonl", row)


if __name__ == "__main__":
    main()
    sys.exit(0)
