# Reference

How AIPERF works inside, for people who want to know or change it. New here? Start with [GETTING_STARTED.md](GETTING_STARTED.md).

As a plugin, the commands carry its name: `/aiperf:perf`, `/aiperf:perf-status` and so on. A manual install drops the prefix. This page writes them without it. `perfctl` stands for `python3 <plugin folder>/scripts/perfctl.py`; only a manual install puts it on your PATH.

## What's inside

| Part | Count | Where |
| --- | --- | --- |
| Agents (6 levels, 7 stack divisions) | 39 agents + 4 division leads | `agents/`, generated from `spec/roster.json` |
| Skills (method loop + domain playbooks) | 45 skills | `skills/` |
| Slash commands | 11 commands | `commands/` |
| Hooks | 11 hook scripts on 7 events | `hooks/hooks.json`, `scripts/hooks/` |
| Rules | 8 rule files; only `always.md` is loaded in every session, the team routes read the others | `rules/aiperf/` |
| Quick-win checklist | 36 items | `spec/checklist.json` |
| Scenario cards | 56 scenarios and a general method | `spec/scenarios.json` |
| State engine | `perfctl` | `scripts/perfctl.py`, `scripts/aiperf/` |
| Hand-off and recipe schemas | 8 | `schemas/` |
| Tests | unit tests + labelled engine evals | `tests/`, `evals/` |

## How a mission runs

On one machine, `/perf` takes the **light route**: one agent, one change at a time, from the largest part to the smallest. perfctl measures, compares and keeps the best version:

```
/perf "this report takes a minute, make it faster"

perfctl start (machine check, goal, recipe) -> you confirm the goal, now or later -> perfctl measure (the original)
perfctl time: the time of every part, and the guide that fits
   +--> one change to the largest part still open -> perfctl check: timed again, answer compared with the original's
   |    faster and the same: kept. Otherwise the best version is put back. It asks for new part times
   +---- until every part of a tenth or more was tried or has a measured reason to stay
perfctl close: the original and the best version once more in turn, then the report
```

A profiler (`perfctl where`) runs only when timings do not show where the time goes. When the parts are timed, `next` names the one specialist that fits the largest part, at most three times a mission. It gets its brief from `perfctl brief`, reads in its own context and only advises ([which problem leads to which agent](ROUTES.md)). An ordinary program needs none until two tries at a part gained nothing. `AIPERF_FLAG_SPECIALISTS=off` turns this off.

**Several ideas at once.** Writing and building can overlap; timing takes turns, because two programs on one machine slow each other down.

```
perfctl copies new "load: read it once" "score: use numpy"   -> two copies of the best version, and a brief for each
   write them at the same time: Claude in one go, or an agent for each
perfctl copies compare [--build "<command>"]                 -> built side by side, then timed in turn beside an unchanged copy
perfctl check "<what and why>" --from a --less none ...      -> the best one comes into the project and is judged; then the next one
```

What git ignores, such as a data folder, is not in a copy: `perfctl copies link <path>` lets the copies use the project's own. While a check runs in the background, the next change can be written in a copy, and `perfctl wait` waits for the check. `AIPERF_FLAG_SIDE_BY_SIDE=on` makes `next` offer this when it may pay; it is off until a comparison shows that the time saved is worth the tokens (D-036).

For a system reached only through commands, a hook opens the record from the first command that measures it, when the user's words name the number; `perfctl decline` ends it. It reads JSON and plain sentences, takes the measuring command out of a line of several, and leaves the record closed when the number would be a guess (`aiperf/fields.py`). With the first measurement `profiling-triage` is named, unless Claude chose a guide: then that guide's agent. Load on a system that serves live users is refused until the user runs `perfctl allow-live-load` (`aiperf/liveload.py`).

**The goal may be provisional** (D-037, flag `provisional_goal`, on). On `/perf`, `perfctl measure` goes on when you have not confirmed the goal yet. The record marks the goal as provisional, and the last line of the turn and the report say that nobody confirmed it. `confirm-slo` confirms it at any time and `confirm-slo --revoke` stops the work. A change outside the project (`check --outside`) waits for your yes, because perfctl cannot take it back. A goal that changes after the measurement needs your yes. Changes to a live system, lower accuracy and doing less work always do. The team routes wait for your yes.

Several GPUs or nodes (`/perf-mission`), or a hard problem on one machine (`/perf-team`), get the team of agents:

```
/perf-mission "my training job is slow, find what is worst and fix it"

perfctl doctor (machine check; `perfctl tools --install` sets up missing profilers) -> intake (one question at most) -> you run perfctl confirm-slo
   -> perfctl recipe init -> preflight -> baseline (in the resource guard)
   -> hygiene pass: perfctl checklist, one contract per unmet quick win
   +--> profile (every share cites a tool and a file) -> pick top Amdahl ceiling
   |    -> code-intelligence maps it to source -> diagnose (regime + confirmed cause)
   |    -> lead routes -> applicable specialists propose -> lead merges (max 3)
   |    -> planner writes the experiment contract (one change, predictions, guards, rollback)
   |    -> before run -> change -> after run (identical recipe, GPU telemetry recorded)
   |    -> perfctl verdict (accept / suspicious / reject / void; baseline ratchets on accept)
   |    -> recorder documents the setting -> perfctl stop-check
   +---- loop until a stop rule fires -> perfctl report + explainer at the user's level
```

`/perf-team` is **quick mode**, for one machine: three agent calls per iteration instead of eight (`diagnosis` profiles, confirms and proposes in one call; the planner and verification stay separate). After a rejected fix the full effort tiers apply to that bottleneck.

## The team, and who calls whom

In the team routes the main session starts every agent, so each delegation is logged and gated in one place. Every agent has a named caller, and a repo test fails if one does not:

- The method agents (inventory, baseline, profiling, diagnosis, planner, verification, recorder) are the steps of the loop.
- Divisions with three or more specialists have a lead (platform, GPU kernel, framework, inference). The others are called directly; `perfctl next` returns the route.
- `code-intelligence` runs before diagnosis at medium and high effort. `autotuning-loop` owns `perfctl sweep`. `research-scout` is called when fixes keep being rejected or every bottleneck is parked, and marks ideas that are outside the book. `guardrails-governance` and `correctness-numerics` run at the gate and after numeric changes. `regression-sentinel` and `incident-troubleshooter` run from their commands.
- `perfctl roster --applicable` filters the team by the hardware inventory and the task. A multi-GPU specialist is not called on a one-GPU machine; the hook blocks it.

## What is enforced, not just suggested

The rules about contracts, separate agents, profiles behind each share, retries and the seven stop rules hold on the team routes only. The [README](../README.md#what-is-enforced-not-just-suggested) says for each rule whether it also holds on the light route of `/perf`.

| Rule from the design | Enforced by |
| --- | --- |
| No change without a confirmed SLO and an open contract | `pre_edit` blocks edits and `pre_bash` blocks shell writes (`sed -i`, redirects, `patch`, inline Python and similar) in an active mission. Only the user confirms (`perfctl confirm-slo`), and editing the SLO, guards, budget, thresholds or mode afterwards withdraws it. A light mission may work with a provisional goal once the original is measured (D-037). With a relative goal ("twice as fast") that includes the target worked out from it |
| The agent cannot switch its own gates off | the SLO confirmation, sandbox marks and pause live in `.perf/approvals/`, written only by human-only commands the hook refuses from Claude |
| Contract has every field: regime, one change, outcome + mechanism prediction, guards, recipe, rollback | `post_write` hook runs `perfctl contract check` on every contract write |
| Before and after use the identical recipe | `perfctl verdict` voids runs whose recipe hash differs |
| Verdict logic (accept, suspicious then rerun, reject on mechanism-only, neither, or any broken guard) | `scripts/aiperf/verdict.py`, unit-tested |
| An unmeasured guard counts as broken | `verdict.py` |
| A rejected change is undone | perfctl copies the project's files when a contract opens and puts them back on a reject. Only the files the contract names (`change.files`) move; other changes and later edits are reported, and a copy of whatever is replaced stays in `.perf/snapshots/`. Changes outside the project's files still need the contract's rollback step |
| A faster wrong answer is rejected | the recipe's `outputs` names the result file and tolerance; `verdict` compares before and after. Without it the verdict warns |
| Slow drift cannot pass for a gain | `perfctl capture-pair` alternates before and after runs, and the gain per round decides (D-016). Used when the recipe starts from the project's files |
| Every guard the user confirmed is in the contract, no looser | `perfctl contract check` and `verdict` |
| The bar is fixed before the result is known; captured timings are not edited | `perfctl capture` log, checked by `verdict` |
| A before run that drifted from the baseline proves nothing | `verdict.py` |
| Baseline only improves (ratchet); noisy baselines refused | `perfctl baseline` and `verdict` |
| Rejected changes never retried in the same context | tried-change ledger, keyed by change key + a context hash of machine-read facts (GPU, driver, CUDA, kernel) and the baseline recipe |
| A share of time needs a measurement behind it | `post_write` rejects a breakdown item without `source_tool` and an existing `evidence_file`, or citing a tool that is not installed |
| A mission ends on "hardware limit" only with a measured ceiling | `stop-check` ignores `ceiling_fraction` without an Nsight Compute or ceiling-benchmark report |
| A GPU run really ran on the GPU, and both runs had the same clocks | the guard records GPU utilization, temperature and the job's presence on the card; `verdict` voids a silent CPU fallback or a pair where one side was thermally throttled |
| Only agents that fit the machine are used | `perfctl roster --applicable`; `pre_agent` hook and `contract check` refuse the rest |
| Oscillation block, attempt limit per bottleneck | `perfctl contract check` |
| Seven stop rules (target met, speed of light, diminishing returns, budget, ideas exhausted, guard conflict, void loop) | `perfctl stop-check`; GPU-hours count every capture, also voided ones |
| No live change without Guardrails + human yes | `pre_bash` hook classifies live commands (Kubernetes, containers, cloud CLIs, services, `git push`); only a human-written approval unblocks them; Claude cannot write approvals |
| The harness cannot be edited while it is judging a mission | `pre_edit` and `pre_bash` hooks |
| Ledgers and verdicts cannot be edited by hand | `pre_edit` and `pre_bash` hooks |
| Study the hardware before anything runs; GPU vs CPU decided from it | `perfctl inventory` (CPU/ISA, NUMA, memory/swap/THP, PCI accelerators with bound driver and PCIe link, NVIDIA state, desktop session, storage, network, cgroups); `baseline set` and `preflight` refuse without a fresh one |
| A GPU that is present but unusable (e.g. on `nouveau`) stops the mission | `preflight` refuses until the driver works or a human runs `perfctl approve-fallback` |
| Every failure point checked before a run | `perfctl preflight`: declared device, peak memory vs safe budget, disk, ports, command |
| Heavy jobs cannot crash or freeze the machine | `perfctl capture` / `perfctl guard`: memory cap, RAM and cores reserved for the OS and desktop, a GPU memory budget that leaves the display its share, watchdog on memory, swap, pressure, GPU memory and GPU temperature, container limits for `docker run`, OOM priority on the job; `pre_bash` blocks unguarded model servers, training, profilers that launch the workload, and recipe scripts run directly |
| GPU recipes do not run on battery | `preflight` refuses; `perfctl doctor` reports battery and power-saver mode |
| sudo, drivers, kernel modules, packages, reboots stay with the human | `pre_bash` blocks them in every mode, mission or not |

## When a version also changes its own check

A faster version that passes a weaker test was not shown to be right. So `perfctl check` asks for a reason (`--because`), and `perfctl verdict` warns, when a version also changed or removed a test, changed the settings of tests and lint (of `pyproject.toml`, `setup.cfg` and `package.json` only that part), or touched lines that name the number the user confirmed as the check of the answer. A new test is fine. perfctl compares the files, so the command that changed them makes no difference.

With `AIPERF_FLAG_PROTECT_CHECKS=on` such a version is not judged at all until the check is as it was. When a test itself is wrong, you decide: `perfctl pause`, change it, `perfctl resume`. `resume` names the checks that changed meanwhile, and they count as your change from then on.

## Other coding agents (experimental)

`python3 scripts/export_adapter.py --agent codex|opencode|gemini|cursor --project <folder>` writes the steps of the light route to `.aiperf/perf.md` and three lines that point there into the file which that agent reads. `--remove` takes both out. perfctl measures, compares the answer and keeps the record as usual. The hooks do not come along, so nothing stops a wrong step before perfctl sees it. `.aiperf/perf.md` holds the place of AIPERF on your machine, so do not commit it. It has not been tried in any of these agents.

## Hook profiles

Set `AIPERF_HOOK_PROFILE`:

- `minimal`: live-change gate and state-file guard only.
- `standard` (default): plus a note that points Claude to `/perf` when you ask for speed in plain words and no mission is open, the contract gate (no project change while a mission is open and its goal is unconfirmed, or without an open contract), hand-off validation, session status, and a Stop hook that will not end a turn while a contract waits for its verdict, and asks once to check `perfctl next` when Claude stops after you confirmed the goal and before any change was judged. After `/perf`, in every profile, it also asks once to measure when the record is open and nothing was measured.
- `strict`: the same as `standard` today (the Stop hook used to be strict-only).

Every refusal is logged to `.perf/audit.jsonl`, without what looks like a password or key. A gate that crashes or cannot read a mission file refuses the call and says how to repair the file. Ledgers, verdicts, the baseline, approvals and the inventory are tamper-evident: `perfctl verify` compares them with what perfctl last wrote, and verdicts are refused after an outside change until a human runs `perfctl verify --accept --by NAME --reason "..."`. This is evidence, not a lock: run untrusted agents as another user or in a container for a hard boundary.

## Watching AIPERF itself

`perfctl story` tells one mission from start to end, and `perfctl missions ~/work` lists many. `perfctl close` writes the story by itself, next to the report. Both print Markdown, or JSON with `perfctl --json` (schemas `aiperf.story/1` and `aiperf.missions/1`).

- **Where it comes from.** Decisions and measurements are read from the ledger, the verdicts and the baseline. What AIPERF did beside them comes from `.perf/trace.jsonl` (one row per `perfctl` command, reminder and session) and `.perf/usage.json` (tokens per model call, and the skills that were opened). Code writes both; Claude spends no tokens on it.
- **Tokens** are read from the session file that Claude Code keeps on your machine. Only counts, times, model names, skill names and the short task of each agent are copied, nothing else of the conversation. "Tokens read" counts the whole conversation again for every model call, as Claude Code does.
- **Dollars** are an estimate at Anthropic's API list prices, and the story names the day of the list. A subscription is not billed that way. A model that is not in the list makes the sum "not known", never too low. Your own prices, for a partner platform or a newer model: `AIPERF_PRICES=/path/prices.json` with `{"claude-opus-5-6": {"input": 4, "output": 20, "cache_read": 0.2}}`, in dollars per million tokens.
- **What sent Claude back most often** is a list at the end of `perfctl missions`: a step that is hard to get right costs a model call each time. `/perf-improve` can start from it.
- **An alert when a long run needs you** comes from Claude Code itself, not from AIPERF. Ghostty and Kitty show one without setup, and iTerm2 after its alerts are switched on; elsewhere set `"preferredNotifChannel": "terminal_bell"` in `~/.claude/settings.json` ([Claude Code's page](https://code.claude.com/docs/en/terminal-config)).
- **What it cannot see.** Its time includes the time a permission prompt waits for you. Everything a session does between two steps is counted, also other work. A command that is killed leaves no row. When `next` named a specialist, the story says whether Claude called it. An agent's own skills are listed as loaded with it; whether it used them is not known. When Claude Code changes its file, the tokens are reported as not known, and nothing else changes: no verdict and no gate reads them.
- **Private.** Nothing is sent anywhere. Both log files are kept out of git. `reports/story.md` and `story.json` can be committed so that a team sees the cost too; they name goals, changes, file names and reasons, and never the text of a refused command.
- **Off switch:** `AIPERF_TRACE=off`. Without hooks, tokens, agents and skills are missing and the story says so.

`AIPERF_HOOKS=off` disables all hooks. The live-change gate is active only in projects with a `.perf/` mission unless `AIPERF_LIVE_GATE=always`.

## Commands

| Command | Does |
| --- | --- |
| `/perf` | the front door: machine check, pick the path, run it |
| `/perf-mission` | the full loop with the whole team, for several GPUs or nodes |
| `/perf-team` | the small team on one machine, for a problem the light route did not solve |
| `/perf-status`, `/perf-report` | where things stand; the report from the ledger plus a plain summary |
| `/perf-deploy` | get a model serving for non-AI users, then tune |
| `/perf-incident`, `/perf-regression` | triage a failure; check for and bisect a slowdown |
| `/perf-estimate` | memory, compute, GPU count and cost estimates |
| `/perf-improve` | find a recurring failure in past missions and propose one tested change to the harness |
| `/perf-approve` | shows the human the pending live change and the approval command (Claude cannot approve) |

Single stages (inventory, baseline, profile, diagnose, plan, verify, one kernel) are described in the `perf-method-loop` skill; ask for them in words.

## perfctl at a glance

| Command | Does |
| --- | --- |
| `perfctl doctor [--python PY]` | one line per check with the fix: GPU and driver, free GPU memory, RAM budget, guard, session cap, hooks, profilers, disk, battery |
| `perfctl session -- claude` | start Claude Code inside one memory-capped scope |
| `perfctl init`, `confirm-slo` (human), `status`, `next` | mission state; `next` names the step, the effort tier, the route and extra agents to call |
| `perfctl inventory`, `preflight`, `recipe init --kind vllm\|sglang\|train\|script` | study the machine; check a recipe; write a recipe sized from the inventory |
| `perfctl capture`, `guard`, `baseline`, `confirm` | run under the guard; set and confirm the baseline. `parse.file` reads a tool's own result file (json, jsonl, csv, regex) |
| `perfctl capture-pair --contract C --recipe R` | alternate before and after runs by swapping the changed files |
| `perfctl snapshot list\|diff\|restore --iteration N` | the file copies behind the automatic undo |
| `perfctl snapshot reapply` | put back accepted changes that are no longer in the project |
| `perfctl measure` | the baseline if there is none, the before profile and its breakdown, in one command |
| `perfctl copies new\|compare\|link\|list\|drop`, `check --from`, `wait` | several ideas at once, each in its own copy; wait for a command in the background |
| `perfctl try [--judge]` | before and after runs in turn, the after profile, the mechanism metric and the verdict, in one command |
| `perfctl close` | end a finished mission: status, memory and report |
| `perfctl scenario [id]` | what to measure first for a symptom, how the result separates the causes, and the method for a problem that is not listed ([docs/SCENARIOS.md](SCENARIOS.md)) |
| `perfctl checklist [--set id=met\|unmet\|na]` | quick wins for this machine and task |
| `perfctl roster --applicable` | the agents that fit this machine and task |
| `perfctl contract check`, `sweep`, `verdict [--before baseline --check-run F]`, `stop-check` | the experiment: one change, an optional one-parameter sweep, the verdict, the stop rules |
| `perfctl regress --recipe F` | baseline recipe against the stored baseline; exit 3 on a regression (CI-friendly) |
| `perfctl story` | the mission step by step, also while it runs: what was measured, decided and why, which agents, skills and guides were used, what was refused, and the time and tokens of each step (`reports/story.md`; `--json` for programs) |
| `perfctl missions [folders]` | every mission below these folders in one table, how AIPERF was used in them, work that never got a mission, and which missions need a look; reads only |
| `perfctl report`, `metrics`, `memory`, `failures` | the report, the harness scorecard, experience across missions |
| `perfctl approve [--last]`, `approve-fallback`, `sandbox`, `pause`, `resume` | human only |

## What the hooks cannot stop

Hooks recognise commands; they cannot see inside every program. Known gaps, kept as labelled cases in `evals/cases/gate.json` so they cannot be forgotten:

- A script with a new name that loads a model (`python my_tool.py`) when it is not a recipe's command. The classifier knows model servers, training launchers, profilers and recipe scripts, not arbitrary code.
- A heavy job started by a program the agent wrote and then ran, or hidden behind `make`, `bash -c "$(cat file)"` or a notebook kernel that is already running.
- A write or a live change made by a program: `python fix.py` or `./deploy.sh` may edit files or call an API, and the hook sees only the file name. The gate reads redirects, common writing tools, git commands that change the working tree, downloads, archives and inline Python, not every possible program.
- A performance request in unusual words or another language than English: the note that points Claude to `/perf` reads a word list. Type `/perf` to be sure. The note is advice; Claude can still ignore it.
- Anything you type yourself with `!`: hooks apply to Claude's tool calls, not to your shell.

What still protects the machine in those cases: start the session with `perfctl session -- claude`, so everything Claude launches shares one memory cap; keep Claude Code's permission prompts on; and read `perfctl doctor` before a heavy session. Hooks are a seat belt for an honest agent, not a sandbox for a hostile one.

## Harness scorecard

`perfctl metrics` (or `perfctl --json metrics`) reports accept rate, diagnosis hit rate, prediction bias per agent, recovery after a reject, GPU-hours per accepted change, and false accepts. A false accept is only visible if someone reports it, so when an accepted change turns out bad, run `perfctl regressed --iteration N --note "..."`.

## Memory across missions

`perfctl memory promote` stores a mission's judged results, and `perfctl memory search` finds them in later missions. Only results with a verdict are stored. The store is `~/.aiperf/experience.jsonl`; **set `AIPERF_MEMORY_DIR` per client** so one client's systems never show up in another's mission.

## Mission state

Everything lives in `.perf/` in the project being optimized: `mission.json`, `status.jsonl`, `workload.json`, `checklist.json`, `baseline.json`, `recipes/`, `runs/`, `breakdowns/`, `work-orders/`, `proposals/`, `contracts/`, `sweeps/`, `verdicts/`, `approval-requests/`, `approvals/` (human-only switches and approvals), `snapshots/`, `outputs/` and `copies/` (file copies, results and the copies for ideas, git-ignored), `ledger.jsonl`, `tried.jsonl`, `voids.jsonl`, `reports/`. See `rules/aiperf/handoffs.md` and `schemas/`.

## Is a change to the harness an improvement?

```bash
python3 evals/run.py                    # score the engine, fail on any regression
python3 evals/run.py --write-baseline   # ratchet after a fix; refused if anything got worse
```

`evals/cases/` holds labelled cases for the four decisions the engine makes: verdicts, contract checks, the live and heavy-job gates and stop rules. The number to watch is **false permits**: bad changes accepted, unapproved commands allowed, missions ended early. Known gaps are listed in `evals/baseline.json`. When a mission shows the engine judging wrongly, add the case first, then fix it. These evals test the engine, not the agents' reasoning.

## Changing the team

Edit `spec/roster.json` (role prompt, skills, tools with O/S/L tags and a real `cmd` or `file`, `applies_when`, success metric), run `python3 scripts/build_agents.py`, and commit both. CI fails if the generated files drift.

## Design differences from ECC

- One domain, so one roster file generates every agent instead of hand-maintained agent files.
- Scorekeeping is code (`perfctl`), so verdicts and stop rules are deterministic and testable.
- Hooks enforce the method loop and the live-change gate rather than code-style checks.
- Agents do not start other agents: division leads work in two calls (route, then merge), the main session runs the specialists, and every cross-cutting agent has a named step that calls it.
