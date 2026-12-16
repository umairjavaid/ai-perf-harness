---
description: Route the work order to the owning division, collect at most three ranked fixes, and write the experiment contract for one change.
---

1. Read the latest `.perf/work-orders/NNN.json` and call the owning division's `lead-*` agent to route it.
2. Run the specialists it names (in parallel when independent); each writes `.perf/proposals/NNN-<agent>.json`.
3. Call the lead again to merge into `.perf/proposals/NNN-lead.json`.
4. Use the `optimization-planner` agent with the `experiment-contract` skill to write `.perf/contracts/NNN.json` for the single best change.
5. Run `perfctl contract check .perf/contracts/NNN.json` and fix any refusal (tried-change ledger, oscillation, attempt limit, missing fields).
6. Show the user the contract in five lines: change, hypothesis, predicted gain, guards, rollback.
