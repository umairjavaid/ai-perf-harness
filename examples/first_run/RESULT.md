# Result of one real run

`demo.py`, run on 2026-12-25 on a cloud machine: 4 cores of an Intel Xeon at 2.30 GHz, no GPU, Python 3.13. The program and the timings are real. The waste in the program was put there on purpose and the changes were written beforehand; no model was involved. Where the report says "as Claude stated", the script stated it.

**Checked without AIPERF:** the original and the final version were then run 8 times each, in turn, by a separate small script. Medians: 5.66 s (5.39 to 6.63) and 0.51 s (0.45 to 0.69), about 11 times faster. All 16 runs wrote the same bytes.

**Repeated:** three more runs the same day on a quiet machine, one of them on Python 3.9, made the same five decisions. A demo that runs beside other heavy work may stop at the last step, because the timings of the parts no longer fit the timing of the whole program. Close other programs and run it again.

A gain this large comes from the planted waste. It says nothing about your program.

Below is the report as `perfctl` wrote it.

---

## write the same report faster

### Result

- **wall_seconds**: 5.568 s before, 0.5249 s after (+90.6% better; run-to-run noise 2.4% before, 9.8% after).
- **Target**: 2.784 s (lower is better): met.
- **Closing comparison**: the original and the final version ran once more in turn: 5.797 s and 0.6338 s, 9.15 times better.
- **What is left**: parse 55% (the script has no further change prepared); visitors 23% (the script has no further change prepared); latency 15% (the script has no further change prepared); rest 7% (the script has no further change prepared); start-up 5% (the script has no further change prepared)
- **Status**: done.
- **Cost of the work**: 5 iteration(s), 0.00 GPU-hours.

### Every version

#### 1. keep each page's visitors in a set, so a lookup does not walk through a list

- Decision: kept: clearly faster than the best version so far
- Measured before the change: visitors 2.567 s (46%)
- Before: 5.568 s (5 runs, 5.396 to 6.468). After: 3.398 s (5 runs, 3.232 to 4.111). +39.0%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 1` puts this version in place

#### 2. take the percentiles from every tenth request, so there is less to sort

- Decision: dropped, the best version was put back: the result is not the same any more: output_match: the bytes differ
- Measured before the change: latency 1.714 s (50%)
- Before: 3.398 s (5 runs, 3.232 to 4.111). After: 1.831 s (5 runs, 1.781 to 2.271). +46.1%
- Check output_match: the bytes differ (BROKEN)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 2` puts this version in place

#### 3. group the response times by page once and sort each group once

- Decision: kept: clearly faster than the best version so far
- Measured before the change: latency 1.714 s (50%)
- Before: 3.398 s (5 runs, 3.232 to 4.111). After: 1.992 s (3 runs, 1.618 to 2.012). +41.4%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 3` puts this version in place

#### 4. cut the hour out of the time stamp instead of parsing the whole date

- Decision: kept: clearly faster than the best version so far
- Measured before the change: parse 1.692 s (85%)
- Before: 1.992 s (3 runs, 1.618 to 2.012). After: 0.5249 s (5 runs, 0.4901 to 0.6605). +73.7%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 4` puts this version in place

#### 5. read the file in one go instead of line by line

- Decision: dropped, the best version was put back: not shown to be faster by 5.0% or more: the gain per round lies between -24.2% and 3.3% over 8 rounds in turn
- Measured before the change: parse 0.2866 s (55%)
- Before: 0.5535 s (8 runs, 0.4431 to 0.6887). After: 0.5829 s (8 runs, 0.4983 to 0.7548). -5.3%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: reads every request in access.log
- Files: report.py. `perfctl use 5` puts this version in place

### Where the numbers come from

Every number above is read from `.perf/ledger.jsonl`, `.perf/verdicts/` and `.perf/baseline.json`, which only `perfctl` writes. Each version ran with the identical recipe under the resource guard. `perfctl reproduce N` shows what experiment N ran on and how to run it again.
