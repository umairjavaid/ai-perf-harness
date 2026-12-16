---
name: ledger-and-reproducibility
description: Recording every iteration so it can be reproduced from its record alone - ledger entries, last-known-good, tried-change ledger, and comments beside non-obvious settings. Use after each verdict and when writing up a mission.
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

## Reproducibility check

Pick a random accepted iteration. From its contract, recipe and comment alone, could a teammate rerun it? If not, fix the record.
