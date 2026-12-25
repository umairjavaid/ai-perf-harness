# Design proposals

Larger changes that follow from the [audit](AUDIT.md). All are **proposed**; none is built. DP-3 has a chosen direction. When one is accepted, record it in [DECISIONS.md](DECISIONS.md) and track it in [ROADMAP.md](ROADMAP.md). All are OPEN SOURCE CORE: each improves the safety, correctness or reliability of one mission.

## DP-1 Isolation for unattended runs (SAFE-6)

**Problem.** Nothing contains a job that does something the hooks do not recognise (F4, F6).

**Existing behavior.** Hooks read the command text. The guard caps memory. Jobs run as the user, with their files, network and credentials.

**Proposed solution.** Three levels, recorded in the mission and shown in the report:

| Level | For | What enforces it |
| --- | --- | --- |
| 0 Attended | a person approves commands | Claude Code permission prompts, hooks and guard, as today |
| 1 Contained session | unattended work on one machine | the whole Claude Code process in a container as an unprivileged user, with the controls below |
| 2 Virtual machine | untrusted code, or a machine shared with production | a disposable VM, or an instance the provider rents for the run |

Controls at level 1:

- **User:** no root, no sudo, no added capabilities, `no-new-privileges`.
- **Files:** only the project is writable. The approvals folder is mounted read-only, so a human confirms from outside. No home directory, no Docker socket.
- **Resources:** cgroup limits for memory, CPU, processes and disk, set from the inventory.
- **Network:** refused except for a list: the model API, plus the hosts the mission names.
- **Credentials:** none from the host except the model login. Jobs get an environment built from an allow list, without that login.
- **GPU:** only the devices the mission names. A GPU given to a container shares its driver with the host, so level 1 does not protect against a driver exploit. Level 2 with a passed-through GPU does better.
- **Approval:** anything outside these limits stops and waits for a human.

`perfctl isolation check` tests each control from the inside, for example by trying to write outside the project, and records the result. Unattended mode refuses to start when a control is missing. It never falls back silently.

**Alternatives.**
- Claude Code's own Bash sandbox: worth switching on at level 0. Its documentation says it is not a security boundary, and it covers shell commands only, not hooks, file edits or MCP servers.
- The sandbox runtime around the whole client: lighter than a container, but in beta. GPU access inside it is untested here.
- More patterns in the hooks: still needed against accidents, but F4 shows a list is never complete.
- One container per experiment: slower, and the agent itself stays outside.

**Why necessary.** The brief requires that hooks are never the boundary, and unattended runs already use automatic permissions.

**Benefits.** An unrecognised command can damage only the project copy.

**Trade-offs.** Docker and the NVIDIA container toolkit become requirements for unattended use. Some profilers need extra privileges in a container; those runs stay at level 0 or go to level 2. Container overhead must be measured, since it could change results.

**Success.** A suite of escape attempts (files, network, credentials, processes, memory, privileged containers) fails at level 1 on a CPU machine and on one GPU machine. Timing inside and outside differs by less than the noise.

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
