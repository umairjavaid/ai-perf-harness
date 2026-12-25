# Result of one real run

`demo.py`, run on 2026-12-25 on a cloud machine: 4 cores of an Intel Xeon at 2.30 GHz, no GPU, Python 3.13. The program and the timings are real. The waste in the program was put there on purpose and the changes were written beforehand; no model was involved. Where the report says "as Claude stated", the script stated it.

**Checked without AIPERF:** the original and the final version were then run 8 times each, in turn, by a separate small script. Medians: 3.11 s (2.99 to 3.38) and 0.15 s (0.15 to 0.16), about 20 times faster. All 16 runs wrote the same bytes.

**Repeated:** five more complete runs the same day, one of them on Python 3.9, made the same five decisions. They ended 16 to 23 times faster than the original.

A gain this large comes from the planted waste. It says nothing about your program.

Below is the report as `perfctl` wrote it.

---

## write the same report faster

### Result

- **wall_seconds**: 2.992 s before, 0.1535 s after (+94.9% better; run-to-run noise 1.0% before, 0.2% after).
- **Target**: 1.496 s (lower is better): met.
- **Closing comparison**: the original and the final version ran once more in turn: 3.029 s and 0.1579 s, 19.18 times better.
- **What is left**: parse 57% (the script has no further change prepared); visitors 14% (the script has no further change prepared); start-up 11% (the script has no further change prepared); latency 10% (the script has no further change prepared); rest 6% (the script has no further change prepared)
- **Status**: done.
- **Cost of the work**: 5 iteration(s), 0.00 GPU-hours.

### Every version

#### 1. keep each page's visitors in a set, so a lookup does not walk through a list

- Decision: kept: clearly faster than the best version so far
- Measured before the change: visitors 2.241 s (75%)
- Before: 2.992 s (3 runs, 2.972 to 3.024). After: 0.8229 s (4 runs, 0.8095 to 0.9149). +72.5%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 1` puts this version in place

#### 2. take the percentiles from every tenth request, so there is less to sort

- Decision: dropped, the best version was put back: the result is not the same any more: output_match: the bytes differ
- Measured before the change: latency 0.3035 s (37%)
- Before: 0.8229 s (4 runs, 0.8095 to 0.9149). After: 0.5751 s (3 runs, 0.57 to 0.702). +30.1%
- Check output_match: the bytes differ (BROKEN)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 2` puts this version in place

#### 3. group the response times by page once and sort each group once

- Decision: kept: clearly faster than the best version so far
- Measured before the change: latency 0.3035 s (37%)
- Before: 0.8229 s (4 runs, 0.8095 to 0.9149). After: 0.5443 s (3 runs, 0.5318 to 0.5466). +33.9%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 3` puts this version in place

#### 4. cut the hour out of the time stamp instead of parsing the whole date

- Decision: kept: clearly faster than the best version so far
- Measured before the change: parse 0.4673 s (86%)
- Before: 0.5443 s (3 runs, 0.5318 to 0.5466). After: 0.1535 s (3 runs, 0.152 to 0.1537). +71.8%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 4` puts this version in place

#### 5. read the file in one go instead of line by line

- Decision: dropped, the best version was put back: slower than the best version so far
- Measured before the change: parse 0.0868 s (57%)
- Before: 0.1535 s (3 runs, 0.152 to 0.1537). After: 0.1632 s (3 runs, 0.1631 to 0.1658). -6.3%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 5` puts this version in place

### Where the numbers come from

Every number above is read from `.perf/ledger.jsonl`, `.perf/verdicts/` and `.perf/baseline.json`, which only `perfctl` writes. Each version ran with the identical recipe under the resource guard. `perfctl reproduce N` shows what experiment N ran on and how to run it again.
