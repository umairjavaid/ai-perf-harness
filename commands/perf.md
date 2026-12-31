---
description: The one front door. Say what you want in your own words - make this faster, cheaper, deploy this model, why did this fail - and the harness picks the path, keeps the record and runs it safely.
argument-hint: "[goal in your own words]"
---

# /perf

Goal from the user: $ARGUMENTS

AIPERF's code writes down every command, number and version by itself, and compares the original with your version when your turn ends. There is nothing to open, save or confirm. It also quotes the reasons that you write before a change, and marks what is missing. So work, and say it in plain words as you go:

- **Before the first change**: measure the useful share of the time (goodput) with the waiting and overhead beside it, on a GPU from a profiler's trace (`... perfctl.py goodput <trace.json or nsys .sqlite>`) and again at the end, and a split that shows the bottleneck. Look at every layer: GPU, CPU, memory, storage, network, libraries, algorithm, scheduling. Name those that you did not look at.
- **Before each change**: the part it goes after and how large that is, why it comes before the others, what stays for later. Software before more hardware, with the effect on cost where a price is known.
- **Throughout**: keep small gains and add them up. Look up a current source when a decision depends on a version of hardware or a library. Take back what did not help.
- **At the end of your answer**, one line each: `goodput:`, `layers:`, `sources:`, `next:` (what is left and why you stop). What does not apply or could not be measured gets its reason there.

Yours to use when you want: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" scenario` lists guides to causes and fixes, `... scenario <id>` prints one, and each names an agent that knows the field. Values in them are places to start; a measurement here decides.

Needs the user's yes: load on a system that serves live users, sudo, drivers, reboots, changes to a live system, and what cannot be undone. Run model servers, training and other heavy jobs with `... perfctl.py guard --memory-gb N --device cpu -- <command>` (or `--device gpu --vram-gb M` for GPU jobs), never in the background.

Another kind of work has its own file in `${CLAUDE_PLUGIN_ROOT}/commands/`: several GPUs or nodes or "use the full team" `perf-mission.md`, a failure to explain `perf-incident.md`, an estimate only `perf-estimate.md`, a model to serve `perf-deploy.md`, a check for regressions `perf-regression.md`.
