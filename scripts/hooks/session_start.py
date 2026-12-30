#!/usr/bin/env python3
"""SessionStart: put the mission status into context (startup, resume, clear and after compaction)."""
import io
import sys
from pathlib import Path
from contextlib import redirect_stdout

from _common import ROOT, disabled, mission_for, read_input

import perfctl
from aiperf import flags, intent, light


def scope_tip() -> str:
    """Hooks can only refuse what they recognise. A memory cap on the whole session also covers what they miss."""
    import os
    import shutil
    if os.environ.get("AIPERF_SESSION_SCOPE") or not shutil.which("systemd-run"):
        return ""
    return ("\n[aiperf] This session has no memory cap of its own. For a hard limit on everything it starts, quit and start it with: "
            "python3 " + str(Path(__file__).resolve().parent.parent / "perfctl.py") + " session -- claude")


def main():
    if disabled():
        return
    data = read_input()
    m = mission_for(data)
    perfctl_path = Path(__file__).resolve().parent.parent / "perfctl.py"
    if not m.exists() and flags.on("quiet"):
        print(f"[aiperf] perfctl = python3 {perfctl_path}. When the user asks to make something faster or cheaper, start with the skill \"{intent.front_door(ROOT)[0]}\", unless they typed /perf: then it is loaded.")
        return
    if not m.exists():
        print(f"[aiperf] perfctl = python3 {perfctl_path}. No performance mission is open. When the user asks to make something faster, leaner "
              f"or cheaper, start with the Skill tool, skill \"{intent.front_door(ROOT)[0]}\" (/perf), before any edit. When the user typed /perf, it is loaded already: do not load it again." + scope_tip())
        return
    if m.tracing():
        print(f"[aiperf] perfctl = python3 {perfctl_path}. Code keeps the record of the performance work that goes on here; nothing has to be done for it.")
        return
    buf = io.StringIO()
    with redirect_stdout(buf):
        perfctl.main(["--perf-dir", str(m.root), "status"])
    print("[aiperf] Active performance mission state (from .perf/):\n" + buf.getvalue().strip()
          + f"\nperfctl = python3 {perfctl_path}"
          + ("\nLight mission: `perfctl next` names the next step." if light.on(m) else f"\nFollow {ROOT}/rules/aiperf/method-loop.md. Resume with /perf-status or /perf.")
          + scope_tip())


if __name__ == "__main__":
    main()
    sys.exit(0)
