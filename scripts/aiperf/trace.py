"""What AIPERF itself did and what it cost: each perfctl command, each reminder, and the tokens, skills and agents of the sessions that worked on a mission.

Two files, both kept out of git and written by code, never by Claude:

  .perf/trace.jsonl  one row per perfctl command (when, how long, how it ended), per reminder a hook gave, and per session that used perfctl
  .perf/usage.json   per session: the model calls with their tokens, and the skills that were opened

The tokens are read from the client's own session file on this machine, which the client deletes after some weeks, so the counts are copied and
nothing of the conversation is. Its format is not documented: what cannot be read is reported as unknown, and no verdict or gate may depend on it
(D-030). This is a log beside the record, not part of it: decisions and measurements are read from the ledger and the verdicts, never from here.
Nothing leaves the machine. AIPERF_TRACE=off switches it off."""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
from pathlib import Path

from . import nudge, redact
from .state import Mission, append_jsonl, keep_out_of_git, read_json, write_json

LOG, USAGE = "trace.jsonl", "usage.json"
VIEWS = {"status", "story", "missions", "stats", "flags", "check-live", "recipe-hash", None}  # looking at a mission is no step of it
NAMES_THE_NEXT = {"measure", "check", "time", "left", "next", "use", "where"}  # these print the next step, which may be to call a specialist
SKILL = re.compile(r"skills/([a-z0-9][\w-]*)/SKILL\.md")
COUNTS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


def off() -> bool:
    return os.environ.get("AIPERF_TRACE", "on").strip().lower() in ("off", "0", "false", "no")


def epoch(at) -> float | None:
    """Seconds since 1970 of a time as perfctl or the client writes it."""
    try:
        return _dt.datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso(t: float) -> str:
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).isoformat(timespec="milliseconds")


def declined(m: Mission) -> bool:
    """The user wants no record of this work (`perfctl decline`), so nothing more is logged or counted until the next /perf or `perfctl start`."""
    return (m.root / nudge.DECLINED).exists()


def rows(root: Path, kind: str | None = None) -> list[dict]:
    """The readable rows. A cut-off line loses itself and nothing else: this log decides nothing."""
    out = []
    try:
        lines = (Path(root) / LOG).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and kind in (None, row.get("kind")):
            out.append(row)
    return out


def _add(m: Mission, row: dict) -> None:
    if not (m.root / LOG).exists():
        keep_out_of_git(m.root, LOG, USAGE)
    append_jsonl(m.root / LOG, row)


# ------------------------------------------------------------------ what perfctl and the hooks write

def command(argv: list[str], began: float, ended: float, code) -> None:
    """One row for a perfctl command that has ended, without its arguments: they may hold a password, and the record has what counts.

    Never raises: a log that fails must not change how a command ends."""
    try:
        argv, folder = list(argv), None
        while argv and argv[0].startswith("-"):
            name, eq, value = argv.pop(0).partition("=")
            if name == "--perf-dir":
                folder = value if eq else argv.pop(0)
        m = Mission(Path(folder) if folder else None)
        if off() or not argv or argv[0] in VIEWS or not m.exists() or declined(m) and argv[0] != "decline":
            return
        said = " ".join(redact.clean(code).split())[:300] if isinstance(code, str) else None
        _add(m, {"kind": "command", "at": iso(began), "seconds": round(ended - began, 3), "command": argv[0], "exit": 1 if said else code or 0, **({"said": said} if said else {}), **(_named(m) if not code and argv[0] in NAMES_THE_NEXT else {})})
    except Exception:  # noqa: BLE001
        pass


def _named(m: Mission) -> dict:
    """The specialist that this command's next step asked Claude to call, so that a call that never came shows."""
    from . import light, specialist
    d = specialist.due(m) or specialist.review(m)
    if d and "version" in d and light.advise(m)["action"] != "close":  # a review is only named before `close`
        d = None
    return {"named": d["agent"], "because": redact.clean(d["why"])[:200]} if d and d.get("agent") else {}  # without a name Claude picks a guide first, and no call is due


def reminder(m: Mission, at: str) -> None:
    if not off() and m.exists():
        _add(m, {"kind": "reminder", "at": at})


def session(m: Mission, data: dict, at: str) -> None:
    """A session that used perfctl on this mission, or that worked after /perf without one, once, with the place of the client's file."""
    sid, path = data.get("session_id"), data.get("transcript_path")
    if off() or not sid or not path or not m.root.is_dir() or any(r.get("id") == sid for r in rows(m.root, "session")):
        return
    _add(m, {"kind": "session", "at": at, "id": sid, "file": str(path)})


# ------------------------------------------------------------------ what the client's session file says

def _asked(row: dict) -> bool:
    """Is this row a message that a person typed, and not a tool's result or a notice of the client?"""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain") or row.get("isCompactSummary"):
        return False
    c = (row.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return False
        c = " ".join(str(b.get("text") or "") for b in c if isinstance(b, dict))
    return bool(c) and not str(c).lstrip().startswith(("<task-notification>", "<local-command", "[Request interrupted"))


def _skills(block: dict) -> list[str]:
    """The skills that this tool call opens: with the Skill tool, or by reading the file."""
    i = block.get("input") or {}
    if block.get("name") == "Skill":
        return [str(i.get("skill") or "").split(":")[-1]] if i.get("skill") else []
    return SKILL.findall(str(i.get("file_path") or "")) if block.get("name") == "Read" else SKILL.findall(str(i.get("command") or "")) if block.get("name") == "Bash" else []


def _read(path: Path, agent: str) -> tuple[list, list, list]:
    """(model calls, skills, a person's messages) of one file. The client writes a message in several rows with the same id; the last one has its full count."""
    calls, skills, asked = {}, {}, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"assistant"' not in line and '"user"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            msg, t = row.get("message") if isinstance(row, dict) else None, epoch(row.get("timestamp")) if isinstance(row, dict) else None
            if not isinstance(msg, dict) or t is None:
                continue
            if row.get("type") == "assistant":
                u = msg.get("usage")
                if msg.get("id") and isinstance(u, dict) and msg.get("model") != "<synthetic>":
                    hour = u["cache_creation"].get("ephemeral_1h_input_tokens") if isinstance(u.get("cache_creation"), dict) else None  # costs more than a short one
                    calls[msg["id"]] = [round(t, 3), agent, f"{msg.get('model') or ''}{' (fast)' if u.get('speed') == 'fast' else ''}", *(int(u.get(k) or 0) for k in COUNTS), hour]
                for b in msg.get("content") if isinstance(msg.get("content"), list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        for s in _skills(b):
                            skills[(b.get("id"), s)] = [round(t, 3), agent, s]
            elif _asked(row):
                asked.append(round(t, 3))
    return list(calls.values()), list(skills.values()), asked


def read_session(path: Path) -> dict | None:
    """The counts of one session with its agents, or None when the file is gone or holds nothing that can be read."""
    path = Path(path)
    if not path.is_file():
        return None
    calls, skills, asked = _read(path, "")
    names = {}
    for f in sorted(path.with_suffix("").glob("subagents/**/agent-*.jsonl")):
        aid = f.stem[len("agent-"):]
        c, s, _ = _read(f, aid)
        calls, skills = calls + c, skills + s
        try:
            meta = json.loads(f.with_name(f"{f.stem}.meta.json").read_text(encoding="utf-8"))
            names[aid] = {"type": str(meta.get("agentType") or ""), "task": redact.likely(str(meta.get("description") or ""))[:120]}
        except (OSError, ValueError, AttributeError):
            pass
    return {"calls": sorted(calls), "skills": sorted(skills), "asked": asked, "agents": names} if calls else None


def collect(m: Mission) -> dict:
    """Bring usage.json up to date from the session files that are still there, and return it. What was counted before stays."""
    try:
        have = read_json(m.root / USAGE, {}) or {}
    except ValueError:  # damaged: count again
        have = {}
    if off() or declined(m):
        return have
    new = dict(have)
    for r in rows(m.root, "session"):
        try:
            doc = read_session(Path(r["file"]))
        except (OSError, KeyError, ValueError, TypeError):
            doc = None
        if doc:
            new[r["id"]] = doc
    if new != have:
        keep_out_of_git(m.root, LOG, USAGE)
        write_json(m.root / USAGE, new)
    return new
