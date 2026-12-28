# Design proposals

Larger changes that follow from the [audit](AUDIT.md). All are **proposed**; none is built. DP-3 has a chosen direction. When one is accepted, record it in [DECISIONS.md](DECISIONS.md) and track it in [ROADMAP.md](ROADMAP.md). All are OPEN SOURCE CORE: each improves the safety, correctness or reliability of one mission.

## DP-1 Isolation for unattended runs (SAFE-6)

**Problem.** Nothing contains a job that does something the hooks do not recognise (F4, F6).

**Existing behavior.** Hooks read the command text. The guard caps memory. Jobs run as the user, with their files and network.

**What Claude Code offers** (its [comparison](https://code.claude.com/docs/en/sandbox-environments), read on 2026-12-25; "tried" means tried here on a CPU machine, as an ordinary user):

| Option | What it contains | Needs | Enough for unattended runs? |
| --- | --- | --- | --- |
| Permission modes and rules | which tool calls run | nothing | no: they decide, they do not contain. Auto mode is a second check on top |
| Sandboxed Bash tool | shell commands only; not file tools, hooks or MCP servers | bubblewrap, socat | no, its documentation says so |
| Sandbox runtime (`srt`) around the whole client | everything the session starts | bubblewrap, socat, ripgrep, Node; no Docker, no root while it runs | yes, its documentation names it. Tried. Beta: its settings may change |
| Dev container or own container | everything, with its own system image | Docker, and the NVIDIA container toolkit for a GPU | yes. Not tried here |
| Virtual machine | everything, with its own kernel | a hypervisor or a rented machine; a passed-through GPU is lost to the host | yes, the strongest |

**Tried with sandbox runtime 0.0.84.** Refused: writing, deleting and reading outside the project, reading an SSH key, forging or moving the approvals folder, direct connections, hosts that are not listed, stopping a process outside, `su`, a nested namespace. Working: the project, a listed host, a local server, worker processes, shared memory, the guard's own tests, and the client's start. Timing of computing, system calls, file writes and process starts differed by less than this noisy machine's own spread; that has to be measured again on a quiet one.

What it does not do by itself:

- **Memory and CPU:** no limits. `perfctl session` already puts a whole session into a systemd scope with a memory cap; the sandbox goes inside it.
- **GPU:** `/dev` holds no GPU devices. The setting `bwrapPath` accepts a small script that adds them. A stand-in device could be opened that way; no real GPU was tried.
- **Unix sockets:** refused by default, which breaks Python's `multiprocessing.Manager`. Allowing them needs `/run` hidden, or a job reaches Docker and systemd.
- **Credentials:** a variable it withholds can still be read in `/proc/1/environ`, so the launcher must start it with an allow-listed environment. A job can read Claude's own login, because the client needs it; the short host list limits where it could go.

**Proposed solution.** Three levels, recorded in the mission and shown in the report:

| Level | For | What enforces it |
| --- | --- | --- |
| 0 Attended | a person approves commands | Claude Code's permission prompts, hooks and guard, as today |
| 1 Contained session | unattended work on one machine | `perfctl session --isolated`: the systemd scope, and in it the sandbox runtime with settings perfctl writes. A container the user already has is accepted when it passes the same check |
| 2 Virtual machine | untrusted code, or a machine shared with production | a disposable VM, or an instance rented for the run |

perfctl writes the settings from the mission: only the project and the client's state are writable; approvals, the client's settings and its plugins are read-only; the home folder is hidden except for the toolchain; the network is the model API plus the hosts the user names; the devices are those of the mission. The hooks stay as a policy layer.

`perfctl isolation check` tries each escape from the inside and records the result. Unattended mode refuses to start when a control is missing, also without a systemd scope. It never falls back silently.

**Alternatives.**
- Requiring Docker: its daemon needs root to install, a GPU needs another toolkit, and jobs that start containers themselves would need the daemon inside. It stays possible, not required.
- Writing our own bubblewrap command: a second sandbox to maintain.
- More patterns in the hooks: F4 shows a list is never complete.

**Trade-offs.** A beta dependency, pinned to a version and needed for unattended runs only. A GPU in the sandbox shares its driver with the host, so level 1 does not stop a driver exploit; level 2 does better. Jobs that start containers do not work at level 1. Profilers that need extra privileges stay at level 0 or go to level 2.

**Success.** The escape attempts (files, network, credentials, processes, memory) fail at level 1 on a CPU machine in CI and on one GPU machine, where PyTorch, CUDA and a profiler still work. Timing inside and outside differs by less than the noise.

## DP-2 Transactional mission storage (REL-1, REL-2)

**Status.** Step 1 is built (D-019, D-020). Step 2 is not needed for now: the lock alone lost no entry.

**Problem.** A verdict touches several files. A stop in the middle leaves a state no command repairs (F7), and memory loses entries (F8).

**Existing behavior.** JSON and JSONL files; a lock only in `integrity.py`.

**Proposed solution.** In two steps:

1. **Now:** one lock per mission and one for the memory store. The verdict writes an intent record first, then the files, then marks it complete. `perfctl next` finishes or undoes an open intent. Every write goes to a temporary file, is synced and then renamed.
2. **Memory store to SQLite**, from the Python standard library. It is one user-level file written by many projects, which is what SQLite is good at. Export to JSONL stays. Mission files stay as files.

**Alternatives.**
- SQLite for everything: real transactions, but agents and people read mission files directly, schemas and hooks depend on them, and the integrity chain would have to be redone. Reconsider if step 1 leaves failures.
- Locks only: fixes F8, not F7.
- A database server: not needed on one machine, and excluded by the brief.

**Why necessary.** Each accepted result has to survive a crash with its record.

**Benefits.** No lost entries, and a mission can always continue.

**Trade-offs.** Two storage forms. SQLite is unreliable on some network drives, so the store must be on a local disk; `perfctl doctor` should check this.

**Success.** The process is killed at every write step of a verdict, and each time the next command ends with the full verdict or none of it. 8 writers over 100 rounds lose nothing.

## DP-3 Delegation gate based on evidence (COR-3)

**Problem.** The gate refuses valid results and accepts empty ones (F10).

**Existing behavior.** `thresholds.required_delegations` lists agents that must have been started since the last final verdict.

**Proposed solution.** Check what the step must produce, not who was started:

- **Profiling:** a valid breakdown, newer than the last accepted change. A reject changes nothing, so the old one stays valid.
- **Diagnosis and planning:** a valid contract that cites that breakdown.
- **Verification:** the verdict itself, computed by `perfctl` from runs it captured.
- **Correctness contracts and first quick wins:** no breakdown needed; before and after runs and the answer check stay.

`required_delegations` stays as an optional setting, off by default. It counts only aiperf agents that finished.

**Alternatives.**
- Keep the gate and only fix the reuse case: smaller, but still counts starts as proof.
- Remove it without a replacement: loses the check that a profile exists.

**Why necessary.** The brief says unnecessary delegation must not block valid results, and three required agents are a large part of the team route's cost.

**Benefits.** Fewer tokens, and no refusal of a correct result.

**Trade-offs.** One agent may both propose and argue for a change. The judge is still code, which it cannot influence. This narrows D-003 for some contracts. The coordinator chose this direction from the owner's messages of 2026-12-25; the owner has not confirmed it and can change it.

**Success.** Labelled cases for reuse after a reject, quick wins, a missing breakdown and an outdated one. No increase in false accepts in the evals. Tokens per team mission go down in Phase 2.

## DP-4 Correctness checks per workload (COR-1, COR-2)

**Status.** The rule itself is built (COR-1, D-023): no accept without compared outputs, a guard the user confirmed as the check of the answer, or a recorded waiver. The checks per workload type below are not built.

**Problem.** A faster result can be accepted without a check of its answer (F14).

**Existing behavior.** An optional comparison of output files.

**Proposed solution.** Each recipe names a check with its limits, or the verdict cannot be "accept". A person may waive it with a recorded reason, and the report then says "answer not checked". The checks share one form: input files and limits in, pass or fail with the measured values out.

| Workload | Check | Limit to confirm with the user |
| --- | --- | --- |
| LLM inference | token agreement on fixed prompts; probability distance (`distmatch`); task score if a set exists | agreement and distance |
| Embedding and retrieval | cosine similarity per item; recall at k against the original | lowest similarity, recall loss |
| Training | loss curve against several seeds of the original; final metric; no NaN | band from the seeds |
| CUDA kernels | element-wise relative and absolute error, over several shapes and edge values | tolerance per data type |
| Image generation | fixed seeds: pixel or perceptual distance; a set score when sampling changes | distance |
| Other programs | exact, text or JSON, as today | tolerance |

**Alternatives.**
- One general similarity score: hides failures that matter, such as one wrong row among a million.
- A model as the judge: not repeatable; useful as a hint, never as the verdict.

**Why necessary.** The brief: speed alone can never be accepted.

**Benefits.** Quantization, mixed precision and approximate methods can be judged fairly instead of failing an exact match.

**Trade-offs.** More setup per recipe. Checks that need NumPy or a model run in the user's environment and pass numbers to the engine, which keeps the standard library rule.

**Success.** For each type, a set of damaged and undamaged results: every damaged one refused, no undamaged one refused. Then one real run per type.

## DP-5 Traces and cost (OBS-1)

Built with one change, see D-034: tokens are read from the client's session file instead of its OpenTelemetry export, which needs a receiver.

**Problem.** Nobody can see afterwards what a mission spent and where (F15).

**Existing behavior.** `.perf/audit.jsonl` holds refusals only.

**Proposed solution.** `perfctl` writes one event per command to `.perf/trace.jsonl`: time, mission, iteration, duration, exit code and the files it wrote, with secrets removed. For tokens, cost and tool calls, use what Claude Code already exports through OpenTelemetry. `perfctl trace` prints one timeline.

**Alternatives.**
- Hooks that log every tool call: repeats what the client exports and adds time to each call.
- A tracing server: not needed for one user.

**Why necessary.** Phase 2 needs tokens, cost and tool calls per run in a form a program can read.

**Benefits.** Costs can be tied to iterations and agents.

**Trade-offs.** The client's export has no documented file target, so a small local receiver or the console form is needed. Its span export is in beta; use its metrics and events only.

**Success.** For one recorded session, the timeline accounts for all `perfctl` commands, and its token total matches the client's own number.
