#!/usr/bin/env python3
"""The safety gates of the Claude Code hooks, for a project where scripts/install_client.py installed AIPERF for Codex or Cursor.

  pre_client.py codex|cursor     reads one event of that client on stdin

It turns the event into the one Claude Code would send and runs the same gate on it (pre_bash.py, pre_edit.py, pre_other.py), so that there is one
set of rules. Exit code 2 refuses the call in both clients. Both let a call through when a hook fails in any other way or takes too long, so
everything that goes wrong here ends in 2 as well.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
sys.path.insert(0, str(HOOKS))

from _common import ROOT, disabled, mission_for, read_input  # noqa: E402

from aiperf import attended, shellwrite  # noqa: E402
from aiperf.state import Mission, perf_dir  # noqa: E402

LONGEST = 20  # seconds for one gate; the client's own limit (scripts/install_client.py) is longer, because after that one the call would go through
# The MCP tools that hooks/hooks.json sends to pre_other.py (a test keeps the two the same).
MCP = re.compile("^mcp__.*([Ww]rite|[Ee]dit|[Cc]reat|[Mm]ov|[Rr]enam|[Dd]elet|[Rr]emov|[Rr]eplac|[Ii]nsert|[Pp]atch|[Aa]ppend|[Cc]opy|[Ss]ave|[Pp]ut|[Ee]xec|[Rr]un|[Ss]hell|"
                 "[Cc]ommand|[Tt]erminal|[Bb]ash|[Uu]pdat|[Mm]odif)")
ASKS = {"codex": "Tell the user: a mission needs an approval mode in which Codex asks them (/permissions in Codex, not --yolo or `never`).",
        "cursor": "Tell the user: a mission needs a run mode in which Cursor asks them."}
PATCHED = re.compile(r"^\*\*\* (Add File|Update File|Delete File|Move to): (.+?)\s*$")


def project() -> Path | None:
    """The project this copy was installed into, or None when it runs from the AIPERF repository."""
    return ROOT.parents[1] if ROOT.name == "runtime" and ROOT.parent.name == ".aiperf" else None


def patch(text: str) -> list[tuple[str, dict]]:
    """What an apply_patch call does, as the calls Claude Code would make for it."""
    calls, file, old, new = [], None, [], []

    def hunk() -> None:
        if file is not None and "edits" in file and (old or new):
            file["edits"].append({"old_string": "".join(old), "new_string": "".join(new)})
        old.clear(), new.clear()

    for line in text.splitlines(keepends=True):
        m = PATCHED.match(line)
        if m:
            hunk()
            kind, path = m.groups()
            if kind == "Delete File":
                calls.append(("Bash", {"command": "rm -- " + shlex.quote(path)}))
                file = None
            elif kind == "Move to" and file is not None:
                calls += [("Bash", {"command": "rm -- " + shlex.quote(file["file_path"])}), ("Write", {"file_path": path, "content": ""})]
            else:
                file = {"file_path": path, **({"content": ""} if kind == "Add File" else {"edits": []})}
                calls.append(("Edit" if kind == "Update File" else "Write", file))
        elif line.startswith("***") or file is None:
            hunk()
        elif "content" in file:
            file["content"] += line[1:] if line.startswith("+") else ""
        elif line.startswith("@@"):
            hunk()
        else:
            if line[:1] in (" ", "-", "\n"):
                old.append(line[1:] or "\n")
            if line[:1] in (" ", "+", "\n"):
                new.append(line[1:] or "\n")
    hunk()
    return calls


def calls(client: str, data: dict) -> list[tuple[str, dict]]:
    """The event as (tool, input) of Claude Code. Empty: nothing that a gate looks at."""
    ti = data.get("tool_input")
    if isinstance(ti, str):  # Cursor sends the input of an MCP tool as text
        ti = json.loads(ti or "{}")
    ti = ti if isinstance(ti, dict) else {}
    event, tool = data.get("hook_event_name"), str(data.get("tool_name") or "")
    if client == "codex":
        if tool == "apply_patch":
            return patch(str(ti.get("command") or ""))
        return [(tool, ti)] if tool == "Bash" or MCP.match(tool) else []
    if event == "beforeShellExecution":
        return [("Bash", {"command": str(data.get("command") or "")})]
    if event == "beforeMCPExecution":
        name = f"mcp__{data.get('mcp_server_name') or 'server'}__{tool}"
        return [(name, ti)] if MCP.match(name) else []
    if event == "preToolUse" and tool in ("Write", "Delete"):
        path = ti.get("file_path") or ti.get("path")
        if not path:
            if mission_for(data).exists():
                refuse(client, "aiperf: Cursor did not say which file this changes, so the check cannot tell whether it is allowed. Make the change another way, or tell the user.")
            return []
        return [("Bash", {"command": "rm -- " + shlex.quote(str(path))})] if tool == "Delete" else [("Write", dict(ti, file_path=str(path)))]
    return []


def own_file(tool: str, ti: dict, cwd: str) -> Path | None:
    """A file that holds this check itself. Without this rule one edit would switch it off."""
    top = project()
    if top is None:
        return None
    paths = [*shellwrite.targets(ti["command"], cwd), *shellwrite.removals(ti["command"], cwd)] if tool == "Bash" else [Path(cwd) / ti["file_path"]] if ti.get("file_path") else []
    mine = [top / ".aiperf", top / ".codex" / "hooks.json", top / ".cursor" / "hooks.json"]
    for p in paths:
        p = Path(p).resolve()
        if any(p == x.resolve() or x.resolve() in p.parents or p in x.resolve().parents and tool == "Bash" and p != top and top in p.parents for x in mine):
            return p
    return None


def refuse(client: str, why: str) -> None:
    why = why.replace(attended.ASKS, ASKS[client]).replace(attended.HEADLESS, ASKS[client]).strip()
    if client == "cursor":
        print(json.dumps({"permission": "deny", "user_message": why, "agent_message": why}))
    sys.stderr.write(why + "\n")
    sys.stdout.flush()
    sys.exit(2)


def main() -> None:
    client = sys.argv[1] if len(sys.argv) > 1 else ""
    if client not in ASKS:
        raise ValueError("call it with codex or cursor")
    if disabled():
        return
    data = read_input()
    top = project()
    cwd = str(data.get("cwd") or next(iter(data.get("workspace_roots") or []), None) or top or os.getcwd())
    data["cwd"] = cwd
    env = dict(os.environ)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    if top and not Mission(perf_dir(cwd)).exists() and Mission(top / ".perf").exists():
        env["PERF_DIR"] = os.environ["PERF_DIR"] = str(top / ".perf")  # the client lets a command start in another folder; the open mission still counts
    session = data.get("session_id") or data.get("conversation_id")
    for tool, ti in calls(client, data):
        mine = own_file(tool, ti, cwd)
        if mine:
            refuse(client, f"aiperf: {mine} belongs to AIPERF's safety check, so an agent does not change it. If the user wants it changed, tell them what to change, or to run install_client.py.")
        if tool == "Edit" and Path(ti["file_path"]).name == "mission.json":
            now = Path(cwd) / ti["file_path"]
            text = now.read_text(errors="replace") if now.is_file() else ""
            if any(e["old_string"] not in text for e in ti["edits"]):
                refuse(client, "aiperf: this patch does not match .perf/mission.json line by line, so the check cannot see what the file would hold. Write the whole file with `*** Add File:`.")
        gate = "pre_bash.py" if tool == "Bash" else "pre_other.py" if tool.startswith("mcp__") else "pre_edit.py"
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti, "cwd": cwd, "session_id": session}
        if data.get("permission_mode"):
            event["permission_mode"] = data["permission_mode"]
        r = subprocess.run([sys.executable, str(HOOKS / gate)], input=json.dumps(event), capture_output=True, text=True, env=env, cwd=cwd, timeout=LONGEST)
        if r.returncode:
            refuse(client, r.stderr or f"aiperf: refused, because the safety check itself failed ({gate}, exit code {r.returncode}).")


if __name__ == "__main__":
    main()
    sys.exit(0)
