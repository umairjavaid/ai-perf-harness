---
name: system-inventory
description: Studying the machine before anything runs - perfctl inventory (CPU, ISA, NUMA, memory, swap, THP, PCI accelerators with bound driver and PCIe link, NVIDIA driver/CUDA/persistence/MIG/ECC/clocks/topology, desktop session, storage, NICs/RDMA, cgroups, software stack) plus the workload fingerprint and cross-node mismatches. Use first in every mission and after any upgrade or reboot.
---

# System inventory

Study the hardware first. Every later decision (GPU or CPU, batch size, cache size, thread binding,
which bottlenecks are even possible) depends on it, and a wrong assumption here wastes the whole
mission or, worse, crashes the machine.

## Step 1: `perfctl inventory` (always first)

```bash
perfctl inventory          # human-readable summary + findings; writes .perf/inventory/hardware.json
perfctl --json inventory   # full facts
```

Then `perfctl platform` names the platform adapter the mission runs on (for example `nvidia-local` or
`cpu-local`), the profilers that apply there and what has been shown on real hardware. Plan only with those
profilers; a platform listed as planned has no adapter yet, so say so instead of improvising one.

Exit code 4 means a blocking finding: stop and report it with its fix. What it captures and why
(Fregly, *AI Systems Performance Engineering*, ch. 2-3):

| Area | Facts | Why it matters |
|---|---|---|
| Accelerators | every display/3D/accelerator PCI function, vendor, **bound kernel driver**, NUMA node, boot VGA, **PCIe link speed and width vs max** | a GPU on `nouveau` or no driver is unusable for CUDA; a x8 link in a x16 slot halves host-device bandwidth; a GPU that drives the display needs VRAM headroom |
| NVIDIA | driver, CUDA, memory used/total, compute capability, persistence mode, MIG, ECC, SM clocks, power limit, temperature, `nvidia-smi topo -m`, NVLink | MIG slices, ECC overhead, clock ramp and power caps change results; topology decides parallel layouts |
| CPU | model, sockets, cores, threads, ISA (AVX2, AVX-512, AVX512-BF16/VNNI, AMX), governor, SMT | CPU backends need AVX-512/AMX for speed; `powersave` governors add noise |
| NUMA | nodes, CPUs and memory per node, numa_balancing | cross-socket memory traffic; which cores to pin near each GPU/NIC |
| Memory | total, available, swap, hugepages, THP mode, swappiness, overcommit, PSI pressure, memlock limit | budgets for the resource guard; swap on a desktop means freezes instead of clean OOMs; memlock limits pinned memory and RDMA |
| Desktop | graphical session / compositor processes | a person is using this machine: reserve RAM and cores |
| Storage | free space for project, home, HF cache, /tmp; block devices, rotational, transport | model downloads; data-loader ceilings |
| Network | NICs, link speed, MTU, RDMA devices | multi-node collectives; serving ingress |
| Host | OS, kernel, cmdline, virtualization, container, cgroup memory/CPU limits | budgets must use cgroup limits, not host totals |
| Software | Python, torch/vLLM/SGLang/TensorRT-LLM/transformers/triton versions, nvcc, docker, NVIDIA container toolkit | compatibility and the context hash |

## Step 2: workload fingerprint (`.perf/workload.json`)

Add what the probe cannot know: model, engine, dtype, workload shape, nodes. The keys in
`context_keys` form the context hash that lets a rejected idea be retried after an upgrade.

```json
{
  "hardware": {"gpus": "8x H100 SXM 80GB", "nvlink": "NV18 all-to-all", "cpu": "2x Xeon 8480+", "numa_nodes": 2},
  "driver": "560.35.03", "cuda": "12.6", "framework": "torch 2.7.0", "engine": "vllm 0.35.0",
  "model": {"name": "qwen2.5-coder-1.5b", "params_b": 1.5, "dtype": "bf16"},
  "workload": {"type": "serving", "client": "claude-code"},
  "nodes": ["a01"], "mismatches": [],
  "context_keys": ["hardware", "driver", "cuda", "framework", "engine", "model", "workload"]
}
```

## Extra read-only probes when needed

```bash
nvidia-smi -q | head -80; nvidia-smi topo -m; nvidia-smi nvlink -s; dcgmi discovery -l
lscpu; numactl -H; lstopo-no-graphics --no-io;   # lstopo is outside the book
 lspci -vvv -s <gpu-bdf> | grep -i lnk
ibstat; ibv_devinfo; ip -br link; ethtool <nic>
cat /proc/cmdline; cat /sys/kernel/mm/transparent_hugepage/enabled; ulimit -a
```

Flag mismatches across nodes (driver, firmware, clocks, NIC link state) in `mismatches`. A mismatch
is a finding, not a footnote. Then follow the `safe-execution` skill before the first heavy run.
