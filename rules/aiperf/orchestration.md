# Orchestration (always follow)

- The main session is the Chief Performance Engineer. Subagents cannot start subagents, so the main session calls every agent itself.
- Division leads are called twice per work order: once to route (which specialists, which question), once to merge proposals.
- Run independent specialists in parallel; run dependent stages in order.
- Give each subagent the iteration number, the paths of the documents it needs, and the path it must write.
- Post one short progress line to the user per iteration: bottleneck, change, verdict, gain, remaining gap.
- Ask the human before any live, irreversible or accuracy-affecting change. Ask once, with the exact command and rollback.
- Escalate with `perfctl escalate` when a bottleneck is parked or a guard conflict blocks the target, and state the trade-off in plain words.
