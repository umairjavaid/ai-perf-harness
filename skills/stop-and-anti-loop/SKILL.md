---
name: stop-and-anti-loop
description: The seven stop rules (target met, speed of light, diminishing returns, budget spent, ideas exhausted, guard conflict, void loop) and anti-loop rules (ratchet, tried-change ledger, oscillation block, attempt limit, mission budget). Use after every verdict and when deciding to continue, stop or escalate.
---

# Stopping and convergence

The baseline can only improve and rejected ideas are never retried in the same context, so every iteration either makes progress or uses up a finite supply of attempts. Run `perfctl stop-check` after every verdict (`--exit-code` exits 3 when the mission should stop).

## Stop rules (any one ends the mission)

| Rule | Fires when | Outcome |
| --- | --- | --- |
| Target met | The SLO holds across repeated runs: the baseline median meets it and `target_confirmations` (default 1) more fresh capture(s) of the baseline recipe (not the run that set it), recorded with `perfctl confirm --run`, meet it too | Done |
| Speed of light | Dominant cost within ~10% of its hardware ceiling | Done; further gains need different hardware or algorithm |
| Diminishing returns | Largest remaining ceiling below threshold (3%), or last three accepted fixes each gained less | Done |
| Budget spent | Iterations, wall-clock or GPU-hours cap reached | Stop and report the remaining gap |
| Ideas exhausted | A bottleneck had its attempt limit (3 rejects) or the division has no proposals | Escalate that bottleneck; continue with the next |
| Guard conflict | The only fixes that would meet the target break a guard | Escalate with the trade-off spelled out |
| Void loop | One iteration was voided `max_voids_per_iteration` times (default 2): runs that cannot be judged keep coming | Stop and show the user the void reasons; fix the recipe or machine state before measuring again |

GPU-hours are counted from every guarded capture, including voided, repeated and unjudged runs, so a failing measurement setup cannot spend the budget unseen.

Record a guard conflict or exhausted division with `perfctl escalate --type guard_conflict --note "..."`.

## Anti-loop rules

- **Ratchet**: the baseline only moves to a better, verified state (`perfctl` enforces).
- **Tried-change ledger**: a rejected change returns only if the environment really changed. The context is the machine facts read by `perfctl inventory` (GPU, driver, CUDA, kernel), the baseline recipe hash, and the workload facts in `.perf/workload.json` (model, engine, framework). Typing a new driver version into a file does not reopen a rejected idea.
- **Oscillation block**: a change that undoes an accepted one is refused unless the context changed (`change.reverts`).
- **Attempt limit per bottleneck**: default 3 rejects, then parked.
- **Mission budget**: the optimization's own cost is tracked from iteration 1 (`gpu_hours` in run captures).

## Ending a mission

Set `mission.status` to `done` or `stopped`, then hand the ledger to Explainer & Report. If the target was missed, list the options that need a human decision: more hardware, lower precision, a smaller model, or a relaxed SLO.
