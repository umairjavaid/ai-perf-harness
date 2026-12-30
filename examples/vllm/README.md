# Local model serving for Claude Code: vLLM before/after with aiperf

A real serving target for the harness. You deploy a local coding model with vLLM, point Claude Code
at it, then run an aiperf mission that tunes the deployment and proves the gain with the same
before/after recipe.

| File | What it is |
|---|---|
| `setup_vllm.sh` | Installs uv, Python 3.12 and vLLM (GPU or the official CPU wheel) into one directory. No sudo. |
| `serve.default.json` | The "before" deployment: vLLM's documented Claude Code setup, no tuning. |
| `serve_bench.py` | Launches a serve config and replays Claude Code style agent sessions on `/v1/messages` (streaming, tools, long shared system prompt, growing tool results, two concurrent sessions). One JSON line per trial. |
| `recipe.serve.gpu.json`, `recipe.serve.cpu.json` | The aiperf recipes (pick the one for your machine; the GPU one declares `limits.vram_gb`) for `perfctl capture`. Outcome `session_ms`; guards for answer quality, tool-call accuracy and memory; mechanism metrics TTFT, TPOT, prefix-cache hit rate, prefill and decode throughput. |
| `cc_task.py` | Times a real `claude -p` task (fix a failing test in `fixture/`) against the local server. |

## 0. Study the machine first

```bash
PERFCTL="python3 /path/to/ai-perf-harness/scripts/perfctl.py"
mkdir -p ~/temp/serve-mission && cd ~/temp/serve-mission && $PERFCTL init --title "local vLLM for Claude Code"
$PERFCTL doctor --python ~/temp/vllm/venv/bin/python   # one line per check, with the fix; --python checks that the workload's torch sees the GPU (after step 1)
```

`doctor` also writes the hardware inventory. On a laptop, plug in the charger first: GPU recipes are refused on battery.

If it reports `GPU_PRESENT_UNUSABLE` (for example an NVIDIA card on the `nouveau` driver, or a sandbox
that hides the GPU), fix the driver first (`sudo ubuntu-drivers install`, reboot, run `inventory` again). To knowingly go on with
the CPU backend instead, run `$PERFCTL approve-fallback --to cpu --by <you> --reason "..."` yourself.

## 1. Install and deploy (before)

```bash
./setup_vllm.sh ~/temp/vllm            # picks GPU or CPU from the hardware; stops if a GPU has no working driver
source ~/temp/vllm/env.sh
cd ~/temp/serve-mission && cp /path/to/examples/vllm/{serve_bench.py,cc_task.py} . && cp -r /path/to/examples/vllm/fixture .
cp /path/to/examples/vllm/serve.default.json serve.json
cp /path/to/examples/vllm/recipe.serve.gpu.json .perf/recipes/serve.json   # or recipe.serve.cpu.json on a machine without a usable GPU
$PERFCTL preflight --recipe .perf/recipes/serve.json      # memory, disk, port, driver checks before anything starts
$PERFCTL guard --memory-gb 12 --device gpu --vram-gb 5 -- python3 serve_bench.py --serve serve.json --trials 2   # guarded smoke test (CPU backend: --device cpu, no --vram-gb)
```

Never start `vllm serve` or `serve_bench.py` directly: the aiperf hooks block it, because an
unbounded server can exhaust RAM and freeze a desktop. `perfctl guard` and `perfctl capture` cap
memory, reserve cores and RAM for the desktop, and kill the job before the machine starts to swap.
`serve_bench.py` also gives vLLM's CPU backend explicit bounds (4 GiB KV cache, threads on the
guard's CPUs) unless `serve.json` sets them.

Use Claude Code with it (from vLLM's Claude Code guide):

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:8000 ANTHROPIC_API_KEY=dummy ANTHROPIC_AUTH_TOKEN=dummy
export ANTHROPIC_DEFAULT_OPUS_MODEL=local-coder ANTHROPIC_DEFAULT_SONNET_MODEL=local-coder ANTHROPIC_DEFAULT_HAIKU_MODEL=local-coder
claude
```

The served name must not contain `/`. The model needs a tool-call parser that matches it (`hermes` for Qwen2.5).

## 2. Optimize with aiperf

```bash
cd ~/temp/serve-mission && git init -q && git add -A && git commit -qm before
$PERFCTL session -- claude --plugin-dir /path/to/ai-perf-harness     # one memory cap around the whole session
> /perf make Claude Code faster on this local vLLM deployment: cut session_ms by 30% without
  losing answer quality or tool-call accuracy. The deployment is serve.json; the workload is
  serve_bench.py and must not change. Use .perf/recipes/serve.json (copy of recipe.serve.gpu.json or recipe.serve.cpu.json).
```

The harness proposes the target in one sentence; confirm it yourself with `! python3 /path/to/ai-perf-harness/scripts/perfctl.py confirm-slo --by <you>`. On one GPU it runs in quick mode: quick wins from `perfctl checklist` first (prefix caching, GPU memory fraction, concurrency limit, a quantized model if the weights do not fit the card), then profiling-led iterations.

The mission edits `serve.json` (engine flags and environment), never `serve_bench.py`, which is in the
recipe's `hash_files`. Each capture starts the server from scratch, so every before and after run is
a full redeploy.

`serve_bench.py` replays scripted Claude Code sessions because that is the workload this example cares about. For a plain chat or completion workload you do not need it: point the recipe's command at the engine's own benchmark (`vllm bench serve --save-result ...`) and read its result file with `parse.file` in the recipe (see `perfctl recipe init --kind vllm`).

## 3. Compare

`perfctl status` and `/perf-report` give the judged before/after from the ledger. For the end-user
view, start the before and the after deployment in turn and run `cc_task.py` with the same flags
against each:

```bash
python3 cc_task.py --url http://127.0.0.1:8000 --model local-coder --claude "$(command -v claude)" --trials 3
```

## CPU notes

With a human-approved CPU fallback (`AIPERF_ALLOW_CPU_FALLBACK=1`) or on a machine without a GPU, `setup_vllm.sh` installs vLLM's official x86 CPU wheel and `env.sh`
preloads Intel OpenMP as vLLM's CPU guide requires. CPU numbers are real but slow; keep the model
small (1.5B) and expect first-turn prefill of a long system prompt to dominate.
