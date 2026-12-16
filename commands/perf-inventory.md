---
description: Build or refresh the system fingerprint (.perf/inventory.json) - hardware, topology, versions, model, workload - and flag mismatches.
---

Use the `context-inventory` agent with the `system-inventory` skill. Observe only. Write `.perf/inventory.json` and list any mismatch across nodes or any version incompatibility as a finding. If this is a refresh after an upgrade, say which context keys changed: changed keys let previously rejected ideas be tried again.
