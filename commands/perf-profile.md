---
description: Profile top down and write the ranked time breakdown for the next iteration.
---

Use the `profiling-triage` agent with the `top-down-profiling` skill. Start with counters and a system timeline, zoom only where the level above points, and write `.perf/breakdowns/NNN.json` (NNN from `perfctl contract next`) with name, regime, share, evidence, effort and, where known, ceiling_fraction. Then run `perfctl rank .perf/breakdowns/NNN.json` and show the top three with their Amdahl ceilings. If less than 90% of time is attributed, say what is unexplained.
