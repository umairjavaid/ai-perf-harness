---
name: multinode-measurement
description: Measuring one distributed job fairly across nodes - declaring a cluster mission, the cluster inventory and the odd node out, capturing through srun in your own allocation (or fake local nodes), slowest-rank outcomes and rank spread, NCCL transport per host, stragglers, and what is never done to shared machines. Use when the workload runs on more than one node.
---

# Multi-node measurement

A distributed job is as fast as its slowest rank, and a cluster is shared. Both facts shape every measurement. This
support is **implemented and tested on fake local nodes; not yet validated on a real cluster**.

## Declare the cluster

In `.perf/workload.json`:

```json
{"platform": "cluster", "nodes": 4, "gpus": 32,
 "cluster": {"launcher": "slurm", "nodes": 4, "procs_per_node": 8}}
```

| launcher | what perfctl does | what stays human |
| --- | --- | --- |
| `slurm` | runs `srun` inside the allocation you are in (`SLURM_JOB_ID` must be set) | requesting nodes (`sbatch`, `salloc`), cancelling jobs |
| `k8s-job` | `perfctl cluster manifest --image IMG -- cmd` renders an indexed Job | `kubectl apply` of it (a live change), cleanup |
| `local-fake` | N fake nodes x K processes on this machine, for trying the path without a cluster | nothing |

## Study every node first

`perfctl inventory --cluster` runs the read-only probe on each node and merges it. The odd node out is a finding:
another driver or CUDA version, a slower NIC, fewer RDMA devices, fewer GPUs (blocking), a GPU much hotter than the
median node. Fix or exclude that node before measuring; a capture refuses to start while a blocking finding stands or
the inventory's node count differs from workload.json.

## Capture

The recipe's command runs once per rank through the launcher. Each rank prints its JSON rows; perfctl adds the rank
when the launcher does not. Per trial the outcome is the slowest rank's value, and the run records `ranks` (rank
medians, the slowest rank and node, `rank_spread_pct`) and the cluster's fingerprint. `rank_spread_pct` is also a
mechanism metric, so a fix for a straggler can predict and check it.

The verdict voids a before/after pair whose node sets differ (another allocation, or a node whose driver or NIC
changed between them) and warns when one rank is more than 10% off the fastest.

## Finding the slow path

- `NCCL_DEBUG=INFO` output, read with `perfctl cluster nccl-log FILE`, shows which transport each host's channels use.
  A host on `NET/Socket` while the others use `NET/IB` is the usual cause of a slow all-reduce.
- nccl-tests as a recipe (`all_reduce_perf`, parsed with `parse.format: regex` on the "Avg bus bandwidth" line) gives
  collective bandwidth as the outcome.
- nsys on a sample of ranks (the slowest and one typical) rather than all of them.

## Never on shared machines

- Remote work is read-only unless it runs inside a job in your own allocation.
- Commands on many hosts at once (`pdsh`, `clush`, Ansible, `for ...; do ssh` loops, `xargs ... ssh`) are live: the hooks
  block them without a human approval, even when each host would only be read. Ask for one node at a time instead.
- Node settings (sysctl, NIC rings, drivers) are live and need a per-node approval. Never drain, reboot or cancel
  anything that is not the mission's own.
