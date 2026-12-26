#!/usr/bin/env python3
"""PreToolUse for the other ways to write a file or start a command: tools of MCP servers, and PowerShell.

The Bash and Edit gates see only Claude Code's own tools. This applies the same rules to an MCP tool whose name says that it writes or runs
something (the matcher in hooks.json), by the paths and the command in its input. A path that belongs to a remote service is not one of this project."""
import re
import sys
from pathlib import Path

from _common import block, disabled, mission_for, read_input, rel_to_perf
from pre_bash import gates
from pre_edit import check

from aiperf import livecheck
from aiperf.state import Damaged

COMMANDS = ("command", "cmd", "script")
PATHS = {"path", "file_path", "filepath", "relative_path", "relativepath", "absolute_path", "notebook_path", "destination", "destination_path", "source", "source_path",
         "target", "target_path", "new_path", "old_path", "filename", "file", "paths", "files"}
REMOTE = {"owner", "repo", "repository", "project_id", "bucket", "host", "container", "artifact"}

SHOWS = re.compile(r"\s*(get-|select-|sort-|measure-object|test-path|format-|where-object\s+\w|write-(host|output)\b|set-location\b|(ls|dir|cat|type|pwd|echo|cd)\b|"
                   r"git\s+(status|log|diff|show)\b|(python[\d.]*(\.exe)?\s+)?\S*perfctl(\.py)?\"?\s)", re.I)


def named(ti: dict) -> list[str]:
    """The paths in the input, also in a list such as files: [{path: ...}]."""
    out = []
    for k, v in ti.items():
        if k.lower() in PATHS:
            for x in v if isinstance(v, list) else [v]:
                out += [x] if isinstance(x, str) else named(x) if isinstance(x, dict) else []
    return [p[7:] if p.startswith("file://") else p for p in out if p and "\n" not in p and (p.startswith("file://") or "://" not in p)]


def only_shows(cmd: str) -> bool:
    """PowerShell that only reads, as far as the text shows."""
    return not re.search(r"[>{}`]|\$\(", cmd) and all(SHOWS.match(s + " ") for s in re.split(r"[;|&\n]+", cmd) if s.strip())


def main():
    if disabled():
        return
    data = read_input()
    ti = data.get("tool_input") or {}
    cmd = next((" ".join(map(str, ti[k])) if isinstance(ti[k], list) else str(ti[k]) for k in COMMANDS if ti.get(k)), "")
    if isinstance(ti.get("args"), list) and cmd:
        cmd += " " + " ".join(map(str, ti["args"]))
    if cmd:
        try:
            gates(cmd, data)
        except Damaged:
            if not livecheck.only_reads(cmd):
                raise
    m = mission_for(data)
    if data.get("tool_name") == "PowerShell":
        if m.exists() and m.mission().get("status") in ("active", "draft") and not only_shows(cmd):
            block("aiperf: perfctl cannot see which files a PowerShell command changes, so none could be put back. While this mission is open, use the Bash tool or the "
                  "Edit tool for this. PowerShell commands that only read are fine.")
        return
    here = Path(data.get("cwd") or ".")
    remote = any(k.lower() in REMOTE for k in ti)
    for p in named(ti):
        path = Path(p).expanduser()
        if path.is_absolute() or not remote:
            if rel_to_perf(here / path, m) == "mission.json" and "content" not in ti:
                block("aiperf: change .perf/mission.json with the Write or Edit tool, so that the hook can see what the file would hold.")
            check(data, m, here / path, ti)


if __name__ == "__main__":
    main()
    sys.exit(0)
