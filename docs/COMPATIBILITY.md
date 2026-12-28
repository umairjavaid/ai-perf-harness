# Compatibility: public engine interfaces

The engine must be drivable by other systems (a CI job, a cron loop, a future commercial control plane) without code changes or private hooks. This page lists the interfaces that exist today and what must be done before they can be called stable.

Status labels: **Exists** (works today), **Unstable** (works, no compatibility promise yet), **Planned**.

## Interfaces today

| Need (charter Part 4) | Interface | Status |
| --- | --- | --- |
| Start a mission | `perfctl init`, then `/perf "<goal>"` in Claude Code. Headless starts (`claude -p`, the SDK) and modes that do not ask are refused until isolation is demonstrated (D-026) | Exists, Unstable. SLO confirmation is human-only (`perfctl confirm-slo --by <name>`) and must stay so |
| Read mission state | `perfctl --json status`; files in `.perf/` (`mission.json`, `ledger.jsonl`) | Exists, Unstable |
| Read one mission as a whole | `perfctl --json story`, also written to `.perf/reports/story.json` at the end of a mission (schema `aiperf.story/1`) | Exists, Unstable |
| Read many missions | `perfctl --json missions <folders>` (schema `aiperf.missions/1`), with estimated dollars in `cost.usd` (null when not known); reads only, keeps no list of projects | Exists, Unstable |
| Read results and verdicts | `.perf/verdicts/`, `.perf/ledger.jsonl`, `.perf/tried.jsonl`; `perfctl report` writes Markdown only | Exists, Unstable |
| Retrieve benchmark records | `.perf/runs/*.json` (captures with recipe hash and digests), `.perf/baseline.json`, `baselines.jsonl` | Exists, Unstable |
| Repeat an experiment | `perfctl reproduce N [--to folder]`, also with `--json`; `.perf/provenance/*.json` (schema `aiperf.provenance/1`) | Exists, Unstable |
| Budgets and stop conditions | `mission.json` thresholds; `perfctl stop-check` (always JSON; `--exit-code` exits 3 when a stop rule fires) | Exists, Unstable |
| Resume a mission | `perfctl next` (always JSON) names the next step from the files | Exists, Unstable |
| Run a regression check | `perfctl regress --recipe F`, exit code 3 on a regression beyond noise | Exists, Unstable |
| Machine-readable output | global `perfctl --json` flag; `status`, `metrics`, `doctor`, `baseline` honour it, and `next`, `stop-check`, `failures` always print JSON | Exists; `report` has no JSON form |
| Hand-off formats | `schemas/*.schema.json` (breakdown, contract, mission, proposal, run, work-order) | Exists, Unstable |
| Scorecard | `perfctl --json metrics` | Exists, Unstable |

## Before calling them stable (P1)

1. Add a `schema_version` to every `perfctl --json` output and every `.perf/` file the engine writes.
2. Document exit codes for every command (today `regress` and `stop-check --exit-code` use 3; others are undocumented).
3. Make every read command honour `--json`, with a test per command.
4. Add a JSON form of `perfctl report`, and contract tests: a fixture `.perf/` directory and the expected JSON for `status`, `next`, `stop-check`, `report`, `metrics`.
5. Semantic versioning for the plugin (now 0.3.0-beta.1). A breaking change to a stable interface needs a major version and a note in [DECISIONS.md](DECISIONS.md).

## Rules

- No interface may require a hosted service, account or licence key.
- The commercial platform uses these interfaces only. If it needs something they do not offer, the interface is added here, in the open repo, with tests.
- Human-only switches (`.perf/approvals/`, SLO confirmation, sandbox marks) stay human-only for every caller, including a remote approval service, which may only relay a human's decision.
