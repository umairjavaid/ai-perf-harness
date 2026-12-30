# Safety: never take the machine down

1. **Inventory first.** `perfctl inventory` runs before any plan or measurement. GPU vs CPU comes from `accelerator.status`, never from assumption. A `block` finding stops the mission until the human resolves it.
2. **Preflight every recipe.** Recipes declare `device`, `limits.memory_gb`, `limits.vram_gb` on a GPU and, when relevant, `ports`, `limits.disk_gb`, `timeout_s`. `perfctl capture` refuses when preflight fails.
3. **Heavy work runs in the guard.** Model servers, training and benchmarks run only via `perfctl capture` or `perfctl guard --memory-gb N --device gpu|cpu [--vram-gb V] -- ...`: the same preflight as a recipe, hard memory cap, reserved RAM and cores for the OS and desktop, watchdog on memory, swap growth and pressure. Never in the background. A profiler that launches the workload (`nsys profile`, `ncu`, `perf record`, `compute-sanitizer`) is heavy too. Containers get `--memory` limits from the guard and may not be detached.
4. **Machine-level changes belong to the human.** sudo, drivers, kernel modules, packages, boot configuration and reboots are blocked by hooks in every mode. Hand over the exact command and the reason.
5. **GPU memory is budgeted like RAM.** Preflight refuses a job whose `limits.vram_gb` does not fit the card's free memory minus a reserve (max(1 GB, 15%) when the GPU drives the display), and the watchdog stops a job before the card fills. Jobs read `AIPERF_GPU_MEMORY_FRACTION` and `AIPERF_VRAM_BUDGET_GB`.
6. **A GPU that is present but unusable is a stop, not a fallback,** for every job that may use it: running that on the CPU needs the human's `perfctl approve-fallback`. A job that uses no GPU goes on with `--device cpu`; never say that of a program that would use one.

Enforced by: `scripts/aiperf/hwprobe.py`, `preflight.py`, `guard.py`, `heavycheck.py`, `livecheck.decide_system`, the `pre_bash` and `pre_edit` hooks, and `perfctl baseline set` (refuses without an inventory).
