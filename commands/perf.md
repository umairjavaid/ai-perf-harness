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

`perfctl init --title "<short goal>"` chooses the mode from the inventory and prints it (`--mode quick` or `--mode full` overrides).

- **Quick** (one GPU or none, one node: a laptop or a single workstation). Three agent calls per iteration instead of eight: `diagnosis` profiles, confirms the cause and proposes in one call; `optimization-planner` writes the contract; `verification` judges. The first iterations come from `perfctl checklist` (the quick wins), one contract each. If a fix is rejected, `perfctl next` raises the effort for that bottleneck on its own.
- **Full** (several GPUs or nodes). The whole team: `/perf-mission`.

Both modes follow `/perf-mission` for the steps and obey the same gates: confirmed SLO, inventory, preflight, the resource guard, one change per contract, verdict by `perfctl verdict`, stop rules.

## 4. Intake in one question

Call `intake` once. If the goal already states a metric and a number ("p95 under 2 s", "40% faster"), it drafts `.perf/mission.json` without asking. Otherwise it proposes the target, the guards and the budget in one plain sentence. Show that sentence and ask the user to confirm by running:

```
! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" confirm-slo --by <name>
```

You cannot run this for them.

## 5. Run and report

Follow `perfctl next` step by step until it says `close`. Post one short line per iteration: bottleneck, change, verdict, gain, remaining gap. At the end run `perfctl report` and give the user the summary from `explainer-report` plus the path of `.perf/reports/report.md`.

Never skip the machine check, the inventory, preflight or verification, and never run a heavy job outside `perfctl capture` or `perfctl guard`.
