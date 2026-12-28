---
description: Improve the harness itself from its own failures - find a recurring failure, propose one change, prove it on the evals, and hand it to a human to merge.
argument-hint: "[paths of .perf directories to learn from]"
---

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

Improve the harness the way it improves a workload: one change, measured before and after. Missions to learn from: $ARGUMENTS (default: the current one).

Work in a clone of the harness repository on a new branch. Never edit the installed harness, and never do this while a mission is active: the `pre_edit` hook blocks it.

1. **Collect.** `perfctl failures --also <other .perf> ...`, the list of what sent Claude back most often in `perfctl missions <folders>`, and the failing rows of the benchmark's dev split from a checkout of the separate benchmark repo (umairjavaid/aiperf-bench; follow its README: a result counts only with its mission record, never touch its holdout). If nothing recurs, stop and say so.
2. **Pick one finding.** A false accept comes first, then the highest count. Read the evidence (verdict, contract, work order) for every listed iteration. `may_mean` is a starting guess, not a diagnosis.
3. **State the hypothesis** in one sentence: which part of the harness allowed this, and which number in `perfctl metrics` or `evals/run.py` should move.
4. **If the engine judged wrongly,** add a labelled case to `evals/cases/` that fails today. Take the label from what should have happened, not from what the new code does.
5. **Make one change** on the branch: a skill, a roster prompt (then `python3 scripts/build_agents.py`), or engine code.
6. **Test.** `python3 evals/run.py`, the unit tests and the demo mission. For a prompt or skill change, re-run the benchmark's dev split with every model the benchmark tracks and require its compare step to say `promote`. Drop the change if anything regresses. Run `--write-baseline` only for gaps that are now fixed.
7. **Hand over.** Show the human the finding, the diff, and the numbers before and after. The human merges.

Say plainly what the evals cannot show. They test the engine, not agent reasoning, so a prompt or skill change is unproven until later missions: give the metric to watch and how many judged iterations would settle it.

Needs the human's explicit yes, whatever the evals say: thresholds, guards, permission rules, the live, system and resource gates, preflight, hooks, and relabelling or removing an eval case.
