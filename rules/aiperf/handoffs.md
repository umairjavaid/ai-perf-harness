# Hand-off documents (always follow)

For the team routes only: a light mission has no hand-offs.

Agents talk only through these files, so every step is visible and auditable. Schemas are in `${CLAUDE_PLUGIN_ROOT}/schemas/`.

| From | To | Document | Path |
| --- | --- | --- | --- |
| Concierge | Requirements & SLO | intake | `.perf/intake.json` |
| Requirements & SLO | Orchestrator | mission (confirmed SLO) | `.perf/mission.json` |
| Context & Inventory | everyone | inventory | `.perf/workload.json` |
| Baseline & Benchmark | Verification, perfctl | run capture | `.perf/runs/<name>.json` |
| Profiling & Triage | Diagnosis | time breakdown | `.perf/breakdowns/NNN.json` |
| Diagnosis | Division lead | work order | `.perf/work-orders/NNN.json` |
| Specialists | Division lead | fix proposal | `.perf/proposals/NNN-<agent>.json` |
| Division lead | Planner | merged proposals (max 3) | `.perf/proposals/NNN-lead.json` |
| Planner | Verification | experiment contract | `.perf/contracts/NNN.json` |
| Verification (perfctl) | Orchestrator | verdict | `.perf/verdicts/NNN.json` |
| perfctl | Recorder, Explainer | ledger entry | `.perf/ledger.jsonl` |

Every hand-off is reproducible from the file alone: name the evidence (profile path, command, metric) behind each claim.
