---
description: The small team loop on one machine - contracts, a profile before and after, and separate diagnosis, planning and verification agents. For a problem the light route of /perf did not solve, or when the user asks for the team.
argument-hint: "[goal in your own words]"
disable-model-invocation: true
---

# /perf-team

Goal from the user: $ARGUMENTS

Below, `perfctl` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`. First read `method-loop.md`, `permissions.md` and `safety.md` in `${CLAUDE_PLUGIN_ROOT}/rules/aiperf/`.

Use this route when the user asks for the team, or agrees to it after the light route and one specialist did not help. It costs several times the tokens of `/perf`: tell the user in one line.

A light mission is open: `perfctl mode quick` hands it over with its goal, baseline and record; go to section 2. Otherwise `perfctl init --title "<short goal>" --mode quick`, then section 1. The gates here: confirmed goal, inventory, preflight, the resource guard, a profile, one change per contract, verdict by `perfctl verdict`, stop rules.

## 1. Agree the goal

**Write the two files yourself**, no agent. Read the program first. In `.perf/mission.json` (made by `init`) fill in:

```json
"slo": {"outcome_metric": "seconds", "direction": "lower", "target_ratio_to_baseline": 0.5, "unit": "s"},
"guards": [{"name": "errors", "kind": "max", "limit": 0, "checks_answer": true}]
```

`outcome_metric` is the bare name of the field the benchmark will print. Use `target` for a number the user gave ("p95 under 2 s" is `"target": 2`), or `target_ratio_to_baseline` ("40% faster" is 0.6). Guards are other fields the benchmark prints that must not get worse. **Something must check that the answer is still right, or no change is accepted**: `outputs` in the recipe (the result file, or `-` for what the program prints), or a guard that measures the answer, marked `"checks_answer": true`. Never mark a guard that says nothing about the answer, such as memory. Only the user can go without, with `--no-answer-check "<reason>"` on the command below. In `.perf/workload.json` write what the hardware inventory cannot know: `{"workload": "...", "framework": "...", "engine": null, "nodes": 1}`.

**How to call an agent named here:** the Agent tool with `subagent_type: "aiperf:specialist"` and a prompt that starts with the agent's name (`diagnosis: ...`).

**A goal you cannot turn into a number:** call the agent `intake` once for the goal and `context-inventory` for `.perf/workload.json`.

If the user named no number, propose one. Show the target, the guards and the budget in one plain sentence and ask the user to confirm by running:

```
! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" confirm-slo --by <name>
```

You cannot run this for them. While you wait, do what needs no confirmation: read the code, write the recipe and the benchmark script. The user may confirm at any moment and nothing tells you, so **just before you end a turn to wait, run `perfctl next` once more, in a command of its own**. End the turn only if it still says `intake`; otherwise carry on. Never wait in a loop.

If the user said they are away, do not end on a question alone. When a step is refused, first do what the refusal says you can do yourself. If only the user can unblock it, end with a result: what you measured or read, the likely cause, the change you would make, and the one command they need to run.

## 2. The loop

Run `perfctl next` whenever you are unsure: it reads the files and names the step. Give each agent the iteration number and the `.perf/` paths it reads and writes. You run `perfctl` and apply the change; the agents profile, diagnose, plan and judge, and `perfctl verdict` refuses if they did not.

1. **Baseline, profile and diagnosis** (`diagnosis`, one call): `perfctl recipe init --kind script` (or `vllm`, `train`, ...) writes `.perf/recipes/main.json`. The benchmark script goes in `.perf/bench/measure.py` (project files stay closed until a contract is open) and prints one JSON line per trial with the goal's metric. `perfctl capture --help` shows a whole recipe. Then **`perfctl measure`** sets the baseline, profiles the run and writes `.perf/breakdowns/NNN.json`. The agent confirms the cause and writes `.perf/work-orders/NNN.json` and `.perf/proposals/NNN-diagnosis.json`. Check the quick wins of `perfctl checklist` against the measured shares.
2. **Plan** (`optimization-planner`): writes `.perf/contracts/NNN.json`, one change, with every file it edits in `change.files` and `bottleneck.name` letter for letter from the breakdown. When the benchmark does not print the mechanism metric, set `mechanism_metric.source` to `"profile"` and predict the bottleneck's share of samples after the change, from 0 to 1. If the change touches a live system or accuracy, or cannot be undone, call `guardrails-governance` and ask the user first.
3. **Change**: make the one change yourself. The version before it was copied when the contract was written.
4. **Measure and judge** (`verification`, one call): **`perfctl try --judge`** runs before and after in turn, takes the after profile, fills in the mechanism metric and gives the verdict. Run it again on `suspicious` or `void`. A reject puts the files back; do what `undo.also` says and look at `undo.left_alone`. For a change outside the project's files (a server flag, a kernel setting), capture `.perf/runs/NNN-before.json`, change, capture `.perf/runs/NNN-after.json`, then `perfctl verdict`.
5. **Go on or stop**: `perfctl next`. Once the target is met it asks for `perfctl confirm` (one more run) and a last `perfctl measure`. If it reports an effort tier other than `solo`, read "The loop" in `${CLAUDE_PLUGIN_ROOT}/commands/perf-mission.md`. Post one short line per iteration: bottleneck, change, verdict, gain, remaining gap. Never put the old code back to measure it: `perfctl try` swaps versions itself, and `perfctl snapshot reapply` puts back an accepted change that was lost.

Each of these commands does several steps, so do not run the steps one by one. If one is refused, its message names the fix; `perfctl <command> --help` lists the options.

## 3. Report

When `perfctl next` says `close`, run `perfctl close`: it sets the status, keeps the lessons and writes `.perf/reports/report.md`. Give the user the summary from `explainer-report` and that path. If the user ends the mission early, `perfctl close --stopped "<reason>"`.

Never skip the machine check, the inventory, preflight, a profile or verification, and never run a heavy job outside `perfctl capture` or `perfctl guard`.
