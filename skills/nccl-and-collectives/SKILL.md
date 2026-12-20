---
name: nccl-and-collectives
description: Making collectives and point-to-point transfers run near link speed - topology discovery, nccl-tests, NCCL env tuning and pitfalls, overlap and bucketing, SHARP, NIXL/NVSHMEM/GPUDirect RDMA. Use when the job is communication bound or KV transfer is slow.
---

# NCCL and collectives

Reduce how often and how much you send before trying to send it faster.

## Find the real path

```bash
nvidia-smi topo -m                         # NV#, PIX, PXB, PHB, SYS between GPUs and NICs
NCCL_DEBUG=INFO NCCL_DEBUG_SUBSYS=INIT,GRAPH,NET <cmd> 2>&1 | grep -E "NET/|Channel|Ring|Tree|via"
ibstat; ibv_devinfo                         # link state, rate
```

Red flags: `NET/Socket` when InfiniBand exists, `via SHM` or `P2P/IPC` disabled across NVLink, GPUs paired with a NIC on the other socket (SYS).

## Measure the ceiling

```bash
# nccl-tests (outside the book): report busbw, compare to link peak. Run under perfctl guard.
# From the book: the NCCL profiler plugin (NCCL_PROFILER_PLUGIN=<plugin.so>) for per-collective timings; ethtool -S <if>, iftop and nload for link traffic and errors.
all_reduce_perf -b 8 -e 4G -f 2 -g 1          # per process with mpirun/srun across GPUs and nodes
all_to_all_perf -b 8 -e 1G -f 2 -g 1
```

`ceiling_fraction` = measured busbw / link peak (NVLink per-GPU, or NIC line rate for inter-node).

## Settings worth testing (one per contract)

| Setting | When |
| --- | --- |
| `NCCL_IB_HCA`, `NCCL_SOCKET_IFNAME` | wrong or missing NIC selection |
| `NCCL_ALGO=Ring/Tree/NVLS/CollnetDirect` | small messages (Tree) vs large (Ring); NVLS on NVSwitch systems |
| `NCCL_PROTO=Simple/LL/LL128` | latency-sensitive small collectives |
| `NCCL_MIN_NCHANNELS`, `NCCL_NCHANNELS_PER_NET_PEER` | under-using links |
| `NCCL_NET_GDR_LEVEL` | GPUDirect RDMA not used |
| `NCCL_COLLNET_ENABLE=1` | SHARP in-network reduction available |

Pitfall: env vars that force an algorithm can win a microbenchmark and lose in the real job. Always confirm with the job's own step time.

## Overlap and volume

- DDP: `bucket_cap_mb`, `gradient_as_bucket_view=True`, `static_graph=True`.
- FSDP: `forward_prefetch`, `backward_prefetch=BACKWARD_PRE`, `limit_all_gathers`.
- Fewer syncs: gradient accumulation with `no_sync()`.
- Less data: BF16 gradients, PowerSGD or other compression hooks where accuracy allows.
- Mechanism metric: exposed (non-overlapped) communication ms per step from HTA `get_comm_comp_overlap()`.

## Point-to-point and KV transfer

- GPUDirect RDMA and NIXL for disaggregated prefill-to-decode KV transfer; NVSHMEM or symmetric memory for fine-grained exchange; UCX for generic transports.
- Use NIXL (async, callbacks, many backends) for streaming inference data and NCCL for bulk collective training patterns.
- Mechanism metrics: transfer latency p50/p99 and achieved GB/s per link.

## Across nodes

On a cluster mission (`platform: cluster`), `perfctl inventory --cluster` flags a node whose NIC speed or RDMA devices
differ from the rest, and `perfctl cluster nccl-log` reads `NCCL_DEBUG=INFO` output to show which host's channels fell
back to `NET/Socket`. The capture's `rank_spread_pct` shows whether one rank bounds the step. See the
multinode-measurement skill.

## RCCL on AMD

RCCL takes the NCCL environment variables and prints the same `NCCL INFO ... via NET/IB` lines, so the cluster tools and
`perfctl cluster nccl-log` read it unchanged. xGMI links play NVLink's role inside a node.
