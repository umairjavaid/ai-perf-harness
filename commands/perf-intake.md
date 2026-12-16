---
description: Intake only - detect persona and task type, then turn the goal into a confirmed SLO, guards, constraints and budget in .perf/mission.json.
argument-hint: "[goal]"
---

Goal: $ARGUMENTS

1. If `.perf/` does not exist, run `perfctl init --title "<short goal>"`.
2. Use the `concierge` agent to classify persona, task type, urgency and risk; it writes `.perf/intake.json`.
3. Use the `requirements-slo` agent with the `slo-elicitation` skill to draft `.perf/mission.json`.
4. Show the user each target, guard, constraint and the budget as a short list, with defaults marked, and ask for confirmation. Do not mark the mission active until they confirm.
