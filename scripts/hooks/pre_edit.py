#!/usr/bin/env python3
"""PreToolUse(Write|Edit|MultiEdit|NotebookEdit): guard state files; with a mission open, no change without a confirmed goal and an open contract."""
import contextlib
import sys
from pathlib import Path

from _common import at_least, block, disabled, mission_for, read_input, rel_to_perf, stop_first_edit

from aiperf import contract, delegation, light, redact, roster, shellwrite, snapshot, trace


def new_text(path: Path, ti: dict) -> str:
    """The file as the tool call would leave it."""
    if "content" in ti:
        return str(ti["content"])
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    for e in ti.get("edits") or [ti]:
        old, new = str(e.get("old_string") or ""), str(e.get("new_string") or "")
        if old:
            text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
        elif not text:
            text = new
    return text


def keep_a_copy(m, path: Path, text: str) -> None:
    snapshot.note_call(m)
    why = snapshot.before_edit(m, path, text)
    if why:
        block(f"aiperf: {why}.")


def main():
    if disabled():
        return
    data = read_input()
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or ""
    if not path:
        return
    check(data, mission_for(data), Path(path), ti)


def check(data: dict, m, path, ti: dict) -> None:
    """Refuse this write, or make sure there is a copy of the file before it."""
    rel = rel_to_perf(path, m)
    if rel is not None:
        if shellwrite.protected(Path(path), m):
            block(f"aiperf: .perf/{rel} is written only by perfctl (baseline ratchet, ledgers, verdicts) or, for approvals, by a human. "
                  "Use scripts/perfctl.py.")
        if redact.held(new_text(Path(path), ti)):
            block(f"aiperf: this would store a password or key in .perf/{rel}. Leave it in the shell's environment and give the recipe its name: "
                  "\"pass_env\": [\"HF_TOKEN\"].")
        if Path(rel) == Path("mission.json"):
            why = shellwrite.status_change(m, new_text(Path(path), ti))
            if why:
                block(why)
        if rel.startswith("contracts/") and Path(path).exists():
            n = Path(path).stem
            v = m.root / "verdicts" / f"{n}.json"
            if v.exists():
                block(f"aiperf: contract {n} already has a verdict; contracts are fixed once judged. Open a new iteration.")
        return
    if m.exists() and (light.on(m) or m.tracing()) and delegation.role_of(data.get("agent_type") or "", roster.agent_ids()) and shellwrite.is_project_code(Path(path), m):
        block(f"aiperf: you are asked as an adviser, so {path} stays as it is: name the change in your answer. The main session makes it and measures it.")
    with contextlib.suppress(Exception):  # a record that fails must not disturb the work
        if not data.get("agent_id") and shellwrite.is_project_code(Path(path), m):
            trace.wake(m, data.get("session_id"), True, Path(path))
        trace.recover(m)
        trace.note_mine(m, [Path(path)], words=True)
        why = trace.on(m, data.get("session_id")) and trace.before_edit(m, data, Path(path))
        if why:
            block(why)
    why = m.tracing() and snapshot.leaves_the_project(m, Path(path))
    if why:
        block(f"aiperf: {why}.")
    stop_first_edit(data, m, lambda: shellwrite.is_project_code(Path(path), m))
    if not at_least("standard") or not m.exists():
        return
    mi = m.mission()
    if mi.get("status") not in ("active", "draft"):
        return
    if shellwrite.judges_the_mission(Path(path), m):
        block(f"aiperf: {path} is part of the harness that judges this mission, so it cannot change while the mission is active, "
              "even under a contract. Improve the harness separately with /perf-improve.")
    if mi.get("tracing"):
        return
    if mi["status"] == "draft":
        if shellwrite.is_project_code(Path(path), m):
            block(shellwrite.unconfirmed(path, mi))
        return
    if light.on(m):
        why = light.closed(m)
        if why and shellwrite.is_project_code(Path(path), m):
            block(f"aiperf: {why}.")
        keep_a_copy(m, Path(path), new_text(Path(path), ti))
        return
    ready, bad = contract.usable(m)
    if not ready and not shellwrite.scratch(Path(path), m) and not shellwrite.new_note(Path(path), m):
        if snapshot.lost(m):
            block(f"aiperf method gate: {snapshot.lost_text(m)}.")
        if bad:
            block(f"aiperf method gate: {bad}")
        block("aiperf method gate: this mission is active and no experiment contract is open, so no change may be made yet. "
              "Run the loop: baseline -> profile -> diagnose -> plan (write .perf/contracts/NNN.json) -> then change one thing. "
              "A benchmark or measuring script goes in `.perf/bench/`, which needs no contract. To edit outside the loop, ask the user to run `perfctl pause` (a human-only switch).")
    snapshot.ensure_before(m, deadline_s=5)  # a contract written from the shell has no copy yet; take it before the first edit
    keep_a_copy(m, Path(path), new_text(Path(path), ti))


if __name__ == "__main__":
    main()
    sys.exit(0)
