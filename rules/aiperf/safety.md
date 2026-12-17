# Safety: never take the machine down

1. **Inventory first.** `perfctl inventory` runs before any plan or measurement. GPU vs CPU comes from `accelerator.status`, never from assumption. A `block` finding stops the mission until the human resolves it.
2. **Preflight every recipe.** Recipes declare `device`, `limits.memory_gb` and, when relevant, `ports`, `limits.disk_gb`, `timeout_s`. `perfctl capture` refuses when preflight fails.
3. **Heavy work runs in the guard.** Model servers, training and benchmarks run only via `perfctl capture` or `perfctl guard --memory-gb N -- ...`: hard memory cap, reserved RAM and cores for the OS and desktop, watchdog on memory, swap growth and pressure. Never in the background.
4. **Machine-level changes belong to the human.** sudo, drivers, kernel modules, packages, boot configuration and reboots are blocked by hooks in every mode. Hand over the exact command and the reason.
5. **A GPU that is present but unusable is a stop, not a fallback.** CPU fallback needs the human's `perfctl approve-fallback`.

Enforced by: `scripts/aiperf/hwprobe.py`, `preflight.py`, `guard.py`, `heavycheck.py`, `livecheck.decide_system`, the `pre_bash` and `pre_edit` hooks, and `perfctl baseline set` (refuses without an inventory).
