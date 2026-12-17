---
name: verification-verdict
description: Judging a change against its contract with the identical recipe - outcome vs noise, mechanism vs prediction, guards - and recording accept, suspicious or reject through perfctl. Use after every after-run.
---

# Verification and verdicts

Your worst failure is a false accept. Judge against the contract and nothing else.

## Steps

1. Confirm `runs/NNN-before.json` and `runs/NNN-after.json` carry the contract's `recipe.hash`. A different setup voids the run.
2. Confirm both runs captured the mechanism metric and every guard. Missing guard = broken guard.
3. If the change touched numerics (precision, fusion, compile, kernel), get a Correctness & Numerics report and put its pass/fail into a guard (for example `max_abs_err` or `eval_accuracy`).
4. Run:

```bash
perfctl verdict --contract .perf/contracts/NNN.json --before .perf/runs/NNN-before.json --after .perf/runs/NNN-after.json
```

## Verdict logic (implemented in `scripts/aiperf/verdict.py`)

| Outcome beat noise | Mechanism moved as predicted | Guards | Verdict |
| --- | --- | --- | --- |
| any | any | any broken | reject |
| yes | yes | held | accept, baseline ratchets |
| yes | no | held | suspicious: rerun once, then `--rerun`; if it holds, accept flagged `diagnosis_wrong` |
| no | yes | held | reject, `bottleneck_shifted`: go back to profiling |
| no | no | held | reject, `hypothesis_disproved` |

Outcome beat noise means median gain > max(noise_multiple x noise, min_effect_pct). A contract can raise the mission's bar, not lower it. Mechanism moved means it covered at least `mechanism_min_fraction` (default 50%) of the distance from the **measured** before value to `predicted_after`.

The verdict is `void` (nothing learned, nothing rejected) when:

- recipe hashes differ, or a run has too few trials;
- the before run is clearly worse than the baseline on the same recipe: the environment drifted;
- a run's timings differ from what `perfctl capture` logged in `.perf/captures.jsonl`;
- the contract's change, predictions, guards or bar changed after an after run was captured. Open a new iteration.

## After the verdict

- Reject: roll back with the contract's rollback step, confirm the rollback with a quick rerun.
- Accept: the Recorder documents the change beside the setting.
- Always: `perfctl stop-check`.
