---
description: Confirm the root cause and regime of the top bottleneck with a discriminating experiment, and name the owning division.
argument-hint: "[bottleneck name, default: top of the latest breakdown]"
---

Use the `diagnosis` agent with the `regime-diagnosis` and `symptom-tables` skills on: $ARGUMENTS (default: the top unparked item in the latest breakdown). Classify the regime, list candidate causes, run the cheapest discriminating experiment in the sandbox, and write `.perf/work-orders/NNN.json`. Never hand on an unconfirmed guess; if the cause is not confirmed, say what experiment would confirm it.
