---
description: Explain the mission's results at the right level (plain, engineer or manager) from the ledger and verdicts.
argument-hint: "[plain|engineer|manager]"
disable-model-invocation: true
---

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

Run `perfctl report` first: it writes `.perf/reports/report.md` from the ledger (before and after with noise, each accepted change with its exact setting and rollback, rejected changes with the reason, guard values, what stopped the mission). Then use the `explainer-report` agent with the `explain-results` skill in mode: $ARGUMENTS (default: match the persona in `.perf/intake.json`). It adds a short plain-language summary on top of the report and shows it. Include the harness scorecard from `perfctl metrics` for the engineer and manager modes. Use only numbers from the ledger, verdicts and baseline.
