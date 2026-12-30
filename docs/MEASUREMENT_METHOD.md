# Measurement methodology

## Measure the outcome first

Use the actual service or training outcome as the recipe metric. The existing
`capture-pair` and `try` paths alternate before and after versions in
before/after, after/before order. The default uses repeated looks and a
round-level interval. Fixed `--rounds` runs use a single final look. Keep
warm-up, request mix, seeds, load, machine allocation and measurement
boundaries consistent. Repeat on independent sessions and machines before
making production claims. Alternation cannot eliminate carryover, cache
effects, workload changes or correlated background load.

## Interpret timelines

GPU kernel durations can overlap each other and host work. Summing them or
multiplying their shares by GPU utilization does not establish an end-to-end
Amdahl ceiling. Use `perfctl timeline` on a Chrome trace with a step window
in the trace's microsecond timestamp coordinates.

```bash
perfctl timeline --trace trace.json --device 0 --start-us 1000 --end-us 2000 --frame attention
```

The result reports union and overlap of selected GPU intervals on one device.
Exclusive GPU coverage is a diagnostic clue. Establish dependencies and
host/device waits in a timeline viewer before claiming exposed elapsed time.
For each breakdown item use `share_basis: elapsed_exposed` only when its
share is measured against end-to-end elapsed time with overlap accounted
for. Use `device_time` for device activity shares and `unknown` otherwise.
Only elapsed-exposed shares receive Amdahl ceilings or contribute to automatic
diminishing-return stopping. Unknown shares remain useful as exploratory
ranking hints. Even an elapsed share assumes the rest of the system stays
constant when estimating a ceiling.

## Specify workload and quality constraints

Confirm the target and guards before measuring. Use representative request
sizes, concurrency, arrival patterns and data distributions. For serving,
consider p99 latency, throughput, error rate, quality and cost per successful
request. For training, check convergence or held-out quality alongside step
time and memory. A short loss check alone cannot establish convergence.

Map numeric measurements to recipe `parse.guards` and declare their limits
in the mission and contract. A workload driver can print separate named
metrics for each scenario. The verdict checks observed guard extrema across
captured rows and rounds, so a failing scenario cannot be hidden by a median.
A driver must actually emit the metrics for each required scenario. Missing
guards in a measured row fail the check. Run independent missions for different
load regimes and retain their results when a single driver cannot cover them.

## Test interacting changes

A change can be one coherent bundle of files or settings when the hypothesis
requires it. Describe the bundle and rollback in the contract. For exploratory
factorial experiments, measure baseline, A, B and A+B in randomized order
within each independent block. Save the matched block medians in a JSON list:

```json
[
  {"baseline": 100, "a": 97, "b": 96, "both": 89},
  {"baseline": 101, "a": 99, "b": 97, "both": 91},
  {"baseline": 99, "a": 96, "b": 95, "both": 90}
]
```

```bash
perfctl interaction --blocks blocks.json --direction lower
```

The interaction is in original metric units. Its interval is exploratory and
assumes independent blocks. Validate the chosen bundle with a fresh
before/after mission and all guards. This analysis does not automatically
accept a change.

## Evaluate the agent team

Compare plain Claude Code, the light route and the full team on unseen
workloads with the same model, tools, time and resource budgets. Record all
attempts, including failures and unfinished missions. Independently remeasure
final versions and report quality, false accepts, elapsed time, tokens and
compute cost. Use the separate benchmark's team-size experiments for this
comparison. Unit tests and synthetic traces cannot establish the team's
real-world advantage.
