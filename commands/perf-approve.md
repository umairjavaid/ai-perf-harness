---
description: Explain how the human approves a live change. Claude cannot approve; the hook blocks it.
argument-hint: "[iteration]"
---

Show the user the pending live change for iteration $ARGUMENTS: the exact command(s), the blast radius from `guardrails-governance`, and the rollback. Then tell them to run it themselves, with the `!` prefix so it runs in their shell:

```
! python3 <harness>/scripts/perfctl.py approve --iteration N --command "<exact command prefix>" --by "<their name>" --rollback "<rollback command>"
```

Do not run this command yourself. The live-change hook refuses it from Claude.
