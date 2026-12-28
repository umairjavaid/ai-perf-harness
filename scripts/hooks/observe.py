#!/usr/bin/env python3
"""PostToolUse(*) and Stop: records that only watch, each behind its own flag and off by default (ideas from ecc).

  cost_log  Stop: read the session transcript and append this session's token and dollar estimate to .perf/cost.jsonl
  tool_log  PostToolUse: append every tool call, cleaned of what looks like a secret, to .perf/tools.jsonl
  notify    Stop: a desktop alert that the turn ended (notify-send, or osascript on macOS)

Each needs an open mission, except `notify`. This hook never refuses and never changes a verdict: any error is swallowed.
With every flag off it reads the flags and exits.
"""
import shutil
import subprocess
import sys

from _common import disabled, mission_for, read_input

from aiperf import flags


def tool_row(data: dict) -> dict:
    from aiperf.redact import likely
    from aiperf.state import now_iso
    ti, tr = data.get("tool_input") or {}, data.get("tool_response")
    what = ti.get("command") or ti.get("file_path") or ti.get("path") or ti.get("pattern") or ti.get("url") or ti.get("subagent_type") or ""
    err = isinstance(tr, dict) and bool(tr.get("is_error") or tr.get("error") or tr.get("interrupted"))
    return {"at": now_iso(), "session_id": data.get("session_id"), "tool": data.get("tool_name"), "tool_use_id": data.get("tool_use_id"),
            "input": likely(str(what))[:500], "error": err, "response_chars": len(str(tr)) if tr is not None else 0}


def alert(text: str) -> None:
    if shutil.which("notify-send"):
        cmd = ["notify-send", "aiperf", text]
    elif shutil.which("osascript"):
        cmd = ["osascript", "-e", f'display notification "{text.replace(chr(34), "")}" with title "aiperf"']
    else:
        return
    subprocess.run(cmd, timeout=3, capture_output=True)


def main():
    if disabled():
        return
    want = {n: flags.on(n) for n in ("cost_log", "tool_log", "notify")}
    if not any(want.values()):
        return
    data = read_input()
    event = data.get("hook_event_name") or ("Stop" if "stop_hook_active" in data else "PostToolUse")
    m = mission_for(data)
    if event == "PostToolUse" and want["tool_log"] and m.exists():
        from aiperf.state import append_jsonl, keep_out_of_git
        keep_out_of_git(m.root, "tools.jsonl")
        append_jsonl(m.root / "tools.jsonl", tool_row(data))
    if event == "Stop":
        if want["cost_log"] and m.exists() and data.get("transcript_path"):
            from aiperf import cost
            cost.record(m, data["transcript_path"], data.get("session_id"))
        if want["notify"]:
            title = (m.mission().get("title") if m.exists() else None) or "Claude Code"
            alert(f"turn ended: {title}"[:120])


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001  a record that fails must never stop the session
        pass
    sys.exit(0)
