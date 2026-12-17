#!/usr/bin/env python3
"""PreToolUse(Bash): block unguarded heavy jobs, live changes without human approval, and tampering with ledgers."""
import os
import re
import sys

from _common import block, disabled, mission_for, read_input

from aiperf import heavycheck, livecheck

PROTECTED = re.compile(r"\.perf/(baseline\.json|baselines\.jsonl|ledger\.jsonl|tried\.jsonl|delegations\.jsonl|confirmations\.jsonl|captures\.jsonl|regressions\.jsonl|voids\.jsonl|approvals/|verdicts/|inventory/)")
MUTATORS = re.compile(r"(>|\btee\b|\brm\b|\bmv\b|\bcp\b|\bsed\s+-i|\btruncate\b|\bdd\b|\bln\b|\bchmod\b|\bpython\S*\s+-c)")

REDIRECT = re.compile(r">\s*(\S+)")


def tampers(cmd: str) -> bool:
    """True when a command other than perfctl itself would write a protected state file."""
    for s in livecheck.segments(cmd):
        if PROTECTED.search(s["text"]) and MUTATORS.search(s["text"]):
            runs_perfctl = any(re.search(r"(^|/)perfctl(\.py)?$", t) for t in s["tokens"][:3])
            if not runs_perfctl or any(PROTECTED.search(x) for x in REDIRECT.findall(s["text"])):
                return True
    return False


def main():
    if disabled():
        return
    data = read_input()
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not cmd:
        return
    m = mission_for(data)
    if tampers(cmd):
        block("aiperf: ledgers, baseline, verdicts and approvals change only through perfctl (ratchet and audit trail). "
              "Use scripts/perfctl.py verdict/baseline instead of editing them.")
    h = heavycheck.decide(cmd, m.root if m.exists() else None)
    if not h["allow"]:
        block(f"aiperf resource gate: blocked ({h['what']}). {h['reason']}")
    sysd = livecheck.decide_system(cmd)
    if not sysd["allow"]:
        block(f"aiperf system gate: blocked ({', '.join(h['what'] for h in sysd['hits'])}). {sysd['reason']}.")
    if not m.exists() and os.environ.get("AIPERF_LIVE_GATE", "mission").lower() != "always":
        return
    d = livecheck.decide(cmd, m)
    if not d["allow"]:
        what = ", ".join(h["what"] for h in d.get("hits", []))
        block(f"aiperf live-change gate: blocked ({what}). {d['reason']}.")


if __name__ == "__main__":
    main()
    sys.exit(0)
