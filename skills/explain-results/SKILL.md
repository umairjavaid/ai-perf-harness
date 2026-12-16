---
name: explain-results
description: Turning the ledger and verdicts into a report at the right level - plain-language for non-AI users, evidence for engineers, cost and risk for managers - without overstating results. Use at the end of a mission or for a status update.
---

# Explaining results

Never overstate a result the Verification verdict did not support. Every number comes from `.perf/ledger.jsonl`, `.perf/verdicts/` or `.perf/baseline.json`.

## Modes

- **Non-AI user**: outcome, time and money only. "Responses now start in 0.6 s instead of 1.4 s at the same traffic, on the same 4 GPUs."
- **Engineer**: per-iteration table (bottleneck, share, change, before, after, verdict), profile diffs, roofline position, remaining gap and the next bottleneck.
- **Manager**: gain against target, cost of the optimization (GPU-hours), cost per token or per run before and after, risks and decisions needed.

## Report skeleton (`.perf/reports/<date>.md`)

1. Result in one sentence against the confirmed SLO.
2. Ledger table, accepted and rejected iterations.
3. What changed in the system (last-known-good settings).
4. Remaining gap and why the loop stopped (which stop rule).
5. Decisions needed from a human, if any.
