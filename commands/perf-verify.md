---
description: Capture before and after runs under the contract's identical recipe and record the verdict through perfctl.
argument-hint: "[iteration number, default: the open contract]"
---

Iteration: $ARGUMENTS (default: the open contract from `perfctl status`).

1. `baseline-benchmark` runs `perfctl capture --recipe <recipe> --out .perf/runs/NNN-before.json`; the run must hold the mechanism metric and every guard.
2. The contract's `owner_agent` applies the change in the sandbox. If it is a live change, stop unless an approval file covers it.
3. Capture `.perf/runs/NNN-after.json` with the same `perfctl capture` command. For numeric changes, get `correctness-numerics` guard values.
4. Use the `verification` agent: `perfctl verdict --contract .perf/contracts/NNN.json --before .perf/runs/NNN-before.json --after .perf/runs/NNN-after.json`.
5. On `suspicious`, rerun the after-run once and judge again with `--rerun`. On `reject`, roll back and confirm.
6. Run `perfctl stop-check` and report verdict, gain and which stop rules fired.
