---
name: verification-verdict
description: Judging a change against its contract with the identical recipe. Use after every after-run.
disable-model-invocation: true
---

# Verification and verdicts

Your worst failure is a false accept. Judge against the contract and nothing else.

## Steps

When the change is in the project's files and the contract is open, one command does all of it: `perfctl try --judge` runs before and after in turn, takes the after profile, fills in the mechanism metric and records the verdict. On `not decided yet`, run the same command again: it goes on with more rounds. Read its output, check point 3 below, and report. Otherwise:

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

## When the verdict is void

A void run cannot be judged. Besides a recipe mismatch, too few trials, drift and edited captures, a GPU pair is void when a run declared `gpu` was never seen on the GPU (a silent CPU fallback) or when only one of the two runs was thermally throttled. Fix the cause and capture again. Two voids on the same iteration fire the void-loop stop rule: stop and show the user the reasons instead of trying a third time.

## Reusing the baseline as the before run

When the baseline was captured in this boot with the contract's recipe, skip the full before run: capture a short check (two trials) and run `perfctl verdict --before baseline --check-run .perf/runs/NNN-check.json --after ...`. perfctl refuses if the check drifted from the baseline or the machine rebooted; then capture a full before run.

## After the verdict

- Reject: perfctl puts the project's files back to the copy it took when the contract opened (`undo` in the verdict). Files edited since are listed in `undo.left_alone` and not touched. Files that `change.files` does not name are listed in `undo.not_declared` and stay: tell the user, and put one back only if it was part of the change. A copy of whatever was replaced or removed is in `.perf/snapshots/NNN-removed/`. Do the contract's rollback step for everything that is not a project file, rebuild when `undo.rebuild` says so, and confirm with a quick rerun. `perfctl snapshot list|diff|restore --iteration N` does it by hand.
- Never answer a broken `output_match` guard by loosening the recipe: the change altered the result.
- Accept: the Recorder documents the change beside the setting.
- Always: `perfctl stop-check`.
