# Local model serving for Claude Code: vLLM before/after with aiperf

A real serving target for the harness. You deploy a local coding model with vLLM, point Claude Code
at it, then run an aiperf mission that tunes the deployment and proves the gain with the same
before/after recipe.

| File | What it is |
|---|---|
| `setup_vllm.sh` | Installs uv, Python 3.12 and vLLM (GPU or the official CPU wheel) into one directory. No sudo. |
| `serve.default.json` | The "before" deployment: vLLM's documented Claude Code setup, no tuning. |
| `serve_bench.py` | Launches a serve config and replays Claude Code style agent sessions on `/v1/messages` (streaming, tools, long shared system prompt, growing tool results, two concurrent sessions). One JSON line per trial. |
| `recipe.serve.json` | The aiperf recipe for `perfctl capture`. Outcome `session_ms`; guards for answer quality, tool-call accuracy and memory; mechanism metrics TTFT, TPOT, prefix-cache hit rate, prefill and decode throughput. |
| `cc_task.py` | Times a real `claude -p` task (fix a failing test in `fixture/`) against the local server. |

## 1. Install and deploy (before)

```bash
./setup_vllm.sh ~/temp/vllm            # auto-detects GPU; pass cpu or gpu to force
source ~/temp/vllm/env.sh
mkdir -p ~/temp/serve-mission && cp serve_bench.py cc_task.py -r fixture ~/temp/serve-mission/
cp serve.default.json ~/temp/serve-mission/serve.json
cd ~/temp/serve-mission && python3 serve_bench.py --serve serve.json --trials 3   # smoke test
```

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
claude --plugin-dir /path/to/ai-perf-harness
> /perf-mission make Claude Code faster on this local vLLM deployment: cut session_ms by 30% without
  losing answer quality or tool-call accuracy. The deployment is serve.json; the workload is
  serve_bench.py and must not change. Use .perf/recipes/serve.json (copy of recipe.serve.json).
```

The mission edits `serve.json` (engine flags and environment), never `serve_bench.py`, which is in the
recipe's `hash_files`. Each capture starts the server from scratch, so every before and after run is
a full redeploy.

## 3. Compare

`perfctl status` and `/perf-report` give the judged before/after from the ledger. For the end-user
view, start the before and the after deployment in turn and run `cc_task.py` with the same flags
against each:

```bash
python3 cc_task.py --url http://127.0.0.1:8000 --model local-coder --claude "$(command -v claude)" --trials 3
```

## CPU notes

Without a working NVIDIA driver, `setup_vllm.sh` installs vLLM's official x86 CPU wheel and `env.sh`
preloads Intel OpenMP as vLLM's CPU guide requires. CPU numbers are real but slow; keep the model
small (1.5B) and expect first-turn prefill of a long system prompt to dominate.
