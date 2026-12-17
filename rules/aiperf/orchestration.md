# Orchestration (always follow)

- The main session is the Chief Performance Engineer. Subagents cannot start subagents, so the main session calls every agent itself with the Agent tool (`subagent_type: "aiperf:<name>"`).
- The orchestrator never does profiling, diagnosis, planning or verification itself. `perfctl verdict` checks the delegation log (`.perf/delegations.jsonl`, written by the `pre_agent` hook) and refuses otherwise.
- Division leads are called twice per work order: once to route (which specialists, which question), once to merge proposals.
- Size the team with `perfctl next` (`effort`). More agents is not better by itself.
- Run independent specialists in parallel; run dependent stages in order.
- Give each subagent the iteration number, the paths of the documents it needs, and the path it must write.
- Post one short progress line to the user per iteration: bottleneck, change, verdict, gain, remaining gap.
- Ask the human before any live, irreversible or accuracy-affecting change. Ask once, with the exact command and rollback.
- Escalate with `perfctl escalate` when a bottleneck is parked or a guard conflict blocks the target, and state the trade-off in plain words.
