---
description: The one front door. Say what you want in your own words - make this faster, cheaper, deploy this model, why did this fail - and the harness picks the path, keeps the record and runs it safely.
argument-hint: "[goal in your own words]"
---

# /perf

Goal from the user: $ARGUMENTS

**Do this work as you would without AIPERF.** Its code writes down every command, number and version by itself, and compares the original with your version when your turn ends. There is nothing to open, save or confirm.

Yours to use when you want: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" scenario` lists guides to causes and fixes, `... scenario <id>` prints one, and each names an agent that knows the field. Values in them are places to start; a measurement here decides.

Needs the user's yes: load on a system that serves live users, sudo, drivers, reboots, changes to a live system, and what cannot be undone. Run model servers, training and other heavy jobs with `... perfctl.py guard --memory-gb N --device gpu|cpu -- <command>`, never in the background.

Another kind of work has its own file in `${CLAUDE_PLUGIN_ROOT}/commands/`: several GPUs or nodes or "use the full team" `perf-mission.md`, a failure to explain `perf-incident.md`, an estimate only `perf-estimate.md`, a model to serve `perf-deploy.md`, a check for regressions `perf-regression.md`.
