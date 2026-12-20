---
name: gpu-runtime-config
description: GPU driver, runtime and platform configuration - driver/CUDA compatibility, persistence mode, clocks and power, throttling, ECC, MPS and MIG sharing, container toolkit, Kubernetes GPU operator, topology-aware scheduling. Use for platform-level stalls, jitter, sharing plans and power efficiency.
---

# GPU runtime and platform configuration

## Health and envelope

```bash
nvidia-smi -q -d PERFORMANCE,CLOCK,POWER,TEMPERATURE,ECC   # throttle reasons, clocks, power, ECC
dcgmi diag -r 2                                            # health check (sandbox)
dcgmi dmon -e 155,150,203,204,1001,1002                    # power, temp, SM util, mem util, activity
```

Throttle reasons other than idle (SW power cap, HW slowdown, thermal) are findings. Compare clocks across GPUs and nodes; a slow GPU makes a straggler rank.

## Settings (sandbox host, or live with approval)

| Setting | Command | Why |
| --- | --- | --- |
| Persistence mode | `nvidia-smi -pm 1` or `nvidia-persistenced` | avoid driver reload latency |
| Lock clocks for benchmarking | `nvidia-smi -lgc <min>,<max>` | lower noise; reset with `-rgc` |
| Power limit | `nvidia-smi -pl <W>` | perf per watt tuning |
| Compute mode | `nvidia-smi -c EXCLUSIVE_PROCESS` | with MPS |
| MPS | `nvidia-cuda-mps-control -d` | many small processes sharing a GPU |
| MIG | `nvidia-smi -mig 1`, `nvidia-smi mig -cgi ... -C` | hard isolation, multitenant inference |

Perf per watt: sweep the power limit and plot throughput per watt; the best point is often 70-85% of TDP.

## Compatibility

Driver supports CUDA versions up to its own; the CUDA forward-compatibility package lets newer toolkits run on older data-center drivers. Inside containers, the host driver plus `nvidia-container-toolkit` must match the image's CUDA runtime requirements.

## Containers and Kubernetes

- Small images, pre-pulled on nodes; model weights on a fast local cache, not baked into images.
- GPU operator and device plugin; `Topology Manager` policy `single-numa-node` for latency-critical pods.
- Guaranteed QoS (requests = limits) for GPU pods; host networking or SR-IOV for RDMA.
- Every `kubectl apply/patch/scale` against a non-sandbox context is live and gated by the hook. Use `--dry-run=server` to validate.

## Scheduling and sharing

Topology-aware placement (keep a job inside one NVLink domain), bin-pack compute-heavy beside memory-heavy jobs, MIG for small inference models, quotas per tenant. Simulate a policy change before proposing it.

## Jetson power modes and AMD GPUs

On Jetson the power mode (`nvpmodel -q`) and clock lock (`jetson_clocks`) decide the ceiling; reading them is free,
changing them is a live change the owner approves (edge-deployment skill). On AMD, `rocm-smi` replaces `nvidia-smi`:
`perfctl platform` says amd-local, the guard reads VRAM, junction temperature and power through it, and power caps or
performance levels (`rocm-smi --setpoweroverdrive`, `--setperflevel`) are live like their NVIDIA counterparts.
