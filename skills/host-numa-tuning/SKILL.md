---
name: host-numa-tuning
description: Making the host invisible to the GPU - NUMA-local CPU and memory binding, pinned memory, IRQ and NIC affinity, hugepages, CPU governor, swap, memlock, isolating system tasks. Use when timelines show host-side stalls or jitter.
---

# Host and NUMA tuning

## Detect

- `nvidia-smi topo -m` shows each GPU's CPU and NUMA affinity.
- Nsight Systems OS runtime rows: long `cudaMemcpy` from pageable memory, CPU thread migrations, page faults.
- `mpstat -P ALL 1` (outside the book), `vmstat 1`, `perf stat -e context-switches,cpu-migrations,page-faults`.

## Fixes (sandbox first; host-wide settings are live on shared machines)

| Fix | How |
| --- | --- |
| Bind each rank to its GPU's NUMA node | `numactl --cpunodebind=N --membind=N`, or `torchrun` with `--local-ranks-filter` plus a launcher wrapper |
| Pinned host memory | `pin_memory=True`, `tensor.pin_memory()`, `non_blocking=True` copies |
| IRQ and NIC affinity | `irqbalance` off for NIC IRQs; set `/proc/irq/*/smp_affinity_list` to the NIC's NUMA node |
| Transparent hugepages | `madvise` or `always` per workload; test both |
| CPU governor and C-states | `performance` governor; limit deep C-states for latency-critical serving |
| Swap | `vm.swappiness=1` or no swap on training nodes |
| Max locked memory | `ulimit -l unlimited` for RDMA and pinned memory |
| Allocator | jemalloc or tcmalloc for Python-heavy data loading |
| Isolation | keep system daemons off the cores used by data loader workers (`isolcpus`, cgroups `cpuset`) |

Only the user can mark the host as a sandbox, and only when it is a dedicated test machine: they run `! perfctl sandbox --host on --by <name>`. Nothing in `mission.json` does it. Otherwise the live-change hook will ask for a human approval for `sysctl -w`, `/proc` and `/sys` writes and `cpupower`.
