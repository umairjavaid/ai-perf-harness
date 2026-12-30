---
name: safe-execution
description: Running heavy work (model servers, training, benchmarks) without crashing or freezing the machine. Use before any command that loads a model or saturates CPU, GPU or RAM.
disable-model-invocation: true
---

# Safe execution

A performance harness that takes the machine down has failed, whatever its numbers say. On a
workstation an out-of-memory job does not die cleanly: the desktop swaps, freezes, and the person
has to hold the power button. The kernel OOM killer may pick the compositor before the job (Fregly
ch. 3, "Memory Isolation and Avoiding the OOM Killer"). So every heavy run goes through four gates.

## 0. One command before anything else

`perfctl doctor` prints one line per check with the fix for each failure: GPU and driver, free GPU memory and what a job may take, the RAM budget, whether the cgroup guard works, whether the session has its own memory cap, hooks, profilers, disk, battery and power profile. If it says NOT READY, stop and show the user the FAIL lines. On battery, GPU recipes are refused.

## 1. Study the machine first

`perfctl inventory` before anything else. It writes `.perf/inventory/hardware.json` and exits 4 on a
blocking finding. Read `accelerator.status`:

| status | meaning | what to do |
|---|---|---|
| `usable` | CUDA/ROCm works | plan for the GPU; a CPU-only recipe draws a warning |
| `present_unusable` | a GPU is in the PCI tree but no working driver (e.g. bound to `nouveau`) | a job that may use it: **stop**. Tell the human the fix (`sudo ubuntu-drivers install`, reboot; or a sandbox hides the GPU) or ask them to run `! perfctl approve-fallback --to cpu --by <name> --reason ...`. A job that uses no GPU goes on: perfctl decides that from its code and watches it while it runs |
| `none` | no discrete accelerator | CPU plan |

Never decide GPU vs CPU from a guess or from whether `nvidia-smi` exists. The inventory is per boot:
after a reboot or driver change, run it again (preflight refuses a stale one).

## 2. List the failure points (preflight)

Every recipe declares what it needs, and `perfctl preflight --recipe <file>` checks it against the
machine *before* the job starts. `perfctl capture` runs the same preflight and refuses on any failure.

```json
{
  "device": "cpu",
  "limits": {"memory_gb": 10, "disk_gb": 8},
  "ports": [8000],
  "timeout_s": 3600
}
```

Preflight fails on: missing or stale inventory; a GPU present but unusable without a human fallback
approval; `device: gpu` without a usable GPU; missing `device` or `limits.memory_gb`; memory need above
the safe budget; a GPU recipe without `limits.vram_gb`, or one that needs more GPU memory than is free minus the reserve; not enough disk for downloads (5 GB kept free); a port already in use; a missing
command. Warnings (shared desktop, swap, GPU driving the display, degraded PCIe link, low headroom)
are printed and belong in your hand-off.

### Estimating `limits.memory_gb`

Peak host RAM of the whole process tree (server + client + workers), not just weights:

- Weights: params x bytes/param (bf16 = 2, int8 = 1, int4 ~ 0.55). A 1.5B model in bf16 is ~3 GB.
- KV cache on CPU backends lives in host RAM: set it explicitly (vLLM CPU: `VLLM_CPU_KVCACHE_SPACE` GiB or `--kv-cache-memory-bytes`). Never leave it on an automatic fraction of RAM on a shared machine.
- Runtime, allocator, compile caches, tokenizer, Python: add 2-4 GB.
- Loading can briefly hold a second copy of the weights: add one weight size for safety.
- On GPU, host RAM still holds pinned buffers and the loader's copy.

### Estimating `limits.vram_gb` (required when `device` is `gpu`)

Peak GPU memory of the job: weights (params x bytes/param) + KV cache or activations + 0.5-1 GB runtime. Preflight compares it with the card's free memory minus a reserve: max(1 GB, 15% of the card) when the GPU also drives the display, 0.3 GB otherwise. The job then receives `AIPERF_VRAM_BUDGET_GB` and `AIPERF_GPU_MEMORY_FRACTION` (budget / card size). Engines that preallocate must be told: vLLM takes 90% of the card by default, so pass `--gpu-memory-utilization $AIPERF_GPU_MEMORY_FRACTION` or lower (`serve_bench.py` does this). The watchdog stops the job when the card's used memory passes total minus half the reserve. If the model does not fit, use quantized weights (AWQ or GPTQ 4-bit, book ch. 16), a shorter `--max-model-len`, or a smaller model; never shrink the reserve.

## 3. Run inside the guard

`perfctl capture` (recipes) and `perfctl guard --memory-gb N --device gpu|cpu [--vram-gb V] -- <cmd>` (anything else heavy: smoke tests, profilers, sanitizers) run the
same preflight and then the job. `perfctl guard` needs a fresh `perfctl inventory` even without a mission. Containers: the guard adds `--memory`, `--memory-swap`, `--cpuset-cpus` and `--cidfile` to `docker run` / `podman run`, refuses `-d`, and stops the container by id. Inside a script the `docker` command works the same way; Docker's API (testcontainers, SDKs) and systemd services do not. Give several containers their own `--memory`, so that they fit the budget together. What a job leaves running is stopped. The job runs:

- in its own process group, `nice 10`, with `oom_score_adj 800` so the job, not the desktop, is the OOM killer's first choice;
- pinned to all CPUs except reserved ones (2 on a desktop, 1 on a server);
- in a systemd user scope with `MemoryMax` and `MemorySwapMax=0` when available;
- under a watchdog (every 0.2 s) that kills the whole tree when its RSS passes 1.5x the declared need (capped by the budget), system `MemAvailable` falls below the floor kept for the OS, swap grows by 0.5 GB, or memory pressure (PSI) passes 60%.

The budget keeps max(6 GB, 20% of RAM) free on a machine with a desktop session, max(2 GB, 8%) on a
headless one. A guard kill is reported with the reason and the peak; shrink the job and try again.
Never raise `limits.memory_gb` just to get past the guard. When preflight refuses because the number was a guess, lowering it to what the job really needs is yours to decide; the reserve is not.

The pre-Bash hook blocks unguarded model servers, training launchers, GPU containers and the bundled
benchmark workloads, and blocks backgrounding a guarded job (`&`, `nohup`): an orphan escapes the
watchdog. Set `AIPERF_HEAVY_GATE=off` only on a dedicated headless benchmark node.

## 4. What stays with the human

The hooks block these always, with or without a mission, even on a sandbox host: `sudo`, driver
installs (`ubuntu-drivers`, `nvidia-installer`, `dkms`), kernel modules, system package managers,
boot configuration, reboot/shutdown, and all `perfctl approve*` commands. Write the exact command
and why in your hand-off; the human runs it.

## Failure-point checklist for a new workload

Before the first capture, the plan names each risk and its control:

1. Accelerator decided from the inventory (and the driver works).
2. Memory: estimate written in `limits.memory_gb`, KV/cache sizes set explicitly.
3. CPU: threads bound to the guard's CPUs (e.g. `VLLM_CPU_OMP_THREADS_BIND`, `OMP_NUM_THREADS`), not all cores.
4. Disk: model and cache downloads fit, caches point inside the project.
5. Ports: free; the server binds 127.0.0.1 unless remote access was asked for.
6. Time: `timeout_s` set; startup timeouts set for servers.
7. Cleanup: the job is a child of the guard so it dies with it; nothing left running after the capture.
8. Shared machine: desktop session and other tenants noted; measurements carry that noise warning.
