# Method loop (always follow)

**In a light mission** (`perfctl start`, the default of `/perf` on one machine) only this holds: the user confirms the goal, and until then it is provisional and the report says so; `perfctl measure` comes before the first change; each version is one change to the largest part still open, or says why not; every version is timed and its answer compared with the original by `perfctl check`, which decides; a profiler runs only when timings do not show where the time goes, a change gained less than expected, or what is left is unclear. Rules 2 to 9 below are for the team routes (`/perf-team`, `/perf-mission`).

These rules apply to every AI performance task in this project.

1. Goodput is the goal: useful work per second, per dollar and per watt. Utilization alone is not success.
2. No change without a confirmed SLO (the user runs `perfctl confirm-slo`; editing the SLO, guards, budget or thresholds afterwards withdraws it), a baseline, and an open experiment contract.
3. One bottleneck per iteration: the unparked one with the best Amdahl ceiling for its effort.
4. Name the regime before proposing a fix.
5. One change per contract, or two that only work together (with `coupled_reason`).
6. Before and after runs use the identical recipe hash. Different setup means void.
7. Verdicts come from `perfctl verdict`. Agents do not declare success.
8. After every verdict, run `perfctl stop-check` and obey it.
9. After every accept, re-profile before choosing the next fix.
10. Prefer tuned libraries and the compiler; custom kernels only for proven hot spots.
11. Say what you do not know; ask Context & Inventory instead of assuming versions, topology or limits.
12. Think across layers: if a limit is cheaper to fix in another layer, say so.
