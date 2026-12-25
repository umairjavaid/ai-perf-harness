#!/usr/bin/env python3
"""Stop: do not end a turn while a contract waits for its verdict, and not, once per confirmation, right after the user confirmed
the goal and before any change was judged (standard and strict profiles; minimal skips both)."""
import sys

from _common import at_least, block, disabled, mission_for, read_input

from aiperf import snapshot


def first_stop_since_confirmation(m, about: str = "") -> bool:
    at = str((m.switches().get("slo_confirmed") or {}).get("at")) + about
    seen = m.root / ".stop-reminder"
    try:
        if seen.exists() and seen.read_text() == at:
            return False
        seen.write_text(at)
        return True
    except OSError:
        return False  # without a record it could repeat on every turn


def main():
    if disabled():
        return
    data = read_input()
    if data.get("stop_hook_active"):
        return
    m = mission_for(data)
    status = m.mission().get("status") if m.exists() else None
    if status in ("active", "done", "stopped") and at_least("standard"):
        gone = snapshot.lost_text(m)
        # once per loss: after the reminder it is the user's choice, for example to go back to the old version
        if gone and first_stop_since_confirmation(m, " " + ",".join(sorted(snapshot.lost(m)))):
            block(f"aiperf: {gone}. If the user asked for the old version, say so and stop again; this reminder comes once.")
    if status != "active":
        return
    oc = m.open_contracts()
    if not at_least("standard"):
        return
    if not oc and not m.ledger() and first_stop_since_confirmation(m):
        block("aiperf: the user has confirmed the goal and no change has been judged yet. Run `perfctl next`, alone, and carry on from the step "
              "it names. If you are waiting for something only the user can give, say what it is and stop again; this reminder comes once.")
    if oc:
        block(f"aiperf: contract(s) {', '.join(map(str, oc))} are open without a final verdict. "
              "Finish the after-run and call perfctl verdict, or roll back and record a reject, before stopping.")


if __name__ == "__main__":
    main()
    sys.exit(0)
