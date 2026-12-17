---
description: Explain the mission's results at the right level (plain, engineer or manager) from the ledger and verdicts.
argument-hint: "[plain|engineer|manager]"
---

Use the `explainer-report` agent with the `explain-results` skill in mode: $ARGUMENTS (default: match the persona in `.perf/intake.json`). Write `.perf/reports/<date>.md` and show the summary. Include the harness scorecard from `perfctl metrics` for the engineer and manager modes. Use only numbers from the ledger, verdicts and baseline.
