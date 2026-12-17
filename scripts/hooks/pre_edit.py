#!/usr/bin/env python3
"""PreToolUse(Write|Edit|MultiEdit): guard state files; in an active mission, no change without an open contract."""
import sys
from pathlib import Path

from _common import at_least, block, disabled, mission_for, read_input, rel_to_perf

PROTECTED_FILES = {"baseline.json", "baselines.jsonl", "ledger.jsonl", "tried.jsonl", "delegations.jsonl", "confirmations.jsonl",
                   "captures.jsonl", "regressions.jsonl"}
PROTECTED_DIRS = ("approvals/", "verdicts/", "inventory/")


def main():
    if disabled():
        return
    data = read_input()
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("path") or ""
    if not path:
        return
    m = mission_for(data)
    rel = rel_to_perf(path, m)
    if rel is not None:
        if rel in PROTECTED_FILES or rel.startswith(PROTECTED_DIRS):
            block(f"aiperf: .perf/{rel} is written only by perfctl (baseline ratchet, ledgers, verdicts) or, for approvals, by a human. "
                  "Use scripts/perfctl.py.")
        if rel.startswith("contracts/") and Path(path).exists():
            n = Path(path).stem
            v = m.root / "verdicts" / f"{n}.json"
            if v.exists():
                block(f"aiperf: contract {n} already has a verdict; contracts are fixed once judged. Open a new iteration.")
        return
    if not at_least("standard") or not m.exists():
        return
    mi = m.mission()
    if mi.get("status") != "active":
        return
    if not m.open_contracts():
        block("aiperf method gate: this mission is active and no experiment contract is open, so no change may be made yet. "
              "Run the loop: baseline -> profile -> diagnose -> plan (write .perf/contracts/NNN.json) -> then change one thing. "
              "Set mission.status to 'paused' to edit freely.")


if __name__ == "__main__":
    main()
    sys.exit(0)
