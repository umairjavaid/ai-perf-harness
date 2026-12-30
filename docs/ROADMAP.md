# Roadmap

Goal: a standalone open-source optimizer that is measurably better than plain Claude Code, safe to leave running, and proven on real GPUs. Based on the [audit](AUDIT.md) of 2026-12-25; larger changes are described in [DESIGN_PROPOSALS.md](DESIGN_PROPOSALS.md). An attended Early Access release comes first (D-027); version 1.0 waits for the comparison (D-012).

Last reviewed: 2026-12-25.

## How to read a status

| Status | Means |
| --- | --- |
| Not started | no code |
| In progress | someone works on it now |
| Implemented | code is merged, its tests are missing or incomplete |
| Tested | automated tests or simulation pass; never run on the real workload or hardware |
| Validated on real hardware | a row in [VALIDATION.md](VALIDATION.md) with before and after evidence |
| Blocked | waits for something named under "Open" |

They are not interchangeable. A change of status names its evidence. P0 blocks the release, P1 comes next, P2 after that.

## Order of work

| Phase | Goal | Tasks | Status |
| --- | --- | --- | --- |
| 1 Audit and plan | know what is true | this file, the audit, the designs | Implemented |
| 2 Comparison | does it beat plain Claude Code, and which part helps | VAL-1 to VAL-4 | In progress |
| 3 Safety and correctness | safe to leave alone, never fast but wrong | SAFE-1 to SAFE-8, COR-0 to COR-4 | In progress |
| 4 Reliability | no result lost, spoiled or unrepeatable | REL-1 to REL-6, OBS-1 | In progress |
| 5 Real workloads | the four priority workloads on real GPUs | REAL-1 to REAL-6 | Blocked |
| 6 Product | others can use it | PROD-1 to PROD-6 | In progress |

Next, in this order:

1. VAL-1 to VAL-3, because their result decides how much of the team route is worth more work.
2. SAFE-6 and COR-1, needed before any unattended run on a rented GPU.
3. REL-1, REL-3 and REL-4, needed before results from an expensive run can be trusted.
4. REAL-1, then the first datacenter mission.

No new platforms, agents or skills until REAL-2 to REAL-5 are done.

## Phase 2: comparison

Design, runner and results live in `umairjavaid/aiperf-bench`.

### VAL-1 Three-way comparison
- **Priority:** P0. **Status:** In progress. **Depends on:** nothing.
- **Accept:** plain Claude Code (A), agents and skills without the engine (B) and the full harness (C) run on the same apps, model and limits. Each run is one machine-readable line. The report separates shown value, no value, regressions, inconclusive, simulated and real hardware. The decision rules are fixed before the runs.
- **Tests:** in aiperf-bench, for the report program and the build of B.
- **Open:** plan limits allow few runs a day. Fewer than 5 apps with 3 runs each counts as inconclusive.

### VAL-2 Workloads for all nine kinds
- **Priority:** P0. **Status:** In progress. **Depends on:** a GPU for most kinds.
- **Accept:** at least one real app each for CPU, PyTorch training, LLM inference, CUDA kernels, data pipelines, distributed training, memory, I/O and GPU, with a reference solution and an answer check.
- **Tests:** the reference passes and a damaged solution fails.
- **Open:** a data pipeline app without a GPU is being built; training and inference need a GPU.

### VAL-3 Which agents and skills earn their place
- **Priority:** P1. **Status:** In progress. **Depends on:** VAL-1, COR-3.
- **Accept:** each group in the audit's agent table is compared with and without, under a rule fixed beforehand. Agents without a measured benefit become skills, are merged or are removed, after the owner's yes.
- **Tests:** `tests/test_repo.py` (counts, callers).
- **Open:** no specialist was ever started in a kept session. Since D-032 `/perf` calls one for the largest part; the comparison with the flag `specialists` on and off is the first test.

### VAL-4 The light route reaches plain Claude Code
- **Priority:** P0. **Status:** Tested. **Depends on:** COR-0, VAL-1.
- **Accept:** at least the same speed as plain on the known apps, at most twice its time and tokens, correct answers, and a stored reason for every kept or dropped version. Then the unseen apps.
- **Tests:** `tests/test_light.py`, `evals/cases/light.json`.
- **Open:** earlier versions trailed plain. Part times are now marked as measured by perfctl or claimed by Claude. The owner's purpose since 2026-12-26 is systematic improvement, not beating plain (D-029): one change per check, largest part first. In five known apps (2026-12-28, one Haiku session each) 10 of 12 versions were one change to the largest part, at 4.3 times plain's tokens; the target is 90% at no more than twice.

## Phase 3: safety and correctness

### SAFE-1 Gates refuse when they cannot decide (F1)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing.
- **Accept:** with any state file damaged or missing, a crash or a timeout, each gated command and edit is refused with a repair hint; only the damaged file can be edited. Hooks use `onFailure: block` and also catch their own errors, for older clients.
- **Tests:** a damaged version of each state file through both hooks; one end-to-end run with the real client.
- **Open:** a hook that times out is refused only by Claude Code 2.1.295 or later (`onFailure`, D-015). The end-to-end run with the real client was made by hand and is not in CI.

### SAFE-2 Recipes pass the same gates (F2)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing.
- **Accept:** perfctl checks the command and build step of each recipe with the system and live rules before every run, also when the recipe was written outside Claude.
- **Tests:** labelled gate cases for each command that runs a recipe.
- **Open:** a script named in a recipe still hides its content; SAFE-6 covers that.

### SAFE-3 Only perfctl changes a mission's state (F3)
- **Priority:** P0. **Status:** Tested. **Depends on:** SAFE-1.
- **Accept:** Claude cannot set a mission to done, remove it or change its status except through perfctl. The first draft of the goal stays editable until it is confirmed.
- **Tests:** labelled cases for edit, shell write and removal.
- **Open:** a program Claude wrote can still change or remove `mission.json`. That no longer opens a gate, and `perfctl verify` reports it (D-017). One that removes the whole `.perf/` folder leaves nothing to check; SAFE-6 covers that. Missions started before the status record keep the old rule for programs.

### SAFE-4 Wider command recognition (F4)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing.
- **Accept:** options in any position are recognised. The destructive commands listed in the audit are refused or need approval. False refusals stay at 0% on the labelled cases.
- **Tests:** one labelled case per command, and a harmless neighbour for each.
- **Open:** the 3 known gaps (new script, make target, shell file) stay until SAFE-6. A value the shell fills in later (`rm -rf "$DIR"`) passes. The Read tool can still open a credentials file, and so can a program. Without `/proc` (macOS), stopping someone else's process is not noticed, and any Claude session's process counts as Claude's own. This reduces accidents; it is not the boundary.

### SAFE-5 No secrets in logs or jobs (F5)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing.
- **Accept:** tokens and keys are removed before anything is written to `.perf/`; `audit.jsonl` is git-ignored; jobs receive an environment built from an allow list, which a recipe can extend by name.
- **Tests:** fake secrets of several kinds, searched for in every written file and in a job's environment.
- **Open:** the allow list was checked against names, not on a GPU or a cluster. The first version took names such as `hf_generate_benchmark.py` for keys and broke missions in such folders; only the exact form of a key counts now, or how random its characters are, and the name of an existing file is never changed. A job runs as the same user, so it can still read the parent's environment through `/proc` and the user's files; SAFE-6 covers that. What a program itself writes to its result file is copied as it is, into the git-ignored `outputs/`.

### SAFE-6 Isolation for unattended runs (F4, F6)
- **Priority:** P0. **Status:** In progress. **Depends on:** SAFE-1, SAFE-2. **Design:** DP-1.
- **Accept:** an unattended session runs unprivileged in Claude Code's sandbox runtime or a container, with limits on files, network, credentials, processes, memory and GPU. `perfctl isolation check` proves each limit from the inside, and unattended mode refuses to start without them.
- **Tests:** escape attempts for each limit, on a CPU machine in CI and on one GPU machine.
- **Open:** the options were compared and the sandbox runtime was tried by hand on a CPU machine; PR 42 builds it and is on hold until after the first release. Until it is shown to hold, the hooks refuse unattended missions (D-026). A GPU and profilers inside it are untested. Docker is not required.

### SAFE-7 The guard holds its whole process tree (F6)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing.
- **Accept:** detached and doubly forked children count towards the cap and end with the run. Without cgroups, the guard says that its limit is weaker, and unattended mode refuses. Container caps apply to every form of container start, or that start is refused.
- **Tests:** `tests/test_guard_tree.py`: the two escapes from the audit without cgroups and, in CI, in a systemd scope; container starts with a stub and, in CI, with a real Docker daemon.
- **Open:** unattended missions are refused everywhere for now (D-026); the check for a missing cgroup comes with SAFE-6. Jobs get no address of Docker's daemon or of systemd (D-027), but a program written to open the daemon's socket, to use `at` or to reset its CPU cores still can. The containers of a job and its own processes hold the cap separately, so both together can take twice as much; the watchdog's floor for the machine's free memory still applies. On macOS only the job's process group is held.

### SAFE-8 Agent permission labels are enforced or dropped (F11)
- **Priority:** P1. **Status:** Not started. **Depends on:** VAL-3.
- **Accept:** an "observe" agent can write its hand-off and nothing else, or the label is removed from the roster and the docs.
- **Tests:** hook cases that carry an agent's type.
- **Open:** none.

### COR-0 The accept rule keeps real gains (F16)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing.
- **Accept:** after runs in turn, the decision uses the gains per round, with a cap on rounds fixed beforehand. On the audit's simulation, a true 10% gain at 5% noise is dropped in under 20% of tries, and equal versions are kept in under 2%, also with recorded real noise. Both routes use the same rule.
- **Tests:** labelled verdict cases, and the simulation as an eval.
- **Open:** built as D-016 and D-019 and simulated; equal versions are kept in 0.5 to 2.1% of tries at 3 to 12% noise. A program that runs for minutes needs several calls, and the first three runs of `measure` and `check` must still fit in one. The smallest gain on an uneven program (5%) held on 15 real pairs of equal programs from one laptop; GPU programs are not measured yet.

### COR-1 No accept without an answer check (F14)
- **Priority:** P0. **Status:** Tested (D-023). **Depends on:** nothing. **Design:** DP-4.
- **Accept:** a verdict cannot be "accept" unless a check ran and passed, or a person waived it with a reason that the report shows.
- **Tests:** labelled cases for missing, failed, passed and waived.
- **Open:** perfctl cannot tell whether a guard marked `checks_answer` really measures the answer; the user confirms it. Not run with a model yet.

### COR-2 Checks per workload type
- **Priority:** P1. **Status:** Not started. **Depends on:** COR-1. **Design:** DP-4.
- **Accept:** checks for LLM inference, embedding and retrieval, training, CUDA kernels and image generation, with limits set by the user. Order: LLM inference and CUDA, then training, retrieval and images.
- **Tests:** damaged and undamaged results for each type; one real run each before "Validated on real hardware".
- **Open:** the probability check exists behind a flag (`distribution_guard`).

### COR-3 Delegation gate based on evidence (F10)
- **Priority:** P1. **Status:** In progress (D-030: a role counts only from a finish with an answer, from aiperf, after the last verdict; another plugin's agent does not count). **Depends on:** nothing. **Design:** DP-3.
- **Accept:** a valid breakdown is reused after a reject; correctness contracts and first quick wins need no profile; no verdict depends on which agent was started.
- **Tests:** labelled cases for each of these, and for a missing or outdated breakdown.
- **Open:** direction chosen by the project's coordinator on 2026-12-25, from the owner's messages that day ("profile only when profiling is needed") and the brief; the owner has not confirmed it and can change it. It narrows D-003, so record a decision when it is built. VAL-1 should measure the team route before and after.

### COR-4 Alternating runs measured on a real machine
- **Priority:** P1. **Status:** Tested. **Depends on:** COR-0.
- **Accept:** on a real machine with drift, two equal versions are not judged different more often than the rule allows.
- **Tests:** `evals/ab_pairs.py` (simulated).
- **Open:** none.

## Phase 4: reliability and memory

### REL-1 A verdict is saved whole or not at all (F7)
- **Priority:** P0. **Status:** Tested. **Depends on:** nothing. **Design:** DP-2.
- **Accept:** a stop at any write step is finished or undone by the next command. Two judging commands at the same moment never count one change twice.
- **Tests:** `tests/test_journal.py`: the process is killed after every write of an accepted and a rejected verdict, in both routes; 100 pairs of verdicts at the same moment.
- **Open:** built as D-019 (lock) and D-020 (journal). Tested against a killed process, not against a power cut. A single write outside a verdict (a captured run, a status) that is killed between the file and its integrity record is still reported as an edit from outside.

### REL-2 Memory keeps every entry (F8)
- **Priority:** P1. **Status:** Tested. **Depends on:** nothing. **Design:** DP-2.
- **Accept:** 8 parallel writers over 100 rounds lose nothing; duplicates are merged; an old store is taken over.
- **Tests:** `tests/test_journal.py` (8 writers, 100 rounds each). The format did not change, so there is nothing to migrate.
- **Open:** one writer at a time (D-020). SQLite is not needed for this: 8 writers with 100 rounds each lost nothing. Every write still rewrites the whole file, so look again when a store holds tens of thousands of entries.

### REL-3 One measurement at a time (F9)
- **Priority:** P0. **Status:** Tested (D-024). **Depends on:** nothing.
- **Accept:** a second measurement on the same machine waits or is refused, also from another project. Other heavy load during a run is noted in it.
- **Tests:** two captures at once; a lock left behind by a killed run.
- **Open:** tested with CPU jobs, and with the locks for GPUs without a GPU present. The load that other programs put on a GPU is not measured yet.

### REL-4 Every result can be repeated (F12)
- **Priority:** P0. **Status:** Tested (D-025). **Depends on:** nothing.
- **Accept:** each iteration holds the hardware, software versions, workload settings, git commit with local changes, baseline, hypothesis, change, runs, answer check, verdict and the commands to repeat it. `perfctl reproduce <n>` prints them.
- **Tests:** a record check for each field; one iteration repeated from its record alone.
- **Open:** repeated on this container with small Python programs. Not yet with a GPU, a container or a real model. Versions inside containers are not read.

### REL-5 Recovery of a stopped session
- **Priority:** P1. **Status:** Not started. **Depends on:** REL-1.
- **Accept:** a session killed during a capture, a swap of versions or a profile continues with `perfctl next`, with the project's files intact.
- **Tests:** one interrupted mission per stage.
- **Open:** none.

### REL-6 Agent regression tests before a release
- **Priority:** P1. **Status:** Blocked. **Depends on:** VAL-1.
- **Accept:** the promotion gate in aiperf-bench runs before each release.
- **Tests:** in aiperf-bench.
- **Open:** needs an allowance for model runs.

### AUD-1 Automated audit on every change
- **Priority:** P0. **Status:** Tested (D-030). **Depends on:** nothing.
- **Accept:** CI fails when a test behind a workflow invariant is missing, skipped or failing, and when a gate is weakened on purpose and its tests stay green.
- **Tests:** `audit/run.py contracts` and `audit/run.py mutants` in `.github/workflows/audit.yml`; `tests/test_audit_runner.py` checks the audit itself.
- **Open:** a merge is blocked only once the owner makes the checks `audit / contracts` and `audit / mutants` required for `main`. Behaviour with a real model and real hardware is not in it.

### OBS-1 Mission trace with tokens and cost (F15)
- **Priority:** P2. **Status:** Not started. **Depends on:** SAFE-5. **Design:** DP-5.
- **Accept:** one timeline of commands, agents, tool calls, tokens and cost per iteration. No server.
- **Tests:** a recorded session whose totals match the client's own.
- **Open:** Claude Code documents no file target for its telemetry.

## Phase 5: real workloads

Each mission publishes its whole ledger, rejected changes and an honest stop included. All need SAFE-6, COR-1, REL-3 and REL-4 first.

### REAL-1 The guard watches all GPUs of a job (F13)
- **Priority:** P0. **Status:** Not started. **Depends on:** nothing.
- **Accept:** caps, telemetry and temperature limits cover each GPU the job uses, and the run records each one.
- **Tests:** recorded output for 2 and 8 GPUs, then a real 2-GPU machine.
- **Open:** `recipe init` writes one GPU.

### REAL-2 vLLM or SGLang on an A100 or H100
- **Priority:** P0. **Status:** Blocked. **Depends on:** one datacenter GPU, COR-2 for LLM inference.
- **Accept:** throughput, time to first token and time per token before and after, with the answer check.
- **Tests:** a row in VALIDATION; `examples/vllm/serve_bench.py`.
- **Open:** no datacenter GPU is available; this is a spending decision for the owner. It is the cheapest of the four and should be first.

### REAL-3 Training limited by its data pipeline
- **Priority:** P0. **Status:** Blocked. **Depends on:** one datacenter GPU, COR-2 for training.
- **Accept:** the ledger shows the limit moving from loading to compute.
- **Tests:** a row in VALIDATION.
- **Open:** can share the machine of REAL-2. A smaller run on a free Colab GPU can come first and counts for that GPU only.

### REAL-4 CUDA kernel on a datacenter GPU
- **Priority:** P0. **Status:** Blocked. **Depends on:** one datacenter GPU, COR-2 for CUDA.
- **Accept:** a kernel change with counters before and after, and the answer checked over several shapes.
- **Tests:** a row in VALIDATION.
- **Open:** can share the machine of REAL-2.

### REAL-5 Training on several GPUs
- **Priority:** P0. **Status:** Blocked. **Depends on:** REAL-1, a machine with 2 or more GPUs.
- **Accept:** at least one accepted change with profiler evidence from every rank, or an honest stop.
- **Tests:** a row in VALIDATION.
- **Open:** needs the owner's spending decision.

### REAL-6 Scenarios and platforms after that
- **Priority:** P2. **Status:** Tested. **Depends on:** REAL-2 to REAL-5.
- **Accept:** a scenario or platform moves up only with a before and after record.
- **Tests:** `tests/test_scenarios.py`, `tests/test_platforms.py`.
- **Open:** 49 of 56 scenarios have no real session. Cluster, TPU, AMD and edge ran only on fake nodes or recorded output.

## Phase 6: product

### PROD-1 Stable JSON interfaces
- **Priority:** P1. **Status:** Not started. **Depends on:** REL-1.
- **Accept:** the list in [COMPATIBILITY.md](COMPATIBILITY.md): `schema_version`, exit codes, `report --json`.
- **Tests:** contract tests on a stored mission.
- **Open:** none.

### PROD-2 Repository history before going public
- **Priority:** P0. **Status:** Implemented. **Depends on:** nothing.
- **Accept:** decided and recorded in DECISIONS (D-028: public at the Early Access release, history unchanged).
- **Tests:** none.
- **Open:** from the release on, the ten benchmark cases in older commits are public with their solutions ([DISTRIBUTION.md](DISTRIBUTION.md)).

### PROD-3 Published records anyone can repeat
- **Priority:** P0. **Status:** Not started. **Depends on:** REL-4, REAL-2 to REAL-5.
- **Accept:** inventory, recipe, verdicts, profiles and rerun steps for each mission.
- **Tests:** someone else repeats one.
- **Open:** none.

### PROD-4 Version 1.0
- **Priority:** P0. **Status:** Blocked. **Depends on:** every other P0 and the owner's approval (D-012).
- **Accept:** tag and release notes that list what is validated and the known gaps.
- **Tests:** full suite, evals, and an install on a clean machine.
- **Open:** the earlier January 2027 goal depends on GPU access.

### PROD-5 Easy start
- **Priority:** P1. **Status:** In progress. **Depends on:** nothing.
- **Accept:** one install command, a quick start on a laptop GPU and on CPU, one example per priority workload, issue templates, an uninstall that leaves nothing behind.
- **Tests:** `tests/test_release.py`; `examples/first_run/demo.py` runs in CI; `examples/pytorch_text/demo.py` runs by hand, because CI has no PyTorch.
- **Open:** a quick start on a laptop GPU, and examples for training, CUDA kernels and data pipelines.

### PROD-6 Telemetry readers
- **Priority:** P2. **Status:** Not started. **Depends on:** REAL-5.
- **Accept:** breakdowns can cite Prometheus and DCGM series, read-only.
- **Tests:** recorded responses.
- **Open:** none.

## Finished before the audit

| Item | Status | Remaining work |
| --- | --- | --- |
| P0-1, P0-2, P0-3 Consolidation, eval ratchet, release hygiene | Tested | |
| P0-2a Log of refusals | Tested | SAFE-5 |
| P0-2b Stop gate on by default (D-010) | Tested | |
| P0-2c Tamper-evident mission state | Tested | evidence, not a lock |
| P0-4 The 3 known gate gaps | Not started | documented; now part of SAFE-4 and SAFE-6 |
| P0-5 Undo, P0-6 Output comparison | Tested | COR-1 |
| P0-6a Alternating runs | Tested | COR-0, COR-4 |
| P0-6b Agents receive their skills; shell writes follow the edit rules | Tested | |
| P0-11 MIT license (D-011) | Implemented | |
| P0-11c Light route (D-013, D-014, D-029) | Tested | VAL-4 |
| P0-11e Every `/perf` job goes through 16 steps with a state each, and the record is the proof (D-040) | Tested | by script only; new sessions on real programs decide |
| P0-11g Every key takeaway of the book is brought up when and where it is needed (D-041) | Tested | by script only; sessions with Claude, then a GPU, decide whether it is used well. Several GPUs or machines cannot be tested on what the project has |
| P0-11f The working practices of the book's key takeaways are checked in every `/perf` job (D-041) | Tested | by script only; a round with and without the flag `practices` decides whether it helps |
| P0-11d Code keeps the record after `/perf`, guides on demand, independent checker behind a flag (D-038), quiet during the work (D-039) | Tested | by script only; stays or goes after a comparison with plain Claude Code |
| P1-8 Adapters for TPU, cluster, edge and AMD, checked hand-offs | Tested | merged; REAL-6 |
| P1-9, P1-10 Flags: do-not-try list, counter labels, shape coverage, candidate search, distribution check | Tested | off by default until a comparison and a real GPU check pass |
| P1-11 Model types beyond LLMs | Tested | off by default for detected types |
| P1-12 Plain-words requests point to `/perf` | Tested | flag `mission_gate` turns on only if the note alone opens a mission in fewer than 9 of 10 sessions, the flag opens it in more, and no other request is stopped |
| P1-13 Scenario cards | Tested | REAL-6 |

Other old items continue under new names: P0-7 is REAL-5, P0-8 is REAL-2, P0-9 is REAL-3, P0-10 is PROD-3, P0-11a is PROD-2, P0-11b is VAL-1, P0-12 is PROD-4, P1-1 is REAL-6, P1-2 is PROD-6, P1-3 is PROD-1, P1-4 is SAFE-6, P1-5 is REL-2, P1-6 is REL-5 and P1-7 is REL-6.

## Commercial work

No platform code here, and none before customers ask for it.

1. Find organizations that run many GPU workloads and offer a paid assessment.
2. Do paid engagements with the open harness and log the problems that recur.
3. Ask each customer how they manage optimization across workloads and whether they would pay for continuous management.
4. Decide on a platform only from that log. Its possible parts are in [COMMERCIAL_PLATFORM.md](COMMERCIAL_PLATFORM.md).

## Risks

| Risk | Mitigation |
| --- | --- |
| The harness does not beat plain Claude Code | VAL-1 measures it before a release; parts that do not help are removed |
| No datacenter GPU, so P0 cannot finish | REAL-2 to REAL-4 can share one rented GPU; the owner decides on spending |
| The hooks are taken for a sandbox | SECURITY.md says they are not; SAFE-6 |
| Repairs during the comparison mix versions | each run pins a harness commit; results of different commits are never combined |
| Undo covers files only | services, kernel settings and containers need the contract's rollback step |
| Dependence on Claude Code's hooks and agents | name the tested client version in release notes; SAFE-1 has an end-to-end test |
| Vendor tools cover kernel work for free | compete on breadth and on trustworthy verdicts |
| MIT allows a competitor to reuse the core | accepted by the owner (D-011) |
