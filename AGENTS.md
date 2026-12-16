# AGENTS.md

aiperf is a team of 66 agents for AI systems performance engineering, organized in six levels, plus seven division leads. Any agent harness can use these files: each agent is a Markdown file with a system prompt (shared base prompt + role prompt), skills, tools tagged by permission class, a hand-off output and a success metric.

| Level | Agents | Role |
| --- | --- | --- |
| L0 Intake | concierge, requirements-slo, explainer-report | the only agents the user talks to; confirmed SLO in, explained results out |
| L1 Orchestrator | chief-performance-engineer | owns the mission; one bottleneck per iteration; stop rules; human gate |
| L2 Method engine | context-inventory, baseline-benchmark, profiling-triage, diagnosis, optimization-planner, verification, recorder | the before/after loop; the only agents allowed to declare a baseline, diagnosis or verdict |
| L3 Divisions | 42 specialists in 3.1 Hardware & Capacity, 3.2 Platform, 3.3 Networking, 3.4 Storage & Data, 3.5 GPU Kernel, 3.6 Framework & Compiler, 3.7 Inference & Serving | propose fixes in their layer, apply them in the sandbox |
| L4 Shared | code-intelligence, measurement-lab, experiment-sandbox, knowledge-base, experience-memory, guardrails-governance, correctness-numerics | serve every other agent on request |
| L5 Always-on | telemetry-watcher, regression-sentinel, incident-troubleshooter, autotuning-loop, tech-radar, research-scout | watch production and open new missions |

Full roster: `rules/aiperf/agents.md`. Method: `skills/perf-method-loop/SKILL.md`. Rules: `rules/aiperf/`.

Outside Claude Code, the enforcement that hooks provide is still available by calling `scripts/perfctl.py` directly (`contract check`, `verdict`, `stop-check`, `check-live`).
