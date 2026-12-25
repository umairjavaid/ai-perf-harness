# Permission classes (always follow)

| Class | Meaning | Who |
| --- | --- | --- |
| Observe | Read code, configs, metrics, logs and profiles. Changes nothing outside `.perf/` hand-off files | every agent |
| Sandbox | Change project code and config reversibly under an open contract; run heavy work only through `perfctl capture` or `perfctl guard` | Level 3 agents, Baseline, Verification, Correctness, Autotuning |
| Live | Change a real cluster, deployment or machine-wide setting | only the orchestrator, after Guardrails approve and the human confirms |

Enforcement:

- The `pre_bash` hook classifies commands (kubectl/helm/terraform mutations, nvidia-smi device settings, sysctl writes, /proc and /sys writes, systemctl, MPS/MIG control, NIC settings, image pushes) and blocks live ones unless a human approval in `.perf/approvals/` covers the exact command prefix, or a human marked the host or the kube context as a sandbox with `perfctl sandbox`. A `--dry-run` passes. Each command in a chained line (`&&`, `;`, `|`, `$(...)`) is judged on its own, and an approval matches whole words only.
- Only a human writes approvals and flips the mission switches: `perfctl approve`, `approve-fallback`, `confirm-slo`, `sandbox`, `pause`, `resume` (run as `! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py" ...`). The hook refuses them from Claude, and they are stored under `.perf/approvals/`, which agents cannot write. `confirmed_by_user`, `environment.sandbox_*` and `status: paused` inside `mission.json` are ignored.
- Ledgers, the baseline, verdicts and approvals are written only by perfctl; hooks block direct edits.
- Throwaway measurement and discriminating experiments under `.perf/profiles/` need no contract while they change nothing in the project. Editing project code or config needs an open contract, or in a light mission the first measurement (the `pre_edit` hook enforces both).
- Anything that affects accuracy, or cannot be undone, needs the human's yes even inside a sandbox.
