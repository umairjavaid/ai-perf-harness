#!/usr/bin/env python3
"""A whole light mission on a small Python program, with real timings on this machine and no model call.

  python3 examples/first_run/demo.py [--dir DIR]

What is real: the program, every run, every timing, the answer check and each decision perfctl makes.
What is scripted: the changes in versions/, which Claude would have to find itself, and the confirmation of the goal,
which a person gives in a real mission. For the real thing, see README.md in this folder.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from scripted import arguments, mission  # noqa: E402

CHANGES = [
    ("1_set.py", "keep each page's visitors in a set, so a lookup does not walk through a list", "visitors"),
    ("2_every_tenth.py", "take the percentiles from every tenth request, so there is less to sort", "latency"),
    ("3_group_once.py", "group the response times by page once and sort each group once", "latency"),
    ("4_slice_the_hour.py", "cut the hour out of the time stamp instead of parsing the whole date", "parse"),
    ("5_read_at_once.py", "read the file in one go instead of line by line", "parse"),
]
PARTS = ["parse", "visitors", "latency", "start-up", "rest"]

if __name__ == "__main__":
    mission(HERE, arguments(__doc__), "report.py", ["make_log.py", "report.py"], "make_log.py", "write the same report faster",
            "report.json", "reads every request in access.log", "1", CHANGES, None,
            [*PARTS, *(word for part in PARTS for word in ("--why", f"{part}=the script has no further change prepared"))])
