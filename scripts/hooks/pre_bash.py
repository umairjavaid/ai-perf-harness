#!/usr/bin/env python3
"""PreToolUse(Bash): block live changes without human approval, and direct tampering with ledgers."""
import os
import re
import sys

from _common import block, disabled, mission_for, read_input

from aiperf import livecheck

PROTECTED = re.compile(r"\.perf/(baseline\.json|baselines\.jsonl|ledger\.jsonl|tried\.jsonl|delegations\.jsonl|confirmations\.jsonl|approvals/|verdicts/)")
MUTATORS = re.compile(r"(>|\btee\b|\brm\b|\bmv\b|\bcp\b|\bsed\s+-i|\btruncate\b|\bdd\b|\bln\b|\bchmod\b|\bpython\S*\s+-c)")


def main():
    if disabled():
        return
    data = read_input()
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not cmd:
        return
    m = mission_for(data)
    if PROTECTED.search(cmd) and MUTATORS.search(cmd) and "perfctl" not in cmd:
        block("aiperf: ledgers, baseline, verdicts and approvals change only through perfctl (ratchet and audit trail). "
              "Use scripts/perfctl.py verdict/baseline instead of editing them.")
    if not m.exists() and os.environ.get("AIPERF_LIVE_GATE", "mission").lower() != "always":
        return
    d = livecheck.decide(cmd, m)
    if not d["allow"]:
        what = ", ".join(h["what"] for h in d.get("hits", []))
        block(f"aiperf live-change gate: blocked ({what}). {d['reason']}.")


if __name__ == "__main__":
    main()
    sys.exit(0)
