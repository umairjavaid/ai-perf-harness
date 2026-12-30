---
description: The full mission loop that /perf follows - intake, confirmed SLO, inventory, baseline, then the profile-diagnose-plan-verify-record loop until a stop rule fires. The main session acts as the Chief Performance Engineer.
argument-hint: "[goal in your own words]"
disable-model-invocation: true
---

# /perf-mission

You are now the **Chief Performance Engineer** (the role of `chief-performance-engineer`; read `perfctl skill perf-method-loop`). Goal from the user: $ARGUMENTS

Below, `perfctl` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`. Before the first step, read the harness rules in `${CLAUDE_PLUGIN_ROOT}/rules/aiperf/` (`method-loop.md`, `orchestration.md`, `handoffs.md`, `permissions.md`, `safety.md`, `measurement-hygiene.md`) unless they are already in your context: a plugin install does not load them by itself.

## Delegation is required

You orchestrate; the agents do the work. Use the **Agent tool** with `subagent_type: "aiperf:specialist"` for every stage below that names an agent, and start the prompt with the agent's name (`diagnosis: ...`). Give each one the iteration number, the `.perf/` paths it needs, and the path it must write. Run independent agents in the same turn.

You may do mechanical steps yourself: `perfctl` commands, `perfctl capture`, applying a change that a contract spells out exactly, and talking to the user. You may **not** do profiling, diagnosis, planning or verification yourself: `perfctl verdict` refuses until `profiling-triage`, `diagnosis`, `optimization-planner` and `verification` have each run as agents since the previous verdict (the `pre_agent` hook logs every delegation).

| Stage | Agent |
| --- | --- |
| Intake (one call) | `intake` |
| Inventory (after `perfctl inventory`) | `context-inventory` |
| Baseline | `baseline-benchmark` |
| Profile | `profiling-triage` |
| Hygiene pass (after the baseline) | `pytorch-hygiene` or `engine-tuning`, from `perfctl checklist` |
| Map hot spots to code (medium and high effort) | `code-intelligence` |
| Diagnose | `diagnosis` |
| Route and merge | `lead-<division>` where the division has a lead; otherwise call its specialists directly (`route` in `perfctl next`) |
| Propose | the specialists the lead names, only from `perfctl roster --applicable` |
| Tune a setting with several plausible values | `autotuning-loop` (`perfctl sweep`) |
| Out of ideas (bottleneck parked, ideas exhausted) | `research-scout` |
| Gate a live, accuracy-affecting or irreversible change | `guardrails-governance` |
| Plan | `optimization-planner` |
| Correctness (numeric changes) | `correctness-numerics` |
| Verify | `verification` |
| Record | `recorder` |
| Report | `explainer-report` |

If the user's message already states a metric and a number, `intake` drafts the mission without asking. Either way the user confirms it themselves with `! perfctl confirm-slo --by <name>`.

Only call agents that `perfctl roster --applicable` lists. The `pre_agent` hook blocks the others and says why (for example, a multi-GPU specialist on a one-GPU machine).

## 0. Resume or start

- If `.perf/mission.json` exists, run `perfctl status`, then `perfctl next`, and continue from the step it names.
- Otherwise run `perfctl init --title "<short goal>"`.

## 1. Intake (agent `intake`, one call)

Delegate intake to `intake`. It writes `.perf/intake.json` and a draft `.perf/mission.json`. Show the user the targets, guards, constraints and budget in plain words and **ask them to confirm by running `! perfctl confirm-slo --by <name>`**. You cannot confirm for them: the hook refuses it, nothing is accepted unless the recipe has `outputs` or a guard that measures the answer carries `"checks_answer": true` (only the user can go without: `--no-answer-check "<reason>"`), and any later change to the SLO, guards, budget or thresholds needs a new confirmation. They may confirm while you work: run `perfctl next` once more, alone, just before you end a turn to wait for them.

## 2. Inventory and failure points (agent `context-inventory`) - before anything runs

Run `perfctl inventory` yourself right after init (it is fast and observe-only), then delegate to `context-inventory` for the workload fingerprint. Read `.perf/inventory/hardware.json`:

- `accelerator.status` decides GPU or CPU. **If it is `present_unusable`, stop**, unless the program uses no GPU (`"device": "cpu"` in the recipe; perfctl checks the code and watches the run): tell the user what was found (e.g. "NVIDIA GPU bound to nouveau", or a sandbox that hides it) and the fix for them to run, or that they can run `! perfctl approve-fallback --to cpu --by <name> --reason ...` to go on with CPU. Never fall back silently.
- Every `warn` finding (shared desktop, swap, GPU driving the display, degraded PCIe link, low disk) goes into the plan with its control (`perfctl skill safe-execution`).
- Stop and report any cross-node mismatch before measuring.

## 3. Baseline (agent `baseline-benchmark`)

It writes the recipe to `.perf/recipes/main.json` (`perfctl recipe init` writes a first one, `perfctl capture --help` shows a whole one; `cwd` is relative to the recipe file) with `device`, `limits.memory_gb` (expected peak RAM), and `ports`/`limits.disk_gb` when it serves or downloads. Run `perfctl preflight --recipe .perf/recipes/main.json` and fix every failure. Heavy jobs run only inside `perfctl capture` or `perfctl guard` (hooks block anything else, and block sudo, drivers and reboots for everyone). It captures the run with `perfctl capture --recipe .perf/recipes/main.json --out .perf/runs/base.json`. Then run `perfctl baseline set --run .perf/runs/base.json`. If perfctl refuses for noise, fix the noise first.

## 3b. Hygiene pass (quick wins before deep work)

Run `perfctl checklist`. It lists the quick wins that apply to this machine and task and have not been checked. Give the list to one agent (`pytorch-hygiene` for training, `engine-tuning` for serving): it checks each item against the code and config and records the state with `perfctl checklist --set <id>=met|unmet|na`. Each unmet item becomes one contract at low effort, in the order `perfctl checklist` prints, before any profiling-led iteration. A quick win is still a change: it gets a before, an after and a verdict.

## 4. The loop (repeat)

For iteration N (`perfctl contract next`). When unsure where you are, run `perfctl next`: it reads the files and names the step.

**Effort.** Once the breakdown exists, `perfctl next` also returns `effort`. Follow it, so a small bottleneck does not get a large team:

| Tier | When | Specialists | Lead merge | Rival causes to test | Contract critic |
| --- | --- | --- | --- | --- | --- |
| solo | `/perf-team` (one GPU, one node), no reject yet on this bottleneck | 0: `diagnosis` profiles, confirms the cause and proposes in one call | skip | 1 | no |
| low | small ceiling, first attempt | 1 | skip; the specialist's file goes to the planner | 1 | no |
| medium | in between | up to 2 | yes | 2 | no |
| high | large ceiling, or a fix was already rejected | up to 4, one from another division if the cause may lie there | yes | 3 | yes |

Profiling, diagnosis, planning and verification run at every tier. *Contract critic*: before the before run, ask a fresh `verification` agent to argue why the contract's prediction could be wrong, and have the planner answer or revise. After a reject, `untried_proposals` lists ideas already on file; give them to `diagnosis` and the lead.


1. **Profile**: `profiling-triage` writes `.perf/breakdowns/NNN.json`; every share cites its `source_tool` and an `evidence_file`. Run `perfctl rank`.
2. **Pick**: choose the top-scoring bottleneck that is not parked.
3. **Diagnose**: when `perfctl next` lists `code-intelligence` under `also_call`, run it first so the hot spots are mapped to source lines, config keys or flags. Then `diagnosis` writes `.perf/work-orders/NNN.json` with a confirmed cause and owning division.
4. **Route**: `perfctl next` returns `route` for the owning division. If it names a `lead`, call that lead with the work order and the output of `perfctl roster --applicable` and `perfctl memory search "<bottleneck>" --regime <regime>`; it names the specialists to wake. If `lead` is null, call the listed `specialists` directly.
5. **Propose**: run those specialists, in parallel when independent; each writes `.perf/proposals/NNN-<agent>.json`. When `also_call` lists `research-scout` (fixes were already rejected here), run it too: its ideas from outside the playbook arrive as a normal proposal, marked "outside the book", with sources.
6. **Merge**: where there is a lead, call it again to write `.perf/proposals/NNN-lead.json` (at most three ranked fixes).
7. **Plan**: `optimization-planner` writes `.perf/contracts/NNN.json`, with every project file the change will edit in `change.files`. The hook validates it. Fix any refusal. If the best change is one setting with several plausible values, the planner writes `change.sweep` and `autotuning-loop` runs `perfctl sweep` to pick the value by measurement.
8. **Gate**: if the change touches a live system, accuracy, or cannot be undone, call `guardrails-governance`: it writes `.perf/approval-requests/NNN.json` (exact command, reason, blast radius, rollback). Then ask the human, who runs `! perfctl approve --last` themselves.
9. **Before**: `baseline-benchmark` runs `perfctl capture --recipe <the contract's recipe file> --out .perf/runs/NNN-before.json` (and `profiling-triage` adds the mechanism metric if the recipe does not print it: `perfctl mechanism --run .perf/runs/NNN-before.json --name <metric> --iteration N --phase before --frame '<function (file.py'` sets it to the sample share of the targeted frames in the registered profile; do the same for the after run with an `after` profile taken before the verdict). When the baseline was captured in this boot with the same recipe, `perfctl verdict --before baseline` reuses it after a short drift check instead of a full before run.
10. **Change**: the contract's `owner_agent` applies exactly that change in the sandbox.
11. **After**: when the recipe starts the program from the project's files, prefer `perfctl capture-pair --contract .perf/contracts/NNN.json --recipe <recipe>` over steps 9 and 11: it swaps the changed files and alternates before and after runs, so slow drift cannot pass for a gain (`--build "<command>"` for compiled sources). Otherwise the same agents run the same `perfctl capture` into `.perf/runs/NNN-after.json`. For numeric changes, `correctness-numerics` adds its guard values.
12. **Verify**: `verification` runs `perfctl verdict ...`. On `suspicious`, rerun once and judge with `--rerun`. On reject, `perfctl verdict` puts the project's files back itself and lists them under `undo`; do what `undo.also` says for anything outside the files (services, kernel settings, containers) and look at every entry in `undo.left_alone`.
13. **Record**: `recorder` comments the setting and updates last-known-good.
14. **Stop check**: `perfctl stop-check`. If it notes the target was reached but not confirmed, run `perfctl confirm` (it captures the baseline recipe once more), then check again. If `stop` is true, go to step 5. Otherwise loop. Post one short progress line to the user per iteration.

## 5. Close

Run `perfctl close`: it sets the status, stores what later missions can learn and writes `.perf/reports/report.md` from the ledger (numbers, settings, rollbacks, what stopped the mission). `perfctl close --stopped "<reason>"` ends it on the user's word. Then call `explainer-report` to add a short summary at the user's level. If `perfctl next` named `research-scout` because every bottleneck is parked, run it once before closing. If the target was missed, list the options that need a human decision.

Never skip inventory, preflight, baseline or verification. Never apply a live change without the human's approval file. Never run a heavy job outside the guard.
