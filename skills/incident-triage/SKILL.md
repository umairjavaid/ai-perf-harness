---
name: incident-triage
description: Ranking likely causes of failures in AI jobs - hangs, NCCL timeouts, NaN loss, ECC and XID errors, OOMs, stragglers, storage and network faults - from logs, metrics and DCGM health, and planning restart and recovery. Use after a failure or for training resilience.
---

# Incident triage

Name the most likely causes, ranked, each with evidence. Do not fix in production; propose.

## Evidence to collect (observe only)

```bash
dmesg -T | grep -Ei "xid|nvrm|ecc|nvlink|mlx5|oom" | tail -50
nvidia-smi -q -d ECC,RETIRED_PAGES,ROW_REMAPPER,PERFORMANCE
dcgmi health -c; dcgmi diag -r 1
journalctl -u nvidia-fabricmanager --since "2 hours ago"   # NVSwitch systems
```

Job logs: last successful step, rank that failed first, NCCL watchdog messages (`TORCH_NCCL_ASYNC_ERROR_HANDLING`, `NCCL_DEBUG=WARN`), Python tracebacks.

## Signatures

| Signature | Likely cause |
| --- | --- |
| XID 79 / fallen off the bus | GPU hardware or power; drain node |
| XID 48/63/64, rising ECC counts | memory errors; check row remapping, drain if uncorrectable |
| NCCL timeout, one rank stuck | that rank hung (data, deadlock) or its link failed |
| Loss NaN after N steps | LR spike, precision overflow, bad batch; check grad norms |
| OOM after hours | fragmentation or a leak (growing caches, logged tensors) |
| Slow rank, no errors | thermal or power throttling, PCIe downtrained link |

## Resilience planning

Health checks before launch (`dcgmi diag`), automated restart from the latest checkpoint (torchrun elastic, SLURM requeue), node exclusion lists, checkpoint cadence from `storage-and-dataloader`. Restart policy changes on shared clusters are live and need approval.

## Stragglers and hangs on many nodes

Start from the cluster inventory (`perfctl inventory --cluster`): a node with another driver, a slower NIC or hotter GPUs
is the first suspect. Then the per-rank capture names the slowest rank and its node, and `perfctl cluster nccl-log`
shows a host on the socket path. Never drain or reboot a node yourself: hand the evidence to the platform team with
`perfctl handoff` (team-handoff skill).
