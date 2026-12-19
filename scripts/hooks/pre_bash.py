#!/usr/bin/env python3
"""PreToolUse(Bash): block unguarded heavy jobs, live changes without human approval, and tampering with ledgers."""
import os
import re
import sys

from _common import block, disabled, mission_for, read_input

from aiperf import heavycheck, livecheck

PROTECTED = re.compile(r"\.perf/(baseline\.json|baselines\.jsonl|ledger\.jsonl|tried\.jsonl|delegations\.jsonl|confirmations\.jsonl|captures\.jsonl|regressions\.jsonl|voids\.jsonl|profiles\.jsonl|audit\.jsonl|integrity[.\w-]*|\.integrity\.lock|approvals/|verdicts/|inventory/)")
WRITERS = {"tee", "rm", "mv", "cp", "truncate", "dd", "ln", "chmod", "chown", "install", "rsync", "unlink", "shred", "touch"}
REDIRECT = re.compile(r"(?<![0-9&])>>?\s*(\S+)|[0-9]>>?\s*(?!&)(\S+)")
PY_WRITE = re.compile(r"""['"][wax]b?\+?['"]|\bwrite(_text|_bytes|lines)?\(|\bunlink\(|\brename\(|\breplace\(|\bremove\(|\brmtree\(|"""
                      r"""\btruncate\(|\bdump\(|\bmove\(|\bcopy\w*\(|\bos\.system\(|\bsubprocess\b""")


def _writes_protected(s: dict) -> bool:
    """True when this simple command writes a protected file: a redirect into it, a writing tool given it as an
    argument, sed -i on it, or inline Python that both names it and writes something. Reading it is fine."""
    text, toks = s["text"], s["tokens"]
    for a, b in REDIRECT.findall(text):
        target = a or b
        if PROTECTED.search(target):
            return True
    names = [os.path.basename(t) for t in toks]
    for i, n in enumerate(names):
        if n in WRITERS and any(PROTECTED.search(t) for t in toks[i + 1:]):
            return True
        if n == "sed" and any(t.startswith("-i") or t == "--in-place" for t in toks[i + 1:]) and any(PROTECTED.search(t) for t in toks[i + 1:]):
            return True
        if n.startswith("python") and "-c" in toks[i + 1:]:
            code = " ".join(toks[toks.index("-c", i) + 1:])
            if PROTECTED.search(code) and PY_WRITE.search(code):
                return True
    return False


def tampers(cmd: str) -> bool:
    """True when a command other than perfctl itself would write a protected state file."""
    for s in livecheck.segments(cmd):
        if not PROTECTED.search(s["text"]):
            continue
        runs_perfctl = any(re.search(r"(^|/)perfctl(\.py)?$", t) for t in s["tokens"][:3])
        redirect_in = any(PROTECTED.search(a or b) for a, b in REDIRECT.findall(s["text"]))
        if (runs_perfctl and redirect_in) or (not runs_perfctl and _writes_protected(s)):
            return True
        if s.get("nested") and not runs_perfctl and re.search(r"\b(bash|sh|zsh)\b\s+-c\b", s["text"]):
            return True  # shell inside a quoted argument cannot be taken apart safely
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
