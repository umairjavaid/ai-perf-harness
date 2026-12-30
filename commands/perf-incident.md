---
description: Triage a failure (hang, NCCL timeout, NaN, ECC/XID, OOM, straggler) and rank likely causes with evidence.
argument-hint: "[what failed, job id or log path]"
disable-model-invocation: true
---

Incident: $ARGUMENTS

Use the `incident-troubleshooter` agent (it reads the `incident-triage` skill). Observe only. Collect logs, metrics and DCGM health, and return the top three likely causes ranked, each with evidence and the cheapest confirming check. Propose recovery steps; anything that drains nodes, restarts services or changes cluster policy is live and needs the human's approval.
