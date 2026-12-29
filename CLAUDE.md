# CLAUDE.md

This repository is **aiperf**, a Claude Code plugin and agent harness for AI systems performance engineering. Structure follows ECC (agents, skills, commands, hooks, rules), narrowed to one domain.

## Product charter and decision rules

`docs/CHARTER.md` is the governing project charter (adopted 2026-12-19). This repo is the open-source engine: a complete AI performance engineer for one workload. A commercial platform for many workloads may come later, in a separate repo, only after customer validation. Read `docs/OPEN_SOURCE_BOUNDARIES.md` before adding a feature.

- Classify every feature before building it: OPEN SOURCE CORE, SHARED INTERFACE / INTEGRATION, COMMERCIAL PLATFORM, CONSULTING / CUSTOMER IMPLEMENTATION or NOT NECESSARY. For significant architectural work, state the class and the reason in the PR before implementing.
- Anything that improves one mission, or its safety, correctness or reliability, belongs here. Never move an agent, skill, profiler, verification or safety feature behind a paid product, and never make a mission depend on a hosted service or an account.
- Anything that coordinates many independent workloads or teams (registry, shared GPU queue, cross-team knowledge, remote approvals) is not built here. Expose what it would need as a documented CLI or JSON interface instead (`docs/COMPATIBILITY.md`).
- Do not add agents to grow the count. A new agent needs a caller, tools, inputs, outputs and a success metric.
- Never claim a capability is validated without a row in `docs/VALIDATION.md` with before and after evidence. Say "implemented", "partial" or "planned" exactly.
- Licensing changes, public releases, production changes and changes to the open or commercial boundary need the owner's approval. Record decisions in `docs/DECISIONS.md`.
- Keep `docs/ARCHITECTURE.md` and `docs/ROADMAP.md` current in the PR that changes a subsystem or finishes a roadmap item. No em dashes in project docs (`docs/CHARTER.md` is kept verbatim as the owner wrote it).

## Layout

- `spec/roster.json` is the single source of truth for the 39 agents and 4 division leads. Every tool entry needs a real `cmd` or `file`; `applies_when` says which machines and tasks an agent fits. Every agent must be named by a command, a skill, a rule or `nextstep.py` (a repo test checks it): the main session starts every agent, so delegations are logged and gated in one place. Edit it, then run `python3 scripts/build_agents.py`. The agents' files are in `roles/`; Claude Code lists only `agents/specialist.md`, through which all are called (D-039). Never edit `roles/*.md`, `agents/specialist.md` or `rules/aiperf/agents.md` by hand.
- `spec/base-prompt.md` is the shared base prompt every agent inherits; `spec/lead-prompt.md` is the division lead role.
- `scripts/perfctl.py` + `scripts/aiperf/` is the deterministic engine: mission state, contract checks, verdicts, baseline ratchet, ledgers, stop rules, live-command classification (`livecheck.py`, and `destructive.py` for commands that destroy, publish or leak something), shell-write rules shared by both edit hooks (`shellwrite.py`, and `pywrites.py` for inline Python), file snapshots and automatic undo (`snapshot.py`), the one-step write of a verdict (`journal.py`), the lock on timing (`window.py`), what a run used and how to repeat it (`provenance.py`), output comparison (`outputs.py`), hardware inventory (`hwprobe.py`), platform adapters (`platforms/`: inventory, telemetry, run, profilers and guard limits per kind of hardware; every adapter must pass `tests/test_platforms.py` from recorded output), load on live systems (`liveload.py`), failure-point preflight (`preflight.py`), the resource guard (`guard.py`; `containers.py` for what goes through Docker), the heavy-job gate (`heavycheck.py`), the environment a job gets (`jobenv.py`) and the cleaner for stored text (`redact.py`), the refusal of unattended missions (`attended.py`), the team filter (`roster.py`), the machine check (`doctor.py`), recipe templates (`recipes.py`), the quick-win checklist (`checklist.py`, items in `spec/checklist.json`), the scenario cards (`scenarios.py`, cards in `spec/scenarios.json`; after an edit run `perfctl scenario --markdown > docs/SCENARIOS.md`), experimental flags (`flags.py`), hybrid candidate search (`search.py`), Nsight Compute labels (`ncu.py`), token-distribution checks (`distmatch.py`), profiler setup without sudo (`tools.py`), the light route (`light.py`), reasons to doubt a gain (`doubts.py`), the record that code keeps after `/perf` while Claude works freely (`trace.py`, D-038), the reminders with that flag off (`nudge.py`), what a measuring command printed and which number the user means (`fields.py`), which agents answered (`delegation.py`), the specialist that the light route calls, its brief and the table of routes (`specialist.py`; after an edit of the roster or the cards run `perfctl routes --markdown > docs/ROUTES.md`), when to ask for help (`route.py`) and the report (`report.py`). Standard library only, Python 3.9+.
- `scripts/hooks/` are the Claude Code hooks; `hooks/hooks.json` registers them for the plugin.
- `docs/REFERENCE.md` holds how the parts work, `README.md` presents the product: the AI performance engineer first, then what is enforced (and on which route), hooks, commands and `perfctl` at a glance. Do not cut these sections to shorten it; keep its counts and claims equal to the code, and benchmark cases out of it. The version is in `scripts/aiperf/__init__.py`, both files of `.claude-plugin/`, the changelog and the install commands (`tests/test_release.py`).
- The benchmark, datasets and training runs live in a separate repo (umairjavaid/aiperf-bench). This repo holds harness files only: never add benchmark cases, solutions, keys or run records here.
- `skills/<name>/SKILL.md` (frontmatter: name, description), `commands/<name>.md` (frontmatter: description), `rules/aiperf/*.md`, `schemas/*.schema.json`, `contexts/`.

## Tests

```bash
python3 scripts/build_agents.py --check
python3 -m unittest discover -s tests -v
python3 evals/run.py
python3 examples/demo_mission.py
```

## Conventions

- Agent frontmatter: `name`, `description`, `tools` (comma-separated scalar), `model`.
- Do not add `agents` or `hooks` fields to `.claude-plugin/plugin.json`: agents are auto-discovered and `hooks/hooks.json` loads by convention (declaring it duplicates the hooks).
- Every behavior rule that can be checked by code belongs in perfctl or a hook, with a test, not only in prose.
- Human-only switches (SLO confirmation, sandbox marks, pause, approvals) live in `.perf/approvals/` and are written only by perfctl commands the hook refuses from Claude. Never move one back into a file an agent can edit.
- Early Access is attended only (D-028): no document may show or suggest a run without permission prompts until SAFE-6 is done.
- Safety first: nothing heavy runs before `perfctl inventory` and `perfctl preflight`, and only inside the resource guard. Never weaken these to make a run pass.
- A change to a verdict, contract check, live gate or stop rule needs a labelled case in `evals/cases/`. Never relabel a case to make it pass.
- Every kept change needs a measured before and after with the identical recipe and a check that the answer is the same, in every mode. A profiler runs when it is needed (D-013): the light route asks for one only when timings do not show where the time goes, a change gained less than expected, or what is left is unclear. A contract verdict (quick and full mode) still needs a profile.
- The light route (`scripts/aiperf/light.py`, `commands/perf.md`) is the default on one machine: one main session, no contracts, no hand-off files. Since D-038 code keeps the record (`trace.py`), and since D-039 AIPERF says almost nothing during the work (flag `quiet`; the principles are in `contexts/principles.md`): anything added to `commands/perf.md` or a hook's text needs a comparison that it helps; the steps are in `contexts/light-route.md` (`perfctl how`) and hold for `perfctl start`. Keep it short: every command and line of text there costs tokens in every mission. perfctl names the one specialist that fits the largest part (`specialist.py`, D-032) and the main session calls it as a step; it advises in its own context, at most three calls a mission, none for an ordinary program until two tries gained nothing. The method is one change per check, to the largest part still open, with the scenario card that fits (D-029). Claude is free in its ideas; perfctl decides, records each version and warns about the order, but never refuses because of it. Nothing on this route may make Claude do less or stop earlier than it would alone, except for safety, a correct answer or the record.
- Keep the design's rigor in the team routes: before/after with an identical recipe, one change per contract, per-agent success metrics, and the seven stop rules.
- Engine changes that must earn their place go behind a flag in `aiperf/flags.py` (off by default, `AIPERF_FLAG_<NAME>` or `config/flags.json`), with labelled cases that set the flag and a pre-registered with-and-without comparison. A flag defaults on only after that comparison and a real-hardware check pass; keep `config/flags.json` as `{}` in the repo.
- Hybrid search (`perfctl search`, flag `parallel_search`) runs several candidates per round only on cheap, isolated layers (`contract.PARALLEL_LAYERS`); heavy layers (`SERIAL_LAYERS`) stay one change per contract. Timing never shares a device, and the winner still goes through before, after and `perfctl verdict`.
