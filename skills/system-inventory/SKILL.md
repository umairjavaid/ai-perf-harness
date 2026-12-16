---
name: system-inventory
description: Building the system fingerprint - GPUs, CPUs, NUMA, NVLink/PCIe/NIC topology, driver/CUDA/NCCL/framework/engine versions, model and workload - and flagging cross-node mismatches. Use before the first measurement and after any upgrade.
---

# System inventory

Record every fact that could change a result. The fields listed in `context_keys` form the context hash that lets a rejected idea be retried after an upgrade.

## Commands (all observe-only)

```bash
nvidia-smi -q | head -60; nvidia-smi topo -m; nvidia-smi nvlink -s
nvidia-smi --query-gpu=name,driver_version,memory.total,clocks.max.sm,power.limit,persistence_mode,mig.mode.current --format=csv
dcgmi discovery -l
lscpu; numactl -H; lstopo-no-graphics --no-io
ibstat; ibv_devinfo; ip -br link; ethtool <nic>   # read only
nvcc --version; python -c "import torch;print(torch.__version__, torch.version.cuda, torch.backends.cudnn.version(), torch.cuda.nccl.version())"
pip list 2>/dev/null | grep -Ei "torch|triton|vllm|sglang|tensorrt|transformer|flash|nccl|deepspeed|megatron"
cat /proc/cmdline; cat /sys/kernel/mm/transparent_hugepage/enabled
```

## inventory.json

```json
{
  "hardware": {"gpus": "8x H100 SXM 80GB", "nvlink": "NV18 all-to-all", "cpu": "2x Xeon 8480+", "numa_nodes": 2, "nics": ["mlx5_0 400G IB", "mlx5_1 400G IB"]},
  "driver": "560.35.03", "cuda": "12.6", "nccl": "2.23.4", "framework": "torch 2.7.0", "engine": null,
  "model": {"name": "llama-3-8b", "params_b": 8.0, "dtype": "bf16"},
  "workload": {"type": "training", "global_batch": 512, "seq_len": 4096},
  "nodes": ["a01", "a02"], "mismatches": [],
  "context_keys": ["hardware", "driver", "cuda", "nccl", "framework", "engine", "model", "workload"]
}
```

Flag mismatches across nodes (driver, firmware, clocks, NIC link state) in `mismatches`. A mismatch is a finding, not a footnote.
