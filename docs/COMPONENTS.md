# The steps of a job, and the component behind each

Every `/perf` job goes through the same steps. Code decides the state of each step from what was printed and written; Claude decides the cause and the fix. Each step is a component of its own: a person can use it alone, and a program can call it and read its result. A program that drives them unattended is not part of this repository, and unattended runs stay refused (D-026).

`perfctl steps` prints the states and `perfctl --json steps` gives them to a program. The same document is in `.perf/steps.json`, and `.perf/steps.jsonl` gets one line for each state that changes.

## States

| State | Meaning |
| --- | --- |
| `done` | A command printed it, or code did it. `evidence` says what |
| `stated` | Claude's own words, and no command printed it. `evidence.figures` lists which figures in them a command printed (`printed`, with the command) and which nothing measured (`not_measured`) |
| `not_applicable` | It does not apply to this job; `reason` says why |
| `not_measured` | It could not be measured; `reason` says why |
| `missing` | Nobody did it or said why not. Never filled in |

`by` is `code` or `claude`. A reason that has fewer than four words, or that is the same for several steps, counts as missing.

## The steps

| Step | What goes in | What comes out | Component | State of the component |
| --- | --- | --- | --- | --- |
| `goal` | the user's words | metric, direction, target, what has to stay | `/perf`, `perfctl start` | Exists |
| `goodput` | printed useful, waiting and overhead time | first and last value | `perfctl profile --device gpu -- CMD` takes a short sample and prints it, which fills `split` too, also with one kernel; the first change of a GPU program waits for it. `perfctl goodput FILE` reads a trace of the PyTorch profiler or an Nsight Systems export: the share in which the GPU works, copies and waits, and what runs on the host meanwhile. For the rest `perfctl steps` takes what was printed. Utilization from nvidia-smi does not count | Partial: tested with stand-ins, not tried on a GPU |
| `baseline` | the command to make faster. A number that only repeats the user's words is no measurement | median, runs, noise | `perfctl measure`; after `/perf` the first printed number | Exists. A system's number often has one run, and the report says so |
| `split` | output of a profiler or of timers | parts with time or share of one whole | `perfctl profile -- <command>` for a Python program; after `/perf` also a printed profile (cProfile, py-spy, perf, callgrind, gprof, pprof, gperftools, line_profiler), a list of times, or a table with one row for each part, rank, GPU or step. Percentiles, hit rates, start-up and the benchmark's own running time are no parts | Exists. A table that does not say its unit is not read |
| `ranking` | the split | parts by size within the time that is split, with the most that each can gain. A time that fits into no known whole comes last | `perfctl --json steps`: the `candidates` | Exists |
| `layers` | what was measured and said | layers that commands, printed names and reasons point to, and layers where nothing was recognised | code, by words; a line of Claude's goes before it | Partial: code cannot tell how well a layer was looked at |
| `choice` | the ranking | one part, and the reason, written before the change | taken from Claude's words; `perfctl check --because` | Exists |
| `change` | the choice | files with a copy of each version, or the command | hooks; `perfctl snapshot` | Exists. A system has no copy |
| `check` | the version, the same command | before, after, noise, same answer, verdict | `perfctl check`, `perfctl finish`; for a system what it printed | Exists for programs, partial for systems |
| `keep` | the verdict | kept, or taken back | `perfctl use`, `perfctl finish` | Exists for programs. In a system Claude takes it back |
| `gains` | all verdicts | each gain and the total | `perfctl steps`, the report | Exists |
| `hardware` | the changes, a price if one is named | software first, effect on cost | `perfctl steps` | Partial: by the names of the changes |
| `sources` | pages opened; what Claude says about versions | address and day, or that none was opened | read from the session. Without a page and without a sentence about what a version does it does not apply | Partial: such a sentence is found by words |
| `record` | all of it | `.perf/reports/report.md`, `.perf/verdicts/`, `.perf/steps.json` | hooks, `perfctl report` | Exists |
| `repeat` | the record | the steps as a list and a script, which works on a copy | `perfctl reproduce` | Exists. A system has to be brought back to its first state by hand |
| `next` | states, limits, target, what is left | the next step, or the reason to stop | `perfctl next`, `perfctl stop-check` | Exists |

## The book's working practices

Beside the steps, `spec/practices.json` holds nine practices that come back in the key takeaways of the book and that a step does not cover. `scripts/aiperf/practices.py` decides for each job which of them apply and what the record shows, with the same states. They stand under `practices` in `perfctl --json steps` and in `.perf/steps.json`, and in a table of the report. None names a fix, and none refuses a step. `AIPERF_FLAG_PRACTICES=off` switches them off.

| Practice | Applies when | `done` or `stated` when | Limit |
| --- | --- | --- | --- |
| `limit` | something was changed | Claude's reasons, or a line of its own, say whether computing, memory, data, network, waiting or overhead holds the part back | Claude's words, by a list of words; that they are true is not checked |
| `confirmed` | a change names a measured part | the same part was printed again after the change. One that did not get smaller is named | by the name of the part; a renamed part counts as not measured |
| `fallback` | always | no command printed a message that is known to mean a slower path, or it was gone the next time the same command ran. A new one is told to Claude at once | only the messages in the list, in what a command printed and not in a log file that was only read; without such a message nothing is known |
| `precision` | a change lowers the precision | an accuracy, a loss or a checksum was printed before and after, or AIPERF compared the answers | by names such as `fp8` or `autocast` |
| `timing` | a program that ran here times GPU work itself | its code has a line that waits for the GPU | not whether that line stands in the right place, nor whether warm-up is left out |
| `tail` | a service answers requests | p95 or p99 was printed, and for a language model the first and the later tokens apart | by the names of the numbers |
| `kernel` | a change adds a GPU kernel | the built-in or compiled version was tried or named before | that it was named does not show that it was measured |
| `scaling` | several GPUs work together | the time for communication and numbers for single GPUs or ranks were printed | by the names of the numbers |
| `checks` | AIPERF showed findings of this machine, or items of the checklist, for the largest part | each one shown was tried, is already set, does not apply, or was left with a reason | "tried" is found by the setting's name in a change; the rest are Claude's words. At most four are shown, chosen by the name of the part |

### The machine and the checks that fit the largest part

On a job that names a GPU or an AI library, `scripts/aiperf/settings.py` reads the machine once when the time is first split (`hwprobe.py`, only reading) and keeps the result in the record. It then shows Claude the findings and the items of `spec/checklist.json` that belong to the field of the largest part. When the name of the part says nothing about its field, a message beside it can: an out-of-memory error points to memory, a compiler that starts again to compiling, a slow rank in the user's words to waiting. It does so again when another field becomes the largest, or when a tool prints a sign of something new, for example a low warp execution efficiency: four at a time, three times in a job, nothing twice. Each is something to check, not a change, and those that alter the machine, the service or the answers say that they need the user's yes. What the code or a command already sets is not shown and stands in the report. On a system reached through commands, the machine here is not the one that matters, so only the checklist is used, and what it has is known from the words. For any other program nothing is read or shown.

[KEY_TAKEAWAYS.md](KEY_TAKEAWAYS.md) lists every key takeaway of the book and what brings it into a job (`spec/takeaways.json`, `perfctl takeaways`).

## For a program that drives the steps

| Need | How | State |
| --- | --- | --- |
| The next step, or stop with a code | `perfctl next` after `/perf`: `{"action": ..., "why": ...}` or `{"action": "stop", "code": ...}` | Exists |
| Codes to stop | `target_met`, `budget_spent`, `nothing_left`, `declined`, `closed` | Exists |
| Say why a step was left out | `perfctl step NAME --not-measured "why"`, `--not-applicable "why"` or `--says "..."` | Exists |
| One line for each step, as it is written | `.perf/steps.jsonl`, in the hash chain of `perfctl verify`. The variable `AIPERF_ON_STEP` of the environment names a command that gets each line on its standard input | Exists |
| Go on after a crash | A comparison that was killed gives files and record back before the next command. An open record goes on in the same session | Exists: `/perf continue` takes the open record over in another session; any other words after `/perf` start a new job there |
| Limits | `perfctl limit --minutes N --changes N --gpu-hours N`; then `perfctl next` answers `budget_spent` | Partial: no limit for tokens until the monitoring (PR 56) is merged. A limit stops no command that is running, and none is set by itself |
| Where the job stands | `perfctl --json status`: `next` is the step that comes now | Exists |
| Exit codes | `0` done, `2` wrong use, `3` a stop rule fired (`stop-check --exit-code`) or a regression, `1` refused with the reason | Partial: not checked for every command |

## What comes from the book, and when

Once a command printed the sizes of parts, code names one or two guides, each with its specialist: the nearest to the largest part and the nearest to the user's words. Only guides that can be about the job come up: none about GPUs for a program that names no GPU or AI library, none about several GPUs for one, none about requests for a program that serves none (D-042). On a system reached through commands its program is not here, so only what the words say excludes a guide. After two changes in a row without a gain it writes out the call of one specialist. Each comes once in a job. The names of parts are weak evidence, so Claude decides whether a guide fits. The report says which guides and specialists were shown and which were used.

## Where a job is asked

Code asks at most twice, and only for what is missing: before the first change (`goodput`, `baseline`, `split` and the reason), and when Claude ends its turn (`keep`, `hardware`, `sources`, `next`; `goodput` and `split` only if they were not asked before). A practice that applies and is missing is asked for in the same question at the end; `limit` and `confirmed` only together with something else, and `limit` also in the question before the first change. A sentence in Claude's answer that says what is left counts as `next`. The user has the answer by then, so Claude replies with the missing lines only, unless a program called Claude Code and reads just the last message. In 100 simulated jobs, by script and with a last answer that says what is left, the question at the end came in 9. That was counted before the checks above existed: on a GPU or AI job the question now also comes when Claude did not say what became of those it was shown. Each change without a reason is sent back once. What does not come stays `missing` in the record.
