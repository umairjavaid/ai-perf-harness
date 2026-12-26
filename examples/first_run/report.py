#!/usr/bin/env python3
"""Summarise access.log per page and write report.json.

  python3 make_log.py    # once: writes access.log
  python3 report.py      # the program to make faster
"""
import json
import re
from datetime import datetime

LINE = re.compile(r'(\S+) \[(.+?)\] "GET (\S+)" (\d+) (\S+)')


def parse(path):
    rows = []
    with open(path) as f:
        for line in f:
            visitor, when, page, status, millis = LINE.match(line).groups()
            hour = datetime.strptime(when, "%d/%b/%Y:%H:%M:%S").hour
            rows.append((visitor, hour, page, int(status), float(millis)))
    return rows


def visitors(rows):
    """How many different visitors each page had."""
    seen = {}
    for visitor, _, page, _, _ in rows:
        known = seen.setdefault(page, [])
        if visitor not in known:
            known.append(visitor)
    return {page: len(known) for page, known in seen.items()}


def latency(rows):
    """Median, 95th and 99th percentile of each page's response time in milliseconds."""
    result = {}
    for page in sorted({row[2] for row in rows}):
        result[page] = {}
        for percent in (50, 95, 99):
            times = sorted(row[4] for row in rows if row[2] == page)
            result[page][f"p{percent}"] = times[len(times) * percent // 100]
    return result


def busiest_hour(rows):
    counts = [0] * 24
    for row in rows:
        counts[row[1]] += 1
    return counts.index(max(counts))


def main():
    rows = parse("access.log")
    report = {"requests": len(rows), "errors": sum(row[3] >= 500 for row in rows), "busiest_hour": busiest_hour(rows),
              "visitors": visitors(rows), "latency_ms": latency(rows)}
    with open("report.json", "w") as f:
        json.dump(report, f, indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
