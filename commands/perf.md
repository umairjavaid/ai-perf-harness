---
description: The one front door. Say what you want in your own words - make this faster, cheaper, deploy this model, why did this fail - and the harness picks the path, keeps the record and runs it safely.
argument-hint: "[goal in your own words]"
---

# /perf

Goal from the user: $ARGUMENTS

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

**Work as you see fit; AIPERF's code keeps the record.** It writes down each command, its time and the numbers it prints, and a copy of every version of the program. You open nothing and save nothing. When you end your turn it runs the original and your versions in turn, compares their answers and gives you the result to pass on. In a system reached only through commands it takes the numbers that the system printed before and after each change.

What decides the result is yours:

1. **Measure first**, with the command that shows what the user cares about, on a real workload. In a system, look once at every layer with commands that only read: the work, its limits, the host, the devices, storage, network.
2. **Find where the time goes** before the first change: time the parts, or read the system's own report. Before you aim at a number, compare it with the hardware's limit (the least work there is, divided by the measured rate); a target beyond that is not tried: tell the user both numbers.
3. **One change at a time, the largest part first.** Measure with the same command after each one. What did not help is taken back.
4. **The same work and the same answer.** Making the work faster is the job; skipping, shortening, sampling or storing it needs the user's yes.
5. **When you have measured, read the one guide that fits**: `perfctl scenario` lists them, `perfctl scenario <id>` prints one. It says how to tell the causes apart, which fixes work, and which specialist knows more. Call that agent when the largest part is in its field, or after two changes without a gain.
6. **Say only what was measured**, with its number: what you changed, before and after, what is left. What you did not measure is a guess, and you call it that.

Start now, with a goal as you understand it, said in one sentence. Do not wait for a confirmation: nobody confirmed the goal, and the report says so. The user wants no record: `perfctl decline`.

| Another path | Read this file first |
| --- | --- |
| Several GPUs or nodes, or "use the full team" | `${CLAUDE_PLUGIN_ROOT}/commands/perf-mission.md`; one machine: `perf-team.md` beside it |
| A failure explained (hang, OOM, NaN, crash, XID) | `perf-incident.md` |
| A size, cost or hardware estimate, nothing run | `perf-estimate.md` |
| A model to serve, and nothing serves it yet | `perf-deploy.md` |
| A check that nothing got slower | `perf-regression.md` |
| Each change judged while the work goes on | `perfctl how` |

**Safety, always.** No load on a system that serves live users: say why, and offer a copy, a replay or the numbers it has recorded already. Only the user can allow it. Model servers, training and other heavy jobs run through `perfctl guard --memory-gb N --device gpu|cpu -- <command>`, never in the background. sudo, drivers, reboots and changes to a live system are the user's: give them the command. A GPU that is present but unusable is a stop, not a reason to use the CPU. Ask before anything that changes accuracy or cannot be undone.
