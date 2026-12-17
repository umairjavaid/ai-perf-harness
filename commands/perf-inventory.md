---
description: Study the machine before anything runs - perfctl inventory (CPU, NUMA, memory, PCI accelerators and drivers, PCIe links, NVIDIA state, desktop session, storage, network, cgroups, software) plus the workload fingerprint - and stop on blocking findings.
---

Use the `context-inventory` agent with the `system-inventory` and `safe-execution` skills. Observe only.

1. `perfctl inventory` writes `.perf/inventory/hardware.json`. If it exits 4, show the user each `block` finding with its fix (for a GPU without a working driver: the driver install command for them to run, or `! perfctl approve-fallback --to cpu --by <name> --reason ...` to proceed on CPU) and stop.
2. Write `.perf/inventory.json` with the workload fingerprint and any cross-node mismatch or version incompatibility as a finding.
3. Summarize for the user in a few lines: accelerator decision, cores/RAM budget the guard will allow, and every warning.

On a refresh after an upgrade or reboot, say which context keys changed: changed keys let previously rejected ideas be tried again.
