---
name: ledger-and-reproducibility
description: Recording every iteration so it can be reproduced from its record alone. Use after each verdict and when writing up a mission.
disable-model-invocation: true
---

# Ledger and reproducibility

`perfctl verdict` appends the iteration ledger and the tried-change ledger and ratchets the baseline. The Recorder's job is everything perfctl cannot see.

## After every accept

1. Leave a comment beside each changed setting, in the file where it lives:
   ```python
   # aiperf iter 003 (2026-12-16): NCCL_IB_HCA pinned to mlx5_0,mlx5_1. Inter-node traffic was on TCP
   # sockets; busbw 11 -> 46 GB/s, step time -22.4%. Revert only if the NIC layout changes.
   os.environ["NCCL_IB_HCA"] = "mlx5_0,mlx5_1"
   ```
2. Commit the change on a sandbox branch named `aiperf/iter-NNN`.
3. Update `.perf/last-known-good.md`: the full set of non-default settings in force now, each with its iteration number.

## After every reject

Add one line to `.perf/notes.md` saying what was learned (for example "bucket_cap_mb 100 did not help: overlap was already 92%"). The tried-change ledger already blocks the retry.

## Memory across missions

`perfctl memory promote` copies this mission's judged iterations, rejects included, into a store that later missions can search. It is safe to repeat, and skips results whose runs did not come from `perfctl capture`. Run it when a mission closes, and again after `perfctl regressed`.

`perfctl memory search <words> --regime <regime>` returns past results with the reason each one matched and which environment facts are the same or differ. Treat a hit as a prior: it can rank a proposal higher or lower, but never replaces the contract and verdict on this system. A past reject in a different environment does not block an idea.

Opinions and unverified observations belong in `.perf/notes.md`, not in the store.

The store is `~/.aiperf/experience.jsonl`. It holds change names, hypotheses and environment facts, so when you work for more than one client, give each its own with `AIPERF_MEMORY_DIR`. `perfctl memory forget --mission <id>` removes one mission.

## Reproducibility check

Pick a random accepted iteration. From its contract, recipe and comment alone, could a teammate rerun it? If not, fix the record.

For results that others will compare, MLPerf's logging rules are a good model: fixed seeds, system description, start and stop events, and every run kept, also the bad ones.
