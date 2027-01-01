# Contributing

aiperf is MIT licensed. By sending a pull request you agree that your contribution is under the same license.

## Before you start

- Read [docs/OPEN_SOURCE_BOUNDARIES.md](docs/OPEN_SOURCE_BOUNDARIES.md). This repo improves one mission on one workload. Features that coordinate many workloads or teams do not belong here.
- For anything larger than a fix, open an issue first and say which class the change is (that page lists them).

## Set up and test

Python 3.9 or later. The engine uses the standard library only. For the optional integration tests, put `py-spy` and a working Claude Code 2.1.295+ on `PATH`. The client tests use a local stand-in for the model API.

```bash
python3 scripts/build_agents.py --check   # generated agent files match spec/roster.json
python3 -m unittest discover -s tests     # unit tests
python3 evals/run.py                      # labelled cases for verdicts, contracts, gates and stop rules
python3 examples/demo_mission.py          # a whole mission with synthetic numbers
```

## Rules

- Never edit `roles/*.md`, `agents/specialist.md` or `rules/aiperf/agents.md` by hand. Edit `spec/roster.json` or `spec/base-prompt.md`, then run `python3 scripts/build_agents.py`.
- A change to a verdict, contract check, gate or stop rule needs a labelled case in `evals/cases/`. Never relabel a case to make it pass.
- Never weaken a safety check to make a run pass.
- A new agent needs a caller, tools, inputs, outputs and a success metric. A new skill needs an agent or command that uses it.
- Optimizations from outside the source book are welcome: mark them "outside the book" and link the source.
- Do not claim that something is validated without before and after evidence in [docs/VALIDATION.md](docs/VALIDATION.md).
- Add a line to [CHANGELOG.md](CHANGELOG.md) for anything a user would notice.

## Good first contributions

A labelled case where the engine judges wrongly, a recorded mission on hardware listed as "Not validated" in [docs/VALIDATION.md](docs/VALIDATION.md), or a profiler output that a parser in `scripts/aiperf/` does not read.
