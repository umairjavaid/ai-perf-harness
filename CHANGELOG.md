# Changelog

## 0.3.0-beta.1 (Early Access, not released yet)

The first version meant for people outside the project. It is experimental and attended only: [what is supported](docs/EARLY_ACCESS.md). It is not shown to beat plain Claude Code.

### For new users
- A README for users, an [install and uninstall guide](docs/INSTALL.md), [getting started](docs/GETTING_STARTED.md), [release notes](docs/RELEASE_NOTES.md), [troubleshooting](docs/TROUBLESHOOTING.md), [support](SUPPORT.md), and forms for bugs, ideas and feedback. What the old README explained is in [REFERENCE.md](docs/REFERENCE.md).
- `examples/first_run/`: a small Python program to try AIPERF on, and `demo.py`, which runs a whole mission on it with real timings and no model. `examples/pytorch_text/` does the same with a small PyTorch text generator (experimental).
- **Uninstalling a manual install removes everything it installed**: agents, skills, commands and the `perfctl` program too. Before, about 100 files stayed. Files you changed are kept and named, and settings return to what they were.
- An update of a manual install replaces files you did not change. Before, it skipped every file that differed, so an update without `--force` left old agents and skills in place.
- The manual install no longer overwrites another program called `perfctl`, and stops with a clear message when `settings.json` is not valid JSON.
- `perfctl --version`. The engine, the plugin and the marketplace now carry one version number.

### Removed
- The instructions for unattended runs with automatic permissions. Nothing isolates such a run yet.

### Added
- `docs/AUDIT.md` (engineering audit of 2026-12-25), `docs/DESIGN_PROPOSALS.md` (five proposed designs, none built) and a roadmap ordered by the audit's findings, with one status per task.
- **The light route**, now the default of `/perf` on one machine. Claude works alone and freely. `perfctl start` opens the mission in one command, the user confirms the goal once, `perfctl measure` times the original, `perfctl check` times each version, compares its answer with the original's and keeps the best one in place, and `perfctl close` runs the original and the best version once more in turn. There are no contracts, hand-offs or required agents, and changes that only work together are judged together.
- `perfctl where` profiles in one command, only when it is needed, and says so when the program mostly waits for a child process, a container or a server. `perfctl use best|N` puts a version in place. `perfctl stuck` names the specialists that fit this machine and the scenarios in which to ask each, taken from the scenario cards. `perfctl mode quick` hands a light mission to the team.
- `/perf-team`: the small team loop that `/perf` used before.
- A recipe can time the whole command (`parse.format: wall`) and compare what a program prints (`outputs.file: "-"`), so most programs need no benchmark script.
- **`perfctl reproduce N`** prints what experiment N ran on, its result and the commands that run it again; `--to <folder>` also writes both versions of the project, the benchmark and the recipe into a new folder (D-025). Every run now stores its environment in `.perf/provenance/`: aiperf and project commit, Python, packages, OS, hardware, driver, CUDA, model, recipe and settings, without secrets.
- `docs/RECOVERY.md`: what to do by hand after an interrupted mission, and what the measurement lock does not cover.

### Changed
- **The guard refuses what it cannot hold** (D-027). A job reaches Docker only through the `docker` command, not through its API or a full path, and cannot start services of its own. The memory limits of a job's containers must fit its budget together, what it leaves running is stopped, and options that lift the limits are refused. A job stops at 4,096 processes. Programs that use Docker's API cannot be measured in this release.
- `perfctl approve` refuses changes to clusters and other shared systems unless the person states `--not-production` (D-027).
- **Unattended missions are refused** (D-026) until isolation is demonstrated. perfctl commands that start a mission or a job do not run in `auto`, `dontAsk` and `bypassPermissions` mode, nor under `claude -p` or the SDK. New Claude Code versions start in `auto`: press Shift+Tab until the mode asks before it runs commands, or start with `claude --permission-mode default`.
- Names that begin like a key (`hf_generate_benchmark.py`, `sk-FlashAttention2-Llama-3-8B-int8-results-2026.json`) are no longer taken for one. A text is a key by its exact form, or, for keys that may hold dashes, by how random its characters are. NVIDIA and Groq keys and JSON web tokens are now removed too.
- **Real gains on uneven programs are kept** (D-016, D-019). After runs in turn, the gain per round decides, in both routes. `check`, `try` and `capture-pair` look after 3, 5, 8 and 12 rounds and stop as soon as it is clear. A slow program goes on when the same command is run again. `--rounds N` still runs exactly N.
- **Breaking for the team routes: nothing is accepted without a check of the answer** (D-023). Give the recipe `outputs`, or mark the guard that measures the answer with `"checks_answer": true`. Only the user can go without, with `perfctl confirm-slo --no-answer-check "<reason>"`, and the report says so. A light mission that is already open and is handed to the team needs its guard marked too.
- **One measurement at a time on the same machine or GPU, across projects** (D-024). A second one waits, says for whom, and is refused after two minutes. Different GPUs can be measured at the same time. Runs record the load of other programs, with a warning when it is high.
- A verdict is recorded whole or not at all (D-020). When perfctl is killed in the middle, the next command finishes the record and puts the files back. `perfctl verify` also reports verdicts, ledgers and a baseline that disagree. The memory shared by missions no longer loses entries when two missions write at once.
- A program whose answer holds a value that changes each run (a time, a date) no longer ends a `/perf` mission before it starts. `measure` says how to leave out only that value with a script in `.perf/bench/`, the correction is not refused any more, and the result and the report tell the user what is compared now. An empty answer is refused, and a benchmark script named in a corrected recipe is watched like any other.
- Inline Python that is plain file access is read exactly, so a snippet that only names a project file is no longer taken for one that writes it. Code that is not understood as a whole still counts as writing every file it names. Installing packages in a throw-away container that sees only a project folder, and a result text that names a human-only command, are no longer refused.
- A refused `confirm-slo` names `perfctl measure` when that is the next step, and `close` says which gain to claim.
- **`perfctl time` shows parts as shares of the goal's own time.** With a time that the program prints as the goal, it divided by the time of the whole timing command, compile and container start included, so the largest part looked small. Parts longer than the goal's time are named as outside it.
- **A program that its own command compiles is compared in turn.** Before, a gain under 20% was dropped when compiled sources had changed and `--build` was missing. `check` now sees that the measured command compiles, or asks for `--build` and leaves the files as they are. `--build none` says that the command compiles the program itself.
- **`perfctl use` puts a version back completely, also after `close`.** Before, it was refused once the mission had ended, and it said `in_place` although a file that a later version had changed was left alone. It now restores the whole version, keeps an edit of your own as a copy, and fails when a file could not be changed. `perfctl use original` puts the program back as it was. The report says which version is in the project.
- Of a file's permissions only the executable bit counts as a change, as in git.
- The report shows no gain for an attempt in a scratch copy, because its answer was not compared, and names versions that failed before they could be judged. `--part` can be repeated. `left` refuses `main` as a part when it is the whole program. `measure`, `close` and the report say who confirmed the goal.
- `perfctl verify` names a record that nobody can read, and `verify --accept` refuses it; before, it was accepted and shown as ok. The report says when the files of a rejected change were not, or not all, rolled back; before, it always said "Rolled back".
- `check` and the report say "Not measured alone" when no lock was possible or other programs kept the machine busy; before, the light route only printed a warning while it measured.
- Two commands that judge one mission at the same moment no longer count a change twice: the second waits, and is refused after ten seconds. Rounds no longer count twice against the GPU-hour budget.
- Part times are recorded, not typed. `perfctl time -- <command>` runs a scratch copy with timers and stores its `<part>=<seconds>` lines; `where` stores its profile. `check --part` and `left` then take part names without a number. A typed number is stored and reported as claimed, and one as long as the whole run is refused.
- An attempt in a scratch copy can be recorded (`perfctl time --tried`), and a version that changed several parts at once counts as an attempt on each, so `close` can be reached.
- New data files stay when a version is dropped by `check` or `use best`, because they may be the user's. Data files that no program file names are no part of a change.
- The guard no longer ends, or takes the result of, a job that another guard of the same command is starting at that moment (`perfctl search` with several jobs).
- `perfctl where` and `profile` try once more when the program ended before py-spy was ready.
- A failed run shows what the program printed on standard output too. In rounds and in the closing comparison a command that fails once is run again, and the run says so.
- `perfctl start` no longer asks for a confirmation that was already given. Notes and commit messages may name `confirm-slo`.
- **The guard holds everything a job starts** (D-021). Detached processes count towards the memory cap and are ended with the run. `docker run`, `create`, `container run` and Compose starts get the cap also inside scripts and `bash -c`; `docker start` of a container without a fitting limit is refused. Flags such as `-dit` no longer push the limit behind the image name.
- **Jobs no longer get the whole environment** (D-018). perfctl passes an allow list without logins and keys. A recipe adds a variable by name with `pass_env`, `perfctl start` and `perfctl guard` with `--pass-env NAME`. Recipes that hold a password or key are refused; name the variable instead. What perfctl stores is cleaned of keys, and `.perf/audit.jsonl` is git-ignored.
- More destructive commands are recognised, by the program and its arguments, not by words in the text. Always refused: formatting or writing to a disk, firewall changes, deleting a system or home folder, stopping every process. In a mission these need a human approval: deleting folders outside the project, stopping a process no Claude session started, privileged containers and ones that mount the whole machine, container `prune`, running a download directly, publishing packages, changing GitHub or Hugging Face, changing scheduled jobs, and reading credentials (also on a machine marked as sandbox).
- Only perfctl ends a mission (D-017). It records each status in `.perf/status.jsonl`, and that record decides, not the field in `mission.json`. Ending a mission by editing the file, removing the file or `.perf/`, and `git clean -d` or `git stash -u` that would take the folder away are refused. A removed `mission.json` keeps the gates closed.
- Gates refuse when they fail or cannot read a mission file, and perfctl puts the commands it starts through the live-change gate (D-015).
- A session carries about 60% less text of the harness (11,600 instead of 28,600 characters in the first request of a manual install). Only one short rule file is loaded always; the team commands read the others. Skills are listed by name only (`skillOverrides`), and agents still preload them.
- `perfctl check` answers a kept version with one question: where does the remaining time go. A target the user did not name is no longer shown.
- A light mission ends when the measured leftovers are not worth more (D-014). `perfctl left "<part>=<seconds>" ...` lists what is still slow, and `perfctl close` waits until the parts add up to the total, the largest was tried, and each other part of a tenth or more was tried or has a measured reason to stay. It sends Claude back twice at most. Advice to stop after a few misses and the limit of ten versions are gone.
- `perfctl check` records the part and its measured time (`--part "<part>=<seconds>"`) and that no work was left out (`--less none`). `perfctl start --keep` names the work that has to stay. The report shows every version, is written after each check, and the next mission in the project starts with what was tried before.
- `perfctl start` reports a CPU limit that libraries do not see (`--cpus`, a compose file, a cgroup), because they then start too many threads. A part counts as at its limit only against a known rate or after varying what could move it.
- `perfctl where` says that it cannot look inside a container or a compiled program, and what to do instead.
- Package installs inside a container or an image build pass the system gate, unless the container is privileged or mounts a host folder.
- `perfctl stats` also takes a run file.
- Text that a line only stores in a notes or data file (`cat > result.json <<'EOF'`) may mention sudo or a reboot. Scripts, and anything the same line could run, are judged as before.
- `perfctl init` picks light mode on one machine; `--mode quick` gives the small team.
- A machine reached over ssh no longer counts as a desktop in use because of `XDG_SESSION_TYPE=tty` or a forwarded `DISPLAY`, which kept 6 GB free and refused every run on a small server. A desktop used by someone else is now found through systemd's logins too. Run `perfctl inventory` again on such a machine. The reserves themselves are unchanged.
- A run refused for memory says what Claude can settle without the user, and what to report when it cannot.
- A contract that fails its check opens nothing: no project edit and no capture. The refusal says what is wrong with it. Before, the file alone opened the gate.
- A mechanism metric the recipe does not print must say `"source": "profile"` in the contract; `perfctl try` then takes it from the before and after profiles.
- The goal's `outcome_metric` must be a bare field name, and its numbers must be numbers, checked when `mission.json` is written and at `perfctl confirm-slo`.
- `workload.json` may give `nodes` and `gpus` as a number or a list of names. Other types are refused when it is written and no longer crash `perfctl next`, `checklist` or `roster`.
- Protected files changed outside perfctl are reported by `perfctl next` and refused at the first capture, not at the verdict.
- The Stop hook is quiet while a subagent or a background perfctl run works, and its reminder comes once per mission.
- In a quick mission the main session writes the goal and the workload file itself, without the intake and context-inventory agents. Diagnosis, planning and verification stay separate agents.
- The quick loop in `/perf` uses one command per stage (`perfctl measure`, `perfctl try --judge`, `perfctl confirm`, `perfctl close`) instead of about fifteen. The gates inside them are the same.
- An accepted change stays in the project: when its files went back to an older version, `perfctl next`, the edit gate and the Stop hook name `perfctl snapshot reapply`, and the mission cannot be measured on or closed before that.
- `perfctl init` in a project whose mission is done or stopped keeps the old one in `.perf/history/` and starts a new, unconfirmed one. Before, it changed nothing and said it had.
- Benchmark scripts go in `.perf/bench/`, and every refusal and help text says so. Files in the system's temporary folder, and new Markdown notes in the project's root, `docs/` or `notes/`, are not held to the edit gate.
- A breakdown's `source_tool` may say more than the tool's name (`nsys stats (kernel table)`). A bottleneck name that is not in the breakdown is reported when the contract is written, and a recipe that measures another metric than the goal is refused before it runs.
- `perfctl next` reports an invalid contract, names the missing mechanism metric before the verdict, and no longer lists specialists in quick mode.
- `perfctl profile` finds profilers installed by `perfctl tools --install`, takes `--recipe`, keeps the program's output in a log, and samples faster when a program ends before the first sample. `--json` also works after the subcommand. `perfctl checklist` is short unless `--full`.
- A void verdict can be measured again with `perfctl capture-pair`.
- Help on a human-only command (`perfctl confirm-slo --help`) passes the Bash gate. Refusals of human-only commands name that reason once, say that nothing in the line ran, and say so when the goal is already confirmed.
- The Stop hook asks once, per confirmation, to run `perfctl next` when Claude ends its turn after the user confirmed the goal and before any change was judged.
- Preflight reports a script that is not in the recipe's `cwd`, with the folder it looked in. `perfctl capture --help` shows a whole recipe, and `schemas/recipe.schema.json` lists every field.
- Less text in every request: shorter agent and skill descriptions, no second copy of the agent list in a manual install, and `/perf` holds the whole quick loop, so a one-machine mission no longer reads `/perf-mission`.
- A manual install names agents without the plugin prefix in commands and rules.
- A performance request in plain words, with no mission open, now adds a note that points Claude to `/perf` (`UserPromptSubmit` hook, `scripts/aiperf/intent.py`); the session-start line says the same. Before, Claude could edit the project with no goal, baseline or profile.
- While a mission is open and its goal is not confirmed, or changed after the user confirmed it, project files cannot be edited. Before, changing the goal or budget switched the edit gate off. `perfctl pause` (human only) lifts it.
- Every agent now receives its skills, the hand-off rules and the resolved path of the engine. Before, subagents got none of them (`tests/test_agent_context.py` checks what an agent really receives).
- The Bash hook applies the Edit hook's rules to shell writes: `sed -i`, redirects, `tee`, `cp`, `patch`, inline Python and similar need an open contract, also after `cd` or through a variable (`scripts/aiperf/shellwrite.py`).
- The live-change gate also stops `docker restart|stop|rm -f`, compose changes, `kubectl exec` of anything but a read, AWS, Google Cloud and Azure changes, and `git push`. Containers the mission starts are exempt when named `aiperf-*`. Quoted text that only mentions such a command (a note, a commit message) is not refused.
- Notebook edits go through the same gate as other edits.
- The Stop hook is on in the default `standard` profile: in an active mission a turn cannot end while a contract waits for its verdict. Set `AIPERF_HOOK_PROFILE=minimal` to turn it off. `strict` now equals `standard`. (D-010)

### Added
- `perfctl scenario`: 56 situations from the whole stack, each with the first cheap measurement, what each result means, the kind of fix, the proof and the one agent to call when stuck, plus a general method for everything else. Nothing is added to a request until it is asked for. `docs/SCENARIOS.md` says which were used in a real session, `docs/BOOK_COVERAGE.md` where each topic of the book leads. The `symptom-tables` skill now points to it.
- `perfctl measure`, `perfctl try`, `perfctl breakdown`, `perfctl close` and `perfctl snapshot reapply`.
- `tests/test_walkthrough.py`: a whole quick mission without a model, every command and edit passed through the hooks.
- Flag `mission_gate` (off by default): after a performance request, the first project edit without a mission is refused once.
- MIT license, CONTRIBUTING and SECURITY.
- Skills for LoRA serving, structured output, RL post-training, cloud fabrics and accelerators (EFA, Trainium, Gaudi), agent and retrieval workloads, and CPU inference. All outside the book and not yet validated on real deployments.
- Snapshots and automatic undo: perfctl copies the project's files when a contract opens and when the after run starts, and a `reject` puts them back. Later edits are never overwritten and nothing is deleted (`perfctl snapshot`, `verdict --keep-changes`).
- Output comparison: a recipe's `outputs` names the result file and the tolerance; a faster program with another answer is rejected (`output_match`).
- `perfctl capture-pair`: alternating before and after runs, so slow drift cannot pass for a gain.
- Tamper evidence for protected mission files (ledgers, verdicts, baseline, approvals, inventory): every perfctl write is recorded in a hash-chained `.perf/integrity.jsonl`; `perfctl verify` reports changes made outside perfctl; `perfctl verdict` refuses until a human runs `perfctl verify --accept --by NAME --reason "..."`.
- `.perf/audit.jsonl`: every hook refusal, with the hook, tool, input and reason. `perfctl status` shows the count.
- Eval cases for the integrity refusals and the human-only accept.
