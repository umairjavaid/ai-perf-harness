"""Recognize heavy jobs (model servers, training launchers, GPU containers) and require the resource guard.

An unguarded model server on a workstation can exhaust RAM, swap the desktop to a standstill and
force a hard reboot. These commands may run only through `perfctl capture` (which runs preflight
and the guard) or `perfctl guard --memory-gb N -- ...`. Active whenever the aiperf hooks are on;
set AIPERF_HEAVY_GATE=off to disable (for example on a dedicated, headless benchmark node).
"""
from __future__ import annotations

import os
import re

HEAVY_PATTERNS = [
    (r"\bvllm\b\s+(serve|bench)\b|\bvllm\.entrypoints\b|-m\s+vllm\b", "vLLM server"),
    (r"\bsglang\.launch_server\b|-m\s+sglang\b", "SGLang server"),
    (r"\btrtllm-serve\b|\btrtllm-build\b|\btensorrt_llm\b.*\bserve\b", "TensorRT-LLM"),
    (r"\bllama-server\b|\bllama\.cpp\b.*\bserver\b|\bllama-cli\b", "llama.cpp"),
    (r"\bollama\b\s+(serve|run)\b", "Ollama"),
    (r"\btext-generation-launcher\b|\btgi\b\s+serve", "TGI server"),
    (r"\btritonserver\b", "Triton server"),
    (r"\btorchrun\b|\btorch\.distributed\.(run|launch)\b|\bdeepspeed\b\s|\baccelerate\b\s+launch\b", "distributed training launcher"),
    (r"\b(docker|podman)\b\s+run\b.*(--gpus|--device\s*=?\s*nvidia|vllm|sglang|tgi|ollama)", "GPU / model-server container"),
    (r"\bserve_bench\.py\b|\btrain_bench\.py\b", "aiperf benchmark workload"),
]
GUARDED = re.compile(r"\bperfctl(\.py)?\b\s+(--perf-dir\s+\S+\s+)?(capture|guard)\b")


def classify(cmd: str) -> list[str]:
    return [what for pat, what in HEAVY_PATTERNS if re.search(pat, cmd)]


def decide(cmd: str) -> dict:
    if os.environ.get("AIPERF_HEAVY_GATE", "on").strip().lower() in ("off", "0", "false", "no"):
        return {"allow": True, "what": None, "reason": "heavy gate disabled"}
    hits = classify(cmd)
    if not hits:
        return {"allow": True, "what": None, "reason": "not a heavy job"}
    if GUARDED.search(cmd) and not re.search(r"&\s*$|\bnohup\b|\bsetsid\b|\bdisown\b", cmd):
        return {"allow": True, "what": ", ".join(hits), "reason": "runs under the resource guard"}
    return {"allow": False, "what": ", ".join(hits),
            "reason": "Heavy jobs run only under the resource guard so they cannot exhaust RAM or starve the desktop: "
                      "`perfctl inventory` first, then `perfctl capture --recipe ...` (preflight + guard) or "
                      "`perfctl guard --memory-gb <expected peak GB> -- <command>`. Do not background it (&, nohup)."}
