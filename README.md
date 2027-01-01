# AIPERF: AI Systems Performance Engineering Harness

**Early Access (`v0.3.0-beta.2`). Experimental. Linux only, with human-in-the-loop permissions on.**

AIPERF turns Claude Code (or any coding agent via standalone `perfctl`) into a disciplined AI systems performance engineer for **PyTorch training, CUDA/Triton kernels, LLM inference (vLLM/SGLang), data pipelines, and host/container code**. Instead of guessing or claiming unverified speedups, it profiles the largest bottleneck first, times every change in turn against the original under resource limits, checks output correctness, rolls back regressions, and writes a reproducible report to `.perf/reports/report.md`.

- **Deterministic scorekeeper (`perfctl`):** stdlib-only Python CLI that measures, runs alternating A/B trials, checks outputs (exact bytes, text with `--rtol`, or JSON with `--rtol`), and restores files on any regression or wrong answer.
- **Real GPU & CPU profiling:** wraps Nsight Systems (`nsys`), PyTorch Profiler, `py-spy`, `perf`, and `ncu`, plus `perfctl goodput` (GPU active vs. copy vs. idle shares and host-wait stacks).
- **Safety hooks (Claude Code, Codex, Cursor):** fail-closed gates block `sudo`, live-system changes, unguarded model servers, unattended runs, and edits to `.perf/` results.
- **Domain playbooks:** 39 specialist roles, 45 skills, 56 scenario guides, and 122 quick-win checks grounded in *AI Systems Performance Engineering* (Fregly).

---

## Real Results

### 1. PyTorch Training (Colab Tesla T4, 25M-parameter causal transformer)

| Stage | Wall time (`perfctl`) | `nsys` + `perfctl goodput` trace | Top kernels (`nsys`) | Correctness |
| --- | --- | --- | --- | --- |
| Baseline (PyTorch defaults) | 22.07 s | 20.6 s span (79.9% working, 1.5% copy, 18.6% idle) | FP32 `volta_sgemm_128x64_*` (2.93 s, 2.31 s, 2.23 s) | baseline |
| Optimized (FP16 autocast, SDPA, fused AdamW, deferred sync) | **9.08 s (2.43x)** | 7.23 s span (55.2% working, 0.3% copy, 44.5% idle) | Turing FP16 `turing_fp16_s1688gemm` (0.52 s), `fmha_cutlassB` (0.28 s), `FusedAdamMathFunctor` (0.23 s) | identical output, verified in turn (23.62 s vs. 9.50 s) |

### 2. Blind End-to-End Missions (`v0.3.0-beta.1`, closing in-turn timings)

| Workload | Hardware | Baseline -> Final | Correctness & Guard |
| --- | --- | --- | --- |
| PyTorch training loop | Local RTX 3050 6 GB | 20.14 s -> **7.03 s (2.86x)** | loss +1.2% (within 5% bar); PyTorch profiler `goodput` 92.0% -> 99.1%; 1 regressive version auto-reverted |
| CUDA C++ kernel (`--build make`) | Colab Tesla T4 15 GB | 2.07 s -> **0.97 s (2.14x)** | exact checksum; 95.1% of measured T4 D2D bandwidth; `nsys` + `goodput` before/after |
| Python multiprocessing pipeline | Local CPU | 2.98 s -> **0.31 s (9.7x)** | identical bytes; 1 marginal version (+4.2% < 5% bar) auto-reverted |

*(Every number above comes from `perfctl` ledgers and closing alternating runs. Full evidence and limits: [docs/VALIDATION.md](docs/VALIDATION.md).)*

---

## Quickstart

### One-line install (any coding agent: Claude Code, Codex, Cursor, Antigravity)

```bash
curl -fsSL https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/main/install.sh | bash
```

Or install directly as a Claude Code plugin (requires **Linux**, **Python 3.9+**, **git**, and **Claude Code 2.1.295+**):

```bash
claude plugin marketplace add umairjavaid/ai-perf-harness
claude plugin install aiperf@aiperf
```

Start a new Claude Code session in a committed git repo (add `/.perf/` to `.gitignore`) with permission prompts on:

```bash
claude --permission-mode default
```

Then run `/aiperf:perf` with what is slow and what must stay the same:

| AI Workload | Example prompt |
| --- | --- |
| **PyTorch training** | `/aiperf:perf "python3 train.py is slow on GPU, make it faster, loss must stay within 5%"` |
| **CUDA / Triton kernel** | `/aiperf:perf "./transpose (built with make) is slow on GPU, keep the exact checksum"` |
| **LLM inference (vLLM)** | `/aiperf:perf "python3 serve_bench.py is slow, keep answer accuracy within 5%"` |
| **Data / CPU pipeline** | `/aiperf:perf "python3 preprocess.py takes 40s, make it faster, out.json must stay identical"` |

### Using `perfctl` standalone (any coding agent or by hand)

`perfctl` has zero external dependencies and works directly in Cursor, Codex, Antigravity, or a plain shell:

```bash
git clone https://github.com/umairjavaid/ai-perf-harness ~/ai-perf-harness
perfctl() { python3 ~/ai-perf-harness/scripts/perfctl.py "$@"; }

# PyTorch training with 5% numeric tolerance on stdout:
perfctl start "speed up training" --run "python3 train.py" --output - \
  --device gpu --compare text --rtol 0.05 --keep "all steps and loss within 5%"
perfctl confirm-slo --by "$USER"
perfctl measure
perfctl profile --recipe .perf/recipes/main.json --iteration 0 --phase before --tool nsys
perfctl goodput .perf/profiles/000-before-nsys.sqlite
# ...edit train.py...
perfctl check "FP16 autocast + SDPA + fused AdamW" --part "forward_backward=80%" --less none
perfctl close && perfctl report --print
```

For compiled CUDA/C++ code add `--build make`. For long-running vLLM/HTTP servers, see [examples/vllm/README.md](examples/vllm/README.md). For Codex/Cursor hook installation, see [docs/CLIENTS.md](docs/CLIENTS.md).

---

## How It Works

```
1. Inventory & preflight -> checks GPU/CPU/RAM/power/profilers; blocks unsafe or OOM runs
2. Baseline & profile    -> perfctl measure + nsys / torch.profiler / py-spy / goodput
3. Targeted change       -> optimize the largest measured bottleneck first
4. Paired A/B check      -> runs original vs. candidate in turn, checks output, rolls back failures
5. Reproducible report   -> .perf/reports/report.md (timings, noise, diff, what is left)
```

- **Two routes:** `/aiperf:perf` (default, one agent with automatic recording and hooks) and `/aiperf:perf-team` / `/aiperf:perf-mission` (multi-agent contract workflow for complex or multi-GPU problems).
- **Enforced by code, not prompts:** `perfctl` and hooks block `sudo`, live production changes, unguarded GPU servers, unattended runs (`claude -p` / auto mode), and edits to `.perf/` records.

See **[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)** for full details on profiling tool selection, `goodput`, ML tolerances, anti-reward-hacking checks, and FAQ.

---

## What Is Proven vs. Experimental

| Area | Status | Notes |
| --- | --- | --- |
| **Single-machine CPU** (`/aiperf:perf`, `perfctl`, `py-spy`, rollback) | **Enabled** | Tested in unit/eval suites and real sessions ([VALIDATION.md](docs/VALIDATION.md)) |
| **Single NVIDIA GPU** (PyTorch, CUDA C++, `nsys`, `torch.profiler`, `goodput`) | **Experimental** | Validated end to end on RTX 3050 6 GB and Colab Tesla T4 15 GB |
| **Multi-agent routes** (`/aiperf:perf-team`, `/aiperf:perf-mission`) | **Experimental** | Tested without a model; benefit over single-agent `/perf` not yet shown |
| **A100/H100, multi-GPU/distributed, TPU, AMD, Edge, K8s** | **Not validated** | Code/guides exist (`examples/tpu/`, `cluster`), never run on real hardware |
| **Unattended runs, production systems, untrusted code, Windows/macOS** | **Not supported** | Hooks are guardrails, not a security sandbox; run on a trusted Linux dev box |

**Honest caveat:** AIPERF is built for disciplined measurement, correctness checks, and auditability, not guaranteed higher speedups than plain Claude Code, and it uses more tokens and wall time. Always review `git diff` and test on fresh input before committing.

---

## Documentation

| Topic | Document |
| --- | --- |
| Profiling tools, `goodput`, ML/CUDA/vLLM & FAQ | [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) |
| 5-minute setup & first run | [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) |
| Install, update, uninstall & manual install | [docs/INSTALL.md](docs/INSTALL.md) |
| Statistical measurement & attribution rules | [docs/MEASUREMENT_METHOD.md](docs/MEASUREMENT_METHOD.md) |
| All commands, hooks, and enforcement rules | [docs/REFERENCE.md](docs/REFERENCE.md) |
| Validation evidence & known limits | [docs/VALIDATION.md](docs/VALIDATION.md) / [docs/EARLY_ACCESS.md](docs/EARLY_ACCESS.md) |
| Codex, Cursor & standalone agent setup | [docs/CLIENTS.md](docs/CLIENTS.md) |
| Troubleshooting & recovery | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) / [docs/RECOVERY.md](docs/RECOVERY.md) |
| All 56 scenario guides & book coverage | [docs/SCENARIOS.md](docs/SCENARIOS.md) / [docs/BOOK_COVERAGE.md](docs/BOOK_COVERAGE.md) |
| Architecture, decisions, roadmap & changelog | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) / [docs/DECISIONS.md](docs/DECISIONS.md) / [docs/ROADMAP.md](docs/ROADMAP.md) / [CHANGELOG.md](CHANGELOG.md) |

---

## Autonomous Fleet Optimization (Cloud / Hybrid VPC / Air-Gapped)

**OSS stays free forever (MIT).** Need `ai-perf-harness` running continuously across production inference endpoints — triggered by GitHub PRs, engine upgrades, or live vLLM/SGLang Prometheus drift, with isolated Cloud/VPC/Air-Gapped GPU runners, version-scoped Fleet Memory, and verified `$/month` GPU savings PRs? See **aiperf Cloud / Enterprise** (private commercial platform built around unmodified `ai-perf-harness`).

---

## Feedback & License

Open an issue via the [feedback or bug form](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose) (omit private code or credentials; AIPERF sends zero telemetry). Security issues: [SECURITY.md](SECURITY.md). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).

MIT License ([LICENSE](LICENSE)). Independent open-source project inspired by *AI Systems Performance Engineering* by Chris Fregly; not affiliated with the author or publisher.
