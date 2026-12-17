# Permission classes (always follow)

| Class | Meaning | Who |
| --- | --- | --- |
| Observe | Read code, configs, metrics, logs and profiles. Changes nothing outside `.perf/` hand-off files | every agent |
| Sandbox | Change things inside the Experiment Sandbox only, reversibly, under an open contract | Level 3 agents, Kernel Author, Baseline, Verification, Sandbox, Correctness |
| Live | Change a real cluster, deployment or machine-wide setting | only the orchestrator, after Guardrails approve and the human confirms |

Enforcement:

- The `pre_bash` hook classifies commands (kubectl/helm/terraform mutations, nvidia-smi device settings, sysctl writes, /proc and /sys writes, systemctl, MPS/MIG control, NIC settings, image pushes) and blocks live ones unless a human approval in `.perf/approvals/` covers the exact command prefix, the host is marked `environment.sandbox_host`, or the kube context is listed in `environment.sandbox_kube_contexts`. A `--dry-run` passes. Each command in a chained line (`&&`, `;`, `|`, `$(...)`) is judged on its own, and an approval matches whole words only.
- Only a human writes approvals: `! python3 <harness>/scripts/perfctl.py approve ...`. The hook refuses it from Claude.
- Ledgers, the baseline, verdicts and approvals are written only by perfctl; hooks block direct edits.
- Throwaway measurement and discriminating experiments under `.perf/profiles/` need no contract while they change nothing in the project. Editing project code or config needs an open contract (the `pre_edit` hook enforces it).
- Anything that affects accuracy, or cannot be undone, needs the human's yes even inside a sandbox.
