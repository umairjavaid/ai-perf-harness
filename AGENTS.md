# AGENTS.md

aiperf is a team of 39 agents for AI systems performance engineering, organized in six levels, plus 4 division leads. Any agent harness can use these files: each agent is a Markdown file with a system prompt (shared base prompt + role prompt), skills, tools (each one a real command or file, tagged by permission class), a hand-off output and a success metric.

| Level | Agents | Role |
| --- | --- | --- |
| L0 Intake | intake, explainer-report | the only agents the user talks to; SLO in (the user confirms it), explained results out |
| L1 Orchestrator | chief-performance-engineer | owns the mission; one bottleneck per iteration; stop rules; human gate |
| L2 Method engine | context-inventory, baseline-benchmark, profiling-triage, diagnosis, optimization-planner, verification, recorder | the before/after loop; the only agents allowed to declare a baseline, diagnosis or verdict |
| L3 Divisions | 19 specialists in 3.1 Hardware & Capacity, 3.2 Platform, 3.3 Networking, 3.4 Storage & Data, 3.5 GPU Kernel, 3.6 Framework & Compiler, 3.7 Inference & Serving | propose fixes in their layer, apply them under a contract |
| L4 Cross-cutting checks | guardrails-governance, correctness-numerics, code-intelligence | called by the orchestrator at a named step: the gate, the numeric check, mapping hot spots to code |
| L5 On demand | regression-sentinel, incident-troubleshooter, autotuning-loop, research-scout | called by a command or when the loop asks: regression check, incident triage, one-parameter sweeps, ideas from outside the playbook |

The main session starts every agent, so each delegation is logged and gated in one place. Every agent has a caller: a command, a step of the loop, or `perfctl next`. A repo test fails if an agent exists that nothing names. `perfctl roster --applicable` lists the agents that fit this machine and task; the rest are not called.

Full roster: `rules/aiperf/agents.md`. Method: `skills/perf-method-loop/SKILL.md`. Rules: `rules/aiperf/`.

Outside Claude Code, the enforcement that hooks provide is still available by calling `scripts/perfctl.py` directly (`doctor`, `contract check`, `verdict`, `stop-check`, `check-live`).
