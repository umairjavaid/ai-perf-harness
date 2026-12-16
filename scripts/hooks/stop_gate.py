#!/usr/bin/env python3
"""Stop: in strict mode, do not end a turn while a contract waits for its verdict."""
import sys

from _common import at_least, block, disabled, mission_for, read_input


def main():
    if disabled():
        return
    data = read_input()
    if data.get("stop_hook_active"):
        return
    m = mission_for(data)
    if not m.exists() or m.mission().get("status") != "active":
        return
    oc = m.open_contracts()
    if oc and at_least("strict"):
        block(f"aiperf (strict): contract(s) {', '.join(map(str, oc))} are open without a final verdict. "
              "Finish the after-run and call perfctl verdict, or roll back and record a reject, before stopping.")


if __name__ == "__main__":
    main()
    sys.exit(0)
