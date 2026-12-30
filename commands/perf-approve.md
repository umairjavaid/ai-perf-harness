---
description: Explain how the human approves a live change. Claude cannot approve; the hook blocks it.
argument-hint: "[iteration]"
disable-model-invocation: true
---

Show the user the pending live change for iteration $ARGUMENTS from `.perf/approval-requests/NNN.json` (written by `guardrails-governance`): the exact command(s), the reason, the blast radius and the rollback. Then tell them to run one of these themselves, with the `!` prefix so it runs in their shell:

```
! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" approve --last --by "<their name>"
! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" approve --iteration N --command "<exact command prefix>" --by "<their name>" --rollback "<rollback command>"
```

`--last` prints the newest request and approves exactly what it shows.

Do not run this command yourself. The live-change hook refuses it from Claude.
