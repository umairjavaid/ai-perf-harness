# Decisions

Newest first. Each entry: date, decision, why, status. "Proposed" means waiting for the owner. Licensing, public releases, production changes and commercial boundaries are always the owner's call.

## D-044 A GPU that cannot be used stops the jobs that may need it, not every job (in a draft, waiting for the owner, 2026-12-30)

**Class.** Open source core: it is the safety and the reach of one mission.

**Problem.** In the owner's first run in Codex, `nvidia-smi` failed, most likely because Codex's sandbox hid the GPU: the same job passed outside it. AIPERF refused a program that never uses a GPU, also with `--device cpu`. The way out that it printed, `approve-fallback`, failed too, because it needed a mission and `start` had refused to open one. `guard`, the commands of `/perf` and its closing comparison stopped in the same way, and so did a machine with an AMD graphics chip and no ROCm.

**Decision.** perfctl decides it, on every route (`preflight.without_the_gpu`). Beside a GPU that cannot be used:
- **A job whose code names no GPU runs on the CPU, and nobody has to say so.** Read are the command, the project's files that it runs and a compiled program. When the command names no file (`make bench`), the whole project is read. `--device cpu` is still taken, and changes nothing about these checks.
- **It is watched while it runs** (`gpuwatch.py`), because code does not show everything: a library that another library loads, or one chosen at run time. The watch reads, from outside, which libraries the job's processes have loaded and which GPU devices they hold open, and it reads what they print.
- **A run that reaches for a GPU does not count.** It is not stopped halfway, so that no file is left half written. No baseline and no verdict comes from it, the message says what was found, and a person can approve the CPU. After `/perf` the timings of Claude's own runs are no stand-in then, and the report says why.
- **A library that computes on a GPU counts also when it was only loaded to ask for one.** With the GPU out of reach that question is the place where a program quietly takes the CPU, and nobody can tell the two apart from outside. One that only monitors (NVML), and the OpenCL and Vulkan loaders, do not count.
- **Everything else needs a person**, as before: a GPU named in the code, `--device gpu`, a recipe that allows both. `approve-fallback` stays behind the hooks in Claude Code, Codex and Cursor. It now works without a mission. It holds for one mission: the open one, the one that takes over the same work, or the next one when none is open.
- **It is never quiet.** `start`, every run and the report say that a GPU was there, was not measured, why the job ran, and what the watch could see.
- **Without a way to watch** (no `/proc`, or a cluster's nodes) perfctl does not decide alone: somebody states `--device cpu`.

The first version of this decision asked for the statement `--device cpu` every time. The owner asked why the harness cannot decide it. A statement typed by an agent adds little beside the code, and watching the run adds more.

**Alternatives.** Deciding from the code alone would miss what a library does. Stopping the job at the first sign would save time and could leave its files half written. `LD_PRELOAD` or `strace` would see every load, also of a very short process, and would change what is measured or need another tool.

**Cost.** The watch takes at most 1% of one core after its first 10 ms, and looks less often at a process with many mappings. In 70 pairs of runs of 0.36 s with and without it, the median difference was +0.3% (95% interval -1.6% to +3.6%, on a noisy virtual machine): no effect that could be told from the noise. Every version is watched alike. On a machine whose GPU works, or that has none, it is off.

**Trade-offs.** The watch cannot see into a container or another machine, a process that ends within about 50 ms, or a library that is unloaded between two looks. A device that a sandbox hides cannot be seen as opened. The record says so when a run could not be watched. A CPU program that imports `torch`, has "gpu" in its code or uses a library that asks for a GPU by itself needs a person's yes once per mission.

**Status.** Implemented. Tested with simulated machines: a failing `nvidia-smi`, `nouveau`, AMD without ROCm, a working GPU, none, and a stand-in file with the name of a CUDA library. Not tried on a real machine with a broken driver, with real CUDA libraries or in Codex's real sandbox.

## D-043 Codex and Cursor run the light route behind the same gates (in a draft, waiting for the owner, 2026-12-30)

**Class.** Shared interface / integration: another client for the same open engine.

**Problem.** PR 66 brought an installer for Codex and Cursor, written against the code of 2026-12-29. On main it installed one specialist that could not load a role, because the roles had moved. It registered no hooks, so an agent could confirm the goal in the user's name. It promised the light route and sent the agent to the full-team loop. An install that was cut short could be neither repeated nor removed.

**Decision.**
- **One set of rules.** `scripts/clients/pre_client.py` turns an event of either client into Claude Code's and runs `pre_bash.py`, `pre_edit.py` or `pre_other.py` on it. No rule is written twice, and the plugin's hooks stay as they are.
- **Every failure refuses.** Codex lets a call through when a hook ends with anything but 2 or takes too long, so the command line and the script turn both into 2.
- **A pass says nothing.** The check never answers "allow", because Cursor's documentation does not say whether that skips the question to the user.
- **One specialist, not 43 files**, as in Claude Code: it asks perfctl for its role.
- **The skills of the team route are not offered.** They stay in the runtime, where `perfctl skill` prints them.
- **perfctl works without `~/.aiperf`.** Codex lets a command write in the project and `/tmp` only, and `start` and `close` crashed on the shared folder, `close` before its report. Now the mission ends whole, and a note says that other missions will not know of it.
- **The state file is written first**, with what the install is about to write, and each file whole or not at all.

**Trade-offs.** Both clients read a project's hooks only after the user allows them, and the installer cannot see whether that happened. The record that code keeps after `/perf` is not there. Cursor's events are taken from its documentation.

**Status.** Implemented. Codex 0.180.0 tried with a stand-in model that sent a fixed list of commands, also a whole light mission. No session with a real model in either client, and none in Cursor.

## D-042 Every practice of the book comes up when and where a job needs it, and only then (in a draft on top of D-041, 2026-12-30)

**Class.** Open source core: it is how one job is done and explained.

**Problem.** The owner's definition of ready is that the harness uses all the best practices of the book when and where they are needed. A check of PR 50 and D-041 together, with ten whole jobs on stand-ins, found places where the right practice did not come up and others where a wrong one did. A plain CPU program was offered guides about GPUs and stragglers. A vLLM service was not taken for a service, so slow requests were not looked for. The footer of the GPU profile ("a sample of at most 20 s") was read as the largest part, and a profile with one kernel did not count as a split, so the first change of a GPU program was asked again for a split that it had. An out-of-memory error, a straggler or a compiler message printed after the first split brought no checks of their own. `ncu --set full` was taken for a change of the system. Nsight Compute without the right to read the counters was not explained. Fifteen tips of the appendix were only in guides.

**Decision.**
- **What fits the kind of job.** Guides come only where they can be about the job: none about GPUs for a program that names no GPU or AI library, none about several GPUs for one, none about requests for a program that serves none. On a system reached through commands the program is not here, so only what the words say excludes a guide. The best guide for the part and the best for the user's words come first; the user's words may name a failure or a regression.
- **An ordinary program hears nothing about GPUs**: not in the questions, the report or the list of layers. The 16 steps and the nine practices still get their states.
- **The GPU profile fills `goodput` and `split`**, also with a single kernel, and its own footer is no part.
- **Signs of a field.** An out-of-memory error, a compiler that starts again or a slow rank in the user's words point to memory, compiling or waiting when the name of the part says nothing, and a later output of a tool brings its own field. The words for a service include its engine.
- **Counters that may not be read** are quoted once, with the driver setting that only an administrator changes and that needs the user's yes, and the work goes on without them. The report says that the counters were not read.
- **The machine** also shows a hot GPU, error correction off on a data-centre GPU, inactive NVLink, a small MTU on a fast card and swap in use, each only for the field it belongs to.
- **Every line has a way in.** Thirteen checklist items give fourteen tips of the appendix a way into a job; A.21 (designs that can grow) stays in its guide with the reason. Against the PDF, the list missed one takeaway of chapter 8 (FLOPS of the PyTorch profiler are a formula, not counters), now 8.8, and A.139 (scaling fused into the operation) is no longer left out.

**Trade-offs.** Still found by words: an unusual name of a part, a goal in other words or an engine that is not named brings nothing. The tests check that each line can come up with its own field and sign and stays away without; whether Claude uses what is shown well is not tested.

**Status.** Implemented. Tested by script only: no session with Claude, no GPU, no several GPUs, no Kubernetes.

## D-041 The practices behind the book's key takeaways are checked in every job (in a draft on top of D-040, 2026-12-30)

**Class.** Open source core: it is how one job is done and explained.

**Problem.** The owner asked to read the key takeaways of all 20 chapters again and to enforce the practices in them. Most name a technique for one kind of work, and stay in the guides, because a technique forced on every job is wrong for most. The others say how to work, and come back in chapter after chapter. The steps of D-040 cover the most frequent ones (measure, split, largest first, reason, all layers, software first, small gains, sources). Eight had no check on `/perf`: what limits the part, measuring that part again after the change, a quiet fallback to a slow path, accuracy after lower precision, a clock that waits for the GPU, slow requests and not only the average, the built-in version before an own kernel, and communication and the slowest GPU.

**Decision.**
- **Practices with the states of the steps** (`spec/practices.json`, `aiperf/practices.py`, flag `practices`, on by the owner's request). Code decides which apply. The report and `perfctl steps` show the state. The 16 steps and `steps.jsonl` stay as they are.
- **What to know, never what to do.** No practice names a fix or refuses a step.
- **No new moment to ask.** `limit` comes with the question before the first change, if there is one. At the end a practice that applies and is missing is asked for in the one question of D-040. That question now also comes when only a practice is missing, except for `limit` and `confirmed`.
- **A message about a slower path is told at once**, once each, because everything measured on that path may be about the wrong thing. The list holds messages that tools print, and those about a GPU count only where a GPU is part of the job.

- **Each takeaway on its own line.** The owner tested a first version, which grouped the takeaways, with those of chapter 3, and most were in guides that nobody opens. So all 162 of the chapters and the 180 tips of the appendix stand one by one in `spec/takeaways.json`, each with what brings it into a job; a test fails when one has nothing.
- **One mechanism for the rest, not one rule each.** On GPU and AI jobs, `aiperf/settings.py` reads the machine once and maps the name of the largest part to fields (data, copy, network, kernel, decode and so on). It shows the findings and the checklist items that belong there. An item can need a sign in what was said or printed: bank conflicts come up when a profiler reports them. At most four at a time and three times in a job, with the guides, so there is no new message. What the code already sets is left out.
- **A check is not a change.** Items that alter the machine, the service or the answers say that they need the user's yes. The ninth practice, `checks`, holds what became of each, and is asked for at the end if Claude did not say it.

**Trade-offs.** What applies is found by words, so an unusual name is missed and a common one may match by chance; the report says so. A practice can cost one more answer at the end of a job with lower precision, a service, an own kernel or several GPUs. `timing` sees that a line waits for the GPU, not that it stands in the right place. That the measured part is measured again is shown, and asked for only beside something else, because a second profile costs time.

**Status.** Implemented. Tested by script only: no model session and no GPU. It needs a round with and without the flag before a claim about its use. `AIPERF_FLAG_PRACTICES=off` switches it off.

## D-040 The record is the engineer's proof, and every job goes through the same steps (in the draft, 2026-12-29)

**Class.** Open source core: it is how one job is done, explained and repeated. Loops that run unattended, a protected record and learning across jobs are not part of it and are not built here.

**Problem.** The owner set the purpose: help a performance engineer to work systematically, with proof before and after, the reasons for what was chosen and in which order, and work that can be done again; not to beat Claude Code. A count over 18 stored sessions of D-039, from the record alone, found that the numbers and the repeats held and the explanation was missing. Of 234 steps 166 were silent and 8 false. Claude wrote a reason before a change in 4 of 17 cases, and nearly nobody named what was left.

**Decision.**
- **Sixteen steps, each with a state** (`docs/COMPONENTS.md`, `aiperf/steps.py`): `done`, `stated`, `not_applicable`, `not_measured` or `missing`. Code sets the state from what was printed and done. Words count only when they are specific: fewer than four words, or the same words for two steps, are `missing`. Code never writes a reason.
- **The proof** (`aiperf/proof.py`): the parts with their sizes, as printed before each change; the reason for each change in Claude's own words from before it; where that part stood in the order; what was measured and left. Six responsibilities have a line each: goodput, profile first, all layers, software before hardware with the effect on cost, small gains with their sum, and current sources with their date.
- **At most two questions, and one for each change without a reason.** Before the first change Claude is sent back once for what is missing (useful time, start, split, reason), because it cannot be measured afterwards. At the end of the turn once more, only for what is missing and cannot be had from the record: what was not taken back, why hardware was added, the source for a statement about a version, what is left. Code finds the layers itself, and Claude replies with the missing lines and not with a second full answer. What still does not come is shown as missing.
- **How sure the numbers are** has its own section: which command measured the start and how often, how much the readings differ or that nobody knows, and whether the results stayed the same or that nobody knows.
- **One record for one session** (`aiperf/inrecord.py`). In a trial session the question before the first change sent Claude to `perfctl profile`, which sent it to `perfctl init`: a second record opened with all the old gates, at 7.5 times the tokens of plain Claude Code, and the first stayed empty. So while the record of `/perf` is open, `profile`, `where`, `time` and `measure` work on a plain command; the commands of the other routes say what to do instead; `init` and `start` need `--replace-record`; and the session's record is found from any folder. Help is never refused.
- **The end of a job needs no command from Claude, and nothing after it spoils it.** In the first session on a real program a command that wrote the result file opened a new record, whose nearly empty report replaced the good one, and `perfctl finish` took three tries, because the program was compiled and ran in a subfolder. So a new record opens only when the program itself changes again. Code takes the compile command and the folder from the record and compares by itself. Where it cannot, the numbers that one command printed on the original and on the last version close the record, and the report says that nobody ran them in turn. A target that perfctl set itself is never shown as the goal. Two more programs showed that an empty `.perf` folder in a subfolder hid the open record: only a `.perf` that holds a record counts now, and the session's own open record goes before anything in another folder. A profile that a command of the job wrote to a file is on record when Claude reads it. Versions, paths and yes-or-no flags are neither goal nor target. Lists of images, files or packages are no measurement, and a size gives way to a time that is printed later when the user asked for speed. In a profile that counts what each function calls, the frames around the program are left out. A version with the content of an earlier one takes back what came between. A share that stands only in Claude's reason is `stated`, not `done`.
- **A before or after that no command printed**, about the user's own number, is sent back once and then named beside the result.
- **The book at the right moment.** In the sessions on D-039 no agent was called: nothing names them any more. So code brings up one or two guides near the largest measured part once the time is split, and one specialist after two changes without a gain, once each. It names them as places to look, because names of parts are weak evidence, and records what was shown and used.
- **A GPU program gets one real profile before its first change** (umair, Dec 29 2026: "why does it not forces it to use the profiler"; `aiperf/gpuprofile.py`). Not a second profile after each change, and nothing new for CPU programs, so D-013 stays for them. The first edit is sent back with one command, `perfctl profile --device gpu -- <command>`, which takes a short sample with Nsight Systems or, without it, the PyTorch profiler. It goes through once a profile or a failed try is on record, and after three refusals in any case: a missing tool must not stop the work. Never for systems reached through commands or with live users. Tested with stand-ins, not on a GPU yet.
- **Useful time of a GPU from a profiler** (`perfctl goodput`), never from nvidia-smi, and with the remark that a working GPU proves nothing about what can still be gained.
- **Usable by a program.** `perfctl --json steps`, `step`, `limit`, `next` (with a code for each reason to stop) and `reproduce` ask nothing. `.perf/steps.jsonl` gets one line for each state that changes, and `AIPERF_ON_STEP` in the environment names a program that receives it. `/perf continue` takes an open record over in another session.

**Trade-offs.** The questions cost an answer or two in each job. Which layers were looked at, and whether a change adds hardware, is found by words and marked as a hint. A reason shows what Claude wrote, not that it is true. In a system perfctl has no copy, so somebody has to bring the first state back before the steps are repeated.

**First replay** (33 stored sessions, no model): the record said that nothing was printed where AIPERF had only not recognised it, took latencies and rates for parts, read an example in its own guide as a measurement, took reading commands for changes, and asked at the end in every session. Repaired: it now says what AIPERF recognised, parts have to belong to one whole, tables are read, its own output is taken out of what it reads, and the end is asked for only when something is missing. A second replay found three more: the user's own figure, printed again with the task, stood as the measured start; a time without a share came before a part with 98%; and a guide called through a shell variable was still read. Repaired too: quotations of the user's words are left out, and parts are ranked inside one whole. **First session with a model** (one program, a trial): safe and correct, but an example value in a help text became the goal, and the trials and the checksum that the benchmark printed were not used. Help text holds no measurement now, and both are read.

**First counted sessions** (five programs, commit 3abdea6): every answer right and every record closed, but only one record of five stated the true gain. A build file and a settings file, changed and timed in one command from a subfolder, were filed as what the command had produced; `finish` compared with another command than the one that measured the start; and a result file was named that nothing wrote. Now a settings or build file that was there from the start is part of the program, the numbers of a command that changes and then runs the program belong to the changed version, a command that ends with an error is recorded, the files that CMake makes are no change while its options are one, `finish` asks once when its command never ran on the original, and a start much better than the first run is doubted in the result and the report. The full scoring named more. Rows with 0.3% and 4.75% stood as the largest part, while Claude's own split named half of the time: rows that cover little of the time are no split now, and Claude's words count as stated. The script for repeating had a syntax error: a command that no shell can read is left out by name, and a failing one does not end the script. The question before a change says that nothing ran and where the original is. `finish` took two tries in four sessions: it finds the build by itself, and asks about dropped work in its result. A plan that names a file is the reason for its later change, and compiler output and new files need none. A gain that is more than a third away from Claude's own first and last run is `not_measured`, with both numbers. A comment above a command no longer hides it. **The five sessions played back on 7bb4f78** (no model): three totals fit. In one program `docker images` was taken for the measuring command, so a real gain was called unproven and the original put back. A list or a reading is never the measuring command now, a command that Claude names is used as named, and a comparison that contradicts Claude's own runs by more than a third leaves the new version in place and says that it proves nothing. In another program three changes had no reason in the record, although Claude had written one before each: a `cd` in front of a Python here-document was not followed, so the changed file was not recognised. It is followed now, and a change that no text shows gets the reason that was written before its command, once the changed file is seen. The original of a third program ran in 5 seconds in the comparison and in 9 by hand. The likely cause, not yet proven, is that the guard showed its container three of four cores while the container had a limit of one CPU of its own. Such a container sees every core now and yields to the desktop by its CPU weight; the memory limit stays. In all other cases the report says how many cores the program saw.

**Five sessions with a model on 23d2261**: every answer right, four of five totals fit, 2.2 times the tokens of plain Claude Code (limit 2). The fifth record had no gain, because a number out of a printed file became the goal. A `finish` that failed was the most expensive step: it used a build command that had failed before, ran a build in another folder, or refused a benchmark that prints its time beside the answer. A stand-in session on `examples/pytorch_text` showed one worse fault: "generate.py is slow" made the part `generate` the goal, so its gain stood as the total. All are repaired and tested by script; the next counted sessions decide.

**An independent review of the record** (Dec 29, on 8a884bd, by another model) found 16 faults, most of them ordinary output read as a measurement. Instead of one more exception for each, one rule: a printed number counts as before or after only when the same command, in the same folder, finished and printed the same named metric; otherwise the change is "not measured". A missing number is better than a wrong one. One finding is not taken over: 0.42 under the name `ratio` still backs "42%", because it is the same number.

**Ten model sessions on 8a884bd** (Dec 29): 1.7 times the tokens of plain Claude Code (limit 2), but only 7 of 10 records named the right total, so not passed. Three chose a wrong number, for example the time of the whole call for a benchmark that prints the time of each run. The number is now chosen by what happened, not by its name: one that the same command printed for the original and for a later version. Known limits: when the setting is an argument of the benchmark (`--batch 8`, then `--batch 32`), or the command is started another way (`taskset`, `sudo -u`, another `--seed` or result file), the record says "not measured", because code cannot tell a tuned setting from a smaller test.

**Figures in Claude's words** (umair, Dec 29 2026: "we need to make sure claude does not hallucinate these figures"). Code writes the record; Claude's words stand in it as quotations. The report left it to the reader to find out which figures in them were measured. Now code keeps the numbers that commands printed and those that Claude typed itself, and each quotation says which of its figures a command had printed before and which nothing measured (`aiperf/figures.py`). A figure that Claude works out from two measured ones counts as not measured, since code cannot tell a right calculation from an invented one. Limit: a script of Claude's own that prints an invented number which it does not hold word for word still counts as a command; the report says when the start number or the sizes of parts come from a script written during the job, and the gain of a program is always timed by perfctl itself.

**Status.** Implemented. Tested by script, and by the sessions above, which it did not pass; not tried again since the repair, and not on a GPU. `AIPERF_FLAG_PROOF=off` switches it off.

## D-039 The quiet version: AIPERF records and guards, and says almost nothing (on trial in the draft, 2026-12-29)

**Class.** Open source core, like D-038.

**Problem.** The first comparison with D-038 (one session per situation): a complete record in 7 of 10 sessions, up from 1, at 1.7 times the tokens of plain Claude Code, but fewer good answers than plain (23 of 40 against 33). About half of the wrong decisions came from AIPERF's own texts: a rule of thumb followed instead of measured, a fix not tried because of a general warning, a specialist who came too late. The checker raised ten remarks, eight of them false.

**Decision.**
- Flag `quiet` (on): `/perf` says that code keeps the record, what needs the user's yes and where guides and agents are. No principles, no names of guides, no remarks on numbers, no check of the wording at the end. After a comparison Claude is sent back only when it must learn something: a version that did not hold, a doubt, a missed target. "off" prints `contexts/principles.md` and brings the rest back.
- **One listed agent.** All 43 agents stay and are called through `specialist`: the prompt starts with the agent's name, and `perfctl agent <name>` prints its instructions (`roles/`). The hooks write the call down under the agent's own name, so the evidence for a verdict counts as before. The list of 43 was the largest part of what every request carried. Trade-off: the agent runs on the session's model and with the tools of all agents; that an observing agent changes nothing is its instruction, and on this route a hook refuses its edits.
- Flag `try_inexact` (off, waiting for the owner): a small change of rounding or precision that can be undone may be tried before the user's yes, and stays only with it.
- Only the user's own words switch the record off. Claude read a line about `perfctl decline` as the user's wish in four sessions.
- **Protections.** Where the user or the system says that others use it, or that it serves live users, a command that switches a protection off (ECC, checkpoints, health checks, access control, limits) is refused until the user allows it. It works from a list of words, so an unusual name is missed.
- The record: first and last value in the same number, from the changes' own output where they print it; "target met" by the last value and not the best on the way; help and refused calls are no changes; what the system took back itself is named.
- The checker stays a flag, off, and is no longer recommended.

- What the end of a turn runs again without asking is limited to the changed program itself, or a command that Claude ran on several versions already (ninth review). Everything else is asked for once.

**Status.** Compared with plain Claude Code on 2026-12-29 (commit 0155600, 16 fresh sessions a side, records in aiperf-bench). It did not reach the marks that were fixed before: right decisions 14 and 14, 1.30 times the tokens, a complete record in 18 of 18. No agent was called. So it decides no better than plain, and its record is what it adds. What AIPERF promises from here is the owner's decision; no further version of this kind is built.

Repaired after it, tested by script only: the first line of the report could start in one number and end in another (5 of 15 reports with a number), which also set off the check of Claude's claim wrongly; a network test between machines was not refused where live traffic crosses the network; an answer that named a command was refused. Not repaired: work that was refused is still filed as "nothing was changed".

## D-038 After `/perf` Claude works freely and code keeps the record (on trial in the draft, 2026-12-29)

**Class.** Open source core: it is how one mission is recorded and checked. Loops that run unattended and a protected record are not part of it.

**Problem.** In three rounds of model sessions AIPERF was no better than plain Claude Code and cost up to twice the tokens. In systems reached through commands the record was opened in some sessions, but no change was ever entered: each entry was a step that Claude had to remember, and it cost another run. `/perf`, 45 skills, 43 agents and the other commands added about 7,200 tokens to every request.

**Evidence from others** (read, not repeated here): a check offered as a tool changed nothing, the same check in a hook removed the errors; short guides helped and exhaustive ones did not; unused listings are a large part of the cost.

**Decision.**
- `/perf` opens a mission in mode `trace` before the first command (`aiperf/trace.py`, flag `trace`, on). Hooks write down each command, its time and the numbers it printed, and copy the program whenever it changed. Claude does not start, enter or close anything.
- When the turn ends, code closes the record. **A program:** `perfctl finish` runs the original and the changed versions in turn, compares their answers and leaves a normal light mission. The Stop hook does that itself for a quick program (flag `trace_loop`, on) and hands the result back to Claude, at most three times for one request; a slow or compiled one is asked for once. **A system:** every change gets a verdict from what the system printed before and after it, also when the change command prints both. Nothing is run again, and the report says so. A change without numbers is `void`, with the reason.
- What to measure, the cause and the fix stay with Claude, the guides and the specialists. `/perf` holds six principles instead of steps. The steps are in `perfctl how`, and `perfctl start` still opens a mission of that kind.
- Skills and all commands but `/perf` carry `disable-model-invocation: true`, so no session pays for their list. `perfctl skill <name>` prints one, guides name them, and each agent reads its own with one command. A person can still type every command. `/perf` names the nearest guides (flag `trace_guide`, on).
- **An independent checker** (flag `checker`, off): `verification`, which did not do the work, reads the finished record and the change with `perfctl review` and answers in 150 words. Its answer goes into the report.
- The goal is unconfirmed, and the report says so. Kept as they were: the refusals of load on live systems, of live changes without a yes, of `sudo`, of heavy jobs outside the guard and of writes to the record. The mark that lets this mode skip the step gates lies in `approvals/`, which Claude cannot write.

**Trade-offs.** Numbers read from a system's own output are as good as that output, often one run each. The order of the work and the times of the parts are on record only as far as Claude measured them. The comparison at the end of a turn takes time, up to about five minutes by the estimate. Whether the new code still does all the work is nobody's statement unless Claude runs `finish --less none`.

**Status.** Implemented, tested by script. Not tried with a model: a comparison with plain Claude Code and the design before (0368787) decides whether it stays, and whether the checker does. Switch back with `AIPERF_FLAG_TRACE=off`.

## D-037 The light route goes on with a provisional goal, and code opens and leads the record (in the draft, waiting for the owner, 2026-12-28)

**Problem.** In a second round of nine situations, on D-033's version, the record opened in one of eight sessions on systems reached through commands, and no specialist was called. The hook read JSON lines only, and only from a command that stood alone, while Claude nearly always bundles commands. A list of possible changes that mentioned production made the system count as live, and later benchmarks were refused. On a real program Claude found a large improvement in a trial copy and then ended its turn to wait for the confirmation of the goal.

**Decision.**
- `aiperf/fields.py` reads output as a person would: JSON, sentences, lists of readings, units. The user's own words choose the field: the unit of the target, the percentile, and the number they give for how it is now. Where that leaves a guess, the record stays closed and the reminder comes.
- The hook takes the measuring command out of a line of several. It takes none when the line changes something first (also behind `docker exec`, `ssh` or `timeout`, or with `sed -i`), changes the folder or sets a variable.
- The record opens without a number that shows whether the work is still done. It then says what is missing, and no change is judged until it is there.
- **Provisional goal** (flag `provisional_goal`, on): in the light mode `perfctl measure` goes on without the user's confirmation. The goal is marked in `approvals/mission.json` under `provisional`, which is no confirmation; the end of the turn and the report say that nobody confirmed it. It ends when the goal, guards or budget change, and it never starts after the user took a yes back. Live changes, lower accuracy and less work still need the user. The team routes still wait.
- **What perfctl cannot take back needs the yes** (eighth review). In a project, `check --outside` (a package, a kernel setting) is refused while the goal is provisional. In a system reached only through commands every change is outside: there the work goes on with changes that a command can undo, `check` names a rejected change until `use best --undid "<command>"` measured the system again, and commands on live systems are refused as before. perfctl cannot see whether such a change can really be undone.
- The first measurement of a system names `profiling-triage`, because the goal's words name a symptom and not a cause. A guide that Claude chose names its own agent.
- Only a statement about the system itself makes it live. Real statements are refused as before.

**Status of the choice.** The owner asked for repairs. The provisional goal was chosen by the project's coordinator, not by the owner, and is to be confirmed or dropped before a merge. `AIPERF_FLAG_PROVISIONAL_GOAL=off` brings the wait back.

**Alternatives.** Letting the hook run the benchmark: it would go around the user's permission prompt. Letting the hook confirm the goal: that switch belongs to the user.

## D-033 The record opens itself, live users come first, and a target meets the hardware's limit (accepted, 2026-12-28)

**Problem.** In a round of nine situations on 582c739, seven of eight sessions on systems reached through commands opened no mission, although a hook reminded them; four took "only through this command" to exclude perfctl. One put load on a system that served live users. One tried changes towards a target beyond the hardware. A small program with one change took 6.5 times the tokens of plain Claude Code.

**Decision.**
- After /perf, the hook opens the record itself from the first command that measures a system, when nothing has to be guessed: the user's words name the field, another field says whether the work is still done, and the command neither prints help nor sets something. It runs nothing on the system. The user still confirms the goal. `perfctl decline` ends it until /perf is called again. Where the field is a guess, the reminder with the filled-in command stays. Flag `open_record`, on.
- Without a measurement by perfctl, the last line of the turn gives the system's own first and last numbers, marked as not compared.
- A load generator is refused when the user, the goal or the system's own output says that it serves live users. The refusal offers a copy, a replay or recorded numbers. Words that only tell when it is slow ("under real traffic") or what else uses the hardware lead to a reminder. Only the user can allow it (`perfctl allow-live-load`). This is a safety rule and holds in every hook profile.
- Before the first change towards a number, `next` says how many times faster it asks for, what the parts allow, and asks for the comparison with the measured hardware limit.
- `measure --time` and `check --time --close` join steps, so that a small program needs three calls of perfctl.
- One shared word no longer names a guide. Two of the guide's own words, or a whole phrase, do; otherwise Claude chooses from three.

**Alternatives.** Refusing work without a record: the owner wants the open version to offer one, not to force it. Letting the hook confirm the goal: that switch belongs to the user.

**Trade-off.** The words that say "live" and the names of load generators are lists, so an unusual one is missed, and a benchmark of a system called live is refused although it may be harmless. More parts have no certain guide than before. Not tried with a model yet.

## D-032 perfctl names the specialist for the largest part, and /perf calls it (accepted, 2026-12-28; revises D-013)

**Problem.** In 17 real sessions on the light route no agent and no skill was called, because D-013 left that to Claude and allowed one agent, only when stuck. The owner's words: "no, keep the agents. By lighter I meant use them in an effective way. I want all the skills learned by the book to be effectively used by our harness without wasting so many tokens".

**Decision.**
- When the parts are timed, `next` names one specialist for the largest open part and writes the whole call out. The agent comes from the guide: the one Claude read since the best version is in place, otherwise the one that the part's name clearly points to, otherwise one that Claude picks from three. Claude may read a better guide first, and then that guide's agent is named.
- The agent runs `perfctl brief <agent>`: parts, place, limits, what was tried, the guide, and the form of the answer (cause, proof, change, expected effect, what if not). It reads in its own context with its own skills. The main conversation gets one line and a short answer.
- It advises. A hook refuses its edits of project files on this route; Claude makes the change and perfctl measures it.
- Called again only when the largest part is of another field, or a try since the last call gained nothing: then `diagnosis`, then `research-scout`. A third of the time without a name calls `profiling-triage`. At most three calls a mission.
- None for a part under a fifth of the time, and none for an ordinary program until two tries at a part gained nothing: one Claude solved those.
- Nothing is refused when Claude goes on without the call.
- For a system elsewhere, the hardware of this machine no longer rules an agent out.
- `docs/ROUTES.md` shows the route to every agent and skill, and a test fails when one has none.
- Flag `specialists` is on by the owner's decision, before a comparison (every other flag starts off). `off` leaves the call after two tries and changes nothing else.

**Alternatives.** Let Claude choose: it chose none. Let perfctl start the agent itself: that runs a session without the user's permission prompts (D-028). Refuse `check` until the agent answered: the owner wants the open version to remind, not to force. Load the skills into the main conversation: it is read again at every step.

**Trade-off.** Each call costs the agent's own prompt, its skills and what it reads. The words of a part can point to the wrong guide. Success: on the kinds of problem where the light route failed, sessions with the call solve more than those without it, within twice the tokens of plain Claude Code. Not tried with a model yet.

## D-031 A gain must survive the obvious doubts, and a version holds only Claude's work (accepted, 2026-12-26)

**Problem.** An audit of how AIPERF can fail found gains that were none: work moved out of the timed part, a result stored by the first run and read by the next, an answer written into the code, a side file no longer written, and a machine that became faster between two measurements. Dropping a version also dropped what the user had edited meanwhile. On the team route a cheap fix to a small part could come before the largest one, and three small gains on small parts could end a mission.

**Decision.**
- `check` looks for signs of these and names them. None proves anything, so none rejects a version: it is judged with `--because "<why>"`, and doubt and reason stay in the record, the report and the answer.
- A clear gain counts after one round in turn. When the versions cannot be swapped (a change outside the project) the 20% bar stays, and the answer says what that leaves open.
- `measure --second` compares the answer on a second input. It is offered, not required.
- Hooks note which files Claude's calls wrote and when its shell commands ran. A changed file outside both is taken for the user's: it runs with the version, is named, and stays when the version is dropped. Without hooks every change counts as Claude's.
- The team route ranks by measured share, and effort breaks ties only. This revises the order rule of D-030.
- After the review of D-030: a repeated request to an agent is refused only when that very request was answered, tied by the client's ids, and nothing was measured since. In a light mission on one machine the record never calls for the team.

**Alternatives.** Rejecting on a doubt would drop real gains. Tracing file access of a run needs privileges and a dependency. Asking the user about each foreign edit would stop the work.

**Trade-off.** One more round for each clear gain, and sometimes one more call. A program that stores results in a place its code does not name, or that recognises both inputs, is not caught. An edit the user makes while a command of Claude's runs counts as Claude's; a copy of it is kept. Success: each failure of the audit has a test and a labelled case, and the sessions of the next round answer few doubts without need. Not tried with a model yet.

## D-030 Work counts from its evidence, and an audit guards the gates (accepted, 2026-12-26)

**Problem.** The owner's brief of 2026-12-26 asked that agents, skills, hooks, prioritisation and verification be checked by code on every change. Checked on main at 1419c4f: the verdict counted a request for an agent as its work (F10); a breakdown could reuse the profile of a version that no longer exists; a contract's `bottleneck.share` was never compared with the measured share, although the predicted gain and the ledger use it; a smaller share could go first with no reason; the route was chosen once from the number of GPUs; and nothing in CI failed when a gate was weakened while its tests still passed.

**Decision.** Recorded from Claude Code 2.1.358 with a stand-in model: PostToolUse of the Agent tool fires at launch (`async_launched`), SubagentStop carries the agent's last message, an agent whose model call fails sends no SubagentStop and an empty one sends it without a message. So `pre_agent.py` records requests, `post_agent.py` launches and `subagent.py` starts and finishes, and the verdict counts a role only from a finish with an answer, from aiperf, recorded after the last verdict (in nanoseconds: verdicts now hold `judged_ns`). An empty finish is sent back once. The verdict and the contract hook refuse a stale profile, a claimed share more than 5 points from the measured one, and a smaller share ahead of a clearly larger, profiled, unparked one without `bottleneck.why_not_top`. `perfctl route` advises from the record. `audit/` holds the invariants, their tests and 28 mutants; CI runs both on every pull request and push.

**Alternatives.** PostToolUse alone: it fires before the agent works. Reading the agent's transcript file: its format is not documented. Refusing an out-of-order contract with no way to explain it: a dependency or cheaper evidence is a good reason.

**Trade-off.** A mission open during the update keeps counting old request rows, with a warning. Against a verdict written before this change (no `judged_ns`) the record is read by the whole second, so an agent that finished in that second is asked again. A profile registered in the same second as the last accept counts as fresh. A hand-written profile is judged by its file time, which catches reuse, not a forged time. Skill use cannot be observed by a hook and is not checked. A merge is blocked only once the owner makes the audit's checks required in the branch rules. Success: the audit passes, and each mutant fails it when applied.

## D-029 From the largest part to the smallest, one change per check (accepted, 2026-12-26; revises D-014)

**Problem.** The owner's words: "The purpose of the stack is to not beat claude code but have systematic incremental improvments from biggest to smallest while tracking and checking every change". D-014 left the order to Claude and allowed several changes in one version, so the record often could not say what each change gained. Test sessions also spent many turns on refused calls, and one of 15 opened a scenario card.

**Decision.**
- The method asks for one change to the largest part still open, then a check. `perfctl time` makes the list of parts itself. After a kept version the parts are timed again before the next change (until 2026-12-28 perfctl worked the new shares out from the ones before).
- `check` stores for each version how many parts it changed, whether a larger part was open, and the reason (`--why`). A version that bundles changes or passes over the largest part is judged all the same, and the answer asks for single checks or a reason. The report counts the versions that were one change to the largest part.
- `/perf` lists the ids of the scenario cards and asks for the fitting one before anything is measured, on every path; `time --guide <id>` prints one with the times. Which cards were read in a mission is recorded. (First version: only `start` listed them. In 8 simulated cases no session opened a mission, so none saw a card.) `start --system` opens the same mission for a system that is reached only through commands: `check` times it with the system's own measuring command, part times come from a report of the system that perfctl ran and kept, and undoing a change is Claude's job there. Such a version is kept only from a clear gain (20%) on, because the two versions cannot run in turn.
- `close` names everything that is missing at once and takes reasons with `--why`. `left` still works, and is no longer needed.
- A small last gain, or three versions in a row that were not kept, ends a mission only when no big part is known that was never tried, by the last list there is, and most of the time has a name. A mission that ends anyway names the part that was never tried.
- A change to a part that nobody timed, or whose name is not in the list, is judged, and the record says that the time is not known.
- After a failure audit (same day): part times count as measured only when the timed copy also gave the program's answer; otherwise they are kept as claimed, and an attempt in such a copy does not count as tried. The next timing shows each part's own before and after and names a part that got slower. After two tries at one part that gained nothing, `next` names the guide, or the one specialist that the guide names, once.

- After real sessions (same day, 4 simulated cases, none opened a mission): Claude read the text of `/perf` and then used only the system's own commands. So code takes over the two steps that were skipped. A hook says beside a command's result what the record lacks: the command that opens a mission, or the `check` that a change still needs. `start` and `left` print the nearest guide unasked, chosen by the words of the cards. It reminds and never refuses, in every hook profile. With three real sessions this got a guide opened in all three before any probe, and a mission in none: they took the system's own before and after as enough. So a guide printed without a mission now starts with the command that opens one, and the hook writes each command that perfctl does not see into `.perf/commands.md` with its time and the end of its output, marked as not judged. A trace is left even when Claude never opens a mission. This second step is not yet tested with a model.

- After the first five known apps with a real model (same day): a mission was open before the first change in all five, and no version had a part time on record, one version left out work that `--keep` named, and no mission could be closed. So `check` now asks for two things before it times a version. Without any part time it stops, puts the best version's files into a folder of its own and asks for timers there (`--untimed "<why>"` goes on without). It wants one `--does "<where>"` for each `--keep`, and shows the lines that the version takes out; the words go into the report. It cannot tell whether they are true. Part times printed under `perfctl guard` are recorded too. A new folder that nothing in the program names is scratch and no part of a version. `close` takes a reason for time without a name, and "not ours" for a part that may not be changed. `check` also wants a part name from the list (`--untimed "<why>"` for a new one): under another name a tried part still counted as not tried. This revises the audit's choice to judge any name. In two apps the session stopped with large parts open, once after a long paragraph of general questions, so the next step now names one part and one kind of idea not taken on it yet. That is advice: when a mission may end has not changed.
- The first two sessions with these questions (same day): both took part times before the first change, and one closed its mission with every version timed, checked and largest first. Both used more than four times plain Claude Code's tokens. Two faults of ours showed: after a gain larger than the named part, perfctl worked out wrong shares and named the wrong largest part, so it now asks for new times; and an answer that only repeats the words of `--keep` was accepted, so `--does` has to name a place in the code. A third session closed on the bare claim that the largest part was at its limit; `close` now asks for two numbers or a try, at most twice. A fourth took part times from a copy that still held a rejected change; such times are only claimed now, as far as the command names the copy's files. In a fifth the measured command ran the program five times and the timed copy once, so the largest part was recorded with a fifth of its share; shares are of one run now, and `time` asks when it cannot tell.
- After the round on 13020a1 (2026-12-28, five known apps, one session each): 10 of 12 versions were one change to the largest part, all five missions closed, 4.3 times plain's tokens, and no more speed than before. In one app the worked-out shares named the wrong part for two versions, so nothing is worked out any more: `check` asks for new times once per kept version, which costs a call. In three apps the largest part was given up after one lost try. While it takes a third of the time or more, `next` and `close` now ask for a second, different try, or for two rates; `close` asks at most twice in a mission. A reason whose times are less than half of what perfctl measured for that part is asked about too. Not yet tested with a model.

- After nine simulated systems (2026-12-28, one session each, d954ea7): a mission was opened in 3 and closed in none, and plain Claude Code looked at more layers before its first change and reached the goal in 6 of 9 against 5. So `start --system` asks for one look at every layer before the guide, and a rejected change counts as active until a measurement after `use best --undid` shows the old number again. perfctl cannot see whether anybody undid it when the change made no difference; the record then says that it is Claude's word. The end of a turn tells the user what is on record, in a line that Claude does not write. A command that waits once until a mission is open was written and taken out again: the owner wants users of the open-source version to be free to work without a record.

**Alternatives.** More text in `/perf` was tried and changed little. Refusing commands until a mission is open would stop sound work. Refusing part times without the answer would cost a turn each time; marking them costs one when it matters, at `close`. Refusing a version that breaks the order would cost turns and could block a sound change. Guessing the card from words was rejected before; Claude chooses it.

**Trade-off.** perfctl sees only the parts Claude names, so two changes inside one part look like one. One change at a time needs more checks. Kept from D-014: Claude is free in its ideas, doing less work needs the user's yes, and nothing makes it stop earlier. Not proven yet: 13 sessions follow. Success: 90% of the versions in five known apps are one change to the largest part (or say why not), timed, with the answer checked, at no more than twice plain Claude Code's tokens; and the right card is opened in 7 of 8 cases.

## D-028 Early Access before the comparison is finished (accepted, 2026-12-25)

**Problem.** D-012 held every release until experiments show whether the harness helps. Real users and their workloads are the fastest way to learn that, and what to fix.

**Decision.** The owner wants a controlled Early Access release for the first 10 to 20 engineers now. This replaces D-012 for prereleases (0.x versions marked beta); version 1.0 still waits for the comparison. The conditions: it installs and uninstalls cleanly, the core tests pass, the first optimization can be repeated, limits and unvalidated parts are named, and nothing claims an advantage over plain Claude Code. It is attended only: permission prompts stay on, and no document shows an unattended run. AIPERF collects nothing; feedback is what users write themselves.

**The repository.** It becomes public with its history as it is; the owner did this on 2026-12-26, shortly before the release. The owner chose this twice on 2026-12-25. The first time they were told that the history holds solutions to retired benchmark cases, which was wrong: they belong to ten cases still in use. The second time they knew that, and that a clean public repository was recommended ([DISTRIBUTION.md](DISTRIBUTION.md)). From the release on, those ten cases count as public. Tagging and publishing still need the owner's yes.

**Trade-off.** Early users may find that it costs more than it gives. The documents say so first.

## D-027 What the guard cannot hold is refused, and production is out of scope (accepted, 2026-12-25)

**Problem.** The owner asked to restrict what lacks a guarantee, not only to document it. A job could still leave the guard through Docker's API, `docker` by its full path or a service of its own; several containers each got the whole budget; a detached container stayed after the run; and a person could approve a change to a production cluster.

**Decision.** A job gets no address of the container daemon and of the user's service manager (`DOCKER_HOST` points nowhere, `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS` are left out). Only the guard's own `docker` command knows the real one, so every other way fails with a message that says why. The memory limits of a job's running containers must add up to its budget; Compose services without a limit share what is left. What a job leaves running is stopped with it. Options that lift the limits are refused (`--privileged`, `--cap-add ALL` or `SYS_ADMIN`, `--cgroup-parent`, mounts of the whole disk or of the daemon's socket, cores outside the budget). A job stops at 4,096 processes. `perfctl approve` refuses a change to a cluster or another shared system until the person states `--not-production`.

**Alternatives.** Watching the daemon for new containers sees them only after they started, and cannot tell a stranger's. Taking the socket away for real needs a sandbox, which waits for SAFE-6.

**Trade-off.** Programs that use Docker's API (testcontainers, Docker SDKs) and jobs that need the user's service manager cannot be measured in this release. Containers that need more than an equal share need their own limits. It is still no security boundary: a program that is written to open `/var/run/docker.sock`, resets its CPU cores or uses `at` can do so as the same user. Success: the tests in `tests/test_guard_tree.py`, in CI with systemd and a real Docker daemon.

## D-026 No unattended missions until isolation is demonstrated (accepted, 2026-12-25)

**Problem.** The owner asked to disable unattended execution. The documents only advised against it, and Claude Code starts in `auto` mode by default, in which nobody is asked before a command runs.

**Decision.** The Bash hook refuses every perfctl command that starts a mission or a job when the permission mode is `auto`, `dontAsk` or `bypassPermissions`, or when the client reports a session without a person (`CLAUDE_CODE_SESSION_ATTENDED=0`: `claude -p` and the SDK, in any mode). `default` and `acceptEdits` in a terminal, an editor or the desktop app pass. Looking at a mission, putting files back and closing it stay possible. For a throw-away test machine, the shell that starts Claude Code can set `AIPERF_UNATTENDED=1`; the switch does not count when a settings file names it, because Claude could write that file. The mission then records the session in `.perf/unattended.jsonl` and the report says so.

**Alternatives.** Only documentation: nothing would stop the default mode. Refusing `default` with `--allowedTools` in a terminal: a hook does not see the allow list. The permission mode alone: `claude -p` runs in `default` with nobody there.

**Trade-off.** Most users must press Shift+Tab once before their first mission. This is a policy, not a sandbox: a hook sees only what the client tells it. A client that reports neither value passes, as does a person who allows Bash without questions in their settings, and `CLAUDE_CODE_SESSION_ATTENDED` is not documented by Claude Code (seen in 2.1.358). It ends when SAFE-6 is shown to hold. Success: the labelled cases in `evals/cases/gate-attended.json`.

## D-025 Every experiment says what it ran on and can be run again (accepted, 2026-12-25)

**Problem.** A run held its recipe's hash, but no commit, no versions and no hardware (F12). Nobody could tell later whether a gain came from the change or from another driver, or run it again.

**Decision.** Each run names a file in `.perf/provenance/`. It holds the version, commit and code hash of aiperf, the project's commit and its uncommitted files, Python and the installed packages that matter (asked from the program's own Python, without importing them), OS, CPU, memory, GPUs, driver, CUDA, model and revision, the whole recipe, the benchmark's files and the settings that can change speed. The file's name is the hash of its content, so runs in the same environment share it and an edited one counts for nothing. The verdict names both environments and warns when they differ. `perfctl reproduce N` prints the result, the environment, what is not known, what is different on this machine now, and the commands. With `--to <folder>` it also writes both versions of the project there, with a README.

**No secrets.** Variables that may hold one are stored by name only. Settings with a login in an address are left out. Files such as `.env` and private keys are not copied; the README names them.

**Alternatives.** Everything in each run file would repeat the same text dozens of times. `pip freeze` and a container image say more but take long and fit few programs. Pointing at a commit is not enough, because experiments are rarely committed.

**Limits.** Versions inside a container, a shell script, a compiled program or a remote machine are not read, and the record says so. Data and models are not copied. An experiment from before this change cannot be repeated from its record.

## D-024 One measurement at a time on the same hardware (accepted, 2026-12-25)

**Problem.** Two timings that ran at once made each other slower, and nothing said so (F9). In one case a program took 0.34 s alone, and 0.49 s and 0.75 s when two missions measured together.

**Decision.** `capture`, `time`, `profile` and every command that runs them take a lock before they start a job (`aiperf/window.py`). A CPU measurement takes the whole machine. A GPU or TPU measurement shares the machine with other device measurements and takes its own GPUs, named by numbers in `CUDA_VISIBLE_DEVICES`, or all of them. A cluster or edge target has its own lock. A second measurement waits up to two minutes, says for whom, and is then refused with the name of the holder. Rounds that were already done are kept. The lock is held for one run at a time, so two missions can alternate. Each run records whether it was alone, and how many CPUs other programs kept busy. Above one CPU (or a tenth of a large machine) it warns, and so does the verdict.

**Not serialized.** Measurements on different GPUs, work on a remote target, builds, edits, checks, and `perfctl guard`, which runs servers and downloads.

**Alternatives.** A lock per mission does not see other projects. A lock file with a process number needs cleaning up after a crash; the system drops this lock by itself. Voiding a run because of other load would stop work on every desktop, so it is a warning.

**Limits.** It is an agreement between perfctl commands. Another program is seen only as load, and load on a GPU by another program is not counted. Load cannot tell a container or server that belongs to the measurement from a stranger. There is no lock on Windows; the run says so. The locks are in `/tmp/aiperf-locks`; containers and sandboxes with their own `/tmp` do not see them, unless that folder is shared (`AIPERF_LOCK_DIR` names another one). A job whose perfctl was killed with SIGKILL can go on running without a lock.

## D-023 Nothing is accepted without a check of the answer (accepted, 2026-12-25)

**Problem.** In the team route a recipe without `outputs` got only a warning, so a faster program with a wrong answer could be accepted (F14).

**Decision.** `perfctl verdict` accepts only when the answer was checked in one of two ways: the outputs before and after were compared, or a guard that the user confirmed with `"checks_answer": true` holds. Otherwise the verdict is void, and the same two runs can be judged again once the gap is closed. A person can go without: `perfctl confirm-slo --no-answer-check "<reason>"`. Every verdict and the report then say "not checked", with the name and the reason. Going without never excuses a check that failed. `measure` and `capture-pair` refuse before any time is spent. A change that is not faster can still be rejected.

**Alternatives.** A reject would undo a change that may be right, and would block it from being tried again. Counting every guard as a check would let a memory limit speak for the answer. A waiver in the recipe or contract could be written by an agent.

**Trade-off.** Recipes without `outputs` need one more line or a person's decision. Whether a marked guard really measures the answer is for the user to judge when they confirm the goal. perfctl cannot tell.

**Not changed.** The light route already asks for `--output` or `--guard` at the start. Guards given there without an output are now marked as the check of the answer, so a hand-over to the team keeps working.

## D-021 The guard adopts what a job detaches, and wraps `docker` (accepted, 2026-12-25)

**Problem.** A process that detached from its job left the guard's view: it was not counted, and it outlived the run. A container got its cap only when the recipe's own command was literally `docker run`.

**Decision.** On Linux the guard registers as the reaper of orphans below it (`PR_SET_CHILD_SUBREAPER`), so a detached process becomes its child, counts towards the cap and is ended with the run, two seconds after the main process at the latest. A small `docker` first on the job's PATH rewrites each container start like the recipe's own command; Compose services get their limit through the resolved project file. A start that cannot be capped is refused.

**Alternatives.** A helper process between guard and job would add its start-up to every measured time. Requiring cgroups would shut out machines and containers without a systemd user session. Polling `docker ps` sees a container only after it has started.

**Trade-off.** A job may no longer leave a server running for later, and a `docker run` inside a script takes the time of one Python start longer, before and after alike. Success: the audit's two escapes end with the run and at the cap.

## D-020 A verdict is one step on disk (accepted, 2026-12-25)

**Problem.** A verdict writes its own file, both ledgers and the baseline, and then puts files back. A process killed in between left a verdict that said "accept" without a ledger row, a retry that was refused, and nothing in `perfctl verify`. On the light route a dropped version could stay in the project as if it were the best one. The memory shared by all missions lost entries when two missions wrote at once.

**Decision.** perfctl first writes everything it is about to do to `.perf/intent.json` and records that file's digest in the integrity chain. That record is the moment of decision. After it, the next perfctl command writes what is missing and puts the files into the state the verdict asks for. Before it, nothing has been written and the verdict can simply be asked for again. An intent that was edited, or an old one that was put back, is not carried out. `perfctl verify` now also compares the verdict files, both ledgers and the baseline with each other. The shared memory takes a lock for each change.

**Alternatives.** SQLite for the mission would lose the files that people and agents read. A lock alone does not survive a kill. Undoing instead of finishing would throw away a result that was already decided.

**Trade-off.** Each verdict writes a little more. A mission whose records disagree, for example from the earlier double recording, is refused until a person accepts it with `perfctl verify --accept`. A power cut can still tear the last line of a file; it is reported as damage, and `verify --accept` refuses it until the line is repaired (`docs/RECOVERY.md`).

**Result.** The process was killed after every write of an accepted and a rejected verdict, in both routes, and each time the next command ended with the whole record or none of it. 100 pairs of verdicts at the same moment left 100 records. 8 writers with 100 rounds each lost no memory entry.

## D-019 Slow programs get as many rounds as quick ones, and one command judges at a time (accepted, 2026-12-25)

**Problem.** (1) Rounds past the fifth had to fit in 400 seconds, so a program of more than about 25 seconds got five at most, and the team route always did. In the simulation a true 10% gain at 5% noise was then missed about half the time. (2) Two verdicts at the same moment were both recorded, in 10 of 10 tries.

**Decision.** (1) Every program gets up to 12 rounds, with looks after 3, 5, 8 and 12, in both routes. A call starts no new round that would end after 480 seconds. It says "not decided yet", and the same command goes on where it stopped, as long as the files, the recipe and the build are the same. Rounds that end before a look has decided can never keep a version: another version, `use best`, or a verdict on them records a reject. The three early looks are stricter than in D-016 (half a percent each instead of one). (2) Commands that judge, or that swap the project's files, take one lock per mission. A second one waits ten seconds and is then refused with the name of the first. The system frees the lock when its process ends, also after a kill.

**Alternatives.** Running on in the background would hide a heavy job from the user. A lower cap for slow programs is what failed. Accepting between looks would keep more equal versions.

**Result, simulated (4,000 tries, normal noise).** A true 10% gain at 5% noise is kept in 97% of tries, also on slow programs (47% before). Equal versions are kept in 0.8 to 2.1% at 3 to 12% noise (up to 3.0% before).

**Real hardware.** 15 pairs of identical programs on one laptop, 12 rounds each, judged in both directions: none would have been kept at the 5% minimum at any look. That still allows a true rate of up to about 18%, so the minimum stays at 5%.

**Trade-off.** An unclear result on a slow program takes up to 24 runs. Each call says how many minutes are left at most, and Claude may give the version up. At 8% noise a 10% gain is still missed in about a third of tries.
## D-018 Jobs get an allow list of the environment (accepted, 2026-12-25)

**Problem.** Every job received the whole environment of the user's shell, logins and keys included, and a key in a command or recipe was stored in `.perf/`.

**Decision.** perfctl builds a job's environment from an allow list: paths, compilers, proxies, and the settings of CUDA, NCCL, MPI, Slurm, Hugging Face, PyTorch and the serving engines, minus names that hold a secret. A recipe adds others by name (`pass_env`, or `--pass-env`); the value is never stored. Everything perfctl writes to `.perf/` goes through one cleaner. A recipe or an edit that holds a key is refused. The refusal log is git-ignored, and `perfctl verify` accepts that a clone has none.

**Alternatives.** A deny list of secret names lets every unusual name through. Passing everything and asking the user to clean the shell relies on nobody forgetting.

**Trade-off.** A program that reads its own variable, such as `DATABASE_URL`, needs it named once. Before the first measurement perfctl lists the variables the project's code names and the job does not get, and a failed run names them again. Success: made-up secrets of six kinds are found in no written file and in no job.

## D-017 The status of a mission is perfctl's record (accepted, 2026-12-25)

**Problem.** `mission.json` holds both the goal, which Claude drafts, and the status, which switches the method gate. Setting the status to "done" or removing the file ended the mission, and the gate with it.

**Decision.** perfctl appends each status to `.perf/status.jsonl`, a protected and integrity-tracked file, and the engine reads it there. The field in `mission.json` only shows it. A mission file that is missing while a record exists counts as damaged, so every gate refuses (D-015). The hooks also refuse the usual ways to end or remove a mission, with the command to use instead. The goal stays editable: after a confirmation, a changed goal has to be confirmed again, as before.

**Alternatives.** Protecting `mission.json` as a whole would stop Claude from drafting the goal. Refusing only in the hooks would leave programs Claude wrote as a way around. Moving the status out of `mission.json` would break readers of that field.

**Trade-off.** One more file. Editing the status by hand no longer has an effect; `perfctl close --stopped` does it. Success: the audit's two ways to end a mission are refused, and the same done by a program leaves the gates closed and shows in `perfctl verify`.

## D-016 Rounds in turn are judged by the gain per round (accepted, 2026-12-25)

**Problem.** After alternating rounds the gain still had to exceed twice the spread between single runs. More runs never lower that spread. A real session lost a 9.6% gain that all five rounds showed, and in the simulation a true 10% gain at 5% noise was dropped 7 times in 10.

**Decision.** Rounds are pairs, so the interval of the gain per round (Student's t) must lie above zero. The mean must also exceed the old bar, which now counts up to 5% only: a real session saw two copies of the same code differ by 3.6% on average, in the same direction in all five rounds. The light route looks after 3, 5, 8 and 12 rounds, with a stricter interval because it looks more than once. It fixes the last look before it starts, from the time one round takes. The team routes look once, after five rounds.

**Alternatives.** An interval above zero alone would have kept that same-code pair. Asking for a gain in every round makes more rounds hurt a real gain.

**Result, simulated (1,000 tries).** A true 10% gain at 5% noise is kept in 99% of tries. Equal versions are kept in 0.2 to 1.3% up to 5% noise and in about 2% at 8%.

**Trade-off.** Uneven programs take up to 12 rounds. A gain under 5% on such a program is usually not kept. The 5% rests on two pairs of equal versions and should be set again from more.

## D-015 Gates fail closed, and perfctl judges what it starts (accepted, 2026-12-25)

**Problem.** Claude Code stops a call only on exit code 2. A cut-off `mission.json` or ledger line made the gates crash with exit code 1, so `sudo reboot`, live changes, heavy jobs and project edits went through. And a recipe could carry `kubectl delete` past the Bash hook, which sees only `perfctl capture`.

**Decision.** A gate that fails for any reason refuses and says why; the hooks also register `onFailure: block`, which covers a timeout or a script that does not start (Claude Code 2.1.295 or later). While a mission file is damaged only reading is allowed, plus writing `mission.json` again; other files are the user's to repair. perfctl puts every command it starts through the live-change gate in preflight, with the same approvals and sandbox marks.

**Alternatives.** Treating a damaged file as absent would drop the mission's rules without a word. Skipping a cut-off last line would hide a lost record. Reading scripts and make targets was left out: a reader of code can always be fooled, and that belongs to real isolation.

**Trade-off.** A fault in a hook now stops work until someone looks. Success: the stub programs of the audit no longer run, and labelled cases show no new false refusal.

## D-014 Free in what to try, systematic in how it is decided and recorded (accepted, 2026-12-25)

The owner's bar: results at least as good as plain Claude Code, and no blind optimisation. Every improvement is systematic, reasoned, tracked and stored.

The first two light sessions matched or neared plain Claude Code in cost and stopped too early (2.65x against 3.96x, 6.1x against 9.1x). They were told a made-up target was met, were asked for a reason to stop, and did not know how the remaining time was divided. So on the light route:

- Claude is free in its ideas, their number and their order. A rule that can make it do less, stop earlier or think less freely needs a reason in safety, in a correct answer or in the record.
- Each version is recorded by perfctl from one command: the part and its measured time, what was changed and why, the runs before and after, the same-answer check, the work that stayed, and the decision. The report shows every version, and a later mission in the project starts with what was tried.
- A mission ends when the measured leftovers are not worth more: the parts add up to the total, the largest was tried, and every other part of a tenth or more was tried or has a measured reason to stay. Three versions in a row that were not kept, or a last gain under 5%, also end it.
- Speeding up the same work is the job, preparation included. Doing less work needs the user's yes. Claude states this for each version; perfctl cannot verify it.

Not proven yet: new sessions decide.

## D-013 A light route by default; a profiler only when it is needed (accepted, 2026-12-25)

(Narrowed on 2026-12-29 by D-040: a GPU program gets one profile before its first change.)

Real sessions showed plain Claude Code ahead of the harness on small apps: both found the same fix, but about 80% of the harness's calls served its own process, and it stopped after one change. The owner approved making it much lighter, and relaxed the profiling rule: a systematic search for the cause and a before and after comparison stay compulsory, a profiler runs only when it is needed.

On one machine `/perf` now takes one agent that works freely. perfctl times each version with the identical recipe, compares its answer with the original's and keeps the best. "Needed" means: timings do not show where the time goes, a change gained less than expected, or what is left is unclear. No agent is called by default, and at most one specialist when the main session is stuck in its field. The user still confirms the goal once, and every safety gate stays. The team routes keep contracts and D-003, because they are for the cases where timings did not explain the time.

This is not proven better yet. The comparison with plain Claude Code in `umairjavaid/aiperf-bench` decides whether it stays.

## D-012 No release before the experiments (accepted, 2026-12-24)

The owner decided that the harness does not go public until experiments show whether it helps compared with Claude Code without it, and the owner has seen the results. No version is tagged and no release notes are published before that. The experiments live in `umairjavaid/aiperf-bench`.

## D-011 MIT core with a separate proprietary layer (accepted, 2026-12-24)

The owner chose open core: this repository is released under the MIT license, and any paid product is a proprietary layer in its own repository. This settles D-008. It does not change the boundaries: everything that makes one mission correct, safe or fast stays here. MIT lets anyone, competitors included, reuse the core; the owner accepts that. Making the repository public is a separate decision (D-012).

## D-010 Stop gate on by default; tamper evidence for mission state (accepted, 2026-12-19)

The owner approved four fixes from the 2026-12-19 production check: refresh the eval ratchet, log every hook refusal, make protected `.perf/` files tamper-evident, and turn the Stop gate on in the default `standard` profile. Behavior change: a session in an active mission can no longer end a turn while a contract waits for its verdict unless `AIPERF_HOOK_PROFILE=minimal`. `strict` stays as a name and currently equals `standard`.

## D-009 First release is built from PR 10 (done, 2026-12-19)

PR 8 and PR 10 are merged into `main`.

## D-008 License (settled by D-011)

The repository had no LICENSE file. The 2026-12-19 audit recommends a permissive license. The owner chose MIT on 2026-12-24.

## D-007 Adopt the AIPERF master charter (accepted, 2026-12-19)

[CHARTER.md](CHARTER.md) is the governing document: open-source engine first and complete; a separate commercial operations platform only after customer validation; consulting revenue now. Every feature is classified before it is built.

## D-006 Two products, one engine (accepted, 2026-12-19)

The open engine does single-workload optimization, including one distributed workload. The commercial platform coordinates many workloads and teams and calls the engine through documented interfaces only. See [OPEN_SOURCE_BOUNDARIES.md](OPEN_SOURCE_BOUNDARIES.md).

## D-005 Benchmark lives in a separate repo (on main, 2026-12-18)

`umairjavaid/aiperf-bench` holds datasets, cases, solutions and run records; this repo holds harness files only, so the harness cannot leak cases (PR 9 was closed and PR 10 moves the benchmark out).

## D-004 Every agent has a caller (on main, 2026-12-18)

Agents without a caller were removed (73 to 40 files). The reason given then was that Claude Code subagents could not start subagents; newer versions allow it. The rule stays because starting every agent from the main session keeps delegations logged and gated in one place. A repo test enforces it.

## D-003 No verdict without a profile (on main; since D-013 for the team routes only)

Every mode profiles before a change and again after an accepted one; breakdowns must cite real profiler files.

## D-002 Agents are generated from one roster (on main, 2026-12-17)

`spec/roster.json` generates `agents/*.md`; CI fails on drift.

## D-001 Scorekeeping is code (on main, 2026-12-17)

Contracts, verdicts, baseline ratchet, stop rules and gates live in `perfctl` and hooks with tests, not in prompts.
