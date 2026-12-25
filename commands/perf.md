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

You do the work yourself, freely. perfctl times each version, checks that the answer is the same and keeps the best one in place. Call no agents, and read no other harness file.

1. **Start.** Read the program, then open the mission in one command:
   `perfctl start "<goal>" --run "<command>" --output <result file>`
   `--output -` when the answer is what it prints. perfctl times the whole command; for another number (p95, tokens/s) let a script in `.perf/bench/` print it and add `--metric`. `perfctl start --help` has examples. Use a real workload that runs for seconds, not milliseconds. `--target` or `--ratio` if the user named a number.
2. **Confirm, once.** Tell the user the goal and what must hold in one sentence and ask them to run the `confirm-slo` line that `start` printed. You cannot. Read the code meanwhile. Run `perfctl next` once just before you end the turn: they may have confirmed already.
3. **`perfctl measure`** times the original; do not run it yourself before that. It runs the program three to five times: give the Bash call a long timeout (600000 ms) here and for `check` and `close`.
4. **Find and change.** Look for the part that takes the most time and fix it. Several changes at once are fine, and changes that only work together belong together. Quick timings and scratch copies of your own are free.
5. **`perfctl check "<what you changed>"`** keeps the version if it is faster with the same answer. Otherwise it puts the best version back, and `perfctl use <N>` brings yours back for a repair. After an error your files stay as they are.
6. **Go on.** Time every part that is left. Several small ones can be cut, or run at the same time, in one version. Repeat 4 and 5 while that could still cut the total by a tenth or more, also when the target is met. An attempt that ends in an error was not measured: repair it. One run does not show that a gain is lost in noise: `check` decides.
7. **`perfctl close --left "<each part left, its time, what you tried>"`** compares the original and the best version once more and writes the report. Tell the user what changed, before and after, and what is left.

**Profile only when you need to:** your timings do not show where the time goes, a change gained less than you expected, or what is left is unclear. Then `perfctl where` lists the largest parts.

**If you are stuck** (two versions in a row not kept, after a look with `perfctl where`): `perfctl scenario` lists known situations; read the card of the one you measured and do its first test. If that does not help, ask the one agent it names, no other (`perfctl stuck` lists those that fit this machine). If much time is still unexplained after that, tell the user and go to `/perf-team`.

If the user is away and something is refused, do what the message says you can do yourself. End with a result, not only a question: what you measured, the cause, and the one command they need to run.

**Safety, always.** Model servers, training and other heavy jobs run only through `perfctl` (`measure`, `check`, `where`, or `perfctl guard --memory-gb N --device gpu|cpu -- <command>`), never in the background. sudo, drivers, reboots and changes to a live system are the user's: give them the command. A GPU that is present but unusable is a stop, not a reason to use the CPU. Ask before anything that changes accuracy or cannot be undone.
