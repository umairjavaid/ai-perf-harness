---
description: The one front door. Say what you want in your own words - make this faster, cheaper, deploy this model, why did this fail - and the harness checks the machine, picks the right path and runs it safely.
argument-hint: "[goal in your own words]"
---

# /perf

Goal from the user: $ARGUMENTS

Below, `perfctl` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`. Before the first step, read the harness rules in `${CLAUDE_PLUGIN_ROOT}/rules/aiperf/` (`method-loop.md`, `orchestration.md`, `handoffs.md`, `permissions.md`, `safety.md`, `measurement-hygiene.md`) unless they are already in your context: a plugin install does not load them by itself.

## 1. Check the machine (always, before anything else)

Run `perfctl doctor`. It prints one line per check with the fix for each failure. If it exits non-zero, show the user the failing lines and their fixes and stop: nothing heavy runs on a machine that failed the check. Show warnings in one short list and go on. If it reports missing profilers, run `perfctl tools --install` now (user space, no sudo), before any baseline: every iteration needs a profile. Show the user the root-only profiler steps it lists (GPU counter access for ncu, `perf_event_paranoid`) as optional commands they may run; never run them.

## 2. Pick the path

Decide from the goal and what `perfctl doctor` and `perfctl roster --applicable` show. Tell the user in one line which path you picked and why.

| The user wants | Path |
| --- | --- |
| A failure explained (hang, OOM, NaN, crash, XID) | `/perf-incident` |
| A size, cost or hardware estimate, nothing run | `/perf-estimate` |
| A model served and nothing is serving yet | `/perf-deploy`, then come back here to tune |
| A check that nothing got slower | `/perf-regression` |
| Something faster, cheaper or more efficient | a mission (below) |

## 3. A mission: quick or full

If `.perf/mission.json` exists, run `perfctl next` and continue from the step it names; if it says the mission is done or stopped, start a new one. To start, `perfctl init --title "<short goal>"` studies the machine, chooses the mode and prints it (`--mode quick|full` overrides).

- **Quick** (one GPU or none, one machine): section 5. You do not need `/perf-mission`.
- **Full** (several GPUs or nodes): follow `/perf-mission` instead of section 5.

Both obey the same gates: confirmed goal, inventory, preflight, the resource guard, a profile, one change per contract, verdict by `perfctl verdict`, stop rules.

## 4. Agree the goal

Call the agent `aiperf:intake` once. If the goal already states a metric and a number ("p95 under 2 s", "40% faster"), it drafts `.perf/mission.json` without asking. Otherwise it proposes the target, the guards and the budget in one plain sentence. Show that sentence and ask the user to confirm by running:

```
! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" confirm-slo --by <name>
```

You cannot run this for them. While you wait, do what needs no confirmation: call `aiperf:context-inventory` for `.perf/workload.json`, read the code, write the recipe. The user may confirm at any moment and nothing tells you, so **just before you end a turn to wait, run `perfctl next` once more, in a command of its own**. End the turn only if it still says `intake`; otherwise carry on. Never wait in a loop.

## 5. The quick loop

Run `perfctl next` whenever you are unsure: it reads the files and names the step. Give each agent the iteration number and the `.perf/` paths it reads and writes. You run `perfctl` and apply the change; the agents profile, diagnose, plan and judge, and `perfctl verdict` refuses if they did not.

1. **Baseline, profile and diagnosis** (`aiperf:diagnosis`, one call): `perfctl recipe init --kind script` (or `vllm`, `train`, ...) writes `.perf/recipes/main.json`. The benchmark script goes in `.perf/bench/measure.py` (project files stay closed until a contract is open) and prints one JSON line per trial with the goal's metric. `perfctl capture --help` shows a whole recipe. Then **`perfctl measure`** sets the baseline, profiles the run and writes `.perf/breakdowns/NNN.json`. The agent confirms the cause and writes `.perf/work-orders/NNN.json` and `.perf/proposals/NNN-diagnosis.json`. Check the quick wins of `perfctl checklist` against the measured shares.
2. **Plan** (`aiperf:optimization-planner`): writes `.perf/contracts/NNN.json`, one change, with every file it edits in `change.files` and `bottleneck.name` letter for letter from the breakdown. When the benchmark does not print the mechanism metric, use the bottleneck's share of samples: `predicted_after` from 0 to 1. If the change touches a live system or accuracy, or cannot be undone, call `aiperf:guardrails-governance` and ask the user first.
3. **Change**: make the one change yourself. The version before it was copied when the contract was written.
4. **Measure and judge** (`aiperf:verification`, one call): **`perfctl try --judge`** runs before and after in turn, takes the after profile, fills in the mechanism metric and gives the verdict. Run it again on `suspicious` or `void`. A reject puts the files back; do what `undo.also` says and look at `undo.left_alone`. For a change outside the project's files (a server flag, a kernel setting), capture `.perf/runs/NNN-before.json`, change, capture `.perf/runs/NNN-after.json`, then `perfctl verdict`.
5. **Go on or stop**: `perfctl next`. Once the target is met it asks for `perfctl confirm` (one more run) and a last `perfctl measure`. If it reports an effort tier other than `solo`, read "The loop" in `${CLAUDE_PLUGIN_ROOT}/commands/perf-mission.md`. Post one short line per iteration: bottleneck, change, verdict, gain, remaining gap. Never put the old code back to measure it: `perfctl try` swaps versions itself, and `perfctl snapshot reapply` puts back an accepted change that was lost.

Each of these commands does several steps, so do not run the steps one by one. If one is refused, its message names the fix; `perfctl <command> --help` lists the options.

## 6. Report

When `perfctl next` says `close`, run `perfctl close`: it sets the status, keeps the lessons and writes `.perf/reports/report.md`. Give the user the summary from `aiperf:explainer-report` and that path. If the user ends the mission early, `perfctl close --stopped "<reason>"`.

Never skip the machine check, the inventory, preflight, a profile or verification, and never run a heavy job outside `perfctl capture` or `perfctl guard`.
