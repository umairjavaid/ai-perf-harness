#!/usr/bin/env python3
"""Instructions for coding agents other than Claude Code (an idea from ecc's adapters). Partial support, on purpose.

  python3 scripts/export_adapter.py --target codex --out /path/to/project      # AGENTS.md
  python3 scripts/export_adapter.py --target cursor --out /path/to/project     # .cursor/rules/aiperf.mdc
  python3 scripts/export_adapter.py --target gemini --out /path/to/project     # GEMINI.md
  python3 scripts/export_adapter.py --target opencode --out /path/to/project   # AGENTS.md

What carries over: perfctl is plain Python, so the light route's measured verdict, the answer check and perfctl's own
refusals work in any agent that can run a shell command. What does not: the hooks (edit gate, shell gate, agent records,
stop gate) and the agents and skills, which use Claude Code's hook and subagent events. The file says so in its first lines.
An existing file is never overwritten; the text goes to <file>.aiperf.md beside it instead.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = {"codex": "AGENTS.md", "opencode": "AGENTS.md", "gemini": "GEMINI.md", "cursor": ".cursor/rules/aiperf.mdc"}
LIMITS = ("**Partial support.** In this agent only perfctl's measured verdict, its answer check and its own refusals are enforced. "
          "The hooks that refuse edits before a measurement, refuse unguarded heavy jobs and record each agent work only in Claude Code. "
          "Nothing here stops you from editing first: follow the steps yourself.")


def light_route() -> str:
    text = (ROOT / "commands" / "perf.md").read_text(encoding="utf-8")
    part = text.split("## The light route", 1)[1]
    part = part.split("If two fixes for a measured part did nothing", 1)[0]
    return part.strip()


def render(target: str) -> str:
    perfctl = ROOT / "scripts" / "perfctl.py"
    always = [line for line in (ROOT / "rules" / "aiperf" / "always.md").read_text(encoding="utf-8").splitlines() if line.startswith("- ")]
    body = re.sub(r"`perfctl stuck`[^.]*\.", "", light_route())
    head = ["---", "description: AIPERF light route, measured performance work", "alwaysApply: false", "---", ""] if target == "cursor" else []
    return "\n".join([*head, "# AIPERF: make it faster, measured", "", LIMITS, "", f"`perfctl` below means `python3 \"{perfctl}\"`.", "",
                      "## Always", "", *always, "", "## The light route", "", body, ""])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", choices=sorted(TARGETS), required=True)
    ap.add_argument("--out", default=".")
    a = ap.parse_args(argv)
    dest = Path(a.out) / TARGETS[a.target]
    if dest.exists():
        dest = dest.with_name(dest.name + ".aiperf.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(render(a.target), encoding="utf-8")
    print(f"wrote {dest} (partial support: only perfctl's verdict and refusals are enforced outside Claude Code)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
