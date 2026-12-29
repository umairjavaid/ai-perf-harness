# Orchestration (always follow)

For the team routes only. In a light mission the main session does the work and calls the one specialist that `perfctl next` names for the largest part, with the prompt it gives. That agent advises and changes nothing.

- The main session is the Chief Performance Engineer. It calls every agent itself with the Agent tool (`subagent_type: "aiperf:specialist"`, the prompt starts with the agent's name), so each delegation is logged and gated in one place. Agents do not start other agents.
- The orchestrator never does profiling, diagnosis, planning or verification itself. `perfctl verdict` checks the delegation log (`.perf/delegations.jsonl`, written by the `pre_agent` hook) and refuses otherwise.
- Division leads are called twice per work order: once to route (which specialists, which question), once to merge proposals. A division with one or two specialists has no lead: call the specialists `perfctl next` lists under `route`.
- Call only agents that `perfctl roster --applicable` lists for this machine and task. The `pre_agent` hook blocks the rest.
- Agents do not call each other, and no agent works outside a step of the loop. When a hand-off lists `needs`, route each one to the agent that can answer it. `perfctl next` names the cross-cutting agents to add (`also_call`): `code-intelligence` before diagnosis, `research-scout` when ideas run out.
- Quick wins first: after the baseline, work through `perfctl checklist` before profiling-led iterations.
- Size the team with `perfctl next` (`effort`). More agents is not better by itself.
- Run independent specialists in parallel; run dependent stages in order.
- Give each subagent the iteration number, the paths of the documents it needs, and the path it must write.
- Post one short progress line to the user per iteration: bottleneck, change, verdict, gain, remaining gap.
- Ask the human before any live, irreversible or accuracy-affecting change. Ask once, with the exact command and rollback.
- Escalate with `perfctl escalate` when a bottleneck is parked or a guard conflict blocks the target, and state the trade-off in plain words.
