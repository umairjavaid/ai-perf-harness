---
description: The one front door. Say what you want in your own words - make this faster, cheaper, deploy this model, why did this fail - and the harness checks the machine, picks the right path and runs it safely.
argument-hint: "[goal in your own words]"
---

# /perf

Goal from the user: $ARGUMENTS

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

| The user wants | Path |
| --- | --- |
| Something faster, leaner or cheaper on one machine | the light route below |
| The same over several GPUs or nodes, or "use the full team" | `/perf-mission` (several GPUs or nodes), `/perf-team` (one machine) |
| A failure explained (hang, OOM, NaN, crash, XID) | `/perf-incident` |
| A size, cost or hardware estimate, nothing run | `/perf-estimate` |
| A model served and nothing is serving yet | `/perf-deploy`, then come back here to tune |
| A check that nothing got slower | `/perf-regression` |

If `.perf/mission.json` exists and its mission is not done or stopped, run `perfctl next` and go on from there.

## The light route

**The aim is the fastest version with the same answer.** Work exactly as you would without this harness, with everything you know. perfctl adds a fair timing, the same-answer check and a second pass over what is still slow. You need no agent and no other harness file.

1. **Start.** Read the program, then open the mission in one command:
   `perfctl start "<goal>" --run "<command>" --output <result file> --keep "<work that must stay>"`
   `--output -` when the answer is what it prints. `--keep` names what the program must go on doing, from the user's words and its own description; repeat it for more. perfctl times the whole command; for another number (p95, tokens/s) let a script in `.perf/bench/` print it and add `--metric`. `perfctl start --help` has examples. Use a real workload that runs for seconds, not milliseconds. `--target` or `--ratio` if the user named a number.
2. **Confirm, once.** Tell the user the route line `start` printed, then the goal and what must hold in one sentence and give them the `confirm-slo` line that `start` printed. Never run it, alone or in a chain: only they can. Read the code meanwhile, then go on to step 3.
3. **`perfctl measure`**, in a call of its own, times the original; do not run it yourself before that. It says so if the goal is not confirmed yet. If the answer holds a value that changes each run, it tells you how to leave out only that. It runs the program three to five times: give the Bash call a long timeout (600000 ms) here and for `check` and `close`.
4. **Improve, with a measured reason each time.** Time the parts first: a scratch copy with timers that prints `<part>=<seconds>` lines, run as `perfctl time -- <command>` (`perfctl where` profiles Python). Take the largest, fix it, and time again, with the steps your change added. You choose the ideas, their number and their order; several changes at once are fine. Quick timings and scratch copies are free. `perfctl check "<what you changed and why it helps>" --part "<part>" --less none` records it all and keeps the version if it is faster with the same answer; otherwise the best version is put back and `perfctl use <N>` brings yours back for a repair. After an error your files stay as they are. `--less none` says that nothing the program did is skipped, shortened, sampled or taken from an earlier run. Speeding up the same work is the job, preparation included: the work stays, its method may change. Doing less of it needs the user's yes. A build for this machine's own CPU is fine when the program runs where it is built, as long as the answer stays the same; if it is shipped elsewhere, ask.
5. **When you would stop, look once more.** Time every part of the best version with `perfctl time`, inside its container if it has one, and run `perfctl left "<part>" ...`; the parts must add up to the total. It shows which parts are open and the known situations to look up (`perfctl scenario <id>`). Take the largest, try it, repair it if it errors, list again. An attempt that failed in a scratch copy is recorded with `perfctl time --tried "<what and why>" --part "<part>" -- <command>`. One run does not show that a gain is lost in noise: `check` decides.
6. **`perfctl close`** when `next` says so: every part of a tenth or more was tried or has a measured reason to stay. It compares the original and the best version once more and finishes `.perf/reports/report.md`, which holds every version. Tell the user what changed, before and after, and what is left. The gain you claim is the one `close` printed, not one you timed yourself.

If two fixes for a measured part did nothing, `perfctl stuck` names the one agent for it, and says when the record calls for the team (`perfctl route`).

If the user is away and something is refused, do what the message says you can do yourself. End with a result, not only a question: what you measured, the cause, and the one command they need to run.

**Safety, always.** Model servers, training and other heavy jobs run only through `perfctl` (`measure`, `check`, `where`, or `perfctl guard --memory-gb N --device gpu|cpu -- <command>`), never in the background. sudo, drivers, reboots and changes to a live system are the user's: give them the command. A GPU that is present but unusable is a stop, not a reason to use the CPU. Ask before anything that changes accuracy or cannot be undone.
