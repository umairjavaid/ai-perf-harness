# Getting started

Five minutes from install to a measured, verified performance report. AIPERF is in Early Access: see [EARLY_ACCESS.md](EARLY_ACCESS.md) for what is proven vs. experimental.

## 1. Install (Linux, Python 3.9+, Claude Code 2.1.295+)

```bash
claude plugin marketplace add umairjavaid/ai-perf-harness
claude plugin install aiperf@aiperf
```

See [INSTALL.md](INSTALL.md) for manual install, uninstall, or updating, and [CLIENTS.md](CLIENTS.md) for Codex/Cursor.

## 2. Pre-flight checklist

- [ ] Project is committed to git (add `/.perf/` to `.gitignore`).
- [ ] Trusted Linux development machine (no production credentials; plug into AC power for GPU runs).
- [ ] Start Claude Code with manual approvals: `claude --permission-mode default` (or press Shift+Tab to manual mode; auto mode and `claude -p` are refused).
- [ ] Quiet machine with one reproducible command that takes seconds (not milliseconds) and prints or writes an output covering what must stay correct.

## 3. Run your first optimization

### With Claude Code (`/aiperf:perf`)

```bash
claude --permission-mode default
```

Examples across AI workloads:
- **PyTorch training:** `/aiperf:perf "python3 train.py is slow on GPU, keep train/val loss within 5%"`
- **CUDA C++ kernel:** `/aiperf:perf "./transpose (built with make) is slow on GPU, checksum must stay identical"`
- **LLM batch inference:** `/aiperf:perf "python3 serve_bench.py is slow on GPU, keep answer accuracy within 5%"`
- **CPU / data pipeline:** `/aiperf:perf "python3 preprocess.py is slow, out.json must stay identical"`

Approve commands as they come. When the turn finishes, AIPERF runs the original and final versions in turn, checks the output, rolls back anything slower or broken, and writes `.perf/reports/report.md`. Review `.perf/reports/report.md` and `git diff`, test on fresh input, and commit only what you agree with.

### Standalone `perfctl` (without Claude Code, or in Cursor / Codex / Antigravity)

```bash
perfctl start "speed up training" --run "python3 train.py" --output - \
  --device gpu --compare text --rtol 0.05 --keep "all steps and loss within 5%"
perfctl confirm-slo --by "$USER"
perfctl measure
perfctl profile --recipe .perf/recipes/main.json --iteration 0 --phase before --tool nsys
perfctl goodput .perf/profiles/000-before-nsys.sqlite
# Make one targeted edit, then:
perfctl check "FP16 autocast + SDPA + fused AdamW" --part "forward_backward=80%" --less none
perfctl close && perfctl report --print
```

For compiled C++/CUDA code, pass `--build make` to `perfctl check` and `perfctl close`. For a 2-minute CPU walkthrough with no model required, see [examples/first_run/README.md](../examples/first_run/README.md). For vLLM HTTP serving, see [examples/vllm/README.md](../examples/vllm/README.md).

## 4. What AIPERF writes

| Path | Contents |
| --- | --- |
| Your project files | Best verified version so far (failed changes are rolled back) |
| `.perf/` | Goal, runs, profiles, snapshots, ledger, `.perf/reports/report.md` |
| `~/.aiperf/` | Local cross-mission history (nothing is uploaded anywhere) |
| `~/.cache/aiperf/` | Optional profilers installed via `perfctl tools --install` |

Press Esc at any time to stop; `/aiperf:perf-status` shows progress. To revert to any version later, run `perfctl use N`, `perfctl use best`, or `perfctl use original`.
