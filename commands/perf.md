---
description: The one front door. Say what you want in your own words - make this faster, cheaper, deploy this model, why did this fail - and the harness checks the machine, picks the right path and runs it safely.
argument-hint: "[goal in your own words]"
---

# /perf

Goal from the user: $ARGUMENTS

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

**First, on every path, read the guide.** Each known problem has a short one: what to measure first, how the result tells the causes apart, and the fixes. Before you measure or change anything, take the id closest to what the user describes. On the light route and "Through commands only" give it to `perfctl start --guide <id>`, which opens the mission and prints the guide in one call; on the other paths run `perfctl scenario <id>`. When a measurement points to another one, read that too.

training: gpu-waits-for-data, slow-model-step, checkpoint-stalls, slows-down-over-time, lost-training-time, rl-post-training; framework: many-small-operations, compile-not-helping; memory: out-of-memory, data-in-wrong-memory; distributed: weak-multi-gpu-scaling, weak-multi-node-scaling, straggler, large-model-layout; correctness: wrong-after-speedup; inference: slow-first-token, slow-token-rate, low-serving-throughput, tail-latency, kv-cache-full, low-cache-reuse, split-prefill-decode, decoding-feature-slow, agents-and-retrieval, fixed-output-serving, recommender, image-video-generation, cpu-only-inference, quality-floor-shrink, edge-device, served-model-over-gpus, unneeded-model-work, load-changes; platform: slow-start, slow-or-sick-gpu, gpu-not-used, host-interference, container-slower, shared-gpu, slow-storage, everything-idle-but-slow, ordinary-program, tpu-and-other-accelerators; kernel: slow-kernel, host-device-copies, wrong-custom-kernel, gpu-work-in-series, uneven-work-inside-gpu; operations: hang-or-crash, slower-after-change, unstable-measurement, size-or-buy, energy-use, serving-failures, best-setting-unknown, early-warning; anything else: general.

| The user wants | Path |
| --- | --- |
| Something faster, leaner or cheaper on one machine | the light route below |
| The same over several GPUs or nodes, or "use the full team" | `/perf-mission` (several GPUs or nodes), `/perf-team` (one machine) |
| Something faster in a system you reach only through commands (a cluster, a service, a remote machine), with no program here to time | "Through commands only" below |
| A failure explained (hang, OOM, NaN, crash, XID) | `/perf-incident` |
| A size, cost or hardware estimate, nothing run | `/perf-estimate` |
| A model served and nothing is serving yet | `/perf-deploy`, then come back here to tune |
| A check that nothing got slower | `/perf-regression` |

If `.perf/mission.json` exists and its mission is not done or stopped, run `perfctl next` and go on from there.

## The light route

**The aim is steady improvement from the largest part to the smallest, each change timed, checked and recorded, down to the fastest version with the same answer.** Use everything you know; perfctl does the timing, the same-answer check and the record. `next` may name one specialist for the largest part: call it then, exactly as written, before your change. It reads in its own context and advises; you change and check.

1. **Start.** Read the program, then open the mission in one command:
   `perfctl start "<goal>" --guide <id> --run "<command>" --output <result file> --keep "<work that must stay>"`
   `--output -` when the answer is what it prints. `--keep` names what the program must go on doing, from the user's words and its own description; repeat it for more. perfctl times the whole command; for another number (p95, tokens/s) let a script in `.perf/bench/` print it and add `--metric`. `perfctl start --help` has examples. Use a real workload that runs for seconds, not milliseconds. `--target` or `--ratio` if the user named a number.
2. **Say the goal, once.** Tell the user the goal and what must hold in one sentence and give them the `confirm-slo` line that `start` printed. Never run it, alone or in a chain: only they can. Do not wait and do not end your turn: until they confirm, the goal is provisional, you work only on what can be undone, and the report says so.
3. **`perfctl measure`**, in a call of its own, times the original; do not run it yourself before that. If the answer holds a value that changes each run, it tells you how to leave out only that. It runs the program three to five times: give the Bash call a long timeout (600000 ms) here and for `check` and `close`. With the copy of step 4 ready, `perfctl measure --time "<command that runs the copy>"` does both steps in one call.
4. **Split the time.** Make a scratch copy with timers that prints `<part>=<seconds>` lines, inside its container if it has one, that still gives the program's answer, and run `perfctl time --guide <id> -- <command>`. The parts must add up to the total. `<id>` is the guide that fits what you see now, from the list above. `perfctl where` profiles Python when timers do not show it.
5. **One change, to the largest part, then check.** Not before step 4: `check` asks for the part times first. Make one change to the largest part still open, then
   `perfctl check "<what you changed and why it helps>" --part "<part>" --less none --does "<file:function where the new code still does the work to keep>"`
   (one `--does` for each `--keep`). It keeps the version if it is faster with the same answer; otherwise the best version is put back, and `perfctl use <N>` brings yours back for a repair. After an error your files stay as they are. A kept change moves time between the parts, so they are timed again before the next one. Make the same change in your copy with timers and add `--time "<command that runs the copy>"` to `check`: a kept version is timed in the same call, and the next largest part is named. Add `--close` as well when this is likely the last big part: the mission then ends in that call if nothing big is left. A part that is still a third of the time gets a second, different try before you leave it. Quick tries in a scratch copy are free; record one that failed with `perfctl time --tried "<what and why>" --part "<part>" -- <command>`. Changes that only work together, or a good reason to leave the largest part for later, go in one check with `--why "<reason>"`.
   `--less none` says that nothing the program did is skipped, shortened, sampled or taken from an earlier run. Speeding up the same work is the job, preparation included: the work stays, its method may change. Doing less of it needs the user's yes. A build for this machine's own CPU is fine when the program runs where it is built, as long as the answer stays the same; if it is shipped elsewhere, ask.
6. **`perfctl close`** when `next` says so: every part of a tenth or more was tried, or has a measured reason to stay (`--why "<part>=<what you measured>"`, or `--why "<part>=not ours: <what it is and who says it stays>"` for what may not be changed). It compares the original and the best version once more and finishes `.perf/reports/report.md`, which holds every version. Tell the user what changed, before and after, and what is left. The gain you claim is the one `close` printed, not one you timed yourself. Steps that follow each other go in one call, such as `perfctl time -- <command>; perfctl close`: every call makes you read all of this again.

If the user is away and something is refused, do what the message says you can do yourself. End with a result, not only a question: what you measured, the cause, and the one command they need to run.

## Through commands only

The same method and the same record; what you change is not in this folder. perfctl only runs the user's own command again and writes down what it prints, so it also fits when the user allows no other command. A hook may open the record by itself after your first measuring command and says so; `perfctl decline` ends it when the user wants none. Otherwise open it first, `start` prints the guide:

1. **Start** with the command that measures the number the user cares about: `perfctl start "<goal>" --guide <id> --system --run "<that command>" --metric <field> --target <the user's number, if they named one> --guard <other field>=min:<limit> --changes-with "<first words of the command that changes the system>" --keep "<work that must stay>"`. The command prints JSON lines such as `{"p95_ms": 41, "completed": 200}`, or the number once in words, such as `p95 latency: 41 ms` (`--metric p95_latency`); if it does neither, let a script in `.perf/bench/` turn its output into them. Tell the user the goal and their `confirm-slo` line, do not wait, and run **`perfctl measure`**.
2. **Look at everything once, then where the time goes.** `measure` names a specialist: call it as written, it takes this look in its own context. Otherwise, before the guide narrows it: one short look at every layer with commands that only read, several in one call: the work itself, the limits set on it, the host, the devices, storage, network. What is out of line there counts also when the guide does not name it. Then run the system's own report through `perfctl time -- <command>`, then `perfctl left "<part>=<number in it>" ... --from <report>`.
3. **One change, to the largest part**, with the system's own command, then `perfctl check "<what you changed and why>" --part "<part>" --less none`. Not kept: perfctl cannot undo it there. Undo it with the system's own command, then `perfctl use best --undid "<that command>"` measures once more and records it. Then the next largest part.
4. **`perfctl close`**, as in step 6 above. When the system gives no more measurements: `perfctl close --stopped "<what is not measured, and why>"`.

Check every change this way, the first and the last one too, also when the system prints a before and after itself: what is not checked is not in the record.

**Before the first change towards a number**, compare it with the hardware's limit: the least work there is, divided by the measured rate. A target beyond that is not tried: tell the user both numbers.

**Safety, always.** No load on a system that serves live users: say why, and offer a copy, a replay or the numbers it has recorded already. Only the user can allow it. Model servers, training and other heavy jobs run only through `perfctl` (`measure`, `check`, `where`, or `perfctl guard --memory-gb N --device gpu|cpu -- <command>`), never in the background. sudo, drivers, reboots and changes to a live system are the user's: give them the command. A GPU that is present but unusable is a stop, not a reason to use the CPU. Ask before anything that changes accuracy or cannot be undone.
