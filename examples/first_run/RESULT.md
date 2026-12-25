# Result of one real run

`demo.py`, run on 2026-12-25 on a cloud machine: 4 cores of an Intel Xeon at 2.30 GHz, 15 GB of memory, no GPU, Python 3.12, PyTorch 2.15.0 (CPU build). The program and the timings are real. The changes were written beforehand; no model was involved. Where the report says "as Claude stated", the script stated it.

**Checked without AIPERF:** the original and the final version were then run 8 times each, in turn, by a separate small script. Medians: 7.05 s (6.54 to 8.17) and 1.88 s (1.61 to 2.33), 3.9 times faster. All 16 runs wrote the same bytes.

What limited the program, by timing its parts:

| Version | Generating | Starting Python and PyTorch | Loading |
| --- | --- | --- | --- |
| original | 5.63 s | 1.39 s | 0.03 s |
| with keys and values kept | 2.24 s | 1.66 s | 0.04 s |
| and prompts in one batch | 0.48 s | 1.47 s | 0.03 s |

Generating did the same work again for every character: the whole text so far went through the model each time. In the end most of the time is importing PyTorch, which this program cannot change.

**Repeated:** three more complete runs the same day made the same decisions on the first three changes. They kept the fourth, which this run dropped: its gain is close to the smallest that counts. They ended 4.1 to 5.3 times faster than the original.

Below is the report as `perfctl` wrote it.

---

## generate the same texts faster

### Result

- **wall_seconds**: 7.454 s before, 1.917 s after (+74.3% better; run-to-run noise 5.2% before, 5.0% after).
- **Target**: 3.727 s (lower is better): met.
- **Closing comparison**: the original and the final version ran once more in turn: 8.376 s and 2.091 s, 4.01 times better.
- **What is left**: start-up 77%; generate 25%; load 2%
- **Status**: done.
- **Cost of the work**: 4 iteration(s), 0.00 GPU-hours.

### Every version

#### 1. only look at the last 64 characters, so each step has less to compute

- Decision: dropped, the best version was put back: the result is not the same any more: output_match: the bytes differ
- Measured before the change: generate 5.625 s (75%)
- Before: 7.454 s (5 runs, 6.899 to 7.756). After: 6.234 s (3 runs, 6.151 to 6.435). +16.4%
- Check output_match: the bytes differ (BROKEN)
- Work still done, as Claude stated: continues all eight prompts by 120 characters
- Files: generate.py. `perfctl use 1` puts this version in place

#### 2. keep the keys and values of earlier characters, so each step computes only the new one

- Decision: kept: clearly faster than the best version so far
- Measured before the change: generate 5.625 s (75%)
- Before: 7.454 s (5 runs, 6.899 to 7.756). After: 3.723 s (3 runs, 3.441 to 3.742). +50.0%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: continues all eight prompts by 120 characters
- Files: generate.py. `perfctl use 2` puts this version in place

#### 3. run prompts of one length as one batch, so eight prompts share each step

- Decision: kept: clearly faster than the best version so far
- Measured before the change: generate 2.24 s (60%)
- Before: 3.723 s (3 runs, 3.441 to 3.742). After: 1.917 s (5 runs, 1.805 to 2.48). +48.5%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: continues all eight prompts by 120 characters
- Files: generate.py. `perfctl use 3` puts this version in place

#### 4. compute all six heads with one matrix and PyTorch's own attention, so each step makes fewer calls

- Decision: dropped, the best version was put back: not shown to be faster by 5.0% or more: the gain per round lies between -2.2% and 16.3% over 12 rounds in turn
- Measured before the change: generate 0.4788 s (25%)
- Before: 1.957 s (12 runs, 1.84 to 2.247). After: 1.751 s (12 runs, 1.634 to 2.355). +10.5%
- Check output_match: identical bytes (held)
- Work still done, as Claude stated: continues all eight prompts by 120 characters
- Files: generate.py. `perfctl use 4` puts this version in place

### Attempts in a scratch copy

- start PyTorch without looking for extra device backends: start-up 77% to 88% of the time, not faster

### Where the numbers come from

Every number above is read from `.perf/ledger.jsonl`, `.perf/verdicts/` and `.perf/baseline.json`, which only `perfctl` writes. Each version ran with the identical recipe under the resource guard.
