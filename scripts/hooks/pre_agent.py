#!/usr/bin/env python3
"""PreToolUse(Agent|Task): log every delegation to an aiperf agent in .perf/delegations.jsonl.

perfctl verdict uses this log to prove the method-engine roles (profiling, diagnosis, planning,
verification) were actually run as separate agents, not done by the orchestrator itself.
"""
import sys

from _common import disabled, mission_for, read_input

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
    append_jsonl(m.root / "delegations.jsonl", {"subagent_type": st, "description": ti.get("description"), "at": now_iso(),
                                                "session_id": data.get("session_id")})


if __name__ == "__main__":
    main()
    sys.exit(0)
