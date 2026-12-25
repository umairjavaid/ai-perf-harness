"""Missions run while a person approves commands (D-026). Unattended runs stay off until isolation is demonstrated (SAFE-6)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .livecheck import READS, program, segments
from .state import Mission, append_jsonl, now_iso, read_jsonl

NOBODY_ASKS = {"auto", "dontAsk", "bypassPermissions"}  # Claude Code's permission modes in which commands run without a person's yes
SWITCH = "AIPERF_UNATTENDED"
LOG = "unattended.jsonl"
STARTS = re.compile(r"(^|[\s/'\"(=])perfctl(\.py)?['\"]?\s+(?:--\S+\s+(?:\S*/\S*\s+)?)*"
                    r"(init|start|measure|check|try|time|where|capture|capture-pair|guard|profile|confirm|sweep|search|regress|session)\b(?!\s+(-h|--help)\b)")
WHY = ("aiperf: {how}, and AIPERF does not run missions unattended yet. {fix}")
ASKS = "In the terminal, press Shift+Tab until the mode asks before it runs commands (default or accept edits), then ask again."
HEADLESS = "Start Claude Code in a terminal, the desktop app or an editor, in a mode that asks before it runs commands."
SETS_SWITCH = re.compile(SWITCH + r"['\"]?\s*[=:]")


def alone(mode: str | None) -> str | None:
    """How this session runs without a person, or None. An older client that tells neither passes: a hook cannot know more."""
    if os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") == "0":  # set by the client itself: `claude -p` and the SDK, in any mode
        return "this session was started without a person (claude -p or the SDK)"
    return f"this session runs commands without asking a person ({mode} mode)" if mode in NOBODY_ASKS else None


def switched_on(project: Path) -> bool:
    """The switch counts only from the shell that started Claude Code. Claude could write it into a settings file itself."""
    if os.environ.get(SWITCH, "").strip().lower() in ("", "0", "off", "false", "no"):
        return False
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    for f in (project / ".claude/settings.json", project / ".claude/settings.local.json", config / "settings.json"):
        try:
            if SWITCH in f.read_text(errors="replace"):
                return False
        except OSError:
            pass
    return True


def refusal(cmd: str, mode: str | None, project: Path) -> str | None:
    """Why this command may not run in this session, or None. Looking, undoing and closing stay possible."""
    how = alone(mode)
    if not how or switched_on(project):
        return None
    why = WHY.format(how=how, fix=HEADLESS if "started" in how else ASKS)
    for s in segments(cmd):
        i = program(s["tokens"])
        name = s["tokens"][i].rsplit("/", 1)[-1] if i is not None else ""
        if name not in READS | {"echo", "git", "rg"} and (STARTS.search(s["text"]) or SETS_SWITCH.search(s["text"])):
            return why
    return None


def record(m: Mission, mode: str | None, session: str | None, project: Path) -> None:
    """The person who starts Claude Code can switch the refusal off with AIPERF_UNATTENDED. Then the mission says so."""
    nobody = alone(mode) or os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") != "1"  # with the switch on, a client that does not say counts as alone
    if nobody and switched_on(project) and m.exists() and m.raw().get("status") not in ("done", "stopped"):
        path = m.root / LOG
        row = {"session_id": session, "mode": mode or "unknown"}
        if not any({k: r.get(k) for k in row} == row for r in read_jsonl(path)):
            append_jsonl(path, {"at": now_iso(), **row})
