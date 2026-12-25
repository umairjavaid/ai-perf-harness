---
name: symptom-tables
description: What to measure first for a symptom, and what the result means. Use when something is slow, costly or failing and the cause is not known.
---

# From symptom to first measurement

`perfctl scenario` lists the known situations across the stack: training, distributed jobs, serving, kernels, memory, storage, containers, hosts, failures and cost. It needs no mission and changes nothing.

1. Read the list and choose the entry closest to what you see. `perfctl scenario <id>` prints its card: the first cheap measurement, how the result separates the causes, the kind of fix, the proof, and the one agent to call if you are stuck.
2. Take that measurement. A card lists candidates. The measurement decides, never the card.
3. Nothing fits, or two entries fit equally: `perfctl scenario general`. It is the method for any problem.

When the measurement contradicts the card, follow the measurement. After every accepted change the largest part is a different one, so choose again.

## Signs in production telemetry (what `/perf-regression` and `/perf-incident` look for)

GPU activity under 50% for a long time; KV cache preemptions that keep coming; p99 above its target for 5 minutes; prefix hit rate down more than 20% from one day to the next; any out-of-memory error; clocks below base under load; XID or ECC errors. These numbers are starting points: replace them with the service's own normal values.
