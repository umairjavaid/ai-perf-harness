# CLAUDE.md

This repository is **aiperf**, a Claude Code plugin and agent harness for AI systems performance engineering. Structure follows ECC (agents, skills, commands, hooks, rules), narrowed to one domain.

## Layout

- `spec/roster.json` is the single source of truth for the 36 agents and 4 division leads. Every tool entry needs a real `cmd` or `file`; `applies_when` says which machines and tasks an agent fits. Every agent must be named by a command, a skill, a rule or `nextstep.py` (a repo test checks it): agents cannot call each other and nothing runs in the background. Edit it, then run `python3 scripts/build_agents.py`. Never edit `agents/*.md` or `rules/aiperf/agents.md` by hand.
- `spec/base-prompt.md` is the shared base prompt every agent inherits; `spec/lead-prompt.md` is the division lead role.
- `scripts/perfctl.py` + `scripts/aiperf/` is the deterministic engine: mission state, contract checks, verdicts, baseline ratchet, ledgers, stop rules, live-command classification, hardware inventory (`hwprobe.py`), failure-point preflight (`preflight.py`), the resource guard (`guard.py`), the heavy-job gate (`heavycheck.py`), the team filter (`roster.py`), the machine check (`doctor.py`), recipe templates (`recipes.py`), the quick-win checklist (`checklist.py`, items in `spec/checklist.json`), profiler setup without sudo (`tools.py`) and the report (`report.py`). Standard library only, Python 3.9+.
- `scripts/hooks/` are the Claude Code hooks; `hooks/hooks.json` registers them for the plugin.
- `bench/` is the self-improvement benchmark built from the book: diagnose cases, simulators, planted-bottleneck workloads and cloud specs, with a held-out test split whose keys are sealed (see `bench/README.md`). Never commit plain test keys, the salt or `bench/solutions` hints into prompts or skills.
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
- Safety first: nothing heavy runs before `perfctl inventory` and `perfctl preflight`, and only inside the resource guard. Never weaken these to make a run pass.
- A change to a verdict, contract check, live gate or stop rule needs a labelled case in `evals/cases/`. Never relabel a case to make it pass.
- No verdict without a profile: every mode profiles before a change and again after an accepted one (`perfctl verdict` enforces it). Never add a mode or threshold that skips it.
- Keep the design's rigor: before/after with an identical recipe, one change per contract, per-agent success metrics, and the seven stop rules.
